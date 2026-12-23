import hashlib

import pytest
from django.core.files.base import ContentFile
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

BEFORE = [("pdf_toolkit", "0001_initial")]
PAGE_SOURCE = [("pdf_toolkit", "0002_page_source")]
THUMBNAIL = [("pdf_toolkit", "0003_document_thumbnail")]
TABLES = [("pdf_toolkit", "0007_tables")]
LATEST = [("pdf_toolkit", "0008_extraction_times")]


def migrate(targets):
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets)
    return executor.loader.project_state(targets).apps


@pytest.mark.django_db(transaction=True)
def test_existing_pages_and_documents_get_sensible_values():
    apps = migrate(BEFORE)
    Document = apps.get_model("pdf_toolkit", "Document")
    Page = apps.get_model("pdf_toolkit", "Page")

    def add(title, content, **fields):
        document = Document(title=title, **fields)
        document.file.save(f"{title}.pdf", ContentFile(content), save=True)
        return document

    now = timezone.now()
    good = add("good", b"good file", indexed_at=now)
    Page.objects.create(document=good, number=1, text="Some text")
    Page.objects.create(document=good, number=2, text="")
    # Its last re-index failed, so its pages came from an older file.
    stale = add("stale", b"newer file", indexed_at=now, index_error="Broken")
    Page.objects.create(document=stale, number=1, text="Old text")
    add("never", b"waiting")
    gone = add("gone", b"deleted", indexed_at=now)
    gone.file.storage.delete(gone.file.name)

    apps = migrate(PAGE_SOURCE)
    Document = apps.get_model("pdf_toolkit", "Document")
    Page = apps.get_model("pdf_toolkit", "Page")

    pages = {(p.document.title, p.number): (p.source, p.error) for p in Page.objects.all()}
    assert pages == {
        ("good", 1): ("pdf", ""),
        ("good", 2): ("missing", "No text found."),
        ("stale", 1): ("pdf", ""),
    }
    checksums = dict(Document.objects.values_list("title", "file_sha256"))
    assert checksums == {
        "good": hashlib.sha256(b"good file").hexdigest(),
        "stale": "",
        "never": "",
        "gone": "",
    }


@pytest.mark.django_db(transaction=True)
def test_extraction_status_migration_preserves_data_and_rolls_back():
    try:
        apps = migrate(THUMBNAIL)
        Document = apps.get_model("pdf_toolkit", "Document")
        Page = apps.get_model("pdf_toolkit", "Page")

        def add(title, content, **fields):
            document = Document(title=title, page_count=1, **fields)
            document.file.save(f"{title}.pdf", ContentFile(content), save=True)
            document.thumbnail.save(f"{title}.jpg", ContentFile(b"thumbnail"), save=True)
            Page.objects.create(
                document=document,
                number=1,
                text=f"{title} page text",
                source="pdf",
            )
            return document

        now = timezone.now()
        add("completed", b"completed file", indexed_at=now)
        add("failed", b"failed file", indexed_at=now, index_error="Broken")
        add("waiting", b"waiting file")

        apps = migrate(LATEST)
        Document = apps.get_model("pdf_toolkit", "Document")
        Page = apps.get_model("pdf_toolkit", "Page")

        def assert_migrated():
            documents = {
                document.title: document for document in Document.objects.order_by("title")
            }
            assert {title: doc.extraction_status for title, doc in documents.items()} == {
                "completed": "done",
                "failed": "failed",
                "waiting": "waiting",
            }
            assert {title: doc.extraction_version for title, doc in documents.items()} == {
                "completed": 0,
                "failed": 0,
                "waiting": 0,
            }
            for title, document in documents.items():
                assert document.page_count == 1
                assert document.file.storage.exists(document.file.name)
                assert document.thumbnail.storage.exists(document.thumbnail.name)
                assert Page.objects.get(document=document).text == f"{title} page text"
            assert documents["failed"].index_error == "Broken"

        assert_migrated()

        apps = migrate(THUMBNAIL)
        Document = apps.get_model("pdf_toolkit", "Document")
        Page = apps.get_model("pdf_toolkit", "Page")
        for document in Document.objects.all():
            assert document.page_count == 1
            assert document.file.storage.exists(document.file.name)
            assert document.thumbnail.storage.exists(document.thumbnail.name)
            assert Page.objects.get(document=document).text == f"{document.title} page text"

        apps = migrate(LATEST)
        Document = apps.get_model("pdf_toolkit", "Document")
        Page = apps.get_model("pdf_toolkit", "Page")
        assert_migrated()
    finally:
        # Leave the database as the other tests expect it, at the latest migration.
        migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())


@pytest.mark.django_db(transaction=True)
def test_only_existing_readers_get_a_grace_period():
    try:
        apps = migrate(TABLES)
        Document = apps.get_model("pdf_toolkit", "Document")
        for status in ("waiting", "being_read", "done", "failed"):
            Document.objects.create(
                title=status, file="example.pdf", extraction_status=status, extraction_version=5
            )
        before = timezone.now()
        apps = migrate(LATEST)
        Document = apps.get_model("pdf_toolkit", "Document")
        for doc in Document.objects.all():
            assert doc.extraction_status == doc.title
            assert doc.extraction_version == 5
            assert doc.extraction_heartbeat_at is None
            if doc.title == "being_read":
                assert before <= doc.extraction_started_at <= timezone.now()
            else:
                assert doc.extraction_started_at is None
    finally:
        # Leave the database as the other tests expect it, at the latest migration.
        migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())
