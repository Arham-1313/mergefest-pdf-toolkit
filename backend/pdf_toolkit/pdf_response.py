"""Conditional GET for PDFs."""

import hashlib
import re

from django.conf import settings
from django.http import FileResponse
from django.utils.cache import get_conditional_response
from django.utils.http import http_date, quote_etag
from django.utils.text import slugify

MAX_FILENAME_LENGTH = 100


def safe_pdf_filename(title):
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f\x7f]+', " ", title).strip()
    if not cleaned:
        return "document.pdf"
    if cleaned.isascii():
        stem = slugify(cleaned)
    else:
        # Keep Unicode letters and vowel signs and " " to "-".
        stem = re.sub(r"\s+", "-", cleaned).strip("-.")
    stem = stem[:MAX_FILENAME_LENGTH].rstrip("-.")
    return f"{stem or 'document'}.pdf"


def _validators(document):
    pdf = document.file
    try:
        modified = pdf.storage.get_modified_time(pdf.name)
    except NotImplementedError:
        # Storage backends aren't required to expose modification times.
        if not pdf.storage.exists(pdf.name):
            raise FileNotFoundError(pdf.name) from None
        modified = document.indexed_at or document.uploaded_at

    # During indexing the checksum can still belong to the previous file.
    # Include the storage key and full timestamp even when a checksum exists.
    identity = f"{pdf.name}\n{modified.timestamp()}\n{document.file_sha256}"
    return quote_etag(hashlib.sha256(identity.encode()).hexdigest()), int(modified.timestamp())


def pdf_response(request, document):
    etag, modified = _validators(document)
    last_modified = http_date(modified)
    response = get_conditional_response(request, etag=etag, last_modified=modified)
    if response is None:
        file = document.file.open("rb")
        filename = safe_pdf_filename(document.title)
        response = FileResponse(file, content_type="application/pdf", filename=filename)

    scope = "private" if getattr(settings, "PDF_TOOLKIT_LOGIN_REQUIRED", False) else "public"
    response["Cache-Control"] = f"{scope}, max-age=0, must-revalidate"
    response["ETag"] = etag
    response["Last-Modified"] = last_modified
    return response
