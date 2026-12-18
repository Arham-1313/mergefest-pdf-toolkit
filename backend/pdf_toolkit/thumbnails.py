import io
import logging

import pypdfium2 as pdfium
from django.core.files.base import ContentFile
from django.db import transaction

from .models import Document

logger = logging.getLogger(__name__)

MAX_WIDTH = 240
MAX_HEIGHT = 340


def render_first_page(fileobj):
    """Draw page 1 of a PDF as a small JPEG and return its bytes.

    The picture always fits inside MAX_WIDTH x MAX_HEIGHT, however big the
    page is, so a huge page can't use up the server's memory.
    """
    pdf = pdfium.PdfDocument(fileobj)
    try:
        page = pdf[0]
        page_width, page_height = page.get_size()
        scale = min(MAX_WIDTH / page_width, MAX_HEIGHT / page_height)
        image = page.render(scale=scale).to_pil().convert("RGB")
        buffer = io.BytesIO()
        image.save(buffer, "JPEG", quality=80)
        return buffer.getvalue()
    finally:
        pdf.close()


def make_thumbnail(document, expected_version=None):
    """Draw page 1 and save it on the document. Returns True if it worked.

    Never raises: a PDF that can't be drawn is logged and the document is
    left without a thumbnail, so the upload and its text still work. When an
    extraction version is supplied, stale work cannot replace a newer image.
    """
    try:
        with document.file.open("rb") as f:
            data = render_first_page(f)
    except Exception as exc:
        logger.warning("Could not draw %s (document %s): %s", document.file.name, document.pk, exc)
        data = None

    storage = document.thumbnail.storage
    new_name = ""
    if data is not None:
        field = document._meta.get_field("thumbnail")
        requested_name = field.generate_filename(document, f"{document.pk}.jpg")
        try:
            new_name = storage.save(requested_name, ContentFile(data))
        except Exception as exc:
            logger.warning("Could not save thumbnail for document %s: %s", document.pk, exc)

    old_name = ""
    stale = False
    try:
        with transaction.atomic():
            locked = Document.objects.select_for_update().filter(pk=document.pk).first()
            if locked is None or (
                expected_version is not None and locked.extraction_version != expected_version
            ):
                stale = True
            else:
                old_name = locked.thumbnail.name
                locked.thumbnail.name = new_name
                locked.save(update_fields=["thumbnail"])
    except Exception:
        if new_name:
            try:
                storage.delete(new_name)
            except Exception as exc:
                logger.warning(
                    "Could not delete unused thumbnail for document %s: %s", document.pk, exc
                )
        raise

    if stale:
        if new_name:
            try:
                storage.delete(new_name)
            except Exception as exc:
                logger.warning(
                    "Could not delete stale thumbnail for document %s: %s", document.pk, exc
                )
        return False

    document.thumbnail.name = new_name
    if old_name and old_name != new_name:
        try:
            storage.delete(old_name)
        except Exception as exc:
            logger.warning("Could not delete old thumbnail for document %s: %s", document.pk, exc)
    return bool(new_name)
