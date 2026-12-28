from unittest.mock import patch

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.test.client import BOUNDARY, MULTIPART_CONTENT, encode_multipart
from django.urls import reverse

from pdf_toolkit.extraction import index_document
from pdf_toolkit.models import Document, PublishStatus
from pdf_toolkit.search import search_pages
from pdf_toolkit.views import PUBLISHED_STATUSES
from tests.conftest import SAMPLES
from tests.pdfs import TextPage, build_pdf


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


def patch_document(client, document, data, **extra):
    """PATCH a form. Django's test client only encodes one by itself for a POST."""
    return client.patch(
        reverse("pdf_toolkit:document-detail", args=[document.pk]),
        encode_multipart(BOUNDARY, data),
        content_type=MULTIPART_CONTENT,
        **extra,
    )


def pdf_upload(*lines):
    pdf = build_pdf([TextPage(list(lines))])
    return SimpleUploadedFile("notice.pdf", pdf, content_type="application/pdf")


@pytest.fixture
def library_rules(add_sample):
    return add_sample("library-rules.pdf", title="Libary rules")


def test_patch_title_changes_nothing_else(client, staff_user, library_rules):
    client.force_login(staff_user)
    before = Document.objects.filter(pk=library_rules.pk).values().get()

    with patch("pdf_toolkit.views.schedule_extraction") as read_again:
        response = patch_document(client, library_rules, {"title": "  Library rules "})

    assert response.status_code == 200
    detail = client.get(reverse("pdf_toolkit:document-detail", args=[library_rules.pk])).json()
    assert response.json() == {**detail, "extractionStatus": Document.ExtractionStatus.DONE}
    after = Document.objects.filter(pk=library_rules.pk).values().get()
    assert after == {**before, "title": "Library rules"}
    read_again.assert_not_called()


def test_patch_title_as_urlencoded_form(client, staff_user, library_rules):
    client.force_login(staff_user)
    response = client.patch(
        reverse("pdf_toolkit:document-detail", args=[library_rules.pk]),
        "title=Library+rules+%E2%80%93+2027",
        content_type="application/x-www-form-urlencoded",
    )
    assert response.status_code == 200
    assert response.json()["title"] == "Library rules \u2013 2027"


def test_patch_file_reads_the_new_one_and_removes_the_old(
    transactional_db, client, staff_user, library_rules
):
    client.force_login(staff_user)
    url = reverse("pdf_toolkit:document-detail", args=[library_rules.pk])
    before = client.get(url).json()
    storage, old_file = library_rules.file.storage, library_rules.file.name
    old_thumbnail = library_rules.thumbnail.name

    response = patch_document(client, library_rules, {"file": sample_upload()})

    assert response.status_code == 200
    data = response.json()
    assert data == {**client.get(url).json(), "extractionStatus": Document.ExtractionStatus.DONE}
    for field in ("id", "title", "uploadedAt", "fileUrl"):
        assert data[field] == before[field]
    assert data["thumbnailUrl"] != before["thumbnailUrl"]

    document = Document.objects.get(pk=library_rules.pk)
    with document.file.open("rb") as f:
        assert f.read() == (SAMPLES / "hostel-fee-spring-2027.pdf").read_bytes()
    assert not storage.exists(old_file)
    assert not storage.exists(old_thumbnail)
    assert [hit.document for hit in search_pages("hostel fee")] == [document]
    assert search_pages("borrow") == []


def test_patch_title_and_file_together(client, staff_user, library_rules):
    client.force_login(staff_user)
    response = patch_document(
        client, library_rules, {"title": "Hostel fee", "file": sample_upload()}
    )
    assert response.status_code == 200
    assert response.json()["title"] == "Hostel fee"
    assert [hit.document.title for hit in search_pages("hostel fee")] == ["Hostel fee"]


@pytest.mark.parametrize(
    ("data", "wrong"),
    [
        ({"title": "   "}, {"title"}),
        ({"title": "x" * 256}, {"title"}),
        ({"file": "not sent as a file"}, {"file"}),
        ({"title": "Good title", "file": "not a pdf"}, {"file"}),
        ({"title": "", "file": "a good pdf"}, {"title"}),
        ({"title": "", "file": "not a pdf"}, {"title", "file"}),
    ],
)
def test_patch_saves_nothing_if_a_field_is_wrong(client, staff_user, library_rules, data, wrong):
    client.force_login(staff_user)
    files = {
        "a good pdf": sample_upload(),
        "not a pdf": SimpleUploadedFile("fake.pdf", b"not a pdf at all"),
    }
    data = {name: files.get(value, value) for name, value in data.items()}
    before = Document.objects.filter(pk=library_rules.pk).values().get()

    response = patch_document(client, library_rules, data)

    assert response.status_code == 400
    assert set(response.json()["errors"]) == wrong
    assert Document.objects.filter(pk=library_rules.pk).values().get() == before


def test_patch_gives_the_same_errors_as_an_upload(client, staff_user, library_rules):
    client.force_login(staff_user)

    def data():
        return {"title": "x" * 256, "file": SimpleUploadedFile("fake.txt", b"not a pdf")}

    uploaded = client.post(reverse("pdf_toolkit:document-list"), data())
    changed = patch_document(client, library_rules, data())
    assert (changed.status_code, changed.json()) == (uploaded.status_code, uploaded.json())


@pytest.mark.parametrize(
    ("body", "content_type", "status"),
    [
        (encode_multipart(BOUNDARY, {"name": "Library rules"}), MULTIPART_CONTENT, 400),
        # The test client leaves the content type out when there is no body.
        (b"", MULTIPART_CONTENT, 415),
        (b"title=x", "multipart/form-data", 400),
        (b'{"title": "Library rules"}', "application/json", 415),
    ],
)
def test_patch_without_a_change_it_can_read(
    client, staff_user, library_rules, body, content_type, status
):
    client.force_login(staff_user)
    url = reverse("pdf_toolkit:document-detail", args=[library_rules.pk])
    response = client.patch(url, body, content_type=content_type)
    assert response.status_code == status
    assert response.json()["error"]
    library_rules.refresh_from_db()
    assert library_rules.title == "Libary rules"


def test_patch_needs_the_same_permission_as_an_upload(
    client, regular_user, staff_user, library_rules, settings
):
    change = {"title": "Changed"}
    assert patch_document(client, library_rules, change).status_code == 401
    client.force_login(regular_user)
    assert patch_document(client, library_rules, change).status_code == 403

    settings.PDF_TOOLKIT_CAN_MANAGE = lambda request: request.user.username == "student"
    assert patch_document(client, library_rules, change).status_code == 200
    client.force_login(staff_user)
    assert patch_document(client, library_rules, {"title": "Again"}).status_code == 403
    library_rules.refresh_from_db()
    assert library_rules.title == "Changed"


def test_patch_missing_document_returns_404(client, staff_user):
    client.force_login(staff_user)
    assert patch_document(client, Document(pk=99999), {"title": "x"}).status_code == 404


def test_csrf_enforced_for_patch(staff_user, library_rules):
    csrf_client = Client(enforce_csrf_checks=True)
    csrf_client.force_login(staff_user)
    change = {"title": "Library rules"}
    assert patch_document(csrf_client, library_rules, change).status_code == 403

    csrf_client.get("/admin/")
    token = csrf_client.cookies["csrftoken"].value
    response = patch_document(csrf_client, library_rules, change, HTTP_X_CSRFTOKEN=token)
    assert response.status_code == 200


def test_patch_title_while_the_pdf_is_being_read(client, staff_user, library_rules):
    """The reader saves its own fields, so a new title mustn't put old values back."""
    client.force_login(staff_user)
    documents = Document.objects.filter(pk=library_rules.pk)
    documents.update(extraction_status=Document.ExtractionStatus.BEING_READ, page_count=0)

    def finish_reading(*args):
        documents.update(extraction_status=Document.ExtractionStatus.DONE, page_count=7)
        return {"title": "Library rules"}, {}

    with patch("pdf_toolkit.views._clean_fields", side_effect=finish_reading):
        response = patch_document(client, library_rules, {"title": "Library rules"})

    assert response.json()["pageCount"] == 7
    assert response.json()["extractionStatus"] == Document.ExtractionStatus.DONE


def test_patch_file_with_celery_replaces_a_read_in_progress(
    client, staff_user, library_rules, django_capture_on_commit_callbacks
):
    client.force_login(staff_user)
    Document.objects.filter(pk=library_rules.pk).update(
        extraction_status=Document.ExtractionStatus.BEING_READ
    )
    with (
        patch("pdf_toolkit.extraction.use_celery", return_value=True),
        patch("pdf_toolkit.tasks.index_document_task.delay", create=True) as delay,
        django_capture_on_commit_callbacks(execute=True),
    ):
        response = patch_document(client, library_rules, {"file": sample_upload()})

    assert response.status_code == 200
    assert response.json()["extractionStatus"] == Document.ExtractionStatus.WAITING
    delay.assert_called_once_with(library_rules.pk, library_rules.extraction_version + 1)


@pytest.fixture
def held_notice(client, staff_user):
    client.force_login(staff_user)
    file = pdf_upload("Mess coordinator: 9876543210")
    response = client.post(
        reverse("pdf_toolkit:document-list"), {"title": "Mess notice", "file": file}
    )
    document = Document.objects.get(pk=response.json()["id"])
    assert document.publish_status == PublishStatus.NEEDS_REVIEW
    return document


@pytest.mark.parametrize(
    ("change", "status"),
    [
        ({"title": "Mess timings"}, PublishStatus.NEEDS_REVIEW),
        ({"file": ["Mess coordinator: 9123456789"]}, PublishStatus.NEEDS_REVIEW),
        ({"file": ["Dinner is from 7:30 pm"]}, PublishStatus.CLEAN),
    ],
)
def test_patch_notice_held_for_review(client, held_notice, change, status):
    if "file" in change:
        change = {"file": pdf_upload(*change["file"])}
    assert patch_document(client, held_notice, change).status_code == 200

    held_notice.refresh_from_db()
    assert held_notice.publish_status == status
    public = client.get(reverse("pdf_toolkit:document-file", args=[held_notice.pk]))
    assert public.status_code == (200 if status == PublishStatus.CLEAN else 404)


@pytest.mark.parametrize("reviewed", [PublishStatus.APPROVED, PublishStatus.REDACTED])
@pytest.mark.parametrize(
    ("line", "status"),
    [
        ("Mess coordinator: 9123456789", PublishStatus.NEEDS_REVIEW),
        ("Dinner is from 7:30 pm", PublishStatus.CLEAN),
    ],
)
def test_patch_file_is_not_covered_by_an_earlier_review(
    client, held_notice, reviewed, line, status
):
    Document.objects.filter(pk=held_notice.pk).update(publish_status=reviewed)

    assert patch_document(client, held_notice, {"title": "Mess timings"}).status_code == 200
    held_notice.refresh_from_db()
    assert held_notice.publish_status == reviewed

    assert patch_document(client, held_notice, {"file": pdf_upload(line)}).status_code == 200
    held_notice.refresh_from_db()
    assert held_notice.publish_status == status


@pytest.mark.parametrize("published", PUBLISHED_STATUSES)
@pytest.mark.parametrize(
    ("line", "status"),
    [
        ("Mess coordinator: 9123456789", PublishStatus.NEEDS_REVIEW),
        ("Dinner is from 7:30 pm", PublishStatus.CLEAN),
    ],
)
def test_patch_file_of_published_notice_is_hidden_until_it_is_checked(
    client, held_notice, django_capture_on_commit_callbacks, published, line, status
):
    Document.objects.filter(pk=held_notice.pk).update(publish_status=published)
    url = reverse("pdf_toolkit:document-file", args=[held_notice.pk])
    with (
        patch("pdf_toolkit.extraction.use_celery", return_value=True),
        patch("pdf_toolkit.tasks.index_document_task.delay", create=True) as delay,
    ):
        with django_capture_on_commit_callbacks(execute=True):
            patch_document(client, held_notice, {"title": "Mess timings"})
        assert client.get(url).status_code == 200

        with django_capture_on_commit_callbacks(execute=True):
            patch_document(client, held_notice, {"file": pdf_upload(line)})
        assert client.get(url).status_code == 404

    # What the Celery worker does.
    pk, version = delay.call_args.args
    assert index_document(Document.objects.get(pk=pk), expected_version=version)
    held_notice.refresh_from_db()
    assert held_notice.publish_status == status
    assert client.get(url).status_code == (200 if status == PublishStatus.CLEAN else 404)
