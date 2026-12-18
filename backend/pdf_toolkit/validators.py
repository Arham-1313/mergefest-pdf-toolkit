import math

from django.conf import settings
from django.core.exceptions import ValidationError

# How far into the file to look for the PDF header. Some scanners put a few
# stray bytes before it, so it isn't always at the very start.
HEADER_SEARCH_BYTES = 1024


def validate_pdf_upload(file):
    """Raise ValidationError if the file is too big or isn't really a PDF."""
    limit_mb = getattr(settings, "PDF_TOOLKIT_MAX_UPLOAD_MB", 25)
    if file.size > limit_mb * 1024 * 1024:
        # Round up, so a file just over the limit never shows the same number as the limit.
        size_mb = math.ceil(file.size / (1024 * 1024) * 10) / 10
        raise ValidationError(f"This file is {size_mb:.1f} MB, but the limit is {limit_mb} MB.")

    file.seek(0)
    start = file.read(HEADER_SEARCH_BYTES)
    file.seek(0)
    if b"%PDF-" not in start:
        raise ValidationError("This file isn't a PDF, even though its name may end in .pdf.")
