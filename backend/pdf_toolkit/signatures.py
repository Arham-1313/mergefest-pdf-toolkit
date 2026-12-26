"""Check the digital signatures of a PDF, with pyHanko (the optional `signatures` extra).

A signature shows who signed a file and whether it changed afterwards. It doesn't show
that the signer speaks for anyone, so nothing here calls a file genuine or official.
"""

import asyncio
import datetime
import hashlib
import importlib.util
import io
import logging
import threading
import time
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .models import Document, SignatureCheck

logger = logging.getLogger(__name__)

DEFAULT_ROOTS = Path(__file__).resolve().parent / "trust"
CERTIFICATE_SUFFIXES = {".pem", ".cer", ".crt", ".der"}
# How long looking up whether certificates were cancelled may take, for a whole file.
REVOCATION_SECONDS = 5
# Words signing tools print on the page. Without a signature, they prove nothing.
STAMP_WORDS = "digitally signed by"

# The most serious first. A file with several signatures shows the first that applies.
STATES = (
    "changed",
    "revoked",
    "damaged",
    "untrusted",
    "expired",
    "unchecked",
    "updated",
    "unlisted",
    "verified",
)


def available():
    return importlib.util.find_spec("pyhanko") is not None


def _root_files():
    configured = getattr(settings, "PDF_TOOLKIT_TRUSTED_ROOTS", None) or [DEFAULT_ROOTS]
    if isinstance(configured, str | Path):
        configured = [configured]
    for entry in map(Path, configured):
        if entry.is_dir():
            yield from sorted(
                p for p in entry.iterdir() if p.suffix.lower() in CERTIFICATE_SUFFIXES
            )
        else:
            yield entry


def _load_roots():
    from asn1crypto import pem, x509

    roots = []
    for path in _root_files():
        data = path.read_bytes()
        if pem.detect(data):
            roots += [x509.Certificate.load(der) for _, _, der in pem.unarmor(data, multiple=True)]
        else:
            roots.append(x509.Certificate.load(data))
    return roots


def _expected_signers():
    names = getattr(settings, "PDF_TOOLKIT_EXPECTED_SIGNERS", ())
    return {name.strip().casefold() for name in names if name.strip()}


def _revocation_enabled():
    return bool(getattr(settings, "PDF_TOOLKIT_CHECK_REVOCATION", True))


def trust_version():
    """A hash of everything besides the file that changes a result."""
    digest = hashlib.sha256()
    for root in sorted(root.dump() for root in _load_roots()):
        digest.update(root)
    digest.update(repr((sorted(_expected_signers()), _revocation_enabled())).encode())
    return digest.hexdigest()


def _validate(signature, roots, moment=None, fetch_seconds=None):
    """pyHanko's status. With `fetch_seconds`, revocation must be looked up and pass."""
    from pyhanko.sign.validation import async_validate_pdf_signature
    from pyhanko_certvalidator import ValidationContext
    from pyhanko_certvalidator.fetchers.requests_fetchers import RequestsFetcherBackend

    options = {"trust_roots": roots, "moment": moment, "allow_fetching": False}
    if fetch_seconds is not None:
        options.update(
            allow_fetching=True,
            revocation_mode="hard-fail",
            fetcher_backend=RequestsFetcherBackend(per_request_timeout=fetch_seconds),
        )

    async def run():
        context = ValidationContext(**options)
        return await async_validate_pdf_signature(signature, context)

    if fetch_seconds is None:
        return asyncio.run(run())
    return _within(fetch_seconds, lambda: asyncio.run(run()))


def _within(seconds, work):
    """The result of `work`, or TimeoutError once `seconds` have passed.

    A request's own timeout starts again with every byte, so a server that sends its
    reply slowly can hold it far longer. The thread it runs in is left to finish.
    """
    outcome = []

    def run():
        try:
            outcome.append((True, work()))
        except Exception as exc:
            outcome.append((False, exc))

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(seconds)
    if not outcome:
        raise TimeoutError(f"took more than {seconds:.1f} seconds")
    succeeded, value = outcome[0]
    if not succeeded:
        raise value
    return value


def _names(certificate):
    subject = certificate.subject.native
    organization = subject.get("organization_name") or ""
    if isinstance(organization, list):
        organization = organization[0]
    name = subject.get("common_name") or organization or "an unnamed signer"
    if isinstance(name, list):
        name = name[0]
    return name, organization


def _check_one(signature, roots, first_checked, deadline):
    from pyhanko.sign.diff_analysis import ModificationLevel
    from pyhanko.sign.validation.status import SignatureCoverageLevel

    certificate = signature.signer_cert
    name, organization = _names(certificate)
    status = _validate(signature, roots)
    expected = _expected_signers()
    listed = not expected or organization.casefold() in expected or name.casefold() in expected

    signed_at, time_source = first_checked, "first checked"
    stamp = status.timestamp_validity
    if stamp is not None and stamp.intact and stamp.valid and stamp.trusted:
        signed_at, time_source = stamp.timestamp, "timestamp"
    result = {
        "signer": name,
        "organization": organization,
        "listed": listed,
        "signedAt": signed_at.isoformat(),
        "timeSource": time_source,
    }

    if not (status.intact and status.valid):
        return {**result, "state": "changed"}
    if status.coverage < SignatureCoverageLevel.ENTIRE_REVISION:
        return {**result, "state": "damaged"}
    # Annotations can be drawn over the text, so only filled fields and later
    # signatures count as allowed changes.
    level = status.modification_level
    if level is None or level > ModificationLevel.FORM_FILLING or status.docmdp_ok is False:
        return {**result, "state": "changed"}

    expires = certificate.not_valid_after
    moment = None
    if expires < timezone.now():
        if signed_at > expires:
            # Nothing shows it was signed while the certificate was valid.
            before = _validate(signature, roots, moment=expires - datetime.timedelta(seconds=1))
            return {**result, "state": "expired" if before.trusted else "untrusted"}
        moment = signed_at
        status = _validate(signature, roots, moment=moment)
    if not status.trusted:
        return {**result, "state": "untrusted"}

    seconds = deadline - time.monotonic()
    if not _revocation_enabled() or moment is not None or seconds <= 0:
        return {**result, "state": "unchecked"}
    try:
        online = _validate(signature, roots, fetch_seconds=seconds)
    except Exception as exc:
        logger.info("Could not check revocation for %s: %s", name, exc)
        return {**result, "state": "unchecked"}
    if online.revoked:
        return {**result, "state": "revoked"}
    if not online.trusted:
        return {**result, "state": "unchecked"}

    if level > ModificationLevel.LTA_UPDATES:
        return {**result, "state": "updated"}
    return {**result, "state": "verified" if listed else "unlisted"}


def _is_scan(pdf_bytes, page_index, source):
    """Whether pictures cover most of the page, so its words are part of a picture."""
    from .extraction import SCANNED_COVERAGE, _image_coverage

    try:
        import pypdfium2 as pdfium
    except ImportError:
        return source == "ocr"
    pdf = pdfium.PdfDocument(pdf_bytes)
    try:
        return _image_coverage(pdf[page_index]) >= SCANNED_COVERAGE
    finally:
        pdf.close()


def check_pdf(pdf_bytes, pages, first_checked):
    """The state of a file and of each signature in it.

    `pages` are the (text, source) of its pages, as far as they could be read. They
    tell a typed stamp from a scan when there is no signature. The state is "" when
    there's nothing to say.
    """
    from pyhanko.pdf_utils.reader import PdfFileReader

    try:
        reader = PdfFileReader(io.BytesIO(pdf_bytes), strict=False)
        if reader.encrypted:
            reader.decrypt("")
        embedded = list(reader.embedded_regular_signatures)
    except Exception as exc:
        logger.warning("Could not look for signatures: %s", exc)
        if b"/ByteRange" in pdf_bytes:  # it has a signature, or had one
            return "damaged", []
        embedded = []

    if not embedded:
        for index, (text, source) in enumerate(pages):
            if STAMP_WORDS in " ".join(text.split()).casefold():
                return ("scan" if _is_scan(pdf_bytes, index, source) else "stamp"), []
        return "", []

    roots = _load_roots()
    deadline = time.monotonic() + REVOCATION_SECONDS
    results = []
    for signature in embedded:
        try:
            results.append(_check_one(signature, roots, first_checked, deadline))
        except Exception as exc:
            logger.warning("Could not check a signature: %s", exc)
            results.append({"signer": "", "organization": "", "state": "damaged"})
    return min((r["state"] for r in results), key=STATES.index), results


def check_document(document, pdf_bytes, pages):
    """Check the document's file and save the result. It never raises: a signature
    that can't be checked mustn't stop an upload or the text extraction."""
    if not available():
        return None
    try:
        sha256 = hashlib.sha256(pdf_bytes).hexdigest()
        old = SignatureCheck.objects.filter(document_id=document.pk).first()
        # A certificate that expires later was still valid when this file was first seen.
        first_checked = old.first_checked_at if old and old.file_sha256 == sha256 else None
        first_checked = first_checked or timezone.now()
        version = trust_version()
        state, results = check_pdf(pdf_bytes, pages, first_checked)
        with transaction.atomic():
            current = Document.objects.select_for_update().filter(pk=document.pk).first()
            if current is None or current.extraction_version != document.extraction_version:
                return None  # the file was replaced while this ran
            check, _ = SignatureCheck.objects.update_or_create(
                document=current,
                defaults={
                    "file_sha256": sha256,
                    "extraction_version": current.extraction_version,
                    "first_checked_at": first_checked,
                    "trust_version": version,
                    "state": state,
                    "signatures": results,
                },
            )
        return check
    except Exception:
        logger.exception("Could not check the signatures of document %s.", document.pk)
        return None


def signature_json(document):
    """What the API says about a document's signature, or None."""
    check = getattr(document, "signature_check", None)
    # A result for an earlier file must never show next to a new one.
    if not check or not check.state or check.extraction_version != document.extraction_version:
        return None
    signatures = check.signatures
    worst = next((s for s in signatures if s["state"] == check.state), {})
    return {
        "state": check.state,
        "signer": worst.get("signer", ""),
        # False if any signer isn't expected, whichever state is shown.
        "listed": all(s.get("listed", True) for s in signatures),
        "signatures": signatures,
        "checkedAt": check.checked_at.isoformat(),
    }
