from io import BytesIO

from django.core.files import File
from django.core.files.base import ContentFile
from PIL import Image
from pypdf import PdfReader, PdfWriter

from pdf_toolkit import extraction, tasks
from pdf_toolkit.extraction import index_document
from pdf_toolkit.models import Document, Page
from pdf_toolkit.thumbnails import make_thumbnail, render_first_page

from .conftest import SAMPLES


def test_thumbnail_is_not_editable_in_admin(db):
    assert Document._meta.get_field("thumbnail").editable is False


def test_replacing_pdf_replaces_and_removes_old_thumbnail(add_sample):
    document = add_sample("library-rules.pdf")
    old_thumbnail = document.thumbnail.name
    assert document.thumbnail.storage.exists(old_thumbnail)

    replacement = SAMPLES / "hostel-fee-spring-2027.pdf"
    with replacement.open("rb") as source:
        document.file.save(replacement.name, File(source), save=True)
    assert index_document(document)

    document.refresh_from_db()
    assert document.thumbnail
    assert document.thumbnail.name != old_thumbnail
    assert not document.thumbnail.storage.exists(old_thumbnail)
    assert document.thumbnail.storage.exists(document.thumbnail.name)
    assert document.pages.count() == 1


def test_unrenderable_pdf_is_still_indexed(add_sample, monkeypatch):
    document = add_sample("library-rules.pdf")

    def cannot_render(_fileobj):
        raise ValueError("unsupported page graphics")

    monkeypatch.setattr("pdf_toolkit.thumbnails.render_first_page", cannot_render)

    assert index_document(document)

    document.refresh_from_db()
    assert document.thumbnail.name == ""
    assert document.pages.count() == 1
    assert document.pages.first().text


def test_huge_page_thumbnail_stays_within_size_limit(db):
    reader = PdfReader(SAMPLES / "library-rules.pdf")
    page = reader.pages[0]
    page.mediabox.upper_right = (1_000_000, 1_000_000)
    writer = PdfWriter()
    writer.add_page(page)
    pdf_bytes = BytesIO()
    writer.write(pdf_bytes)
    pdf_bytes.seek(0)

    image_bytes = render_first_page(pdf_bytes)

    image = Image.open(BytesIO(image_bytes))
    assert image.width <= 240
    assert image.height <= 340


def test_thumbnail_save_error_does_not_stop_indexing(add_sample, monkeypatch):
    document = add_sample("library-rules.pdf")
    storage = document.thumbnail.storage

    def fail_save(*_args, **_kwargs):
        raise OSError("storage unavailable")

    monkeypatch.setattr(storage, "save", fail_save)

    assert index_document(document)

    document.refresh_from_db()
    assert document.thumbnail.name == ""
    assert document.pages.count() == 1


def test_thumbnail_delete_error_does_not_stop_indexing(add_sample, monkeypatch):
    document = add_sample("library-rules.pdf")
    original_name = document.thumbnail.name
    storage = document.thumbnail.storage
    real_delete = storage.delete

    def fail_old_thumbnail(name):
        if name == original_name:
            raise OSError("storage unavailable")
        return real_delete(name)

    monkeypatch.setattr(storage, "delete", fail_old_thumbnail)

    assert index_document(document)

    document.refresh_from_db()
    assert document.thumbnail.name != original_name
    assert storage.exists(document.thumbnail.name)
    assert document.pages.count() == 1


def test_stale_thumbnail_generation_cannot_replace_or_delete_current_image(add_sample, monkeypatch):
    document = add_sample("library-rules.pdf")
    current_name = document.thumbnail.name
    document.extraction_version = 1
    document.save(update_fields=["extraction_version"])

    def replace_during_render(_fileobj):
        Document.objects.filter(pk=document.pk).update(extraction_version=2)
        return b"stale thumbnail"

    monkeypatch.setattr("pdf_toolkit.thumbnails.render_first_page", replace_during_render)

    assert not make_thumbnail(document, expected_version=1)

    document.refresh_from_db()
    assert document.extraction_version == 2
    assert document.thumbnail.name == current_name
    assert document.thumbnail.storage.exists(current_name)


def test_old_extraction_finishing_after_replacement_keeps_new_thumbnail(db, monkeypatch):
    old_pdf = (SAMPLES / "library-rules.pdf").read_bytes()
    new_pdf = (SAMPLES / "hostel-fee-spring-2027.pdf").read_bytes()
    document = Document(title="Replacing")
    document.file.save("old.pdf", ContentFile(old_pdf), save=True)
    document.extraction_version = 1
    document.save(update_fields=["extraction_version"])
    real_extract = extraction._extract
    replacement_thumbnail = []

    def replace_while_extracting(pdf_bytes):
        if pdf_bytes == old_pdf:
            document.file.save("new.pdf", ContentFile(new_pdf), save=True)
            Document.objects.filter(pk=document.pk).update(
                extraction_version=2,
                extraction_status=Document.ExtractionStatus.WAITING,
            )
            assert tasks.index_document_task(document.pk, expected_version=2) is True
            replacement_thumbnail.append(Document.objects.get(pk=document.pk).thumbnail.name)
            return extraction.Extraction([extraction.PageText("old results", Page.Source.PDF)])
        return real_extract(pdf_bytes)

    monkeypatch.setattr("pdf_toolkit.extraction._extract", replace_while_extracting)

    assert tasks.index_document_task(document.pk, expected_version=1) is False

    document.refresh_from_db()
    assert document.extraction_status == Document.ExtractionStatus.DONE
    assert document.extraction_version == 2
    assert document.thumbnail.name == replacement_thumbnail[0]
    assert document.thumbnail.storage.exists(document.thumbnail.name)
