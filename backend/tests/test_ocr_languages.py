import io
import sys
import unicodedata
from types import SimpleNamespace

from django.contrib.admin.sites import AdminSite
from django.contrib.messages.storage.fallback import FallbackStorage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import RequestFactory

from pdf_toolkit.admin import DocumentAdmin
from pdf_toolkit.extraction import extract_pages, index_document, ocr_languages
from pdf_toolkit.models import Document, Page
from pdf_toolkit.search import search_pages

from . import pdfs
from .test_extraction import _install_fake_ocr


def test_default_ocr_language_is_eng(monkeypatch):
    seen_langs = []

    def fake_ocr(_img, lang=None):
        seen_langs.append(lang)
        return "Notice text"

    _install_fake_ocr(monkeypatch, fake_ocr, languages=("eng",))
    buf = io.BytesIO(pdfs.build_pdf([pdfs.ScanPage(["Notice"])]))

    assert extract_pages(buf) == ["Notice text"]
    assert seen_langs == ["eng"]


def test_configured_ocr_languages_passed_to_tesseract(monkeypatch, settings):
    settings.PDF_TOOLKIT_OCR_LANGUAGES = "eng+hin"
    seen_langs = []
    sample_text = "Hostel notice छात्रावास सूचना"

    def fake_ocr(_img, lang=None):
        seen_langs.append(lang)
        return sample_text

    _install_fake_ocr(monkeypatch, fake_ocr, languages=("eng", "hin", "osd"))
    buf = io.BytesIO(pdfs.build_pdf([pdfs.ScanPage(["Notice"])]))

    assert extract_pages(buf) == [sample_text]
    assert seen_langs == ["eng+hin"]


def test_ocr_languages_accepts_list_setting(settings):
    settings.PDF_TOOLKIT_OCR_LANGUAGES = ["eng", "hin"]
    assert ocr_languages() == ["eng", "hin"]


def test_missing_configured_language_never_falls_back_to_english(db, monkeypatch, settings):
    settings.PDF_TOOLKIT_OCR_LANGUAGES = "eng+hin"
    ocr_called = False

    def fake_ocr(_img, lang=None):
        nonlocal ocr_called
        ocr_called = True
        return "should never run"

    _install_fake_ocr(monkeypatch, fake_ocr, languages=("eng", "osd"))
    doc = Document.objects.create(
        title="Bilingual scan",
        file=SimpleUploadedFile("scan.pdf", pdfs.build_pdf([pdfs.ScanPage(["Scan"])])),
    )
    assert index_document(doc) is True
    assert ocr_called is False

    page = doc.pages.get(number=1)
    assert page.source == Page.Source.MISSING
    assert page.text == ""
    assert "missing OCR language data for hin" in page.error
    assert "configured: eng+hin" in page.error


def test_add_pdfs_warns_clearly_on_missing_ocr_language(db, tmp_path, monkeypatch, settings):
    settings.PDF_TOOLKIT_OCR_LANGUAGES = "eng+hin"
    _install_fake_ocr(monkeypatch, lambda _img, lang=None: "x", languages=("eng",))

    scan = tmp_path / "bilingual-scan.pdf"
    scan.write_bytes(pdfs.build_pdf([pdfs.ScanPage(["Scan"])]))

    out = io.StringIO()
    call_command("add_pdfs", str(scan), stdout=out)
    output = out.getvalue()

    assert "missing OCR language data for hin" in output
    assert "configured: eng+hin" in output


def test_admin_warns_clearly_on_missing_ocr_language(db, monkeypatch, settings):
    settings.PDF_TOOLKIT_OCR_LANGUAGES = "eng+hin"
    _install_fake_ocr(monkeypatch, lambda _img, lang=None: "x", languages=("eng",))

    rf = RequestFactory()
    request = rf.post("/admin/pdf_toolkit/document/add/")
    request.session = {}
    request._messages = FallbackStorage(request)

    admin_obj = DocumentAdmin(Document, AdminSite())
    doc = Document(
        title="Bilingual scan",
        file=SimpleUploadedFile("scan.pdf", pdfs.build_pdf([pdfs.ScanPage(["Scan"])])),
    )
    form = SimpleNamespace(changed_data=["file"])
    admin_obj.save_model(request, doc, form, change=False)

    msgs = [m.message for m in request._messages]
    assert any("missing OCR language data for hin" in m for m in msgs)


def test_hindi_ocr_text_normalized_to_nfc_and_searchable(db, monkeypatch, settings):
    settings.PDF_TOOLKIT_OCR_LANGUAGES = "eng+hin"
    # Precomposed Devanagari FA (U+095E) vs canonical NFC (U+092B + U+093C).
    precomposed = "\u095e\u0949\u0930\u094d\u092e"
    canonical = "\u092b\u093c\u0949\u0930\u094d\u092e"
    assert precomposed != canonical
    assert unicodedata.normalize("NFC", precomposed) == canonical

    _install_fake_ocr(
        monkeypatch,
        lambda _img, lang=None: f"छात्रावास {precomposed}",
        languages=("eng", "hin"),
    )
    doc = Document.objects.create(
        title="Hindi notice",
        file=SimpleUploadedFile("hindi.pdf", pdfs.build_pdf([pdfs.ScanPage(["Hindi"])])),
    )
    index_document(doc)

    stored = doc.pages.get(number=1).text
    assert stored == unicodedata.normalize("NFC", stored)
    assert len(search_pages(precomposed)) == 1
    assert len(search_pages(canonical)) == 1


def test_works_without_ocr_packages_installed(db, monkeypatch, settings):
    settings.PDF_TOOLKIT_OCR_LANGUAGES = "eng+hin"
    monkeypatch.setitem(sys.modules, "pytesseract", None)
    doc = Document.objects.create(
        title="Scan without OCR",
        file=SimpleUploadedFile("scan.pdf", pdfs.build_pdf([pdfs.ScanPage(["Scan"])])),
    )
    assert index_document(doc) is True
    page = doc.pages.get(number=1)
    assert page.source == Page.Source.MISSING
    assert "OCR packages aren't installed" in page.error


def test_bilingual_sample_hindi_search_with_real_tesseract(db, settings):
    import importlib.util

    import pytest

    if not all(importlib.util.find_spec(pkg) for pkg in ("pypdfium2", "PIL", "pytesseract")):
        pytest.skip("OCR packages not installed")
    import pytesseract

    try:
        langs = set(pytesseract.get_languages(config=""))
    except Exception:
        pytest.skip("Tesseract not installed")
    if not {"eng", "hin"}.issubset(langs):
        pytest.skip("Tesseract eng+hin language data not installed")

    from .conftest import SAMPLES

    settings.PDF_TOOLKIT_OCR_LANGUAGES = "eng+hin"
    pdf_bytes = (SAMPLES / "hostel-mess-bilingual-scan.pdf").read_bytes()
    doc = Document.objects.create(
        title="Mess rebate and winter schedule (bilingual notice)",
        file=SimpleUploadedFile("hostel-mess-bilingual-scan.pdf", pdf_bytes),
    )
    assert index_document(doc) is True

    # Search for a Hindi word ("bhojanalaya" / mess) from the scanned notice.
    hits = search_pages("\u092d\u094b\u091c\u0928\u093e\u0932\u092f")
    assert len(hits) == 1
    assert hits[0].document.pk == doc.pk
    assert hits[0].page == 1
