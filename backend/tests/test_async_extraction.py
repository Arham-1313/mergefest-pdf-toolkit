import sys
from unittest.mock import MagicMock

import pytest
from django.core.checks import Error, run_checks
from django.core.exceptions import ImproperlyConfigured
from django.core.files import File
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.urls import reverse

from pdf_toolkit import extraction, tasks
from pdf_toolkit.extraction import Extraction, PageText, index_document, schedule_extraction
from pdf_toolkit.models import Document, Page

from .conftest import SAMPLES

NOT_A_PDF = b"%PDF-1.4 this is not really a pdf"


def _enable_fake_celery(monkeypatch):
    """Simulate Celery being installed and capture .delay() calls."""
    monkeypatch.setattr(
        "pdf_toolkit.extraction.importlib.util.find_spec",
        lambda name: object() if name == "celery" else None,
    )
    delay_mock = MagicMock()
    monkeypatch.setattr(tasks.index_document_task, "delay", delay_mock, raising=False)
    return delay_mock


def test_tasks_module_imports_without_celery(monkeypatch):
    monkeypatch.setitem(sys.modules, "celery", None)
    assert callable(tasks.index_document_task)


def test_use_celery_without_celery_installed_raises(db, settings, monkeypatch):
    settings.PDF_TOOLKIT_USE_CELERY = True
    monkeypatch.setattr("pdf_toolkit.extraction.importlib.util.find_spec", lambda _name: None)

    doc = Document.objects.create(title="Test", file="test.pdf")
    with pytest.raises(ImproperlyConfigured):
        schedule_extraction(doc)


def test_schedule_extraction_inline_when_celery_disabled(db, settings):
    settings.PDF_TOOLKIT_USE_CELERY = False
    path = SAMPLES / "library-rules.pdf"
    doc = Document(title="Library")
    with path.open("rb") as f:
        doc.file.save(path.name, File(f), save=True)

    assert doc.extraction_status == Document.ExtractionStatus.WAITING
    assert doc.extraction_version == 0

    result = schedule_extraction(doc)
    doc.refresh_from_db()

    assert result is True
    assert doc.extraction_status == Document.ExtractionStatus.DONE
    assert doc.extraction_version == 1
    assert doc.pages.count() == 1


def test_schedule_extraction_queues_on_commit_when_celery_enabled(
    db, settings, monkeypatch, django_capture_on_commit_callbacks
):
    settings.PDF_TOOLKIT_USE_CELERY = True
    delay_mock = _enable_fake_celery(monkeypatch)

    path = SAMPLES / "library-rules.pdf"
    doc = Document(title="Library")
    with path.open("rb") as f:
        doc.file.save(path.name, File(f), save=True)

    with django_capture_on_commit_callbacks(execute=True) as callbacks:
        result = schedule_extraction(doc)
        # Not queued yet before transaction commits
        assert delay_mock.call_count == 0

    assert len(callbacks) == 1
    doc.refresh_from_db()
    assert result is None
    assert doc.extraction_status == Document.ExtractionStatus.WAITING
    assert doc.extraction_version == 1
    delay_mock.assert_called_once_with(doc.pk, 1)


def test_task_extracts_document_and_updates_status(db):
    path = SAMPLES / "exam-schedule-autumn-2026.pdf"
    doc = Document(title="Exam Schedule")
    with path.open("rb") as f:
        doc.file.save(path.name, File(f), save=True)
    doc.extraction_version = 1
    doc.save(update_fields=["extraction_version"])

    assert tasks.index_document_task(doc.pk, 1) is True

    doc.refresh_from_db()
    assert doc.extraction_status == Document.ExtractionStatus.DONE
    assert doc.page_count == 2
    assert doc.pages.count() == 2
    assert doc.thumbnail
    assert doc.thumbnail.storage.exists(doc.thumbnail.name)


def test_duplicate_tasks_do_not_reextract_or_overwrite_success(db, monkeypatch):
    doc = Document(title="Duplicate task")
    with (SAMPLES / "library-rules.pdf").open("rb") as f:
        doc.file.save("duplicate.pdf", File(f), save=True)
    doc.extraction_version = 1
    doc.save(update_fields=["extraction_version"])
    thumbnail_mock = MagicMock()
    monkeypatch.setattr("pdf_toolkit.extraction.make_thumbnail", thumbnail_mock)

    extract_calls = 0
    duplicate_results = []

    def fake_extract(_pdf_bytes):
        nonlocal extract_calls
        extract_calls += 1
        assert (
            Document.objects.get(pk=doc.pk).extraction_status
            == Document.ExtractionStatus.BEING_READ
        )
        if extract_calls == 1:
            duplicate_results.append(tasks.index_document_task(doc.pk, expected_version=1))
        return Extraction(pages=[PageText("Extracted once", Page.Source.PDF)])

    monkeypatch.setattr("pdf_toolkit.extraction._extract", fake_extract)

    assert tasks.index_document_task(doc.pk, expected_version=0) is False
    assert tasks.index_document_task(doc.pk, expected_version=1) is True
    assert duplicate_results == [False]
    assert extract_calls == 1
    assert thumbnail_mock.call_count == 1

    doc.refresh_from_db()
    existing_pages = list(doc.pages.values_list("number", "text", "source", "error"))
    assert doc.extraction_status == Document.ExtractionStatus.DONE

    doc.file.storage.delete(doc.file.name)
    assert tasks.index_document_task(doc.pk, expected_version=1) is False

    doc.refresh_from_db()
    assert doc.extraction_status == Document.ExtractionStatus.DONE
    assert doc.index_error == ""
    assert list(doc.pages.values_list("number", "text", "source", "error")) == existing_pages
    assert extract_calls == 1


def test_thumbnail_failure_does_not_fail_background_extraction(db, monkeypatch):
    doc = Document(title="Thumbnail failure")
    with (SAMPLES / "library-rules.pdf").open("rb") as f:
        doc.file.save("thumbnail-failure.pdf", File(f), save=True)
    doc.extraction_version = 1
    doc.save(update_fields=["extraction_version"])

    def fail_thumbnail(*_args, **_kwargs):
        raise OSError("thumbnail storage unavailable")

    monkeypatch.setattr("pdf_toolkit.extraction.make_thumbnail", fail_thumbnail)

    assert tasks.index_document_task(doc.pk, expected_version=1) is True
    doc.refresh_from_db()
    assert doc.extraction_status == Document.ExtractionStatus.DONE
    assert doc.pages.count() == 1


def test_deleted_document_during_extraction_is_safe(db, monkeypatch):
    doc = Document(title="Deleted during extraction")
    with (SAMPLES / "library-rules.pdf").open("rb") as f:
        doc.file.save("deleted-during-extraction.pdf", File(f), save=True)
    doc.extraction_version = 1
    doc.save(update_fields=["extraction_version"])

    def delete_during_extraction(_pdf_bytes):
        Document.objects.filter(pk=doc.pk).delete()
        return Extraction([PageText("orphan result", Page.Source.PDF)])

    monkeypatch.setattr("pdf_toolkit.extraction._extract", delete_during_extraction)

    assert tasks.index_document_task(doc.pk, expected_version=1) is False
    assert not Document.objects.filter(pk=doc.pk).exists()


def test_stale_failure_does_not_overwrite_newer_success(db, monkeypatch):
    old_pdf = (SAMPLES / "library-rules.pdf").read_bytes()
    new_pdf = (SAMPLES / "hostel-fee-spring-2027.pdf").read_bytes()
    doc = Document(title="Stale failure")
    doc.file.save("old.pdf", ContentFile(old_pdf), save=True)
    doc.extraction_version = 1
    doc.save(update_fields=["extraction_version"])

    def replace_then_fail(pdf_bytes):
        if pdf_bytes == old_pdf:
            doc.file.save("new.pdf", ContentFile(new_pdf), save=True)
            Document.objects.filter(pk=doc.pk).update(
                extraction_version=2,
                extraction_status=Document.ExtractionStatus.WAITING,
            )
            assert tasks.index_document_task(doc.pk, expected_version=2) is True
            raise ValueError("old extraction failed")
        return Extraction([PageText("new result", Page.Source.PDF)])

    monkeypatch.setattr("pdf_toolkit.extraction._extract", replace_then_fail)

    assert tasks.index_document_task(doc.pk, expected_version=1) is False
    doc.refresh_from_db()
    assert doc.extraction_version == 2
    assert doc.extraction_status == Document.ExtractionStatus.DONE
    assert doc.index_error == ""
    assert doc.pages.get().text == "new result"


def test_task_marks_broken_pdf_failed(db):
    doc = Document(title="Broken")
    doc.file.save("broken.pdf", ContentFile(NOT_A_PDF), save=True)
    doc.extraction_version = 1
    doc.save(update_fields=["extraction_version"])

    assert tasks.index_document_task(doc.pk, 1) is False

    doc.refresh_from_db()
    assert doc.extraction_status == Document.ExtractionStatus.FAILED
    assert doc.index_error


def test_deleted_document_while_queued_is_ignored(db):
    assert tasks.index_document_task(999999, 1) is False


def test_stale_task_does_not_overwrite_newer_upload(db):
    doc = Document(title="Notice")
    with (SAMPLES / "hostel-fee-spring-2027.pdf").open("rb") as f:
        doc.file.save("v2.pdf", File(f), save=True)

    doc.extraction_version = 2
    doc.extraction_status = Document.ExtractionStatus.WAITING
    doc.save(update_fields=["extraction_version", "extraction_status"])

    # Stale task for version 1 arrives late and must be ignored
    assert tasks.index_document_task(doc.pk, expected_version=1) is False
    doc.refresh_from_db()
    assert doc.extraction_version == 2
    assert doc.extraction_status == Document.ExtractionStatus.WAITING
    assert doc.pages.count() == 0

    # Current task for version 2 succeeds
    assert tasks.index_document_task(doc.pk, expected_version=2) is True
    doc.refresh_from_db()
    assert doc.extraction_status == Document.ExtractionStatus.DONE
    assert doc.pages.count() == 1


def test_stale_task_does_not_modify_newer_completed_extraction(db, add_sample, monkeypatch):
    doc = add_sample("library-rules.pdf")
    doc.extraction_version = 2
    doc.extraction_status = Document.ExtractionStatus.DONE
    doc.index_error = "Preserve existing error state"
    doc.save(update_fields=["extraction_version", "extraction_status", "index_error"])
    existing_pages = list(doc.pages.values_list("number", "text", "source", "error"))
    existing_page_count = doc.page_count
    existing_index_error = doc.index_error
    extract_calls = []

    def fake_extract(_pdf_bytes):
        extract_calls.append(True)
        pytest.fail("A stale task must not perform extraction")

    monkeypatch.setattr("pdf_toolkit.extraction._extract", fake_extract)

    assert tasks.index_document_task(doc.pk, expected_version=1) is False
    doc.refresh_from_db()

    assert extract_calls == []
    assert doc.extraction_version == 2
    assert doc.extraction_status == Document.ExtractionStatus.DONE
    assert doc.page_count == existing_page_count
    assert doc.index_error == existing_index_error
    assert list(doc.pages.values_list("number", "text", "source", "error")) == existing_pages


def test_stale_task_discarded_if_version_changes_mid_extraction(db, monkeypatch):
    doc = Document(title="Race condition")
    with (SAMPLES / "library-rules.pdf").open("rb") as f:
        doc.file.save("race.pdf", File(f), save=True)
    doc.extraction_version = 1
    doc.save(update_fields=["extraction_version"])

    def fake_extract(_pdf_bytes):
        Document.objects.filter(pk=doc.pk).update(
            extraction_version=2,
            extraction_status=Document.ExtractionStatus.WAITING,
        )
        return Extraction(pages=[PageText("Stale page text", Page.Source.PDF)])

    monkeypatch.setattr("pdf_toolkit.extraction._extract", fake_extract)

    assert index_document(doc, expected_version=1) is False
    doc.refresh_from_db()
    assert doc.extraction_version == 2
    assert doc.extraction_status == Document.ExtractionStatus.WAITING
    assert doc.pages.count() == 0


def test_admin_upload_queues_when_celery_enabled(
    admin_client, settings, monkeypatch, django_capture_on_commit_callbacks
):
    settings.PDF_TOOLKIT_USE_CELERY = True
    delay_mock = _enable_fake_celery(monkeypatch)

    add_url = reverse("admin:pdf_toolkit_document_add")
    get_resp = admin_client.get(add_url)
    data = {
        key: val
        for key, val in get_resp.context["adminform"].form.initial.items()
        if val is not None
    }
    for inline in get_resp.context["inline_admin_formsets"]:
        prefix = inline.formset.prefix
        mgmt = inline.formset.management_form.initial
        data.update(
            {
                f"{prefix}-TOTAL_FORMS": str(mgmt["TOTAL_FORMS"]),
                f"{prefix}-INITIAL_FORMS": str(mgmt["INITIAL_FORMS"]),
                f"{prefix}-MIN_NUM_FORMS": str(mgmt["MIN_NUM_FORMS"]),
                f"{prefix}-MAX_NUM_FORMS": str(mgmt["MAX_NUM_FORMS"]),
            }
        )
    data["title"] = "Uploaded via Admin"

    with (
        (SAMPLES / "library-rules.pdf").open("rb") as f,
        django_capture_on_commit_callbacks(execute=True),
    ):
        response = admin_client.post(
            add_url,
            {**data, "file": f},
            follow=True,
        )

    assert response.status_code == 200
    if "adminform" in response.context:
        pytest.fail(f"Admin form validation failed: {response.context['adminform'].form.errors}")

    doc = Document.objects.get(title="Uploaded via Admin")
    assert doc.extraction_status == Document.ExtractionStatus.WAITING
    assert doc.extraction_version == 1
    delay_mock.assert_called_once_with(doc.pk, 1)


@pytest.mark.parametrize(
    "old_status",
    [
        Document.ExtractionStatus.BEING_READ,
        Document.ExtractionStatus.FAILED,
        Document.ExtractionStatus.DONE,
    ],
)
def test_admin_reindex_action_queues_when_celery_enabled(
    admin_client,
    add_sample,
    settings,
    monkeypatch,
    django_capture_on_commit_callbacks,
    old_status,
):
    doc = add_sample("library-rules.pdf")
    doc.extraction_version = 4
    doc.extraction_status = old_status
    doc.save(update_fields=["extraction_version", "extraction_status"])
    settings.PDF_TOOLKIT_USE_CELERY = True
    delay_mock = _enable_fake_celery(monkeypatch)

    with django_capture_on_commit_callbacks(execute=True):
        response = admin_client.post(
            reverse("admin:pdf_toolkit_document_changelist"),
            {"action": "reindex", "_selected_action": [str(doc.pk)]},
            follow=True,
        )

    assert response.status_code == 200
    doc.refresh_from_db()
    assert doc.extraction_status == Document.ExtractionStatus.WAITING
    assert doc.extraction_version == 5
    delay_mock.assert_called_once_with(doc.pk, 5)


def test_commands_queue_when_celery_enabled(
    db, capsys, settings, monkeypatch, django_capture_on_commit_callbacks
):
    settings.PDF_TOOLKIT_USE_CELERY = True
    delay_mock = _enable_fake_celery(monkeypatch)

    with django_capture_on_commit_callbacks(execute=True):
        call_command("add_pdfs", str(SAMPLES / "library-rules.pdf"))

    out = capsys.readouterr().out
    assert "library-rules.pdf: added (extraction queued)." in out
    doc = Document.objects.get()
    delay_mock.assert_called_once_with(doc.pk, 1)

    delay_mock.reset_mock()
    with django_capture_on_commit_callbacks(execute=True):
        call_command("reindex")

    out = capsys.readouterr().out
    assert "Queued extraction for 1 document(s)." in out
    delay_mock.assert_called_once_with(doc.pk, 2)


def test_real_celery_eager_mode_extracts_on_commit(
    db, settings, monkeypatch, django_capture_on_commit_callbacks
):
    pytest.importorskip("celery")
    make_thumbnail = extraction.make_thumbnail
    thumbnail_versions = []

    def make_thumbnail_after_extraction(document, expected_version=None):
        document.refresh_from_db()
        assert document.extraction_status == Document.ExtractionStatus.DONE
        assert document.pages.count() == 1
        thumbnail_versions.append(expected_version)
        return make_thumbnail(document, expected_version=expected_version)

    monkeypatch.setattr("pdf_toolkit.extraction.make_thumbnail", make_thumbnail_after_extraction)
    monkeypatch.setitem(tasks.index_document_task.app.conf, "task_always_eager", True)
    monkeypatch.setitem(tasks.index_document_task.app.conf, "task_eager_propagates", True)

    settings.PDF_TOOLKIT_USE_CELERY = True

    path = SAMPLES / "library-rules.pdf"
    doc = Document(title="Eager Celery")
    with path.open("rb") as f:
        doc.file.save(path.name, File(f), save=True)

    with django_capture_on_commit_callbacks(execute=True):
        result = schedule_extraction(doc)

    assert result is None
    doc.refresh_from_db()
    assert doc.extraction_status == Document.ExtractionStatus.DONE
    assert doc.extraction_version == 1
    assert doc.pages.count() == 1
    assert doc.thumbnail
    assert thumbnail_versions == [1]


def test_celery_system_check_passes_when_setting_unset_or_false(settings, monkeypatch):
    monkeypatch.setattr("pdf_toolkit.checks.importlib.util.find_spec", lambda _name: None)

    if hasattr(settings, "PDF_TOOLKIT_USE_CELERY"):
        delattr(settings, "PDF_TOOLKIT_USE_CELERY")
    assert run_checks() == []

    settings.PDF_TOOLKIT_USE_CELERY = False
    assert run_checks() == []


def test_celery_system_check_fails_when_enabled_without_celery(settings, monkeypatch):
    settings.PDF_TOOLKIT_USE_CELERY = True
    monkeypatch.setattr("pdf_toolkit.checks.importlib.util.find_spec", lambda _name: None)

    errors = run_checks()
    assert len(errors) == 1
    assert isinstance(errors[0], Error)
    assert errors[0].id == "pdf_toolkit.E001"
    assert (
        'pip install "django-pdf-toolkit[celery] @ '
        "git+https://github.com/IMGIITRoorkee/mergefest-pdf-toolkit#subdirectory=backend"
        in errors[0].hint
    )


def test_celery_system_check_passes_when_enabled_with_celery(settings, monkeypatch):
    settings.PDF_TOOLKIT_USE_CELERY = True
    monkeypatch.setattr(
        "pdf_toolkit.checks.importlib.util.find_spec",
        lambda name: object() if name == "celery" else None,
    )

    assert run_checks() == []
