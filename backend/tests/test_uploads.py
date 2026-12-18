from pathlib import Path
from unittest.mock import Mock

import pytest
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.urls import reverse

from pdf_toolkit.models import Document

from .conftest import SAMPLES

ONE_MB = 1024 * 1024
REAL_PDF = (SAMPLES / "library-rules.pdf").read_bytes()
TOO_BIG = REAL_PDF + b"\x00" * (2 * ONE_MB)
# The start of a HEIC photo, the kind of file someone might rename to .pdf.
PHOTO = b"\x00\x00\x00\x18ftypheic" + b"\x00" * 100

# The document page has an inline for its pages, so every post needs these.
NO_PAGES = {
    "pages-TOTAL_FORMS": "0",
    "pages-INITIAL_FORMS": "0",
    "pages-MIN_NUM_FORMS": "0",
    "pages-MAX_NUM_FORMS": "0",
}


@pytest.fixture(autouse=True)
def small_limit(settings):
    settings.PDF_TOOLKIT_MAX_UPLOAD_MB = 1


def add_document(admin_client, name, content):
    upload = SimpleUploadedFile(name, content, content_type="application/pdf")
    return admin_client.post(
        reverse("admin:pdf_toolkit_document_add"),
        {"title": "Test notice", "file": upload, **NO_PAGES},
    )


def file_errors(response):
    return response.context["adminform"].form.errors["file"]


def media_files(settings):
    media = Path(settings.MEDIA_ROOT)
    if not media.exists():
        return []
    return [path for path in media.rglob("*") if path.is_file()]


def test_admin_refuses_a_file_over_the_limit(admin_client, settings):
    response = add_document(admin_client, "big.pdf", TOO_BIG)

    assert response.status_code == 200
    assert "the limit is 1 MB" in file_errors(response)[0]
    assert Document.objects.count() == 0
    assert media_files(settings) == []


def test_size_message_for_a_file_just_over_the_limit(admin_client):
    just_over = REAL_PDF + b"\x00" * (ONE_MB - len(REAL_PDF) + 1)

    response = add_document(admin_client, "big.pdf", just_over)

    assert file_errors(response)[0] == "This file is 1.1 MB, but the limit is 1 MB."


def test_admin_refuses_a_file_that_isnt_a_pdf(admin_client, settings):
    response = add_document(admin_client, "notice.pdf", PHOTO)

    assert response.status_code == 200
    assert "isn't a PDF" in file_errors(response)[0]
    assert Document.objects.count() == 0
    assert media_files(settings) == []


def test_invalid_upload_does_not_schedule_celery_extraction(admin_client, settings, monkeypatch):
    settings.PDF_TOOLKIT_USE_CELERY = True
    schedule = Mock()
    monkeypatch.setattr("pdf_toolkit.admin.schedule_extraction", schedule)

    response = add_document(admin_client, "notice.pdf", PHOTO)

    assert response.status_code == 200
    assert "isn't a PDF" in file_errors(response)[0]
    schedule.assert_not_called()
    assert Document.objects.count() == 0


def test_admin_accepts_a_real_pdf(admin_client):
    response = add_document(admin_client, "library-rules.pdf", REAL_PDF)

    assert response.status_code == 302
    assert Document.objects.count() == 1


def test_admin_accepts_a_pdf_with_stray_bytes_before_the_header(admin_client):
    response = add_document(admin_client, "scan.pdf", b"\r\n " + REAL_PDF)

    assert response.status_code == 302
    assert Document.objects.count() == 1


def test_title_of_a_document_over_the_limit_can_still_be_edited(admin_client):
    document = Document(title="Old title")
    document.file.save("big.pdf", ContentFile(TOO_BIG), save=True)

    response = admin_client.post(
        reverse("admin:pdf_toolkit_document_change", args=[document.pk]),
        {"title": "New title", **NO_PAGES},
    )

    assert response.status_code == 302
    document.refresh_from_db()
    assert document.title == "New title"


def test_changing_the_limit_needs_no_migration(db, settings):
    settings.PDF_TOOLKIT_MAX_UPLOAD_MB = 2

    call_command("makemigrations", "pdf_toolkit", "--check", "--dry-run")
