"""Apps registering their own models' PDFs: the whole flow, with tests/testapp."""

from datetime import date, datetime, timezone
from unittest import mock

import pytest
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ImproperlyConfigured
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.urls import reverse

from pdf_toolkit import registry
from pdf_toolkit.models import IndexedFile
from pdf_toolkit.search import search_pages
from tests.testapp.models import Brochure, JobDescription, Notice

from .conftest import SAMPLES

EXAM = "exam-schedule-autumn-2026.pdf"
FEE = "hostel-fee-spring-2027.pdf"


def sample(name):
    return ContentFile((SAMPLES / name).read_bytes(), name=name)


@pytest.fixture
def saved(django_capture_on_commit_callbacks):
    """Save an object and run what's waiting for the commit, as a real request would."""

    def save(obj):
        with django_capture_on_commit_callbacks(execute=True):
            obj.save()
        return obj

    return save


def notice(saved, name=EXAM, **fields):
    fields.setdefault("subject", "End semester examination schedule")
    return saved(Notice(attachment=sample(name) if name else "", **fields))


def search(client, query):
    response = client.get(reverse("pdf_toolkit:search"), {"q": query})
    assert response.status_code == 200
    return response.json()["results"]


# ---------------------------------------------------------------- indexing


@pytest.mark.django_db
def test_saving_a_notice_indexes_its_pdf_where_it_is(saved):
    exam = notice(saved)

    indexed = IndexedFile.objects.get(object_id=exam.pk)
    assert indexed.content_object == exam
    assert indexed.field_name == "attachment"
    assert indexed.file_name == exam.attachment.name
    assert indexed.page_count == 2
    assert indexed.index_error == ""
    assert indexed.date == exam.published_at
    assert "Forenoon" in indexed.pages.get(number=1).text


@pytest.mark.django_db
def test_saving_again_with_the_same_file_doesnt_extract_it_again(saved):
    exam = notice(saved)
    with mock.patch("pdf_toolkit.extraction._extract") as extract:
        exam.subject = "Exam schedule (revised)"
        saved(exam)
    extract.assert_not_called()
    assert IndexedFile.objects.get(object_id=exam.pk).page_count == 2


@pytest.mark.django_db
def test_a_file_replaced_under_the_same_name_is_indexed_again(saved, client):
    # Storage that overwrites files (S3 does by default) keeps the name when the content
    # changes. The new text must be found, and the old text must not.
    exam = notice(saved)
    name = exam.attachment.name
    indexed = IndexedFile.objects.get(object_id=exam.pk)
    old_hash = indexed.file_sha256
    assert len(old_hash) == 64

    storage = exam.attachment.storage
    storage.delete(name)
    with storage.open(name, "wb") as f:
        f.write((SAMPLES / FEE).read_bytes())
    assert exam.attachment.name == name

    exam.subject = "Hostel fee (replaced file, same name)"
    saved(exam)

    indexed.refresh_from_db()
    assert indexed.file_name == name
    assert indexed.file_sha256 != old_hash
    assert indexed.page_count == 1
    assert search(client, "mess advance")[0]["object"]["id"] == exam.pk
    assert search(client, "Forenoon") == []


@pytest.mark.django_db
def test_a_new_file_is_indexed_again(saved, client):
    exam = notice(saved)
    exam.attachment = sample(FEE)
    saved(exam)

    indexed = IndexedFile.objects.get(object_id=exam.pk)
    assert indexed.page_count == 1
    assert search(client, "mess advance")[0]["object"]["id"] == exam.pk
    assert search(client, "Forenoon") == []


@pytest.mark.django_db
def test_clearing_the_file_or_deleting_the_object_removes_its_index(saved, client):
    exam = notice(saved)
    exam.attachment = ""
    saved(exam)
    assert not IndexedFile.objects.exists()

    fee = notice(saved, FEE, subject="Hostel fee")
    fee.delete()
    assert not IndexedFile.objects.exists()
    assert search(client, "mess advance") == []


@pytest.mark.django_db
def test_a_broken_pdf_doesnt_stop_the_save_and_is_recorded(saved):
    broken = saved(Notice(subject="Broken", attachment=ContentFile(b"not a pdf", name="x.pdf")))

    assert Notice.objects.filter(pk=broken.pk).exists()
    indexed = IndexedFile.objects.get(object_id=broken.pk)
    assert indexed.index_error
    assert indexed.page_count == 0


@pytest.mark.django_db
def test_indexing_never_raises_into_the_apps_save(saved):
    # Even something unexpected, not just a bad PDF, mustn't stop a notice
    # from being saved: the app's save is what matters.
    with mock.patch("pdf_toolkit.extraction._index_object", side_effect=RuntimeError("boom")):
        exam = notice(saved)
    assert Notice.objects.filter(pk=exam.pk).exists()


# ---------------------------------------------------------------- search


@pytest.mark.django_db
def test_search_points_back_to_the_apps_object(saved, client):
    exam = notice(saved)

    [hit] = [r for r in search(client, "Forenoon") if "object" in r]
    assert hit["page"] == 1
    assert "Forenoon" in hit["snippet"]
    assert hit["object"] == {
        "type": "testapp.notice",
        "id": exam.pk,
        "title": "End semester examination schedule",
        "url": f"/noticeboard/{exam.pk}/",
        "fileUrl": exam.attachment.url,
        "date": exam.published_at.isoformat(),
    }


@pytest.mark.django_db
def test_file_url_from_register_is_used_instead_of_the_media_link(saved, client):
    jd = saved(JobDescription(company="Made-up Labs", pdf=sample(FEE)))
    [hit] = search(client, "mess advance")
    assert hit["object"]["fileUrl"] == f"/placement/jd/{jd.pk}/file/"
    # Without a title function, the object's str() is used.
    assert hit["object"]["title"] == "Made-up Labs"
    assert hit["object"]["url"] is None


@pytest.mark.django_db
def test_documents_and_app_objects_come_out_together_newest_first(saved, client, add_sample):
    old_notice = notice(saved, published_at=datetime(2020, 1, 1, tzinfo=timezone.utc))
    document = add_sample(EXAM, title="Exam schedule document")  # uploaded now
    new_notice = notice(saved, published_at=datetime(2099, 1, 1, tzinfo=timezone.utc))

    order = [
        ("document", r["document"]["id"]) if "document" in r else ("object", r["object"]["id"])
        for r in search(client, "Forenoon")
    ]
    newest_first = [("object", new_notice.pk), ("document", document.pk), ("object", old_notice.pk)]
    assert order == newest_first


@pytest.mark.django_db
def test_visible_to_decides_who_finds_what(saved, client):
    private = notice(saved, subject="Draft", is_public=False)

    assert search(client, "Forenoon") == []

    staff = get_user_model().objects.create_user("warden", is_staff=True)
    client.force_login(staff)
    assert [r["object"]["id"] for r in search(client, "Forenoon")] == [private.pk]


@pytest.mark.django_db
def test_date_filter_uses_the_date_the_object_is_sorted_by(saved):
    # The notice's own date decides, not when its row was saved, so the
    # filters keep and drop it the same way the results are ordered.
    old = notice(saved, subject="Old", published_at=datetime(2020, 1, 1, tzinfo=timezone.utc))
    new = notice(saved, subject="New", published_at=datetime(2026, 6, 1, tzinfo=timezone.utc))

    assert [hit.obj.pk for hit in search_pages("Forenoon", date_from=date(2026, 1, 1))] == [new.pk]
    assert [hit.obj.pk for hit in search_pages("Forenoon", date_to=date(2021, 1, 1))] == [old.pk]
    assert {hit.obj.pk for hit in search_pages("Forenoon", date_from=date(2019, 1, 1))} == {
        old.pk,
        new.pk,
    }


@pytest.mark.django_db
def test_visible_to_is_applied_before_the_limit(saved):
    # Three newer private notices would fill a limit of 1 if they were only
    # filtered out afterwards. The public one must still be found.
    public = notice(saved, subject="Public", published_at=datetime(2020, 1, 1, tzinfo=timezone.utc))
    for _ in range(3):
        notice(saved, subject="Private", is_public=False)

    hits = search_pages("Forenoon", limit=1, user=None)
    assert [hit.obj.pk for hit in hits] == [public.pk]


@pytest.mark.django_db
def test_documents_api_has_no_object_fields(add_sample, client):
    fee = add_sample(FEE)
    [hit] = search(client, "mess advance")
    assert set(hit) == {"document", "page", "snippet", "olderVersions", "replaced", "matchingPages"}
    assert hit["document"]["id"] == fee.pk


# ---------------------------------------------------------------- register()


def test_register_refuses_a_model_whose_key_isnt_an_integer():
    with pytest.raises(ImproperlyConfigured, match="primary key isn't an integer"):
        registry.register(Brochure, file_field="file")
    assert registry.registration_for(Brochure) is None


def test_register_refuses_a_missing_or_wrong_field():
    with pytest.raises(ImproperlyConfigured, match="already registered"):
        registry.register(Notice, file_field="attachment")
    registry.unregister(JobDescription)
    try:
        with pytest.raises(ImproperlyConfigured, match="no field called"):
            registry.register(JobDescription, file_field="missing")
        with pytest.raises(ImproperlyConfigured, match="not a FileField"):
            registry.register(JobDescription, file_field="company")
    finally:
        registry.register(
            JobDescription, file_field="pdf", file_url=lambda jd: f"/placement/jd/{jd.pk}/file/"
        )


# ---------------------------------------------------------------- reindex


@pytest.mark.django_db
def test_reindex_model_catches_up_on_changes_made_without_signals(saved, client, capsys):
    exam = notice(saved)
    fee = notice(saved, FEE, subject="Hostel fee")
    # Neither of these sends a signal.
    Notice.objects.filter(pk=exam.pk).update(attachment="")
    Notice.objects.filter(pk=fee.pk).delete()
    # (A queryset delete does send post_delete, so put a stale index back by hand.)
    IndexedFile.objects.create(
        content_type=ContentType.objects.get_for_model(Notice),
        object_id=fee.pk,
        field_name="attachment",
        file_name="gone.pdf",
        date=datetime(2020, 1, 1, tzinfo=timezone.utc),
    )

    call_command("reindex", "--model", "testapp.notice")

    assert not IndexedFile.objects.exists()
    assert search(client, "Forenoon") == []
    assert "removed 1 for deleted objects" in capsys.readouterr().out


@pytest.mark.django_db
def test_reindex_model_needs_a_registered_model():
    from django.core.management.base import CommandError

    with pytest.raises(CommandError, match="isn't registered"):
        call_command("reindex", "--model", "testapp.brochure")
