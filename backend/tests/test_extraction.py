import hashlib
import importlib.util
import io
import shutil
import sys
from types import SimpleNamespace

import pytest
from django.core.files.base import ContentFile
from pypdf import PdfReader, PdfWriter

from pdf_toolkit.extraction import (
    _extract,
    _merge,
    clean_text,
    extract_pages,
    index_document,
    read_title,
)
from pdf_toolkit.models import Document
from pdf_toolkit.search import search_pages

from . import pdfs
from .conftest import SAMPLES


def _install_fake_ocr(monkeypatch, image_to_string, languages=("eng",)):
    """Register minimal fake pypdfium2, PIL.Image, and pytesseract modules."""

    class FakeTesseractNotFoundError(Exception):
        pass

    class FakeTesseractError(Exception):
        pass

    class FakeImage:
        def close(self):
            pass

    class FakeBitmap:
        def to_pil(self):
            return FakeImage()

        def close(self):
            pass

    class FakePage:
        def render(self, scale=1):
            return FakeBitmap()

        def close(self):
            pass

    class FakePdfDocument:
        def __init__(self, data):
            self.data = data

        def __getitem__(self, index):
            return FakePage()

        def close(self):
            pass

    fake_pdfium = SimpleNamespace(PdfDocument=FakePdfDocument)

    def _image_to_string(img, lang=None):
        try:
            return image_to_string(img, lang=lang)
        except TypeError:
            return image_to_string(img)

    fake_pytesseract = SimpleNamespace(
        TesseractNotFoundError=FakeTesseractNotFoundError,
        TesseractError=FakeTesseractError,
        get_languages=lambda config="": list(languages),
        image_to_string=_image_to_string,
    )
    fake_pil = SimpleNamespace(Image=FakeImage)

    monkeypatch.setitem(sys.modules, "pypdfium2", fake_pdfium)
    monkeypatch.setitem(sys.modules, "pytesseract", fake_pytesseract)
    monkeypatch.setitem(sys.modules, "PIL", fake_pil)
    monkeypatch.setitem(sys.modules, "PIL.Image", FakeImage)
    return FakeTesseractNotFoundError


def test_extracts_each_page():
    with (SAMPLES / "exam-schedule-autumn-2026.pdf").open("rb") as f:
        pages = extract_pages(f)

    assert len(pages) == 2
    assert "END SEMESTER EXAMINATION SCHEDULE" in pages[0]
    assert "Make-up examinations" not in pages[0]
    assert "MAKE-UP EXAMINATIONS" in pages[1]


def test_scanned_page_has_no_text_when_ocr_unavailable(monkeypatch):
    monkeypatch.setitem(sys.modules, "pytesseract", None)
    with (SAMPLES / "sports-winter-timings-scan.pdf").open("rb") as f:
        assert extract_pages(f) == [""]


def test_scanned_page_falls_back_when_tesseract_missing(monkeypatch):
    not_found_exc = _install_fake_ocr(monkeypatch, lambda _img: None)

    def raise_missing(_img, **_kw):
        raise not_found_exc("tesseract is not installed")

    monkeypatch.setattr(sys.modules["pytesseract"], "image_to_string", raise_missing)
    with (SAMPLES / "sports-winter-timings-scan.pdf").open("rb") as f:
        assert extract_pages(f) == [""]


def test_ocr_falls_back_when_pdf_open_fails(monkeypatch):
    _install_fake_ocr(monkeypatch, lambda _img: "unused")

    def raise_open_error(_data):
        raise RuntimeError("corrupt pdfium document")

    monkeypatch.setattr(sys.modules["pypdfium2"], "PdfDocument", raise_open_error)
    with (SAMPLES / "sports-winter-timings-scan.pdf").open("rb") as f:
        assert extract_pages(f) == [""]


def test_ocr_falls_back_when_page_render_fails(monkeypatch):
    _install_fake_ocr(monkeypatch, lambda _img: "unused")

    class BrokenPage:
        def render(self, scale=1):
            raise RuntimeError("render failed")

        def close(self):
            pass

    class BrokenPdfDocument:
        def __init__(self, _data):
            pass

        def __getitem__(self, _index):
            return BrokenPage()

        def close(self):
            pass

    monkeypatch.setattr(sys.modules["pypdfium2"], "PdfDocument", BrokenPdfDocument)
    with (SAMPLES / "sports-winter-timings-scan.pdf").open("rb") as f:
        assert extract_pages(f) == [""]


def test_scanned_page_extracts_text_with_ocr(monkeypatch):
    _install_fake_ocr(monkeypatch, lambda _img: "  Swimming   pool \n\n  timings  ")
    with (SAMPLES / "sports-winter-timings-scan.pdf").open("rb") as f:
        assert extract_pages(f) == ["Swimming pool\ntimings"]


def test_pages_with_embedded_text_skip_ocr(monkeypatch):
    ocr_calls = 0

    def fake_ocr(_img):
        nonlocal ocr_calls
        ocr_calls += 1
        return "should not be called"

    _install_fake_ocr(monkeypatch, fake_ocr)
    with (SAMPLES / "exam-schedule-autumn-2026.pdf").open("rb") as f:
        pages = extract_pages(f)

    assert ocr_calls == 0
    assert len(pages) == 2


def test_mixed_pdf_ocrs_only_blank_pages(monkeypatch):
    ocr_calls = 0

    def fake_ocr(_img):
        nonlocal ocr_calls
        ocr_calls += 1
        return "Scanned appendix text"

    _install_fake_ocr(monkeypatch, fake_ocr)

    writer = PdfWriter()
    writer.append(PdfReader(SAMPLES / "library-rules.pdf"))
    writer.append(PdfReader(SAMPLES / "sports-winter-timings-scan.pdf"))
    buf = io.BytesIO()
    writer.write(buf)
    buf.seek(0)

    pages = extract_pages(buf)

    assert ocr_calls == 1
    assert "Mahatma Gandhi Central Library" in pages[0]
    assert pages[1] == "Scanned appendix text"


def test_scanned_sample_searchable_when_tesseract_installed(add_sample):
    has_deps = all(
        importlib.util.find_spec(pkg) is not None for pkg in ("pytesseract", "pypdfium2", "PIL")
    )
    if not (has_deps and shutil.which("tesseract")):
        pytest.skip("Tesseract or optional OCR packages not installed")

    document = add_sample("sports-winter-timings-scan.pdf")
    hits = search_pages("swimming pool")

    assert document.has_text is True
    assert [hit.document for hit in hits] == [document]


def test_clean_text_squashes_spaces_and_blank_lines():
    assert clean_text("  Dated:   1 Dec \n\n\n  No.  12  \n") == "Dated: 1 Dec\nNo. 12"


def test_clean_text_has_no_nul_characters():
    """pypdf writes one for a glyph it can't map, and PostgreSQL can't store it."""
    assert clean_text("संपक\x00 कर\x00।\nRoom\x0012") == "संपक कर ।\nRoom 12"


def test_read_title_from_metadata():
    with (SAMPLES / "hostel-fee-spring-2027.pdf").open("rb") as f:
        assert read_title(f) == "Hostel and mess fee for the spring semester"


def test_read_title_of_broken_file():
    assert read_title(io.BytesIO(b"not a pdf")) is None


def test_index_document_stores_pages(add_sample):
    document = add_sample("exam-schedule-autumn-2026.pdf")

    assert document.page_count == 2
    assert document.indexed_at is not None
    assert document.index_error == ""
    assert [p.number for p in document.pages.all()] == [1, 2]


def test_index_document_twice_replaces_pages(add_sample):
    document = add_sample("library-rules.pdf")
    index_document(document)

    assert document.pages.count() == document.page_count == 1


def test_broken_pdf_is_recorded_not_raised(db):
    document = Document(title="Broken")
    document.file.save("broken.pdf", ContentFile(b"%PDF-1.4 this is not really a pdf"), save=True)

    assert index_document(document) is False
    document.refresh_from_db()
    assert document.index_error
    assert document.indexed_at is not None
    assert document.pages.count() == 0


def _index(pdf_bytes, name="made-up.pdf"):
    document = Document(title=name)
    document.file.save(name, ContentFile(pdf_bytes), save=True)
    assert index_document(document) is True
    return document


def _pages(document):
    return [(p.number, p.text, p.source, p.error) for p in document.pages.all()]


def test_broken_page_does_not_affect_the_others(db, monkeypatch):
    monkeypatch.setitem(sys.modules, "pytesseract", None)
    document = _index(pdfs.one_broken_page())

    assert document.page_count == 3
    assert document.index_error == ""
    assert _pages(document) == [
        (1, "Hostel night canteen timings\nOpen from 22:00 to 02:00 on all days.", "pdf", ""),
        (
            2,
            "",
            "missing",
            "Couldn't read the page (Unsupported filter /NoSuchDecode); "
            "OCR isn't available (the OCR packages aren't installed)",
        ),
        (3, "Payments by UPI only.\nComplaints to the bhawan secretary.", "pdf", ""),
    ]
    assert [hit.page for hit in search_pages("UPI")] == [3]


def test_broken_page_is_read_with_ocr(db, monkeypatch):
    seen = []

    def fake_ocr(pdf_bytes, indices, only_if_scanned=()):
        # Pages 1 and 3 are short, but they aren't scans.
        assert set(only_if_scanned) == {0, 2}
        seen.extend(i for i in indices if i not in only_if_scanned)
        return {i: "Annexure: canteen menu" for i in seen}, {}

    monkeypatch.setattr("pdf_toolkit.extraction._ocr_pages", fake_ocr)
    document = _index(pdfs.one_broken_page())

    assert seen == [1]
    assert [p[2] for p in _pages(document)] == ["pdf", "ocr", "pdf"]
    assert document.pages.get(number=2).text == "Annexure: canteen menu"


def test_page_without_text_records_why(db, monkeypatch):
    blank = pdfs.build_pdf([pdfs.ScanPage(["Scanned"]), pdfs.ScanPage(["Also scanned"])])

    monkeypatch.setattr(
        "pdf_toolkit.extraction._ocr_pages",
        lambda _pdf, _indices, only_if_scanned=(): ({0: ""}, {1: "render failed"}),
    )
    document = _index(blank)

    assert _pages(document) == [
        (1, "", "missing", "No text in the PDF; OCR found no text either"),
        (2, "", "missing", "No text in the PDF; OCR failed (render failed)"),
    ]


def test_tesseract_missing_is_recorded(db, monkeypatch):
    not_found = _install_fake_ocr(monkeypatch, lambda _img: None)

    def raise_missing(_img, **_kw):
        raise not_found("tesseract is not installed")

    monkeypatch.setattr(sys.modules["pytesseract"], "image_to_string", raise_missing)
    document = _index(pdfs.build_pdf([pdfs.ScanPage(["Scanned"])]))

    assert _pages(document) == [
        (1, "", "missing", "No text in the PDF; OCR isn't available (Tesseract isn't installed)")
    ]


def test_index_document_stores_the_file_checksum(add_sample):
    document = add_sample("library-rules.pdf")

    expected = hashlib.sha256((SAMPLES / "library-rules.pdf").read_bytes()).hexdigest()
    assert document.file_sha256 == expected


def test_merge_keeps_the_pdf_lines_exact_and_stores_nothing_twice():
    ocr = "Notice body\nDigitaly signed by Assistant Registar\nFooter textDate: 2026.12.09"
    pdf = "Digitally signed by Assistant Registrar\nDate: 2026.12.09\nPage 1 of 2"

    assert _merge(ocr, pdf) == (
        # The misread stamp line becomes the PDF's exact one, the date OCR
        # read into another line isn't added again, the page number OCR
        # missed is added at the end.
        "Notice body\nDigitally signed by Assistant Registrar\nFooter textDate: 2026.12.09\n"
        "Page 1 of 2"
    )


def test_merge_keeps_ocr_lines_unlike_any_pdf_line():
    assert _merge("Swimming pool\nGym", "Copy for the noticeboard") == (
        "Swimming pool\nGym\nCopy for the noticeboard"
    )


def test_stamped_scan_goes_through_ocr(db, monkeypatch):
    def fake_ocr(_pdf, indices, only_if_scanned=()):
        assert indices == [0] and set(only_if_scanned) == {0}
        return {0: "Common room booking\nDigitally signed by Asistant Registrar"}, {}

    monkeypatch.setattr("pdf_toolkit.extraction._ocr_pages", fake_ocr)
    document = _index(pdfs.stamped_scan())

    page = document.pages.get()
    assert page.source == "ocr"
    assert page.text == (
        "Common room booking\n"
        "Digitally signed by Assistant Registrar\n"
        "Date: 2026.12.09 16:42:10 +05:30"
    )
    assert [hit.page for hit in search_pages("common room")] == [1]
    assert [hit.page for hit in search_pages("Digitally signed")] == [1]


@pytest.mark.parametrize("ocr", [{}, {0: ""}])
def test_short_page_keeps_its_text_when_ocr_finds_nothing(db, monkeypatch, ocr):
    monkeypatch.setattr(
        "pdf_toolkit.extraction._ocr_pages", lambda _pdf, _indices, only_if_scanned=(): (ocr, {})
    )
    document = _index(pdfs.stamped_scan())

    assert _pages(document) == [
        (1, "Digitally signed by Assistant Registrar\nDate: 2026.12.09 16:42:10 +05:30", "pdf", "")
    ]


def test_short_page_keeps_its_text_without_ocr(monkeypatch):
    monkeypatch.setitem(sys.modules, "pytesseract", None)

    result = _extract(pdfs.stamped_scan())

    assert result.pages[0].source == "pdf"
    assert result.pages[0].text.startswith("Digitally signed by")
    assert result.ocr_unavailable == "the OCR packages aren't installed"


def test_ocr_is_not_needed_for_long_pages(monkeypatch):
    monkeypatch.setitem(sys.modules, "pytesseract", None)

    with (SAMPLES / "library-rules.pdf").open("rb") as f:
        assert _extract(f.read()).ocr_unavailable == ""


@pytest.mark.parametrize(
    "spec, ocr_runs",
    [(spec, ocr) for _name, spec, ocr in pdfs.RULE_PAGES],
    ids=[name for name, _spec, _ocr in pdfs.RULE_PAGES],
)
def test_which_pages_go_through_ocr(monkeypatch, spec, ocr_runs):
    """With the real pdfium measuring the pictures, and OCR itself faked."""
    if not all(importlib.util.find_spec(pkg) for pkg in ("pypdfium2", "PIL")):
        pytest.skip("pypdfium2 or Pillow not installed")
    monkeypatch.setitem(
        sys.modules,
        "pytesseract",
        SimpleNamespace(
            TesseractNotFoundError=OSError,
            get_languages=lambda config="": ["eng"],
            image_to_string=lambda _img, **_kw: "OCR text",
        ),
    )

    page = _extract(pdfs.build_pdf([spec])).pages[0]

    assert (page.source == "ocr") is ocr_runs


def test_replaced_file_that_cant_be_read_drops_the_old_text(add_sample):
    """Regression test for PR #84's review."""
    document = add_sample("library-rules.pdf")
    document.file.save("corrupted.pdf", ContentFile(b"%PDF-1.4 not really a pdf"), save=True)

    assert index_document(document) is False

    document.refresh_from_db()
    assert document.index_error
    assert (document.page_count, document.pages.count(), document.file_sha256) == (0, 0, "")
    assert search_pages("library") == []


def test_same_file_failing_again_keeps_its_pages(add_sample, monkeypatch):
    document = add_sample("library-rules.pdf")
    checksum = document.file_sha256

    def broken(_pdf_bytes):
        raise ValueError("the extraction code broke")

    monkeypatch.setattr("pdf_toolkit.extraction._extract", broken)
    assert index_document(document) is False

    document.refresh_from_db()
    assert document.index_error == "the extraction code broke"
    assert (document.page_count, document.pages.count()) == (1, 1)
    assert document.file_sha256 == checksum
    assert [hit.document for hit in search_pages("library")] == [document]


def test_file_that_cant_be_read_at_all_drops_the_old_text(add_sample):
    document = add_sample("library-rules.pdf")
    document.file.storage.delete(document.file.name)

    assert index_document(document) is False

    document.refresh_from_db()
    assert document.index_error
    assert document.pages.count() == 0


def test_unchanged_scan_still_keeps_ocr_text_without_ocr(add_sample, monkeypatch):
    """The fix for a replaced file mustn't undo keeping OCR text on reindex."""
    with monkeypatch.context() as m:
        m.setattr(
            "pdf_toolkit.extraction._ocr_pages",
            lambda _pdf, indices, only_if_scanned=(): (dict.fromkeys(indices, "Swimming pool"), {}),
        )
        document = add_sample("sports-winter-timings-scan.pdf")
    monkeypatch.setitem(sys.modules, "pytesseract", None)

    assert index_document(document) is True

    assert [hit.document for hit in search_pages("swimming pool")] == [document]
