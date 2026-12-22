"""Notices that are encrypted.

Most are only locked against editing: an owner password, no password to open.
They are read like any other notice, whichever encryption they use. A notice
that needs a password to open can't be read, and says so.
"""

import io

import pytest
from django.core.files.base import ContentFile
from django.core.management import call_command
from pypdf import PageObject, PdfReader, PdfWriter
from pypdf.errors import DependencyError

from pdf_toolkit.extraction import (
    NEEDS_PASSWORD,
    CantDecrypt,
    _extract,
    extract_pages,
    index_document,
    read_title,
)
from pdf_toolkit.models import Document, Page
from pdf_toolkit.search import search_pages

from . import pdfs
from .conftest import SAMPLES

LOCKED_SAMPLE = "mess-timings-locked.pdf"
NO_CRYPTOGRAPHY = "cryptography>=3.1 is required for AES algorithm"


def encrypted(algorithm, user_password=""):
    """The common room notice, encrypted. No user password: locked against editing."""
    plain = pdfs.build_pdf([pdfs.TextPage(pdfs.FEE_LINES)], title="Common room booking")
    writer = PdfWriter(clone_from=io.BytesIO(plain))
    writer.encrypt(user_password=user_password, owner_password="owner", algorithm=algorithm)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def add(name, pdf_bytes):
    document = Document(title=name)
    document.file.save(name, ContentFile(pdf_bytes), save=True)
    return document


def test_the_locked_sample_is_encrypted_with_aes_256():
    reader = PdfReader(SAMPLES / LOCKED_SAMPLE)

    assert reader.is_encrypted
    assert reader.trailer["/Encrypt"]["/V"] == 5  # AES-256
    assert reader.decrypt("")  # opens without a password


def test_the_locked_sample_is_read_and_found_by_search(add_sample):
    document = add_sample(LOCKED_SAMPLE)

    assert document.index_error == ""
    assert document.page_count == 1
    page = document.pages.get()
    assert page.source == Page.Source.PDF
    assert "Packed lunch will be given on request" in page.text
    assert [hit.document for hit in search_pages("packed lunch")] == [document]


@pytest.mark.parametrize("algorithm", ["RC4-128", "AES-128", "AES-256"])
def test_locked_against_editing_is_read_without_a_password(algorithm):
    pdf_bytes = encrypted(algorithm)
    assert PdfReader(io.BytesIO(pdf_bytes)).is_encrypted

    (text,) = extract_pages(io.BytesIO(pdf_bytes))

    assert "REVISED DATES FOR THE COMMON ROOM BOOKING" in text


@pytest.mark.parametrize("algorithm", ["RC4-128", "AES-128", "AES-256"])
def test_a_pdf_that_needs_a_password_says_so(db, algorithm):
    pdf_bytes = encrypted(algorithm, user_password="open sesame")

    with pytest.raises(CantDecrypt, match=NEEDS_PASSWORD):
        _extract(pdf_bytes)

    document = add("needs-password.pdf", pdf_bytes)
    assert index_document(document) is False
    assert document.index_error == NEEDS_PASSWORD
    assert document.pages.count() == 0


def test_add_pdfs_reads_the_locked_sample(db, capsys):
    call_command("add_pdfs", str(SAMPLES / LOCKED_SAMPLE))

    assert f"{LOCKED_SAMPLE}: added (1 page)" in capsys.readouterr().out
    title = Document.objects.get().title
    assert title == "Mess timings during the end semester examinations"


def test_add_pdfs_does_not_call_a_password_protected_pdf_a_scan(db, tmp_path, capsys):
    path = tmp_path / "needs-password.pdf"
    path.write_bytes(encrypted("AES-256", user_password="open sesame"))

    call_command("add_pdfs", str(path))

    captured = capsys.readouterr()
    assert "needs-password.pdf: added, but couldn't read it." in captured.err
    assert NEEDS_PASSWORD in captured.err
    assert "Is it a scan?" not in captured.out


def test_add_pdfs_does_not_call_a_pdf_it_cannot_decrypt_a_scan(db, tmp_path, capsys, monkeypatch):
    """Without the cryptography package an AES-128 file unlocks, but none of
    its pages can be read. That used to be reported as a scan."""

    def no_cryptography(self, *args, **kwargs):
        raise DependencyError(NO_CRYPTOGRAPHY)

    monkeypatch.setattr(PageObject, "extract_text", no_cryptography)
    path = tmp_path / "owner-aes128.pdf"
    path.write_bytes(encrypted("AES-128"))

    call_command("add_pdfs", str(path))

    captured = capsys.readouterr()
    assert "owner-aes128.pdf: added, but couldn't read it." in captured.err
    assert f"Couldn't decrypt the PDF ({NO_CRYPTOGRAPHY})" in captured.err
    assert "Is it a scan?" not in captured.out
    assert Document.objects.get().pages.count() == 0


def test_a_pdf_that_cannot_be_unlocked_without_cryptography_says_so(monkeypatch):
    """AES-256 files fail earlier: pypdf tries the empty password as it opens them."""
    pdf_bytes = encrypted("AES-256")

    def no_cryptography(self, *args, **kwargs):
        raise DependencyError(NO_CRYPTOGRAPHY)

    monkeypatch.setattr(PdfReader, "__init__", no_cryptography)

    with pytest.raises(CantDecrypt, match="Couldn't decrypt the PDF"):
        _extract(pdf_bytes)


def test_read_title_of_a_locked_pdf():
    with (SAMPLES / LOCKED_SAMPLE).open("rb") as f:
        assert read_title(f) == "Mess timings during the end semester examinations"


def test_read_title_of_a_pdf_that_needs_a_password():
    pdf_bytes = encrypted("AES-256", user_password="open sesame")

    assert read_title(io.BytesIO(pdf_bytes)) is None
