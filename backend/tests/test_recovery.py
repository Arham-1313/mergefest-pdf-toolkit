import time
from datetime import timedelta
from unittest.mock import Mock

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.urls import reverse
from django.utils import timezone

from pdf_toolkit import extraction, tasks
from pdf_toolkit.models import Document

from .conftest import SAMPLES

READING = Document.ExtractionStatus.BEING_READ


def reading(age=3600):
    return Document.objects.create(
        title="Reading",
        file="notice.pdf",
        extraction_version=3,
        extraction_status=READING,
        extraction_started_at=timezone.now() - timedelta(seconds=age),
    )


def test_stuck_cannot_reindex_a_registered_model():
    with pytest.raises(CommandError, match="--stuck only applies to documents"):
        call_command("reindex", "--model", "testapp.notice", "--stuck")


def test_interrupted_import_recovers_same_document(db, settings, monkeypatch, capsys):
    settings.PDF_TOOLKIT_EXTRACTION_TIMEOUT = 60
    with monkeypatch.context() as patch:
        patch.setattr(extraction, "_extract", Mock(side_effect=KeyboardInterrupt))
        with pytest.raises(KeyboardInterrupt):
            call_command("add_pdfs", str(SAMPLES / "library-rules.pdf"))
    assert "reindex --stuck" in capsys.readouterr().err
    doc = Document.objects.get()
    assert doc.extraction_status == READING
    assert doc.extraction_started_at is not None
    assert doc.page_count == 0
    call_command("reindex", "--stuck")
    doc.refresh_from_db()
    assert doc.extraction_version == 1
    Document.objects.filter(pk=doc.pk).update(
        extraction_started_at=timezone.now() - timedelta(seconds=61)
    )
    call_command("reindex", "--stuck")
    assert f"Retried stuck document {doc.pk}" in capsys.readouterr().out
    recovered = Document.objects.get()
    assert recovered.pk == doc.pk
    assert recovered.has_text
    assert recovered.extraction_version == 2
    assert recovered.extraction_status == Document.ExtractionStatus.DONE
    assert recovered.extraction_started_at is recovered.extraction_heartbeat_at is None
    assert tasks.index_document_task(doc.pk, 1) is False


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("stage", ["_extract", "_read_tables"])
def test_long_read_keeps_heartbeat_and_refuses_concurrent_reindex(settings, monkeypatch, stage):
    settings.PDF_TOOLKIT_EXTRACTION_TIMEOUT = 2
    read = getattr(extraction, stage)

    def slow_read(*args):
        doc = Document.objects.get()
        start = doc.extraction_started_at
        # A heartbeat from a previous stage cannot prove this stage is protected.
        previous = doc.extraction_heartbeat_at
        deadline = time.monotonic() + 5
        while doc.extraction_heartbeat_at == previous and time.monotonic() < deadline:
            time.sleep(0.05)
            doc.refresh_from_db()
        assert doc.extraction_heartbeat_at > (previous or start)
        assert doc.extraction_started_at == start
        Document.objects.filter(pk=doc.pk).update(extraction_started_at=start - timedelta(hours=1))
        call_command("reindex", "--stuck")
        call_command("reindex", str(doc.pk))
        doc.refresh_from_db()
        assert doc.extraction_status == READING
        assert doc.extraction_version == 1
        return read(*args)

    monkeypatch.setattr(extraction, stage, slow_read)
    call_command("add_pdfs", str(SAMPLES / "library-rules.pdf"))
    doc = Document.objects.get()
    assert doc.extraction_status == Document.ExtractionStatus.DONE, doc.index_error
    assert doc.extraction_version == 1
    assert doc.extraction_started_at is doc.extraction_heartbeat_at is None


def test_recheck_after_selection_cannot_steal_renewed_or_replaced_job(db):
    doc = reading()
    row = Document.objects.filter(pk=doc.pk)
    row.update(extraction_heartbeat_at=timezone.now())
    assert extraction.schedule_extraction(doc, stuck_only=True) is extraction.SKIPPED
    row.update(extraction_heartbeat_at=None, extraction_version=4)
    assert extraction.schedule_extraction(doc, stuck_only=True) is extraction.SKIPPED
    doc.refresh_from_db()
    assert doc.extraction_version == 4
    assert doc.extraction_status == READING


def test_recovery_queues_once_after_commit(db, monkeypatch, django_capture_on_commit_callbacks):
    stale = reading()
    live = reading(age=1)
    Document.objects.create(title="Waiting", file="waiting.pdf")
    monkeypatch.setattr(extraction, "use_celery", lambda: True)
    delay = Mock()
    monkeypatch.setattr(tasks.index_document_task, "delay", delay, raising=False)
    with django_capture_on_commit_callbacks(execute=True):
        call_command("reindex", "--stuck")
        call_command("reindex", "--stuck")
        delay.assert_not_called()
    delay.assert_called_once_with(stale.pk, 4)
    stale.refresh_from_db()
    live.refresh_from_db()
    assert live.extraction_status == READING
    assert stale.extraction_status == Document.ExtractionStatus.WAITING
    assert stale.extraction_started_at is stale.extraction_heartbeat_at is None
    assert tasks.index_document_task(stale.pk, 3) is False
    assert tasks.index_document_task(stale.pk, 4) is False  # missing PDF
    stale.refresh_from_db()
    assert stale.extraction_status == Document.ExtractionStatus.FAILED
    assert stale.extraction_started_at is stale.extraction_heartbeat_at is None


def test_admin_marks_expired_reader_and_skips_live_job(admin_client):
    reading()
    live = reading(age=120)
    url = reverse("admin:pdf_toolkit_document_changelist")
    html = " ".join(admin_client.get(url).content.decode().split())
    assert "Reading time" in html
    assert "1 hour (stuck)" in html
    assert "2 minutes" in html
    admin_client.post(url, {"action": "reindex", "_selected_action": [str(live.pk)]})
    live.refresh_from_db()
    assert live.extraction_status == READING
    assert live.extraction_version == 3


def test_celery_redelivery_waits_before_reclaiming(
    db, settings, monkeypatch, django_capture_on_commit_callbacks
):
    pytest.importorskip("celery")
    from celery.exceptions import Retry

    settings.PDF_TOOLKIT_USE_CELERY = True
    settings.PDF_TOOLKIT_EXTRACTION_TIMEOUT = 300
    task = tasks.index_document_task
    assert task.acks_late and task.reject_on_worker_lost
    doc = reading(age=10)
    retry = Mock(side_effect=Retry())
    delay = Mock()
    monkeypatch.setattr(task, "retry", retry)
    monkeypatch.setattr(task, "delay", delay)
    task.push_request(delivery_info={"redelivered": True})
    try:
        with pytest.raises(Retry):
            task.run(doc.pk, 3)
        retry.assert_called_once_with(countdown=301)
        delay.assert_not_called()
    finally:
        task.pop_request()

    task.push_request(retries=1)
    try:
        assert task.run(doc.pk, 3) is False
        delay.assert_not_called()
        Document.objects.filter(pk=doc.pk).update(
            extraction_started_at=timezone.now() - timedelta(seconds=310)
        )
        with django_capture_on_commit_callbacks(execute=True):
            assert task.run(doc.pk, 3)
        delay.assert_called_once_with(doc.pk, 4)
    finally:
        task.pop_request()
