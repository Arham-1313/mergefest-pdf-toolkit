import logging

from django.db import transaction
from django.utils import timezone
from pypdf import PdfReader

from .models import IndexedFile, Page

logger = logging.getLogger(__name__)

OCR_DPI = 200


def _ocr_pages(fileobj, page_indices):
    """Render and OCR the requested 0-based pages, returning {index: text}.

    Returns an empty dict when optional OCR packages or the Tesseract binary
    are missing, so environments without OCR behave like embedded-text-only.
    """
    try:
        import pypdfium2 as pdfium
        import pytesseract
        from PIL import Image  # noqa: F401
    except ImportError:
        logger.debug("OCR dependencies not installed; skipping OCR.")
        return {}

    fileobj.seek(0)
    pdf_bytes = fileobj.read()
    scale = OCR_DPI / 72
    results = {}

    try:
        pdf = pdfium.PdfDocument(pdf_bytes)
    except Exception as exc:
        logger.warning("Could not open PDF for OCR: %s", exc)
        return {}

    try:
        for index in page_indices:
            page = None
            bitmap = None
            image = None
            try:
                page = pdf[index]
                bitmap = page.render(scale=scale)
                image = bitmap.to_pil()
                raw_text = pytesseract.image_to_string(image)
                results[index] = clean_text(raw_text or "")
            except pytesseract.TesseractNotFoundError:
                logger.warning("Tesseract binary not found; skipping OCR.")
                return {}
            except Exception as exc:
                logger.warning("OCR failed on page %s: %s", index + 1, exc)
                results[index] = ""
            finally:
                if image is not None:
                    image.close()
                if bitmap is not None:
                    bitmap.close()
                if page is not None:
                    page.close()
    finally:
        pdf.close()

    return results


def _extract_pages(fileobj):
    reader = PdfReader(fileobj)
    if reader.is_encrypted:
        # A lot of notices are "protected" with an owner password but open
        # without one. This raises if a password really is needed.
        reader.decrypt("")
    texts = [clean_text(page.extract_text() or "") for page in reader.pages]

    blank_indices = [i for i, text in enumerate(texts) if not text]
    if not blank_indices:
        return texts, 0

    ocr_texts = _ocr_pages(fileobj, blank_indices)
    ocr_used = 0
    for index, text in ocr_texts.items():
        if text:
            texts[index] = text
            ocr_used += 1
    return texts, ocr_used


def extract_pages(fileobj):
    """Return the text of each page of a PDF, in order.

    Pages without a text layer (scans, photos of notices) fall back to OCR when
    Tesseract and the optional OCR packages are available; otherwise they come
    back as "".
    """
    texts, _ = _extract_pages(fileobj)
    return texts


def clean_text(text):
    lines = (" ".join(line.split()) for line in text.splitlines())
    return "\n".join(line for line in lines if line)


def read_title(fileobj):
    """The title stored in the PDF's metadata, or None."""
    try:
        metadata = PdfReader(fileobj).metadata
    except Exception:
        return None
    title = (metadata.title or "").strip() if metadata else ""
    return title or None


def index_document(document):
    """Extract the document's text page by page and store it for search.

    Returns True if it worked. A broken PDF is logged and saved on the
    document as index_error instead of raising, so one bad upload doesn't
    stop the rest.
    """
    try:
        with document.file.open("rb") as f:
            texts, ocr_pages = _extract_pages(f)
    except Exception as exc:
        logger.warning("Could not read %s (document %s): %s", document.file.name, document.pk, exc)
        document.index_error = str(exc) or exc.__class__.__name__
        document.indexed_at = timezone.now()
        document.save(update_fields=["index_error", "indexed_at"])
        return False

    with transaction.atomic():
        document.pages.all().delete()
        Page.objects.bulk_create(
            Page(document=document, number=number, text=text)
            for number, text in enumerate(texts, start=1)
        )
        document.page_count = len(texts)
        document.index_error = ""
        document.indexed_at = timezone.now()
        document.save(update_fields=["page_count", "index_error", "indexed_at"])
    document._ocr_pages = ocr_pages
    return True


def index_object(obj, registration, *, force=False):
    """Index the PDF in a registered object's file field, where it is.

    Called after the object is saved (see registry.py), and by `manage.py
    reindex --model`. It never raises: this runs inside the app's own save, and
    a broken PDF mustn't stop a notice from being saved. A file that can't be
    read is logged and kept on the IndexedFile as index_error instead. Returns
    the IndexedFile, or None if there's no file to index or it went wrong.
    """
    try:
        return _index_object(obj, registration, force)
    except Exception:
        logger.exception("Could not index %s %s", registration.label, obj.pk)
        return None


def _index_object(obj, registration, force):
    from django.contrib.contenttypes.models import ContentType

    content_type = ContentType.objects.get_for_model(registration.model)
    fieldfile = getattr(obj, registration.file_field)
    existing = IndexedFile.objects.filter(
        content_type=content_type, object_id=obj.pk, field_name=registration.file_field
    ).first()

    if not fieldfile:
        # The file was cleared: there's nothing to find any more.
        if existing:
            existing.delete()
        return None

    if registration.date:
        date = registration.date(obj)
    else:
        date = existing.date if existing else timezone.now()

    if existing and existing.file_name == fieldfile.name and not force:
        # Same file as last time, e.g. only the title changed. Don't read it again.
        if existing.date != date:
            existing.date = date
            existing.save(update_fields=["date"])
        return existing

    indexed = existing or IndexedFile(
        content_type=content_type, object_id=obj.pk, field_name=registration.file_field
    )
    indexed.file_name = fieldfile.name
    indexed.date = date
    try:
        with fieldfile.open("rb") as f:
            texts, _ = _extract_pages(f)
    except Exception as exc:
        logger.warning(
            "Could not read %s (%s %s): %s", fieldfile.name, registration.label, obj.pk, exc
        )
        texts = []
        indexed.index_error = str(exc) or exc.__class__.__name__
    else:
        indexed.index_error = ""

    with transaction.atomic():
        indexed.page_count = len(texts)
        indexed.indexed_at = timezone.now()
        indexed.save()
        indexed.pages.all().delete()
        Page.objects.bulk_create(
            Page(source=indexed, number=number, text=text)
            for number, text in enumerate(texts, start=1)
        )
    return indexed


def remove_index(obj):
    """Forget the PDFs of an object that was deleted."""
    from django.contrib.contenttypes.models import ContentType

    try:
        content_type = ContentType.objects.get_for_model(type(obj))
        IndexedFile.objects.filter(content_type=content_type, object_id=obj.pk).delete()
    except Exception:
        logger.exception("Could not remove the index of %s %s", type(obj).__name__, obj.pk)
