import io
import sys

import pytest
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.db import DatabaseError
from django.db.models import F
from pypdf import PdfReader, PdfWriter

from pdf_toolkit import extraction
from pdf_toolkit.extraction import index_document
from pdf_toolkit.models import Document, Table, TableRow

from .conftest import SAMPLES
from .test_tables import HEADING, MORE, ROWS, at_bottom, pdf, table

EXAMS = "exam-schedule-autumn-2026.pdf"
UNCERTAIN = table([*ROWS, *MORE], bold_rows=0)  # no heading


def add(content, title="Notice"):
    document = Document(title=title)
    document.file.save("notice.pdf", ContentFile(content), save=True)
    index_document(document)
    return document


def replace_file(document, content):
    document.file.save("new.pdf", ContentFile(content), save=True)
    return index_document(document)


def stored(document):
    """Everything saved about a document's tables, without the ids."""
    fields = ["number", "first_page", "last_page", "certain", "reasons", "heading", "spans"]
    rows = TableRow.objects.filter(table__document=document)
    return (
        list(document.tables.values_list(*fields)),
        list(rows.values_list("table__number", "number", "page", "cells", "text")),
    )


def test_tables_are_stored(add_sample):
    document = add_sample(EXAMS)

    found = document.tables.get()
    assert found.certain
    assert (found.first_page, found.last_page) == (1, 1)
    assert found.heading == [["Date", "Forenoon (09:30-12:30)", "Afternoon (14:30-17:30)"]]
    row = found.rows.get(text__contains="Slot D3")
    assert row.cells == ["19 Dec 2026", "Slot C2", "Slot D3"]
    assert row.page == 1
    assert row.text == "19 Dec 2026\nSlot C2\nSlot D3"


def test_rows_keep_their_own_page(db):
    document = add(
        pdf(at_bottom([HEADING, *ROWS]), table(MORE, bold_rows=0)).getvalue(),
    )

    found = document.tables.get()
    assert (found.first_page, found.last_page) == (1, 2)
    assert list(found.rows.values_list("number", "page")) == [(1, 1), (2, 1), (3, 2), (4, 2)]


def test_cells_of_uncertain_tables_are_not_stored(db):
    document = add(pdf(UNCERTAIN).getvalue())

    found = document.tables.get()
    assert not found.certain
    assert found.reasons
    assert found.heading == found.spans == []
    assert found.rows.count() == 0


def test_indexing_twice_gives_the_same_tables(add_sample):
    document = add_sample(EXAMS)
    before = stored(document)

    index_document(document)

    assert stored(document) == before
    assert Table.objects.count() == 1


def test_old_tables_go_when_the_new_file_has_none(add_sample):
    document = add_sample(EXAMS)

    assert replace_file(document, (SAMPLES / "library-rules.pdf").read_bytes())
    assert Table.objects.count() == TableRow.objects.count() == 0


def test_old_tables_go_when_the_new_file_is_broken(add_sample):
    document = add_sample(EXAMS)

    assert not replace_file(document, b"%PDF-1.4 not really a pdf")
    assert Table.objects.count() == TableRow.objects.count() == 0


def fail(*_args):
    raise ValueError("can't read this")


def test_same_file_failing_again_keeps_its_tables(add_sample, monkeypatch):
    document = add_sample(EXAMS)
    before = stored(document)
    monkeypatch.setattr(extraction, "_extract", fail)

    assert not index_document(document)
    assert stored(document) == before


@pytest.mark.parametrize("problem", ["no pdfplumber", "tables fail"])
def test_same_file_keeps_its_tables_when_they_cant_be_read_now(add_sample, monkeypatch, problem):
    document = add_sample(EXAMS)
    before = stored(document)
    if problem == "no pdfplumber":
        monkeypatch.setitem(sys.modules, "pdfplumber", None)
    else:
        monkeypatch.setattr(extraction, "extract_tables", fail)

    assert index_document(document)
    assert stored(document) == before


def test_replaced_file_drops_old_tables_when_new_ones_cant_be_read(add_sample, monkeypatch):
    document = add_sample(EXAMS)
    monkeypatch.setitem(sys.modules, "pdfplumber", None)

    assert replace_file(document, (SAMPLES / "hostel-fee-spring-2027.pdf").read_bytes())
    assert Table.objects.count() == TableRow.objects.count() == 0


def test_stale_run_does_not_write_its_tables(add_sample, monkeypatch):
    """The file is replaced while an older run is still reading it."""
    document = add_sample(EXAMS)
    before = stored(document)
    Document.objects.filter(pk=document.pk).update(
        extraction_version=F("extraction_version") + 1,
        extraction_status=Document.ExtractionStatus.WAITING,
    )
    document.refresh_from_db()
    old_version = document.extraction_version
    read_tables = extraction._read_tables

    def replaced_meanwhile(pdf_bytes, doc):
        found = read_tables(pdf_bytes, doc)
        Document.objects.filter(pk=doc.pk).update(extraction_version=F("extraction_version") + 1)
        return found[:0]  # would delete the old tables if it were saved

    monkeypatch.setattr(extraction, "_read_tables", replaced_meanwhile)

    assert not index_document(document, expected_version=old_version)
    assert stored(document) == before


def test_only_this_documents_tables_are_replaced(add_sample):
    other, document = add_sample(EXAMS), add_sample("hostel-fee-spring-2027.pdf")
    before = stored(other)

    index_document(document)

    assert stored(other) == before


def test_deleting_a_document_deletes_its_tables(add_sample):
    add_sample(EXAMS).delete()

    assert Table.objects.count() == TableRow.objects.count() == 0


def test_reindex_adds_tables_to_existing_documents(add_sample):
    document = add_sample(EXAMS)
    before = stored(document)
    document.tables.all().delete()

    call_command("reindex")

    assert stored(document) == before


def test_text_is_indexed_without_pdfplumber(add_sample, monkeypatch):
    monkeypatch.setitem(sys.modules, "pdfplumber", None)
    document = add_sample(EXAMS)

    assert document.index_error == ""
    assert "Slot D3" in document.pages.get(number=1).text
    assert document.tables.count() == 0


def test_text_is_indexed_when_tables_fail(add_sample, monkeypatch):
    monkeypatch.setattr(extraction, "extract_tables", fail)
    document = add_sample(EXAMS)

    assert document.index_error == ""
    assert "Slot D3" in document.pages.get(number=1).text
    assert document.tables.count() == 0


def test_database_error_leaves_everything_as_it_was(add_sample, monkeypatch):
    document = add_sample(EXAMS)
    before, pages = stored(document), list(document.pages.values())

    def fail(_rows):
        raise DatabaseError("disk full")

    monkeypatch.setattr(TableRow.objects, "bulk_create", fail)
    with pytest.raises(DatabaseError):
        index_document(document)

    assert stored(document) == before
    assert list(document.pages.values()) == pages


def test_protected_notice_that_opens_without_a_password(db):
    writer = PdfWriter(clone_from=PdfReader(SAMPLES / EXAMS))
    writer.encrypt(user_password="", owner_password="secret", algorithm="RC4-128")
    out = io.BytesIO()
    writer.write(out)

    document = add(out.getvalue())

    assert document.index_error == ""
    assert document.tables.get().rows.filter(text__contains="Slot D3").count() == 1


def test_system_checks_need_no_database():
    """Django 6 checks a JSONField against the database unless the model says it
    needs JSON support. Checks run before the database may be ready."""
    from django.core.checks import run_checks

    assert run_checks(databases=["default"]) == []
