import datetime as dt
import time

import pytest
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

pytest.importorskip("pyhanko")

from pdf_toolkit.extraction import index_document  # noqa: E402
from pdf_toolkit.models import Document, SignatureCheck  # noqa: E402
from pdf_toolkit.signatures import signature_json  # noqa: E402
from tests.pdfs import ScanPage, TextPage, build_pdf  # noqa: E402
from tests.signing import DAY, Authority, change_page, sign  # noqa: E402

pytestmark = pytest.mark.django_db

NOTICE = build_pdf([TextPage(["The library stays open till midnight this week."])])


@pytest.fixture(scope="module")
def authority():
    authority = Authority()
    server = authority.serve_crl()
    yield authority
    server.shutdown()


@pytest.fixture(autouse=True)
def trust(settings, tmp_path, authority):
    root = tmp_path / "root.pem"
    root.write_bytes(authority.pem())
    settings.PDF_TOOLKIT_TRUSTED_ROOTS = [root]
    authority.revoked.clear()


def upload(pdf_bytes):
    document = Document.objects.create(title="Notice", file=ContentFile(pdf_bytes, "n.pdf"))
    index_document(document)
    return Document.objects.get(pk=document.pk)


def state(pdf_bytes):
    return upload(pdf_bytes).signature_check.state


def test_a_valid_signature(authority):
    document = upload(sign(NOTICE, authority.signer()))
    check = document.signature_check
    assert check.state == "verified"
    assert check.signatures[0]["signer"] == "Asha Verma"
    assert check.signatures[0]["timeSource"] == "first checked"


@pytest.mark.parametrize(
    "expected, result",
    [(["Test Institute"], "verified"), (["asha verma"], "verified"), (["Another"], "unlisted")],
)
def test_expected_signers(settings, authority, expected, result):
    settings.PDF_TOOLKIT_EXPECTED_SIGNERS = expected
    assert state(sign(NOTICE, authority.signer())) == result


def test_an_unlisted_signer_is_still_told_apart_when_revocation_is_off(settings, authority):
    settings.PDF_TOOLKIT_EXPECTED_SIGNERS = ["Another"]
    settings.PDF_TOOLKIT_CHECK_REVOCATION = False
    check = upload(sign(NOTICE, authority.signer())).signature_check
    assert check.state == "unchecked"
    assert check.signatures[0]["listed"] is False
    assert signature_json(check.document)["listed"] is False


def test_an_unlisted_signer_is_still_told_apart_after_a_later_signature(settings, authority):
    settings.PDF_TOOLKIT_EXPECTED_SIGNERS = ["Ravi Rao"]
    signed = sign(NOTICE, authority.signer())
    both = sign(signed, authority.signer("Ravi Rao"), field="Signature2")
    document = upload(both)
    assert document.signature_check.state == "updated"
    assert signature_json(document)["listed"] is False


def test_a_slow_revocation_server_cannot_hold_up_the_upload(monkeypatch, settings):
    other = Authority()
    server = other.serve_crl(byte_delay=0.2, limit=30)  # about 6 seconds of trickling
    pdf_bytes = sign(NOTICE, other.signer())
    monkeypatch.setattr("pdf_toolkit.signatures._load_roots", lambda: [_root(other)])
    monkeypatch.setattr("pdf_toolkit.signatures.REVOCATION_SECONDS", 1)
    started = time.monotonic()
    assert state(pdf_bytes) == "unchecked"
    assert time.monotonic() - started < 4
    server.shutdown()


@pytest.mark.parametrize(
    "stamped_days_ago, result", [(5, "unchecked"), (0, "expired")], ids=["before", "after"]
)
def test_an_expired_certificate_with_a_trusted_timestamp(authority, stamped_days_ago, result):
    signer = authority.signer(expires=-DAY)
    stamper = authority.timestamper(timezone.now() - stamped_days_ago * DAY)
    check = upload(sign(NOTICE, signer, timestamper=stamper)).signature_check
    assert check.signatures[0]["timeSource"] == "timestamp"
    assert check.state == result


def test_changed_after_signing(authority):
    assert state(change_page(sign(NOTICE, authority.signer()))) == "changed"


def test_a_second_signature_is_an_allowed_change(authority):
    signed = sign(NOTICE, authority.signer())
    both = sign(signed, authority.signer("Ravi Rao"), field="Signature2")
    check = upload(both).signature_check
    assert check.state == "updated"
    assert [s["state"] for s in check.signatures] == ["updated", "verified"]


def test_a_root_that_is_not_trusted(authority):
    assert state(sign(NOTICE, Authority("Other Root").signer())) == "untrusted"


def test_a_revoked_certificate(authority):
    signer = authority.signer()
    authority.revoked.append(signer.serial_number)
    assert state(sign(NOTICE, signer)) == "revoked"


def test_revocation_that_cannot_be_looked_up():
    other = Authority()
    other.crl_url = "http://127.0.0.1:9/nothing.crl"
    pdf_bytes = sign(NOTICE, other.signer())
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("pdf_toolkit.signatures._load_roots", lambda: [_root(other)])
        assert state(pdf_bytes) == "unchecked"


def _root(authority):
    from asn1crypto import pem, x509

    return x509.Certificate.load(pem.unarmor(authority.pem())[2])


def test_revocation_turned_off(settings, authority):
    settings.PDF_TOOLKIT_CHECK_REVOCATION = False
    assert state(sign(NOTICE, authority.signer())) == "unchecked"


def test_expired_and_first_seen_afterwards(authority):
    signer = authority.signer(expires=-DAY)
    # pyHanko signs with an expired certificate; nothing shows the file is older than today.
    assert state(sign(NOTICE, signer)) == "expired"


def test_a_certificate_that_expires_after_the_first_check(authority):
    signer = authority.signer(expires=-DAY)
    document = upload(sign(NOTICE, signer))
    SignatureCheck.objects.filter(document=document).update(
        first_checked_at=timezone.now() - dt.timedelta(days=5)
    )
    index_document(document)
    check = SignatureCheck.objects.get(document=document)
    # Valid when first seen. Revocation at a past time isn't looked up.
    assert check.state == "unchecked"


def test_a_new_file_starts_its_own_first_check_time(authority):
    document = upload(sign(NOTICE, authority.signer()))
    long_ago = timezone.now() - dt.timedelta(days=5)
    SignatureCheck.objects.filter(document=document).update(first_checked_at=long_ago)
    document.file.save("n.pdf", ContentFile(sign(NOTICE, authority.signer("Ravi Rao"))))
    index_document(document)
    assert SignatureCheck.objects.get(document=document).first_checked_at > long_ago


def test_typed_stamp():
    assert state(build_pdf([TextPage(["Digitally signed by the Registrar"])])) == "stamp"


def test_scan_that_shows_a_stamp():
    pdf_bytes = build_pdf([ScanPage(["Notice"], overlay=["Digitally signed by Registrar"])])
    assert state(pdf_bytes) == "scan"


def test_damaged_signature(authority):
    signed = bytearray(sign(NOTICE, authority.signer()))
    start = signed.index(b"/Contents <") + len(b"/Contents <")
    signed[start : start + 40] = b"0" * 40  # the signature itself can't be read now
    assert state(bytes(signed)) == "damaged"


def test_unsigned_says_nothing(client):
    document = upload(NOTICE)
    assert document.signature_check.state == ""
    response = client.get(reverse("pdf_toolkit:document-detail", args=[document.pk]))
    assert response.json()["signature"] is None


def test_api_and_replaced_file(client, authority):
    document = upload(sign(NOTICE, authority.signer()))
    url = reverse("pdf_toolkit:document-detail", args=[document.pk])
    signature = client.get(url).json()["signature"]
    assert (signature["state"], signature["signer"]) == ("verified", "Asha Verma")

    # The old result must not show while the new file is waiting to be read.
    Document.objects.filter(pk=document.pk).update(
        extraction_version=document.extraction_version + 1
    )
    assert client.get(url).json()["signature"] is None


def test_checked_even_when_the_text_cannot_be_read(authority, monkeypatch):
    def fail(pdf_bytes):
        raise ValueError("unreadable")

    monkeypatch.setattr("pdf_toolkit.extraction._extract", fail)
    assert state(sign(NOTICE, authority.signer())) == "verified"


def test_a_failing_check_does_not_stop_extraction(monkeypatch):
    def fail(*args):
        raise RuntimeError("boom")

    monkeypatch.setattr("pdf_toolkit.signatures.check_pdf", fail)
    document = upload(NOTICE)
    assert document.extraction_status == Document.ExtractionStatus.DONE
    assert not SignatureCheck.objects.exists()


def test_command_checks_again_only_when_trust_changes(settings, authority, capsys):
    document = upload(sign(NOTICE, authority.signer()))
    call_command("check_signatures")
    assert "Checked 0 document(s)" in capsys.readouterr().out

    settings.PDF_TOOLKIT_EXPECTED_SIGNERS = ["Another"]
    call_command("check_signatures")
    assert "Checked 1 document(s)" in capsys.readouterr().out
    assert SignatureCheck.objects.get(document=document).state == "unlisted"
    assert Document.objects.get(pk=document.pk).pages.count() == 1


def test_default_roots_are_the_cca_roots(settings):
    from pdf_toolkit.signatures import _load_roots

    del settings.PDF_TOOLKIT_TRUSTED_ROOTS
    names = {root.subject.native["common_name"] for root in _load_roots()}
    assert names == {"CCA India 2014", "CCA India 2022"}
