"""The migration that lets pages belong to other apps' objects keeps existing data."""

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from pdf_toolkit.search import search_pages

BEFORE = [("pdf_toolkit", "0005_populate_extraction_status")]
AFTER = [("pdf_toolkit", "0006_indexed_file")]


def migrate(targets):
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    executor.migrate(targets)
    return executor.loader.project_state(targets).apps


@pytest.mark.django_db(transaction=True)
def test_existing_documents_and_pages_survive_the_migration():
    old = migrate(BEFORE)
    Document = old.get_model("pdf_toolkit", "Document")
    Page = old.get_model("pdf_toolkit", "Page")
    exam = Document.objects.create(title="Exam schedule", file="pdf_toolkit/exam.pdf", page_count=2)
    Page.objects.create(document=exam, number=1, text="Date Forenoon Afternoon")
    Page.objects.create(document=exam, number=2, text="Make-up examinations")
    fee = Document.objects.create(title="Hostel fee", file="pdf_toolkit/fee.pdf", page_count=1)
    Page.objects.create(document=fee, number=1, text="Mess advance 24,000")

    try:
        new = migrate(AFTER)
        Page = new.get_model("pdf_toolkit", "Page")
        assert Page.objects.count() == 3
        assert all(page.indexed_file_id is None for page in Page.objects.all())
        assert [p.number for p in Page.objects.filter(document_id=exam.pk)] == [1, 2]

        # And search, which needs the latest migration, finds them as before.
        migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())
        [hit] = search_pages("Forenoon")
        assert hit.document.title == "Exam schedule"
        assert hit.page == 1
    finally:
        # Leave the database as the other tests expect it, at the latest migration.
        migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())
