"""Apps registering their own models' PDFs: the whole flow, with tests/testapp."""

import copy
import io
import pickle
from datetime import date, datetime, timezone
from unittest import mock

import pytest
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ImproperlyConfigured
from django.core.files import File
from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage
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


# ---------------------------------------------------------------- with Celery


class Queue:
    """Stands in for Celery: keeps what was queued, and runs it when the test says so."""

    def __init__(self):
        self.sent = []
        self.broken = False

    def delay(self, *args):
        if self.broken:
            raise ConnectionError("broker unreachable")
        self.sent.append(args)

    def run(self, args):
        from pdf_toolkit.tasks import index_object_task

        return index_object_task(*args)

    def run_all(self):
        sent, self.sent = self.sent, []
        return [self.run(args) for args in sent]


@pytest.fixture
def queue(settings, monkeypatch):
    from pdf_toolkit import tasks

    settings.PDF_TOOLKIT_USE_CELERY = True
    monkeypatch.setattr(
        "pdf_toolkit.extraction.importlib.util.find_spec",
        lambda name: object() if name == "celery" else None,
    )
    queue = Queue()
    monkeypatch.setattr(tasks.index_object_task, "delay", queue.delay, raising=False)
    return queue


@pytest.fixture
def reindex(django_capture_on_commit_callbacks):
    """Run `reindex --model` for notices, and what it leaves for the commit."""

    def run():
        with django_capture_on_commit_callbacks(execute=True):
            call_command("reindex", "--model", "testapp.notice")

    return run


@pytest.fixture
def no_reading():
    """Fail the test if a PDF's pages are read."""
    with mock.patch("pdf_toolkit.extraction._extract", side_effect=AssertionError("read")) as m:
        yield m


def with_details(name="placement.pdf"):
    from tests.pdfs import TextPage, build_pdf

    lines = ["Placement drive shortlist", "Student Email: student23@me.iitr.ac.in"]
    return ContentFile(build_pdf([TextPage(lines)]), name=name)


def waiting(obj):
    return IndexedFile.objects.get(object_id=obj.pk)


@pytest.mark.django_db
def test_with_celery_saving_only_queues_the_work(saved, client, queue, no_reading):
    exam = notice(saved)

    # Identifiers a broker can carry, not the object.
    assert queue.sent == [("testapp.notice", exam.pk, 1, False)]
    indexed = waiting(exam)
    assert indexed.publish_status == "pending"
    assert indexed.page_count == 0 and not indexed.pages.exists()
    assert search(client, "Forenoon") == []


@pytest.mark.django_db
def test_with_celery_the_task_reads_the_file_and_search_finds_it(saved, client, queue):
    exam = notice(saved)

    assert queue.run_all() == [True]

    indexed = waiting(exam)
    assert indexed.publish_status == "clean"
    assert indexed.pages.count() == indexed.page_count > 0 and indexed.file_sha256
    assert search(client, "Forenoon")[0]["object"]["id"] == exam.pk


@pytest.mark.django_db
def test_without_celery_nothing_is_queued(saved, client, monkeypatch):
    from pdf_toolkit import tasks

    delay = mock.Mock()
    monkeypatch.setattr(tasks.index_object_task, "delay", delay, raising=False)

    exam = notice(saved)

    delay.assert_not_called()
    assert search(client, "Forenoon")[0]["object"]["id"] == exam.pk


@pytest.mark.django_db
def test_task_copes_with_the_object_being_deleted_first(saved, queue):
    exam = notice(saved)
    exam.delete()

    assert queue.run_all() == [False]
    assert not IndexedFile.objects.exists()


@pytest.mark.django_db
def test_task_copes_with_the_file_being_cleared_first(saved, queue):
    exam = notice(saved)
    exam.attachment = ""
    saved(exam)

    # Clearing the file reads nothing, so it isn't queued.
    assert len(queue.sent) == 1
    assert not IndexedFile.objects.exists()
    assert queue.run_all() == [False]
    assert not IndexedFile.objects.exists()


@pytest.mark.django_db
def test_task_for_a_model_that_is_no_longer_registered_does_nothing(saved, queue):
    exam = notice(saved)

    assert queue.run(("testapp.gone", exam.pk, 1, False)) is False
    assert waiting(exam).publish_status == "pending"


@pytest.mark.django_db
def test_task_reads_the_file_the_object_has_when_it_runs(saved, client, queue):
    exam = notice(saved)
    # Replaced without a signal before the first task ran.
    fee = sample(FEE)
    name = exam.attachment.storage.save("notices/fee.pdf", fee)
    Notice.objects.filter(pk=exam.pk).update(attachment=name)

    assert queue.run_all() == [True]

    assert search(client, "mess advance")[0]["object"]["id"] == exam.pk
    assert search(client, "Forenoon") == []


@pytest.mark.django_db
@pytest.mark.parametrize("order", [(0, 1), (1, 0)])
def test_two_saves_close_together_end_with_the_latest_file(saved, client, queue, order):
    exam = notice(saved)
    exam.attachment = sample(FEE)
    saved(exam)
    first, second = queue.sent

    results = [queue.run(queue.sent[i]) for i in order]

    # The earlier save's task stores nothing, whenever it runs.
    assert results[order.index(0)] is False and results[order.index(1)] is True
    assert (first[2], second[2]) == (1, 2)
    assert search(client, "mess advance")[0]["object"]["id"] == exam.pk
    assert search(client, "Forenoon") == []


@pytest.mark.django_db
def test_a_task_overtaken_while_it_reads_stores_nothing(saved, client, queue):
    from pdf_toolkit import extraction

    exam = notice(saved)
    real_extract = extraction._extract
    overtaken = []

    def replaced_meanwhile(pdf_bytes):
        pages = real_extract(pdf_bytes)
        if not overtaken:
            # The notice gets a new file while the first task is still reading the old one.
            overtaken.append(True)
            exam.attachment = sample(FEE)
            saved(exam)
        return pages

    first = queue.sent.pop()
    with mock.patch("pdf_toolkit.extraction._extract", side_effect=replaced_meanwhile):
        assert queue.run(first) is False

    indexed = waiting(exam)
    assert indexed.publish_status == "pending" and not indexed.pages.exists()
    assert search(client, "Forenoon") == []

    assert queue.run_all() == [True]
    assert search(client, "mess advance")[0]["object"]["id"] == exam.pk
    assert search(client, "Forenoon") == []


@pytest.mark.django_db
def test_with_celery_saving_without_changing_the_pdf_reads_nothing(saved, client, queue):
    exam = notice(saved)
    queue.run_all()
    indexed_at = waiting(exam).indexed_at

    with mock.patch("pdf_toolkit.extraction._extract", side_effect=AssertionError("read")):
        exam.subject = "Revised examination schedule"
        exam.published_at = datetime(2026, 11, 1, tzinfo=timezone.utc)
        saved(exam)
        again = Notice.objects.get(pk=exam.pk)
        saved(again)

    assert queue.sent == []
    indexed = waiting(exam)
    assert indexed.indexed_at == indexed_at and indexed.publish_status == "clean"
    assert indexed.date == datetime(2026, 11, 1, tzinfo=timezone.utc)
    result = search(client, "Forenoon")[0]["object"]
    assert result["title"] == "Revised examination schedule"


@pytest.mark.django_db
def test_with_celery_uploading_the_same_pdf_again_keeps_an_approval(saved, client, queue):
    held = saved(Notice(subject="Placement", attachment=with_details()))
    queue.run_all()
    indexed = waiting(held)
    assert indexed.publish_status == "needs_review"
    indexed.pii_findings.update(is_fine=True)
    indexed.publish_status = "approved"
    indexed.save(update_fields=["publish_status"])

    # Storage gives the same bytes a new name. It's still the file that was approved.
    held.attachment = with_details()
    saved(held)

    assert queue.sent == []
    indexed.refresh_from_db()
    assert indexed.publish_status == "approved"
    assert indexed.file_name == held.attachment.name
    assert search(client, "shortlist")[0]["object"]["id"] == held.pk


@pytest.mark.django_db
def test_a_replaced_file_is_not_searchable_until_it_has_been_checked(saved, client, queue):
    exam = notice(saved)
    queue.run_all()
    assert search(client, "Forenoon")

    exam.attachment = with_details()
    saved(exam)

    # Waiting: neither the old file's text nor the new one's.
    indexed = waiting(exam)
    assert indexed.publish_status == "pending"
    assert not indexed.pages.exists() and not indexed.pii_findings.exists()
    assert search(client, "Forenoon") == []
    assert search(client, "shortlist") == []

    assert queue.run_all() == [True]

    # Checked, and held for review because of the email address in it.
    indexed.refresh_from_db()
    assert indexed.publish_status == "needs_review"
    assert indexed.pii_findings.count() == 1
    assert search(client, "shortlist") == []
    assert search(client, "Forenoon") == []


@pytest.mark.django_db
def test_a_file_overwritten_under_the_same_name_counts_as_replaced(saved, client, queue):
    exam = notice(saved)
    queue.run_all()
    name = exam.attachment.name
    storage = exam.attachment.storage

    # What S3 does by default: the new file takes the old one's name.
    storage.delete(name)
    keep_name = mock.patch.object(
        FileSystemStorage, "get_available_name", lambda self, name, max_length=None: name
    )
    with keep_name:
        exam.attachment = ContentFile((SAMPLES / FEE).read_bytes(), name=EXAM)
        saved(exam)
    assert exam.attachment.name == name

    assert waiting(exam).publish_status == "pending"
    assert search(client, "Forenoon") == []
    assert queue.run_all() == [True]
    assert search(client, "mess advance")[0]["object"]["id"] == exam.pk


@pytest.mark.django_db
@pytest.mark.parametrize("save_object", [False, True])
def test_a_file_stored_with_fieldfile_save_under_the_same_name_counts_as_replaced(
    saved, client, queue, django_capture_on_commit_callbacks, save_object
):
    exam = notice(saved)
    queue.run_all()
    name = exam.attachment.name
    storage = exam.attachment.storage
    assert search(client, "Forenoon")

    # attachment.save() writes to storage at once, and this storage keeps the name.
    storage.delete(name)
    keep_name = mock.patch.object(
        FileSystemStorage, "get_available_name", lambda self, name, max_length=None: name
    )
    with keep_name, django_capture_on_commit_callbacks(execute=True):
        exam.attachment.save(EXAM, sample(FEE), save=save_object)
        if not save_object:
            exam.save()
    assert exam.attachment.name == name

    indexed = waiting(exam)
    assert indexed.publish_status == "pending" and not indexed.pages.exists()
    assert search(client, "Forenoon") == []
    assert len(queue.sent) == 1
    assert queue.run_all() == [True]
    assert search(client, "mess advance")[0]["object"]["id"] == exam.pk
    assert search(client, "Forenoon") == []


@pytest.mark.django_db
def test_fieldfile_save_of_the_same_pdf_keeps_an_approval(saved, queue):
    held = saved(Notice(subject="Placement", attachment=with_details()))
    queue.run_all()
    indexed = waiting(held)
    indexed.publish_status = "approved"
    indexed.save(update_fields=["publish_status"])

    held.attachment.save("placement.pdf", with_details(), save=False)
    saved(held)

    assert queue.sent == []
    indexed.refresh_from_db()
    assert indexed.publish_status == "approved"
    assert indexed.file_name == held.attachment.name


@pytest.mark.django_db
def test_fieldfile_save_of_a_plain_file_object_is_hashed_too(saved, queue):
    import io

    exam = notice(saved)
    queue.run_all()

    exam.attachment.save("fee.pdf", io.BytesIO((SAMPLES / FEE).read_bytes()), save=False)
    saved(exam)

    assert waiting(exam).publish_status == "pending"
    assert len(queue.sent) == 1


def test_unregistering_gives_the_field_its_own_file_class_back():
    field = JobDescription._meta.get_field("pdf")
    noting = field.attr_class
    registry.unregister(JobDescription)
    try:
        assert field.attr_class is not noting
        assert issubclass(noting, field.attr_class)
    finally:
        registry.register(
            JobDescription, file_field="pdf", file_url=lambda jd: f"/placement/jd/{jd.pk}/file/"
        )
    assert field.attr_class is not noting and issubclass(field.attr_class, noting.__mro__[1])


class Stream(io.RawIOBase):
    """A file that can only be read once from start to end, like urlopen()'s response."""

    def __init__(self, data, says_seekable=False):
        self.data, self.says_seekable = io.BytesIO(data), says_seekable

    def readable(self):
        return True

    def seekable(self):
        return self.says_seekable

    def readinto(self, buffer):
        return self.data.readinto(buffer)

    def seek(self, *args):
        raise io.UnsupportedOperation("seek")

    def tell(self):
        raise io.UnsupportedOperation("tell")


@pytest.mark.django_db
@pytest.mark.parametrize("says_seekable", [False, True])
@pytest.mark.parametrize(
    "how", ["with the save", "attachment.save()", "attachment.save() of a bare stream"]
)
def test_a_file_that_cant_be_rewound_is_stored_whole(saved, client, queue, how, says_seekable):
    content = (SAMPLES / FEE).read_bytes()
    exam = notice(saved)
    queue.run_all()

    stream = Stream(content, says_seekable)
    if how == "with the save":
        exam.attachment = File(stream, name="fee.pdf")
    elif how == "attachment.save()":
        exam.attachment.save("fee.pdf", File(stream), save=False)
    else:
        exam.attachment.save("fee.pdf", stream, save=False)
    saved(exam)

    with exam.attachment.storage.open(exam.attachment.name) as stored:
        assert stored.read() == content
    # It couldn't be hashed in the request, so it counts as a new file.
    assert waiting(exam).publish_status == "pending"
    assert queue.run_all() == [True]
    assert search(client, "mess advance")[0]["object"]["id"] == exam.pk
    assert search(client, "Forenoon") == []


@pytest.mark.django_db
def test_without_celery_a_file_that_cant_be_rewound_is_stored_whole(saved, client):
    content = (SAMPLES / FEE).read_bytes()

    fee = saved(Notice(subject="Hostel fee", attachment=File(Stream(content), name="fee.pdf")))

    with fee.attachment.storage.open(fee.attachment.name) as stored:
        assert stored.read() == content
    assert search(client, "mess advance")[0]["object"]["id"] == fee.pk


@pytest.mark.django_db
@pytest.mark.parametrize("celery", [False, True])
def test_an_object_whose_file_was_read_can_be_pickled_and_cached(saved, settings, celery):
    from django.core.cache import cache

    exam = notice(saved)
    if celery:
        settings.PDF_TOOLKIT_USE_CELERY = True
    exam = Notice.objects.get(pk=exam.pk)
    name = exam.attachment.name

    loaded = pickle.loads(pickle.dumps(exam))
    cache.set("notice", exam)
    cached = cache.get("notice")
    copied = copy.deepcopy(exam)

    for other in (loaded, cached, copied):
        assert other.pk == exam.pk
        assert other.attachment.name == name
        # Still a file of the field, tied to its object, that can be read and replaced.
        assert type(other.attachment) is Notice._meta.get_field("attachment").attr_class
        assert other.attachment.instance is other
        with other.attachment.open("rb") as stored:
            assert stored.read() == (SAMPLES / EXAM).read_bytes()
    assert pickle.loads(pickle.dumps(exam.attachment)).name == name


@pytest.mark.django_db
def test_a_pickled_object_can_be_loaded_after_its_model_is_unregistered(saved):
    job = saved(JobDescription(company="Acme", pdf=sample(EXAM)))
    job = JobDescription.objects.get(pk=job.pk)
    # Reading the field makes its file object, which is then pickled with the job.
    name = job.pdf.name
    pickled = pickle.dumps(job)

    registry.unregister(JobDescription)
    try:
        loaded = pickle.loads(pickled)
        assert loaded.pdf.name == name
        assert type(loaded.pdf) is JobDescription._meta.get_field("pdf").attr_class
    finally:
        registry.register(
            JobDescription, file_field="pdf", file_url=lambda jd: f"/placement/jd/{jd.pk}/file/"
        )


@pytest.mark.django_db
def test_an_upload_that_cant_be_hashed_counts_as_replaced(saved, queue):
    exam = notice(saved)
    queue.run_all()

    with mock.patch("pdf_toolkit.registry._sha256", side_effect=OSError("gone")):
        exam.attachment = sample(EXAM)
        saved(exam)

    assert waiting(exam).publish_status == "pending"
    assert len(queue.sent) == 1


@pytest.mark.django_db
def test_a_save_of_other_fields_only_doesnt_count_as_an_upload(
    saved, queue, django_capture_on_commit_callbacks
):
    exam = notice(saved)
    queue.run_all()
    name = exam.attachment.name

    # Django doesn't store this file: the save is told to write the subject only.
    exam.attachment = sample(FEE)
    exam.subject = "Only the subject"
    with mock.patch("pdf_toolkit.registry._sha256") as hashed:
        with django_capture_on_commit_callbacks(execute=True):
            exam.save(update_fields=["subject"])

    hashed.assert_not_called()
    assert Notice.objects.get(pk=exam.pk).attachment.name == name


@pytest.mark.django_db
def test_when_the_queue_cant_be_reached_the_save_still_works(saved, client, queue, reindex, caplog):
    queue.broken = True

    with caplog.at_level("ERROR", logger="pdf_toolkit.extraction"):
        exam = notice(saved)

    assert Notice.objects.filter(pk=exam.pk).exists()
    assert "Could not queue indexing of testapp.notice" in caplog.text
    assert "broker unreachable" in caplog.text
    # Waiting, so it isn't found, until reindex queues it again.
    assert waiting(exam).publish_status == "pending"
    assert search(client, "Forenoon") == []

    queue.broken = False
    reindex()
    assert queue.run_all() == [True]
    assert search(client, "Forenoon")[0]["object"]["id"] == exam.pk


@pytest.mark.django_db
def test_a_saved_file_waiting_for_a_lost_task_is_queued_again_on_the_next_save(saved, queue):
    exam = notice(saved)
    queue.sent.clear()

    exam.subject = "Saved again"
    saved(exam)

    assert queue.sent == [("testapp.notice", exam.pk, 2, False)]
    assert queue.run_all() == [True]
    assert waiting(exam).publish_status == "clean"


@pytest.mark.django_db
def test_with_celery_reindex_model_queues_its_work(saved, client, queue, reindex, capsys):
    exam = notice(saved)
    queue.run_all()

    with mock.patch("pdf_toolkit.extraction._extract", side_effect=AssertionError("read")):
        reindex()

    # To be read again in the worker (force). What's published stays findable meanwhile.
    assert queue.sent == [("testapp.notice", exam.pk, 2, True)]
    assert waiting(exam).publish_status == "clean"
    assert search(client, "Forenoon")[0]["object"]["id"] == exam.pk
    assert "Queued indexing for 1 testapp.notice file(s)." in capsys.readouterr().out


@pytest.mark.django_db
def test_with_celery_reindex_model_reads_again_in_the_task(saved, client, queue, reindex):
    exam = notice(saved)
    queue.run_all()
    Notice.objects.filter(pk=exam.pk).update(
        attachment=exam.attachment.storage.save("notices/fee.pdf", sample(FEE))
    )
    assert search(client, "Forenoon")

    reindex()
    assert queue.run_all() == [True]

    assert search(client, "mess advance")[0]["object"]["id"] == exam.pk
    assert search(client, "Forenoon") == []


@pytest.mark.django_db
def test_with_celery_reindex_model_still_removes_what_was_deleted(saved, queue, reindex):
    exam = notice(saved)
    queue.run_all()
    Notice.objects.filter(pk=exam.pk).update(attachment="")

    reindex()

    assert not IndexedFile.objects.exists()
    assert queue.sent == []


@pytest.mark.django_db
def test_reindex_model_says_so_when_celery_is_on_but_missing(settings, monkeypatch):
    settings.PDF_TOOLKIT_USE_CELERY = True
    monkeypatch.setattr("pdf_toolkit.extraction.importlib.util.find_spec", lambda name: None)

    with pytest.raises(ImproperlyConfigured, match="celery is not installed"):
        call_command("reindex", "--model", "testapp.notice")


@pytest.mark.django_db
def test_real_celery_runs_the_task_after_the_commit(saved, client, settings):
    celery = pytest.importorskip("celery")
    app = celery.Celery("tests")
    app.conf.task_always_eager = True
    app.set_current()
    settings.PDF_TOOLKIT_USE_CELERY = True

    exam = notice(saved)

    assert waiting(exam).publish_status == "clean"
    assert search(client, "Forenoon")[0]["object"]["id"] == exam.pk
