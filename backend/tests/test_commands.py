import sys
from datetime import date
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest
from django.core.files.base import ContentFile
from django.core.management import CommandError, call_command
from django.utils import timezone

from pdf_toolkit.extraction import index_document
from pdf_toolkit.models import Document

from . import pdfs
from .conftest import SAMPLES

ONE_MB = 1024 * 1024


def test_add_pdfs_without_ocr(db, capsys, monkeypatch):
    monkeypatch.setitem(sys.modules, "pytesseract", None)
    call_command(
        "add_pdfs",
        str(SAMPLES / "internship-registration-2027.pdf"),
        str(SAMPLES / "sports-winter-timings-scan.pdf"),
    )

    out = capsys.readouterr().out
    assert "internship-registration-2027.pdf: added (1 page)" in out
    assert "sports-winter-timings-scan.pdf: added, but no text found." in out
    titles = set(Document.objects.values_list("title", flat=True))
    assert titles == {
        "Registration for the summer internship season 2027",
        "Winter timings of the swimming pool and gym",
    }


def test_add_pdfs_reports_ocr_usage(db, capsys, monkeypatch):
    monkeypatch.setattr(
        "pdf_toolkit.extraction._ocr_pages",
        lambda _pdf, indices, only_if_scanned=(): (
            {i: "Swimming pool winter timings" for i in indices if i not in only_if_scanned},
            {},
        ),
    )
    call_command(
        "add_pdfs",
        str(SAMPLES / "internship-registration-2027.pdf"),
        str(SAMPLES / "sports-winter-timings-scan.pdf"),
    )

    out = capsys.readouterr().out
    assert "internship-registration-2027.pdf: added (1 page)\n" in out
    assert "sports-winter-timings-scan.pdf: added (1 page, OCR used on 1 page)" in out
    assert "no text found" not in out


def test_add_pdfs_reports_pages_without_text(db, capsys, monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "pytesseract", None)
    path = tmp_path / "one-broken-page.pdf"
    path.write_bytes(pdfs.one_broken_page())

    call_command("add_pdfs", str(path))

    out = capsys.readouterr().out
    assert "one-broken-page.pdf: added (3 pages, no text on 1 page)" in out
    assert "  page 2: Couldn't read the page (Unsupported filter /NoSuchDecode); " in out


def test_add_pdfs_skips_other_files(db, capsys):
    call_command("add_pdfs", str(SAMPLES / "index.json"))

    captured = capsys.readouterr()
    assert "index.json: skipped, not a PDF file or folder." in captured.err
    assert "Skipped 1 file." in captured.out
    assert Document.objects.count() == 0


def test_add_pdfs_skips_bad_files_and_adds_the_rest(db, settings, tmp_path, capsys):
    settings.PDF_TOOLKIT_MAX_UPLOAD_MB = 1
    real_pdf = (SAMPLES / "library-rules.pdf").read_bytes()
    too_big = tmp_path / "too-big.pdf"
    too_big.write_bytes(real_pdf + b"\x00" * (2 * ONE_MB))
    photo = tmp_path / "photo.pdf"
    photo.write_bytes(b"\x00\x00\x00\x18ftypheic" + b"\x00" * 100)

    call_command("add_pdfs", str(too_big), str(photo), str(SAMPLES / "library-rules.pdf"))

    captured = capsys.readouterr()
    assert "too-big.pdf: skipped" in captured.err
    assert "the limit is 1 MB" in captured.err
    assert "photo.pdf: skipped" in captured.err
    assert "isn't a PDF" in captured.err
    assert "library-rules.pdf: added (1 page)" in captured.out
    assert "Skipped 2 files." in captured.out
    assert Document.objects.count() == 1


def test_add_pdfs_does_not_schedule_invalid_pdf_in_celery_mode(
    db, settings, tmp_path, capsys, monkeypatch
):
    settings.PDF_TOOLKIT_USE_CELERY = True
    schedule = Mock()
    monkeypatch.setattr("pdf_toolkit.management.commands.add_pdfs.schedule_extraction", schedule)
    invalid = tmp_path / "not-a-pdf.pdf"
    invalid.write_bytes(b"not a PDF")

    call_command("add_pdfs", str(invalid))

    captured = capsys.readouterr()
    assert "isn't a PDF" in captured.err
    assert "Skipped 1 file." in captured.out
    assert Document.objects.count() == 0
    schedule.assert_not_called()


def test_reindex(add_sample, capsys):
    document = add_sample("library-rules.pdf")
    document.pages.all().delete()
    document.thumbnail.storage.delete(document.thumbnail.name)
    document.thumbnail = ""
    document.save(update_fields=["thumbnail"])

    call_command("reindex")

    assert "Re-indexed 1 document(s), 0 failed." in capsys.readouterr().out
    assert document.pages.count() == 1
    document.refresh_from_db()
    assert document.thumbnail
    assert document.thumbnail.storage.exists(document.thumbnail.name)


def test_reindex_only_some(add_sample, capsys):
    first = add_sample("library-rules.pdf")
    add_sample("hostel-fee-spring-2027.pdf")

    call_command("reindex", str(first.pk))

    assert "Re-indexed 1 document(s)" in capsys.readouterr().out


def _ocr_finds(text):
    """A stand-in for _ocr_pages: OCR finds `text` on every page it's asked for."""
    return lambda _pdf, indices, only_if_scanned=(): (dict.fromkeys(indices, text), {})


@pytest.fixture
def ocr_read_scan(add_sample, monkeypatch):
    """The scanned sample, read with OCR."""
    with monkeypatch.context() as m:
        m.setattr("pdf_toolkit.extraction._ocr_pages", _ocr_finds("Swimming pool timings"))
        document = add_sample("sports-winter-timings-scan.pdf")
    assert document.pages.get().source == "ocr"
    return document


def test_reindex_without_ocr_keeps_text_ocr_found(ocr_read_scan, capsys, monkeypatch):
    monkeypatch.setitem(sys.modules, "pytesseract", None)

    call_command("reindex")

    page = ocr_read_scan.pages.get()
    assert (page.text, page.source) == ("Swimming pool timings", "ocr")
    assert page.error == (
        "Kept the text OCR found earlier; "
        "OCR isn't available now (the OCR packages aren't installed)"
    )
    out = capsys.readouterr().out
    assert "Re-indexed 1 document(s), 0 failed." in out
    assert "OCR isn't available, so 1 page(s) kept the text OCR found earlier." in out


def test_reindex_without_ocr_keeps_ocr_text_from_before_the_migration(ocr_read_scan, monkeypatch):
    # The migration marks every page with text as from the PDF.
    ocr_read_scan.pages.update(source="pdf")
    monkeypatch.setitem(sys.modules, "pytesseract", None)

    call_command("reindex")

    page = ocr_read_scan.pages.get()
    assert (page.text, page.source) == ("Swimming pool timings", "ocr")


def test_replaced_file_never_keeps_the_old_text(ocr_read_scan, monkeypatch):
    monkeypatch.setitem(sys.modules, "pytesseract", None)
    other_scan = pdfs.build_pdf([pdfs.ScanPage(["A different notice"])])
    ocr_read_scan.file.save("replaced.pdf", ContentFile(other_scan), save=True)

    call_command("reindex")

    page = ocr_read_scan.pages.get()
    assert (page.text, page.source) == ("", "missing")


def test_reindex_with_ocr_replaces_the_old_text(ocr_read_scan, monkeypatch):
    # OCR runs and finds nothing this time: that's a real answer, not a
    # missing install, so the old text goes.
    monkeypatch.setattr("pdf_toolkit.extraction._ocr_pages", _ocr_finds(""))

    call_command("reindex")

    page = ocr_read_scan.pages.get()
    assert (page.text, page.source) == ("", "missing")


def test_reindex_without_ocr_keeps_merged_text_of_a_stamped_scan(db, monkeypatch):
    document = Document(title="Stamped")
    document.file.save("stamped.pdf", ContentFile(pdfs.stamped_scan()), save=True)
    with monkeypatch.context() as m:
        m.setattr("pdf_toolkit.extraction._ocr_pages", _ocr_finds("Common room booking"))
        index_document(document)
    merged = document.pages.get().text
    assert merged.startswith("Common room booking\nDigitally signed by")

    monkeypatch.setitem(sys.modules, "pytesseract", None)
    call_command("reindex")

    assert document.pages.get().text == merged


def copy_sample(name, folder):
    (folder / name).write_bytes((SAMPLES / name).read_bytes())


def test_add_pdfs_takes_a_folder(db, tmp_path):
    sub = tmp_path / "sub"
    sub.mkdir()
    (tmp_path / "notes.txt").write_text("not a pdf")
    copy_sample("library-rules.pdf", tmp_path)
    copy_sample("hostel-fee-spring-2027.pdf", sub)

    call_command("add_pdfs", str(tmp_path))

    assert Document.objects.count() == 2


def test_add_pdfs_mixes_folders_and_files(db, tmp_path):
    copy_sample("library-rules.pdf", tmp_path)

    call_command("add_pdfs", str(tmp_path), str(SAMPLES / "hostel-fee-spring-2027.pdf"))

    assert Document.objects.count() == 2


def test_add_pdfs_dry_run(db, capsys):
    call_command("add_pdfs", str(SAMPLES), "--dry-run")

    out = capsys.readouterr().out
    assert "Would add:" in out
    assert Document.objects.count() == 0


def test_add_pdfs_dry_run_skips_the_files_a_real_run_would_skip(db, settings, tmp_path, capsys):
    settings.PDF_TOOLKIT_MAX_UPLOAD_MB = 1
    real_pdf = (SAMPLES / "library-rules.pdf").read_bytes()
    too_big = tmp_path / "too-big.pdf"
    too_big.write_bytes(real_pdf + b"\x00" * (2 * ONE_MB))
    photo = tmp_path / "photo.pdf"
    photo.write_bytes(b"\x00\x00\x00\x18ftypheic" + b"\x00" * 100)

    call_command(
        "add_pdfs", str(too_big), str(photo), str(SAMPLES / "library-rules.pdf"), "--dry-run"
    )

    captured = capsys.readouterr()
    assert "too-big.pdf: skipped" in captured.err
    assert "photo.pdf: skipped" in captured.err
    assert f"Would add: {SAMPLES / 'library-rules.pdf'}" in captured.out
    assert "too-big.pdf" not in captured.out
    assert "photo.pdf" not in captured.out
    assert "1 PDF(s) would be added." in captured.out
    assert "Skipped 2 files." in captured.out
    assert Document.objects.count() == 0


def test_add_pdfs_skips_duplicates(db, tmp_path):
    sub = tmp_path / "sub"
    sub.mkdir()
    copy_sample("library-rules.pdf", sub)

    call_command("add_pdfs", str(tmp_path), str(sub), str(sub / "library-rules.pdf"))

    assert Document.objects.count() == 1


def _copies(folder, *names):
    """Sample notices under the given names."""
    samples = ["library-rules.pdf", "internship-registration-2027.pdf"]
    for name, sample in zip(names, samples, strict=False):
        (folder / name).write_bytes((SAMPLES / sample).read_bytes())


def _day(document):
    return document.uploaded_at.astimezone(ZoneInfo("Asia/Kolkata")).date()


@pytest.mark.parametrize("zone", ["UTC", "America/Los_Angeles", "Pacific/Kiritimati"])
def test_add_pdfs_uploaded_on_is_a_day_in_roorkee(db, settings, client, zone):
    settings.TIME_ZONE = zone
    call_command("add_pdfs", str(SAMPLES / "library-rules.pdf"), "--uploaded-on", "2025-07-14")

    def found(day):
        response = client.get("/api/pdf/search/", {"q": "library", "from": day, "to": day})
        return len(response.json()["results"])

    assert found("2025-07-14") == 1
    assert found("2025-07-13") == 0
    assert found("2025-07-15") == 0
    assert _day(Document.objects.get()) == date(2025, 7, 14)


@pytest.mark.parametrize(
    "value, message",
    [
        ("14-07-2025", "isn't a date like"),
        ("2025-02-30", "isn't a date like"),
        ("20250714", "isn't a date like"),
        ("", "isn't a date like"),
        ("2999-01-01", "is in the future"),
    ],
)
def test_add_pdfs_bad_uploaded_on_adds_nothing(db, value, message):
    with pytest.raises(CommandError, match=message):
        call_command("add_pdfs", str(SAMPLES / "library-rules.pdf"), "--uploaded-on", value)

    assert Document.objects.count() == 0


def test_add_pdfs_date_from_name(db, tmp_path, capsys):
    _copies(tmp_path, "2025-07-14-hostel-fee.pdf", "2025-08-01-internship.pdf")

    call_command("add_pdfs", str(tmp_path), "--date-from-name")

    assert sorted(map(_day, Document.objects.all())) == [date(2025, 7, 14), date(2025, 8, 1)]


@pytest.mark.parametrize(
    "name, message",
    [
        ("hostel-fee.pdf", "doesn't start with a date"),
        ("2025-13-01-hostel-fee.pdf", "isn't a date like"),
        ("2999-01-01-hostel-fee.pdf", "is in the future"),
    ],
)
def test_add_pdfs_date_from_name_skips_bad_names(db, tmp_path, capsys, name, message):
    _copies(tmp_path, name, "2025-08-01-internship.pdf")

    call_command("add_pdfs", str(tmp_path), "--date-from-name")

    captured = capsys.readouterr()
    assert f"{name}: skipped." in captured.err
    assert message in captured.err
    assert "Skipped 1 file." in captured.out
    assert _day(Document.objects.get()) == date(2025, 8, 1)


def test_add_pdfs_dry_run_shows_dates(db, tmp_path, capsys):
    _copies(tmp_path, "2025-07-14-hostel-fee.pdf")

    call_command("add_pdfs", str(tmp_path), "--dry-run", "--date-from-name")
    call_command("add_pdfs", str(tmp_path), "--dry-run", "--uploaded-on", "2024-01-02")
    call_command("add_pdfs", str(tmp_path), "--dry-run")

    lines = [line for line in capsys.readouterr().out.splitlines() if "Would add:" in line]
    assert lines[0].endswith("(uploaded on 2025-07-14)")
    assert lines[1].endswith("(uploaded on 2024-01-02)")
    assert lines[2].endswith("2025-07-14-hostel-fee.pdf")
    assert Document.objects.count() == 0


def test_add_pdfs_takes_only_one_date_option(db):
    with pytest.raises(CommandError, match="not allowed with"):
        call_command(
            "add_pdfs",
            str(SAMPLES / "library-rules.pdf"),
            "--uploaded-on=2025-07-14",
            "--date-from-name",
        )


def test_add_pdfs_without_date_options_uses_now(db, tmp_path):
    _copies(tmp_path, "2025-07-14-hostel-fee.pdf")
    before = timezone.now()

    call_command("add_pdfs", str(tmp_path))

    assert before <= Document.objects.get().uploaded_at <= timezone.now()
