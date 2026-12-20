import logging

import pytest
from django.core.files.base import ContentFile
from django.core.files.storage import Storage
from django.db import transaction
from django.urls import reverse

from pdf_toolkit.models import Document

PDF = b"%PDF-1.4 made up"


@pytest.fixture
def make(db):
    def make(name="notice.pdf", title=None):
        document = Document(title=title or name)
        document.file.save(name, ContentFile(PDF), save=True)
        return document

    return make


@pytest.fixture
def run_on_commit(django_capture_on_commit_callbacks):
    """Tests run inside a transaction that never commits; this runs the
    on-commit callbacks registered inside the block as if it had."""
    return lambda: django_capture_on_commit_callbacks(execute=True)


@pytest.fixture
def make_with_thumbnail(make):
    def make_with_thumbnail(name="notice.pdf"):
        document = make(name)
        document.thumbnail.save(f"{document.pk}.jpg", ContentFile(b"made up"), save=True)
        return document

    return make_with_thumbnail


def thumbnail_exists(name):
    return Document._meta.get_field("thumbnail").storage.exists(name)


def exists(name):
    return Document._meta.get_field("file").storage.exists(name)


def test_deleting_a_document_from_its_admin_page_deletes_its_file(
    admin_client, make, run_on_commit
):
    document = make()
    name = document.file.name

    with run_on_commit():
        url = reverse("admin:pdf_toolkit_document_delete", args=[document.pk])
        response = admin_client.post(url, {"post": "yes"})

    assert response.status_code == 302
    assert not Document.objects.exists()
    assert not exists(name)


def test_delete_selected_action_deletes_the_files(admin_client, make, run_on_commit):
    first, second, kept = make("first.pdf"), make("second.pdf"), make("kept.pdf")

    with run_on_commit():
        admin_client.post(
            reverse("admin:pdf_toolkit_document_changelist"),
            {"action": "delete_selected", "_selected_action": [first.pk, second.pk], "post": "yes"},
        )

    assert list(Document.objects.all()) == [kept]
    assert not exists(first.file.name)
    assert not exists(second.file.name)
    assert exists(kept.file.name)


def test_queryset_delete_deletes_the_files(make, run_on_commit):
    names = [make("a.pdf").file.name, make("b.pdf").file.name]

    with run_on_commit():
        Document.objects.all().delete()

    assert not any(exists(name) for name in names)


def test_replacing_the_file_deletes_the_old_one(make, run_on_commit):
    document = make("wrong.pdf")
    old_name = document.file.name

    with run_on_commit():
        document.file.save("corrected.pdf", ContentFile(PDF), save=True)

    assert not exists(old_name)
    assert exists(document.file.name)


def test_editing_only_the_title_never_touches_the_file(make, run_on_commit, monkeypatch):
    document = make()
    deleted = []
    storage = Document._meta.get_field("file").storage
    monkeypatch.setattr(storage, "delete", deleted.append)

    with run_on_commit() as callbacks:
        document.title = "A better title"
        document.save()
        Document.objects.get(pk=document.pk).save(update_fields=["title"])

    assert callbacks == []
    assert deleted == []
    assert exists(document.file.name)


def test_a_shared_file_goes_with_the_last_document(make, run_on_commit):
    first = make("shared.pdf")
    second = Document.objects.create(title="Same file", file=first.file.name)

    with run_on_commit():
        first.delete()
    assert exists(second.file.name)

    with run_on_commit():
        second.delete()
    assert not exists(second.file.name)


def test_replacing_a_shared_file_keeps_it_for_the_other_document(make, run_on_commit):
    first = make("shared.pdf")
    second = Document.objects.create(title="Same file", file=first.file.name)

    with run_on_commit():
        first.file.save("own.pdf", ContentFile(PDF), save=True)

    assert exists(second.file.name)


def test_rolled_back_delete_keeps_the_file(make, run_on_commit):
    document = make()

    with run_on_commit() as callbacks:
        with pytest.raises(RuntimeError), transaction.atomic():
            Document.objects.filter(pk=document.pk).delete()
            raise RuntimeError("something later in the request failed")

    assert callbacks == []
    assert Document.objects.filter(pk=document.pk).exists()
    assert exists(document.file.name)


@pytest.mark.django_db(transaction=True)
def test_rollback_and_commit_with_real_transactions(settings, tmp_path):
    """The same without the test transaction around it, so commits are real."""
    document = Document(title="Real")
    document.file.save("real.pdf", ContentFile(PDF), save=True)
    name = document.file.name

    with pytest.raises(RuntimeError), transaction.atomic():
        document.delete()
        raise RuntimeError("rolled back")
    assert exists(name)

    with transaction.atomic():
        replaced = Document.objects.get(title="Real")
        replaced.file.save("again.pdf", ContentFile(PDF), save=True)
        assert exists(name)  # not until the commit
    assert not exists(name)

    replaced.delete()
    assert not exists(replaced.file.name)


def test_file_already_gone_is_logged_and_the_document_still_deleted(make, run_on_commit, caplog):
    document = make()
    Document._meta.get_field("file").storage.delete(document.file.name)

    with caplog.at_level(logging.WARNING, logger="pdf_toolkit.signals"), run_on_commit():
        document.delete()

    assert not Document.objects.exists()
    assert "was already gone" in caplog.text


def test_storage_errors_are_logged_and_the_document_still_deleted(
    make, run_on_commit, caplog, monkeypatch
):
    document = make()

    def unreachable(_name):
        raise ConnectionError("storage is down")

    monkeypatch.setattr(Document._meta.get_field("file").storage, "delete", unreachable)
    with caplog.at_level(logging.WARNING, logger="pdf_toolkit.signals"), run_on_commit():
        document.delete()

    assert not Document.objects.exists()
    assert f"Could not delete the PDF {document.file.name}" in caplog.text
    assert "storage is down" in caplog.text


def test_deleting_a_document_deletes_its_thumbnail(make_with_thumbnail, run_on_commit):
    deleted, kept = make_with_thumbnail("deleted.pdf"), make_with_thumbnail("kept.pdf")

    with run_on_commit():
        deleted.delete()
        assert thumbnail_exists(deleted.thumbnail.name)  # not until the commit

    assert not exists(deleted.file.name)
    assert not thumbnail_exists(deleted.thumbnail.name)
    assert thumbnail_exists(kept.thumbnail.name)


def test_delete_selected_action_deletes_the_thumbnails(
    admin_client, make_with_thumbnail, run_on_commit
):
    documents = [make_with_thumbnail("first.pdf"), make_with_thumbnail("second.pdf")]

    with run_on_commit():
        admin_client.post(
            reverse("admin:pdf_toolkit_document_changelist"),
            {
                "action": "delete_selected",
                "_selected_action": [document.pk for document in documents],
                "post": "yes",
            },
        )

    assert not Document.objects.exists()
    assert not any(thumbnail_exists(document.thumbnail.name) for document in documents)


def test_a_thumbnail_goes_even_when_the_pdf_is_shared(make_with_thumbnail, run_on_commit):
    first = make_with_thumbnail("shared.pdf")
    second = Document.objects.create(title="Same file", file=first.file.name)

    with run_on_commit():
        first.delete()

    assert exists(second.file.name)
    assert not thumbnail_exists(first.thumbnail.name)


def test_rolled_back_delete_keeps_the_thumbnail(make_with_thumbnail, run_on_commit):
    document = make_with_thumbnail()

    with run_on_commit() as callbacks:
        with pytest.raises(RuntimeError), transaction.atomic():
            Document.objects.filter(pk=document.pk).delete()
            raise RuntimeError("something later in the request failed")

    assert callbacks == []
    assert thumbnail_exists(document.thumbnail.name)


def test_thumbnail_storage_errors_are_logged_and_the_pdf_still_deleted(
    make_with_thumbnail, run_on_commit, caplog, monkeypatch
):
    document = make_with_thumbnail()

    class BrokenStorage(MemoryStorage):
        def exists(self, name):
            raise ConnectionError("storage is down")

    document.thumbnail.storage = BrokenStorage()
    with caplog.at_level(logging.WARNING, logger="pdf_toolkit.signals"), run_on_commit():
        document.delete()

    assert not Document.objects.exists()
    assert not exists(document.file.name)
    assert f"Could not delete the thumbnail {document.thumbnail.name}" in caplog.text


class MemoryStorage(Storage):
    """A storage with no files on disk, like the custom storages apps use."""

    def __init__(self):
        self.files = {}

    def _save(self, name, content):
        self.files[name] = content.read()
        return name

    def _open(self, name, mode="rb"):
        return ContentFile(self.files[name], name=name)

    def exists(self, name):
        return name in self.files

    def delete(self, name):
        del self.files[name]

    def url(self, name):
        return f"/files/{name}"


def test_works_with_any_storage(make, run_on_commit, monkeypatch):
    storage = MemoryStorage()
    monkeypatch.setattr(Document._meta.get_field("file"), "storage", storage)
    deleted, replaced = make("deleted.pdf"), make("replaced.pdf")
    old_name = replaced.file.name

    with run_on_commit():
        deleted.delete()
        replaced.file.save("corrected.pdf", ContentFile(PDF), save=True)

    assert list(storage.files) == [replaced.file.name]
    assert old_name not in storage.files
