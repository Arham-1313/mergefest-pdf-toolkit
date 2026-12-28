import difflib
import hashlib
import importlib.util
import io
import json
import logging
import unicodedata
from dataclasses import dataclass

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import models, transaction
from django.utils import timezone
from pypdf import PdfReader
from pypdf.errors import DependencyError

from .models import Document, IndexedFile, Page, PiiFinding, PublishStatus, Table, TableRow
from .pii import scan_pdf_pages
from .recovery import keep_alive, stuck_filter
from .signatures import check_document
from .tables import extract_tables
from .text import split_ligatures
from .thumbnails import make_thumbnail
from .versions import forget, update_versions

logger = logging.getLogger(__name__)

OCR_DPI = 200
DEFAULT_OCR_LANGUAGES = "eng"


def ocr_languages():
    """Return the configured Tesseract language codes, e.g. ['eng', 'hin'].

    Reads settings.PDF_TOOLKIT_OCR_LANGUAGES (a '+'-separated string like
    "eng+hin", or a list/tuple of codes). Defaults to "eng" because many
    servers only have English Tesseract data installed.
    """
    raw = getattr(settings, "PDF_TOOLKIT_OCR_LANGUAGES", DEFAULT_OCR_LANGUAGES)
    parts = raw.split("+") if isinstance(raw, str) else list(raw)
    langs = [str(part).strip() for part in parts if str(part).strip()]
    return langs or [DEFAULT_OCR_LANGUAGES]


# When OCR runs on a page that already has some text in the PDF.
#
# A scan that a signing tool, a scanner or an office stamped afterwards has a
# few lines of real text (a "Digitally signed by" stamp, a page number, a
# header) on top of a picture of the notice. So OCR also runs on a page whose
# text is shorter than SHORT_TEXT characters if pictures cover at least
# SCANNED_COVERAGE of it. A short notice with a logo or a seal has pictures on
# only a small part of the page and keeps its text as it is.
#
# When OCR does run on such a page, its text is merged with the PDF's (see
# _merge), so no line of the PDF's text is ever lost.
SHORT_TEXT = 200
SCANNED_COVERAGE = 0.5
# How alike an OCR line and a PDF line must be to count as the same line.
SAME_LINE = 0.8


@dataclass
class PageText:
    """The text of one page, how it was found, and why not if it wasn't."""

    text: str
    source: str  # a Page.Source value
    error: str = ""


@dataclass
class Extraction:
    pages: list
    # Why OCR couldn't run at all (packages or Tesseract missing), if it was
    # needed and couldn't. Blank when OCR ran or wasn't needed.
    ocr_unavailable: str = ""


class OcrUnavailable(Exception):
    """OCR can't run on this machine: a package or Tesseract is missing."""


class CantDecrypt(Exception):
    """The PDF is encrypted and can't be opened: it needs a password, or the
    package that decrypts it is missing."""


NEEDS_PASSWORD = "The PDF needs a password to open"


def _open(pdf_bytes):
    """Open a PDF with pypdf, unlocking it if it opens without a password.

    A lot of notices are locked against editing: they have an owner password
    but no password to open, and are usually encrypted with AES. They are read
    like any other notice. Raises CantDecrypt if a password is needed.
    """
    try:
        # pypdf tries the empty password itself while opening the file, so an
        # AES-256 file without the cryptography package fails on this line.
        reader = PdfReader(io.BytesIO(pdf_bytes))
        opened = not reader.is_encrypted or reader.decrypt("")
    except DependencyError as exc:
        raise CantDecrypt(f"Couldn't decrypt the PDF ({exc})") from exc
    if not opened:
        raise CantDecrypt(NEEDS_PASSWORD)
    return reader


def _ocr_pages(pdf_bytes, page_indices, only_if_scanned=()):
    """Render and OCR the requested 0-based pages.

    Pages in `only_if_scanned` are skipped unless they look like a scan, i.e.
    pictures cover at least SCANNED_COVERAGE of them.

    Returns (texts, errors): {index: text} for the pages OCR ran on and
    {index: reason} for those it failed on; skipped pages are in neither.
    Raises OcrUnavailable if the optional OCR packages or the Tesseract
    binary are missing.
    """
    try:
        import pypdfium2 as pdfium
        import pytesseract
        from PIL import Image  # noqa: F401
    except ImportError as exc:
        raise OcrUnavailable("the OCR packages aren't installed") from exc
    langs = ocr_languages()
    lang_arg = "+".join(langs)
    try:
        installed = set(pytesseract.get_languages(config=""))
    except pytesseract.TesseractNotFoundError as exc:
        logger.warning("Tesseract binary not found; skipping OCR.")
        raise OcrUnavailable("Tesseract isn't installed") from exc
    except Exception as exc:
        logger.warning("Could not list installed Tesseract languages: %s", exc)
        raise OcrUnavailable(f"couldn't check installed OCR languages ({exc})") from exc

    missing_langs = [lang for lang in langs if lang not in installed]
    if missing_langs:
        missing_list = ", ".join(missing_langs)
        installed_list = ", ".join(sorted(installed)) or "none"
        msg = (
            f"missing OCR language data for {missing_list} "
            f"(configured: {lang_arg}; installed: {installed_list})"
        )
        logger.warning("%s; skipping OCR.", msg)
        raise OcrUnavailable(msg)

    scale = OCR_DPI / 72
    texts, errors = {}, {}

    try:
        pdf = pdfium.PdfDocument(pdf_bytes)
    except Exception as exc:
        logger.warning("Could not open PDF for OCR: %s", exc)
        return texts, dict.fromkeys(page_indices, f"couldn't open the file: {exc}")

    try:
        for index in page_indices:
            page = None
            bitmap = None
            image = None
            try:
                page = pdf[index]
                if index in only_if_scanned and _image_coverage(page) < SCANNED_COVERAGE:
                    continue
                bitmap = page.render(scale=scale)
                image = bitmap.to_pil()
                raw_text = pytesseract.image_to_string(image, lang=lang_arg)
                texts[index] = clean_text(raw_text or "")
            except pytesseract.TesseractNotFoundError as exc:
                logger.warning("Tesseract binary not found; skipping OCR.")
                raise OcrUnavailable("Tesseract isn't installed") from exc
            except Exception as exc:
                logger.warning("OCR failed on page %s: %s", index + 1, exc)
                errors[index] = str(exc) or exc.__class__.__name__
            finally:
                if image is not None:
                    image.close()
                if bitmap is not None:
                    bitmap.close()
                if page is not None:
                    page.close()
    finally:
        pdf.close()

    return texts, errors


def _image_coverage(page):
    """The share of a pdfium page that pictures cover, from 0 to 1.

    Overlapping pictures are counted twice, which only matters near the
    threshold for pages that are mostly pictures anyway.
    """
    import pypdfium2.raw as pdfium_c

    left, bottom, right, top = page.get_mediabox()
    area = (right - left) * (top - bottom)
    covered = 0.0
    for obj in page.get_objects(filter=[pdfium_c.FPDF_PAGEOBJ_IMAGE]):
        # pypdfium2 4 calls it get_pos.
        get_bounds = getattr(obj, "get_bounds", None) or obj.get_pos
        x0, y0, x1, y1 = get_bounds()
        width = min(x1, right) - max(x0, left)
        height = min(y1, top) - max(y0, bottom)
        if width > 0 and height > 0:
            covered += width * height
    return min(covered / area, 1.0) if area > 0 else 0.0


def _merge(ocr_text, pdf_text):
    """Combine OCR's text of a page with the few lines its PDF text has.

    OCR's lines come first, in page order. An OCR line that is the same as a
    line of the PDF text, give or take OCR's misreadings, is replaced by the
    PDF's line, which is exact. PDF lines OCR didn't find are added at the end.
    So every line of the PDF text is kept, and none is stored twice.
    """
    unused = pdf_text.splitlines()
    lines = []
    for ocr_line in ocr_text.splitlines():
        found = _normalise(ocr_line)
        # PDF lines OCR read as part of a longer line are already there.
        unused = [line for line in unused if _normalise(line) not in found]
        best, best_ratio = None, SAME_LINE
        for line in unused:
            ratio = difflib.SequenceMatcher(None, found, _normalise(line)).ratio()
            if ratio >= best_ratio:
                best, best_ratio = line, ratio
        if best is None:
            lines.append(ocr_line)
        else:
            lines.append(best)
            unused.remove(best)
    return "\n".join(lines + unused)


def _normalise(line):
    return " ".join(line.casefold().split())


def _extract(pdf_bytes):
    """Read each page's text on its own, falling back to OCR page by page.

    Raises only if the file can't be opened at all, or can't be decrypted. A
    page pypdf can't read doesn't affect the others: it goes to OCR like a page
    without text.
    """
    reader = _open(pdf_bytes)

    pages = []
    for index in range(len(reader.pages)):
        try:
            text = clean_text(reader.pages[index].extract_text() or "")
        except Exception as exc:
            if isinstance(exc, DependencyError) and reader.is_encrypted:
                # AES-128 files unlock without the cryptography package, but
                # their pages can't be decrypted. That's the whole file, not a scan.
                raise CantDecrypt(f"Couldn't decrypt the PDF ({exc})") from exc
            logger.warning("Could not read the text of page %s: %s", index + 1, exc)
            reason = str(exc) or exc.__class__.__name__
            pages.append(PageText("", Page.Source.MISSING, f"Couldn't read the page ({reason})"))
        else:
            if text:
                pages.append(PageText(text, Page.Source.PDF))
            else:
                pages.append(PageText("", Page.Source.MISSING, "No text in the PDF"))

    result = Extraction(pages)
    missing = [i for i, page in enumerate(pages) if page.source == Page.Source.MISSING]
    short = [
        i
        for i, page in enumerate(pages)
        if page.source == Page.Source.PDF and len(page.text) < SHORT_TEXT
    ]
    if not missing and not short:
        return result

    try:
        texts, errors = _ocr_pages(pdf_bytes, sorted(missing + short), only_if_scanned=set(short))
    except OcrUnavailable as exc:
        result.ocr_unavailable = str(exc)
        texts, errors = {}, {}

    # A short page keeps its PDF text unless OCR found more.
    for index in short:
        if texts.get(index):
            pages[index] = PageText(_merge(texts[index], pages[index].text), Page.Source.OCR)

    for index in missing:
        if texts.get(index):
            pages[index] = PageText(texts[index], Page.Source.OCR)
            continue
        if result.ocr_unavailable:
            why = f"OCR isn't available ({result.ocr_unavailable})"
        elif index in errors:
            why = f"OCR failed ({errors[index]})"
        else:
            why = "OCR found no text either"
        pages[index].error += f"; {why}"
    return result


def extract_pages(fileobj):
    """Return the text of each page of a PDF, in order.

    Pages without a text layer (scans, photos of notices), scans with only a
    stamp or a page number as text, and pages whose text can't be read fall
    back to OCR when Tesseract and the optional OCR packages are
    available; otherwise they come back as "".
    """
    return [page.text for page in _extract(fileobj.read()).pages]


def clean_text(text):
    # pypdf writes NUL for a glyph it can't map, mostly in Hindi. PostgreSQL
    # can't store one in text, and it stood where a character was: a space.
    text = split_ligatures(unicodedata.normalize("NFC", text.replace("\x00", " ")))
    lines = (" ".join(line.split()) for line in text.splitlines())
    return "\n".join(line for line in lines if line)


def read_title(fileobj):
    """The title stored in the PDF's metadata, or None."""
    try:
        reader = PdfReader(fileobj)
        if reader.is_encrypted:
            reader.decrypt("")
        metadata = reader.metadata
    except Exception:
        return None
    title = (metadata.title or "").strip() if metadata else ""
    return title or None


def use_celery():
    """Return True if Celery background extraction is enabled.

    Raises ImproperlyConfigured if PDF_TOOLKIT_USE_CELERY is True but Celery
    is not installed.
    """
    enabled = bool(getattr(settings, "PDF_TOOLKIT_USE_CELERY", False))
    if enabled and importlib.util.find_spec("celery") is None:
        raise ImproperlyConfigured(
            "PDF_TOOLKIT_USE_CELERY is True, but celery is not installed. "
            "Install the optional dependency with "
            'pip install "django-pdf-toolkit[celery] @ '
            "git+https://github.com/IMGIITRoorkee/mergefest-pdf-toolkit"
            '#subdirectory=backend".'
        )
    return enabled


# Starts the note on a page that kept the text OCR found earlier.
KEPT_OCR_NOTE = "Kept the text OCR found earlier"


def _keep_earlier_ocr(document, result):
    """Keep the text OCR found earlier on pages it can't be found on now.

    Only call this when OCR isn't available and the file is the one the old
    pages came from. A page keeps its old text if that came from OCR, or if
    the page has no text without OCR: then the old text can only have come
    from OCR (pages read with OCR before the source was recorded are marked
    as from the PDF).
    """
    old = {page.number: page for page in document.pages.all()}
    note = f"{KEPT_OCR_NOTE}; OCR isn't available now ({result.ocr_unavailable})"
    for number, page in enumerate(result.pages, start=1):
        before = old.get(number)
        if page.source == Page.Source.OCR or before is None or not before.text:
            continue
        if before.source == Page.Source.OCR or page.source == Page.Source.MISSING:
            result.pages[number - 1] = PageText(before.text, Page.Source.OCR, note)


def _record_failure(document, pdf_bytes, error, expected_version=None):
    """Save why the file couldn't be read, and drop pages from another file.

    The old pages stay only if the checksum shows they came from this very
    file. If the file was replaced, or couldn't be read at all, they go.
    When expected_version is given, stale runs abort without overwriting newer uploads.
    """
    with transaction.atomic():
        locked = Document.objects.select_for_update().filter(pk=document.pk).first()
        if locked is None or (
            expected_version is not None and locked.extraction_version != expected_version
        ):
            return False
        fields = [
            "index_error",
            "indexed_at",
            "extraction_status",
            "extraction_started_at",
            "extraction_heartbeat_at",
        ]
        same_file = (
            pdf_bytes is not None and locked.file_sha256 == hashlib.sha256(pdf_bytes).hexdigest()
        )
        if not same_file:
            locked.pages.all().delete()
            locked.tables.all().delete()
            locked.page_count = 0
            locked.file_sha256 = ""
            fields += ["page_count", "file_sha256"]
            forget(locked)
        locked.index_error = error
        locked.indexed_at = (
            None
            if locked.publish_status in (PublishStatus.PENDING, PublishStatus.NEEDS_REVIEW)
            else timezone.now()
        )
        locked.extraction_started_at = locked.extraction_heartbeat_at = None
        locked.extraction_status = Document.ExtractionStatus.FAILED
        if not same_file and locked.publish_status != PublishStatus.NEEDS_REVIEW:
            locked.publish_status = PublishStatus.NEEDS_REVIEW
            fields.append("publish_status")
        locked.save(update_fields=fields)

    document.page_count = locked.page_count
    document.file_sha256 = locked.file_sha256
    document.index_error = error
    document.indexed_at = locked.indexed_at
    document.extraction_started_at = document.extraction_heartbeat_at = None
    document.extraction_status = Document.ExtractionStatus.FAILED
    document.publish_status = locked.publish_status
    return True


def _read_tables(pdf_bytes, document):
    """The document's tables, or None if they couldn't be read: pdfplumber
    isn't installed or failed on this file. They are extra, so the text is
    indexed either way."""
    try:
        return extract_tables(io.BytesIO(pdf_bytes))
    except Exception as exc:
        logger.warning("Could not read the tables of document %s: %s", document.pk, exc)
        return None


def _store_tables(document, tables):
    document.tables.all().delete()
    for number, found in enumerate(tables, start=1):
        table = Table(
            document=document,
            number=number,
            first_page=found.pages[0],
            last_page=found.pages[-1],
            certain=found.certain,
            reasons=found.reasons,
        )
        if not found.certain:
            table.save()
            continue
        grid = [[split_ligatures(cell) for cell in cells] for cells in found.grid]
        table.heading = grid[: found.heading_rows]
        table.spans = found.spans
        table.save()
        rows = zip(grid, found.row_pages, strict=True)
        TableRow.objects.bulk_create(
            TableRow(table=table, number=n, page=page, cells=cells, text="\n".join(cells))
            for n, (cells, page) in enumerate(list(rows)[found.heading_rows :], start=1)
        )


def index_document(document, expected_version=None):
    """Extract the document's text page by page, and its tables, and store
    them for search.

    Returns True if the file could be opened. Each page records whether its
    text came from the PDF or from OCR, or why it's missing. A file that can't
    be opened at all is logged and saved on the document as index_error
    instead of raising, so one bad upload doesn't stop the rest.

    A replaced file never keeps the old file's text: if the new file can't be
    opened, the old pages are removed, so search doesn't point at a file they
    aren't in. They are only kept when the same file fails again, e.g. after
    the extraction code changed. Re-indexing on a machine without OCR keeps
    the text OCR found earlier, as long as the file is the same. Tables
    follow the same rule. Queued attempts must claim a waiting version.
    Direct calls may also re-read a completed file. Both discard stale
    results after a replacement.

    Last, the document is compared with the others to find older and newer
    versions of the same notice (see versions.py).
    """
    candidates = Document.objects.filter(pk=document.pk)
    if expected_version is None:
        expected_version = document.extraction_version
        candidates = candidates.exclude(extraction_status=Document.ExtractionStatus.BEING_READ)
    else:
        candidates = candidates.filter(extraction_status=Document.ExtractionStatus.WAITING)

    started = timezone.now()
    claimed = candidates.filter(extraction_version=expected_version).update(
        extraction_status=Document.ExtractionStatus.BEING_READ,
        extraction_started_at=started,
        extraction_heartbeat_at=None,
        index_error="",
    )
    if not claimed:
        logger.info(
            "Skipping claimed, stale or deleted document %s (version %s).",
            document.pk,
            expected_version,
        )
        return False

    def generate_thumbnail():
        try:
            make_thumbnail(document, expected_version=expected_version)
        except Exception:
            logger.exception("Could not generate thumbnail for document %s.", document.pk)

    pdf_bytes = None
    try:
        with keep_alive(document.pk, expected_version):
            with document.file.open("rb") as f:
                pdf_bytes = f.read()
            result = _extract(pdf_bytes)
            tables = _read_tables(pdf_bytes, document)
    except Exception as exc:
        logger.warning("Could not read %s (document %s): %s", document.file.name, document.pk, exc)
        failed = _record_failure(
            document,
            pdf_bytes,
            str(exc) or exc.__class__.__name__,
            expected_version=expected_version,
        )
        if failed:
            generate_thumbnail()
            if pdf_bytes is not None:
                check_document(document, pdf_bytes, [])
        return False

    sha256 = hashlib.sha256(pdf_bytes).hexdigest()
    with transaction.atomic():
        locked = Document.objects.select_for_update().filter(pk=document.pk).first()
        if locked is None or locked.extraction_version != expected_version:
            logger.info(
                "Discarding extraction result for stale or deleted document %s (version %s).",
                document.pk,
                expected_version,
            )
            return False
        same_file = locked.file_sha256 == sha256
        if result.ocr_unavailable and same_file:
            _keep_earlier_ocr(locked, result)
        locked.pages.all().delete()
        Page.objects.bulk_create(
            Page(
                document=locked,
                number=number,
                text=page.text,
                source=page.source,
                error=page.error,
            )
            for number, page in enumerate(result.pages, start=1)
        )
        detected = scan_pdf_pages(pdf_bytes, result.pages)
        locked.pii_findings.all().delete()
        if detected:
            PiiFinding.objects.bulk_create(
                PiiFinding(
                    document=locked,
                    page_number=item.page_number,
                    category=item.category,
                    matched_text=item.matched_text,
                    context=item.context,
                    rects_json=json.dumps(item.rects),
                )
                for item in detected
            )
            if not same_file or locked.publish_status != PublishStatus.APPROVED:
                locked.publish_status = PublishStatus.NEEDS_REVIEW
        elif locked.publish_status != PublishStatus.REDACTED and (
            not same_file or locked.publish_status != PublishStatus.APPROVED
        ):
            locked.publish_status = PublishStatus.CLEAN

        if locked.publish_status == PublishStatus.NEEDS_REVIEW:
            locked.pages.all().delete()
            locked.tables.all().delete()
        elif tables is not None:
            _store_tables(locked, tables)
        elif locked.file_sha256 != sha256:
            locked.tables.all().delete()
        locked.page_count = len(result.pages)
        locked.file_sha256 = sha256
        locked.index_error = ""
        locked.indexed_at = (
            None
            if locked.publish_status in (PublishStatus.PENDING, PublishStatus.NEEDS_REVIEW)
            else timezone.now()
        )
        locked.extraction_started_at = locked.extraction_heartbeat_at = None
        locked.extraction_status = Document.ExtractionStatus.DONE
        locked.save(
            update_fields=[
                "page_count",
                "file_sha256",
                "index_error",
                "indexed_at",
                "extraction_status",
                "publish_status",
                "extraction_started_at",
                "extraction_heartbeat_at",
            ]
        )

    document.page_count = locked.page_count
    document.file_sha256 = locked.file_sha256
    document.index_error = ""
    document.indexed_at = locked.indexed_at
    document.extraction_started_at = document.extraction_heartbeat_at = None
    document.extraction_status = Document.ExtractionStatus.DONE
    document.publish_status = locked.publish_status
    generate_thumbnail()
    check_document(document, pdf_bytes, [(page.text, page.source) for page in result.pages])
    update_versions(document)
    return True


SKIPPED = object()


def schedule_extraction(document, *, stuck_only=False, replacement=False):
    """Return SKIPPED for an active or superseded job, None for a queued
    task or the inline result. Only a replacement may supersede a live read.
    """
    from .tasks import index_document_task

    celery_enabled = use_celery()

    # Recheck both the lease and version in the UPDATE. A heartbeat, a
    # concurrent recovery, or an upload can win after the command's SELECT.
    candidates = Document.objects.filter(
        pk=document.pk, extraction_version=document.extraction_version
    )
    if stuck_only:
        candidates = candidates.filter(stuck_filter())
    elif not replacement:
        candidates = candidates.filter(
            ~models.Q(extraction_status=Document.ExtractionStatus.BEING_READ)
            | models.Q(extraction_started_at__isnull=True)
            | stuck_filter()
        )
    version = document.extraction_version + 1
    fields = {
        "extraction_version": version,
        "extraction_status": Document.ExtractionStatus.WAITING,
        "extraction_started_at": None,
        "extraction_heartbeat_at": None,
        "index_error": "",
    }
    if replacement and celery_enabled:
        fields["publish_status"] = PublishStatus.PENDING
    updated = candidates.update(**fields)
    if not updated:
        return SKIPPED

    document.extraction_version = version
    document.extraction_status = Document.ExtractionStatus.WAITING
    document.extraction_started_at = document.extraction_heartbeat_at = None
    document.index_error = ""
    if replacement and celery_enabled:
        document.publish_status = PublishStatus.PENDING
    if celery_enabled:
        doc_id = document.pk
        transaction.on_commit(lambda: index_document_task.delay(doc_id, version))
        return None

    return index_document(document, expected_version=version)


QUEUED = object()


def schedule_object_index(obj, registration, *, force=False, uploaded_sha256=None):
    """Index a registered object's PDF now, or queue it when Celery is on.

    Called after the object is saved (see registry.py), and by `manage.py
    reindex --model`. uploaded_sha256 is the hash of a file uploaded in this
    save ("" if it couldn't be hashed), or None if the save uploaded nothing.
    Returns QUEUED for a queued task, and otherwise what index_object returns.
    Like index_object, it never raises: a queue that can't be reached is
    logged, and the app's own save carries on.
    """
    try:
        if not use_celery():
            return index_object(obj, registration, force=force)
        return _queue_object_index(obj, registration, force, uploaded_sha256)
    except Exception:
        logger.exception("Could not queue indexing of %s %s", registration.label, obj.pk)
        return None


def _queue_object_index(obj, registration, force, uploaded_sha256):
    """The request's share of the work: no page is read here, only rows change.

    A new or replaced file is marked as waiting for its privacy check at once,
    and the old file's pages are deleted, so search can't show either until the
    task has read the new file.
    """
    from django.contrib.contenttypes.models import ContentType

    fieldfile = getattr(obj, registration.file_field)
    if not fieldfile:
        # Nothing to read: this only deletes the index of a cleared file.
        return _index_object(obj, registration, force)

    lookup = {
        "content_type": ContentType.objects.get_for_model(registration.model),
        "object_id": obj.pk,
        "field_name": registration.file_field,
    }
    existing = IndexedFile.objects.filter(**lookup).first()
    if registration.date:
        date = registration.date(obj)
    else:
        date = existing.date if existing else timezone.now()

    if existing is None:
        replaced = True
    elif force:
        replaced = False
    elif uploaded_sha256 is not None:
        # An upload's content says whether it's new, also where storage keeps the name.
        replaced = not uploaded_sha256 or uploaded_sha256 != existing.file_sha256
    else:
        replaced = existing.file_name != fieldfile.name

    waiting = PublishStatus.PENDING
    if existing and not replaced and not force:
        if existing.publish_status != waiting and existing.file_sha256:
            # The same file as last time, already read: nothing to queue.
            if (existing.file_name, existing.date) != (fieldfile.name, date):
                existing.file_name, existing.date = fieldfile.name, date
                existing.save(update_fields=["file_name", "date"])
            return existing

    with transaction.atomic():
        created = False
        if existing is None:
            existing, created = IndexedFile.objects.get_or_create(
                **lookup,
                defaults={
                    "file_name": fieldfile.name,
                    "date": date,
                    "publish_status": waiting,
                    "extraction_version": 1,
                },
            )
        if not created:
            changes = {"file_name": fieldfile.name, "date": date}
            if replaced:
                changes.update(
                    publish_status=waiting,
                    file_sha256="",
                    page_count=0,
                    indexed_at=None,
                    index_error="",
                )
                existing.pages.all().delete()
                existing.pii_findings.all().delete()
            IndexedFile.objects.filter(pk=existing.pk).update(
                extraction_version=models.F("extraction_version") + 1, **changes
            )
            existing.refresh_from_db()

    label, object_id, version = registration.label, obj.pk, existing.extraction_version

    def send():
        from .tasks import index_object_task

        try:
            index_object_task.delay(label, object_id, version, force)
        except Exception:
            # The file stays out of search, waiting. `reindex --model` queues it again.
            logger.exception(
                "Could not queue indexing of %s %s. Is the Celery broker running?",
                label,
                object_id,
            )

    transaction.on_commit(send)
    return QUEUED


def index_object(obj, registration, *, force=False, expected_version=None):
    """Index the PDF in a registered object's file field, where it is.

    Called by schedule_object_index, or by its Celery task with the
    expected_version the task was queued for. It never raises: this can run
    inside the app's own save, and a broken PDF mustn't stop a notice from
    being saved. A file that can't be read is logged and kept on the
    IndexedFile as index_error instead. Returns the IndexedFile, or None if
    there's no file to index, a newer save took over, or it went wrong.
    """
    try:
        return _index_object(obj, registration, force, expected_version)
    except Exception:
        logger.exception("Could not index %s %s", registration.label, obj.pk)
        return None


def _index_object(obj, registration, force, expected_version=None):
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

    if expected_version is not None:
        # A task for an earlier save, or for an index that's gone: a later one does the work.
        if existing is None or existing.extraction_version != expected_version:
            return None

    if registration.date:
        date = registration.date(obj)
    else:
        date = existing.date if existing else timezone.now()

    pdf_bytes = None
    read_error = None
    try:
        with fieldfile.open("rb") as f:
            pdf_bytes = f.read()
    except Exception as exc:
        read_error = exc
    sha256 = hashlib.sha256(pdf_bytes).hexdigest() if pdf_bytes is not None else ""

    if existing and sha256 and existing.file_sha256 == sha256 and not force:
        # Same content as last time, e.g. only the title changed. Don't extract it again.
        # This compares the content, not the name: storage that overwrites files keeps the
        # name when a notice's PDF is replaced.
        changed = []
        if existing.date != date:
            existing.date = date
            changed.append("date")
        if existing.file_name != fieldfile.name:
            existing.file_name = fieldfile.name
            changed.append("file_name")
        if changed:
            existing.save(update_fields=changed)
        return existing

    indexed = existing or IndexedFile(
        content_type=content_type, object_id=obj.pk, field_name=registration.file_field
    )
    indexed.file_name = fieldfile.name
    indexed.date = date
    indexed.file_sha256 = sha256
    try:
        if read_error is not None:
            raise read_error
        pages = _extract(pdf_bytes).pages
    except Exception as exc:
        logger.warning(
            "Could not read %s (%s %s): %s", fieldfile.name, registration.label, obj.pk, exc
        )
        pages = []
        indexed.index_error = str(exc) or exc.__class__.__name__
    else:
        indexed.index_error = ""

    detected = scan_pdf_pages(pdf_bytes, pages) if (pdf_bytes is not None and pages) else []
    if indexed.index_error:
        indexed.publish_status = PublishStatus.NEEDS_REVIEW
    elif detected:
        indexed.publish_status = PublishStatus.NEEDS_REVIEW
    else:
        indexed.publish_status = PublishStatus.CLEAN

    with transaction.atomic():
        if expected_version is not None and not _still_current(indexed, expected_version):
            return None
        indexed.page_count = len(pages)
        indexed.indexed_at = timezone.now()
        indexed.save()
        indexed.pages.all().delete()
        indexed.pii_findings.all().delete()
        Page.objects.bulk_create(
            Page(
                indexed_file=indexed,
                number=number,
                text=page.text,
                source=page.source,
                error=page.error,
            )
            for number, page in enumerate(pages, start=1)
        )
        if detected:
            PiiFinding.objects.bulk_create(
                PiiFinding(
                    indexed_file=indexed,
                    page_number=item.page_number,
                    category=item.category,
                    matched_text=item.matched_text,
                    context=item.context,
                    rects_json=json.dumps(item.rects),
                )
                for item in detected
            )
    return indexed


def _still_current(indexed, expected_version):
    """Lock the row and say whether no later save has queued newer work for it."""
    current = (
        IndexedFile.objects.select_for_update()
        .filter(pk=indexed.pk)
        .values_list("extraction_version", flat=True)
        .first()
    )
    return current == expected_version


def remove_index(obj):
    """Forget the PDFs of an object that was deleted."""
    from django.contrib.contenttypes.models import ContentType

    try:
        content_type = ContentType.objects.get_for_model(type(obj))
        IndexedFile.objects.filter(content_type=content_type, object_id=obj.pk).delete()
    except Exception:
        logger.exception("Could not remove the index of %s %s", type(obj).__name__, obj.pk)
