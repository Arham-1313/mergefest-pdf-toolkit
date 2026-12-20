from unittest.mock import patch

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse

from pdf_toolkit.models import Document
from tests.conftest import SAMPLES


def allow_by_username(request):
    return request.user.username == "poster"


def sample_upload(name="hostel-fee-spring-2027.pdf"):
    data = (SAMPLES / name).read_bytes()
    return SimpleUploadedFile(name, data, content_type="application/pdf")


@pytest.fixture
def staff_user(django_user_model):
    return django_user_model.objects.create_user("staff", password="pw", is_staff=True)


@pytest.fixture
def regular_user(django_user_model):
    return django_user_model.objects.create_user("student", password="pw", is_staff=False)


def test_upload_requires_login(client, db):
    response = client.post(
        reverse("pdf_toolkit:document-list"),
        {"title": "New notice", "file": sample_upload()},
    )
    assert response.status_code == 401
    assert Document.objects.count() == 0


def test_upload_forbids_non_staff_by_default(client, regular_user):
    client.force_login(regular_user)
    response = client.post(
        reverse("pdf_toolkit:document-list"),
        {"title": "New notice", "file": sample_upload()},
    )
    assert response.status_code == 403
    assert Document.objects.count() == 0


def test_upload_success_matches_detail_shape(client, staff_user):
    client.force_login(staff_user)
    response = client.post(
        reverse("pdf_toolkit:document-list"),
        {"title": "Spring hostel fee", "file": sample_upload()},
    )

    assert response.status_code == 201
    data = response.json()
    doc = Document.objects.get(pk=data["id"])
    detail = client.get(reverse("pdf_toolkit:document-detail", args=[doc.pk])).json()

    assert data == {**detail, "extractionStatus": Document.ExtractionStatus.DONE}
    assert doc.title == "Spring hostel fee"
    assert doc.page_count == 1
    assert doc.has_text


def test_upload_with_celery_reports_waiting(transactional_db, client, staff_user, settings):
    settings.PDF_TOOLKIT_USE_CELERY = True
    client.force_login(staff_user)

    with (
        patch("pdf_toolkit.extraction.use_celery", return_value=True),
        patch("pdf_toolkit.tasks.index_document_task.delay", create=True) as mock_delay,
    ):
        response = client.post(
            reverse("pdf_toolkit:document-list"),
            {"title": "Queued notice", "file": sample_upload()},
        )

    assert response.status_code == 201
    data = response.json()
    assert data["extractionStatus"] == Document.ExtractionStatus.WAITING
    assert data["pageCount"] == 0
    assert data["thumbnailUrl"] is None
    mock_delay.assert_called_once()


def test_upload_missing_fields_returns_per_field_errors(client, staff_user):
    client.force_login(staff_user)
    response = client.post(reverse("pdf_toolkit:document-list"), {})

    assert response.status_code == 400
    errors = response.json()["errors"]
    assert "title" in errors
    assert "file" in errors


def test_upload_rejects_non_pdf_via_validator(client, staff_user):
    client.force_login(staff_user)
    fake = SimpleUploadedFile("fake.pdf", b"not a pdf at all", content_type="application/pdf")
    response = client.post(
        reverse("pdf_toolkit:document-list"),
        {"title": "Fake", "file": fake},
    )

    assert response.status_code == 400
    errors = response.json()["errors"]
    assert "file" in errors
    assert "PDF" in errors["file"]
    assert Document.objects.count() == 0


def test_upload_rejects_oversized_pdf_via_validator(client, staff_user, settings):
    settings.PDF_TOOLKIT_MAX_UPLOAD_MB = 0
    client.force_login(staff_user)
    response = client.post(
        reverse("pdf_toolkit:document-list"),
        {"title": "Too big", "file": sample_upload()},
    )

    assert response.status_code == 400
    errors = response.json()["errors"]
    assert "file" in errors
    assert "limit" in errors["file"]
    assert Document.objects.count() == 0


def test_upload_custom_permission_dotted_path(client, django_user_model, settings):
    settings.PDF_TOOLKIT_CAN_MANAGE = "tests.test_api_write.allow_by_username"
    allowed = django_user_model.objects.create_user("poster", password="pw", is_staff=False)
    denied = django_user_model.objects.create_user("other", password="pw", is_staff=True)

    client.force_login(denied)
    res_denied = client.post(
        reverse("pdf_toolkit:document-list"),
        {"title": "Blocked", "file": sample_upload()},
    )
    assert res_denied.status_code == 403

    client.force_login(allowed)
    res_allowed = client.post(
        reverse("pdf_toolkit:document-list"),
        {"title": "Allowed", "file": sample_upload()},
    )
    assert res_allowed.status_code == 201


def test_upload_custom_permission_callable(client, regular_user, settings):
    settings.PDF_TOOLKIT_CAN_MANAGE = lambda request: request.user.username == "student"
    client.force_login(regular_user)

    response = client.post(
        reverse("pdf_toolkit:document-list"),
        {"title": "Callable allowed", "file": sample_upload()},
    )
    assert response.status_code == 201


def test_delete_requires_login_and_permission(client, add_sample, regular_user):
    doc = add_sample("library-rules.pdf", title="Library rules")
    url = reverse("pdf_toolkit:document-detail", args=[doc.pk])

    assert client.delete(url).status_code == 401
    assert Document.objects.filter(pk=doc.pk).exists()

    client.force_login(regular_user)
    assert client.delete(url).status_code == 403
    assert Document.objects.filter(pk=doc.pk).exists()


def test_delete_removes_document_and_pdf_file(transactional_db, client, add_sample, staff_user):
    doc = add_sample("library-rules.pdf", title="Library rules")
    storage = doc.file.storage
    file_name = doc.file.name
    assert storage.exists(file_name)

    client.force_login(staff_user)
    response = client.delete(reverse("pdf_toolkit:document-detail", args=[doc.pk]))

    assert response.status_code == 204
    assert not Document.objects.filter(pk=doc.pk).exists()
    assert not storage.exists(file_name)


def test_delete_missing_document_returns_404(client, staff_user):
    client.force_login(staff_user)
    response = client.delete(reverse("pdf_toolkit:document-detail", args=[99999]))
    assert response.status_code == 404


def test_csrf_enforced_for_upload_and_delete(transactional_db, staff_user):
    csrf_client = Client(enforce_csrf_checks=True)
    csrf_client.force_login(staff_user)

    list_url = reverse("pdf_toolkit:document-list")

    # POST without CSRF token is rejected with 403.
    res_no_csrf = csrf_client.post(
        list_url,
        {"title": "No CSRF", "file": sample_upload()},
    )
    assert res_no_csrf.status_code == 403
    assert Document.objects.count() == 0

    # Fetch a CSRF cookie (e.g. from the admin login page) and pass it in the header.
    csrf_client.get("/admin/")
    token = csrf_client.cookies["csrftoken"].value

    res_upload = csrf_client.post(
        list_url,
        {"title": "With CSRF", "file": sample_upload()},
        HTTP_X_CSRFTOKEN=token,
    )
    assert res_upload.status_code == 201
    doc_id = res_upload.json()["id"]
    detail_url = reverse("pdf_toolkit:document-detail", args=[doc_id])

    # DELETE without CSRF token is rejected with 403.
    res_del_no_csrf = csrf_client.delete(detail_url)
    assert res_del_no_csrf.status_code == 403
    assert Document.objects.filter(pk=doc_id).exists()

    # DELETE with CSRF token succeeds.
    res_del = csrf_client.delete(detail_url, HTTP_X_CSRFTOKEN=token)
    assert res_del.status_code == 204
    assert not Document.objects.filter(pk=doc_id).exists()
