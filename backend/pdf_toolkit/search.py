import re
from dataclasses import dataclass
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from django.db.models import Q, TextField, Value
from django.db.models.functions import Replace

from .models import Document, Page

MIN_QUERY_LENGTH = 2
SNIPPET_RADIUS = 80
# Dates in a search are days in Roorkee, whatever TIME_ZONE the host app uses.
IST = ZoneInfo("Asia/Kolkata")

# Page.text keeps the PDF's line breaks. A line can end in a hyphen that is
# either a real one ("make-" + "up") or only marks a split word ("examina-" +
# "tion"), and we can't tell which. So search looks at the text in both forms
# and the stored text is never changed.
KEEP_HYPHEN = "-"
DROP_HYPHEN = ""


@dataclass
class Hit:
    document: Document
    page: int
    snippet: str


def search_pages(query, limit=20, date_from=None, date_to=None):
    """Find pages whose text contains the query, newest documents first.

    Line breaks count as spaces, and a word split across two lines with a
    hyphen matches with or without that hyphen. `date_from` and `date_to` keep
    documents uploaded on those days (Indian time), both included.
    """
    query = " ".join(query.split())
    if len(query) < MIN_QUERY_LENGTH:
        return []

    matches = Page.objects.all()
    # Nothing is uploaded before date.min, and it can't be converted to UTC.
    if date_from and date_from > date.min:
        start = datetime.combine(date_from, time.min, tzinfo=IST)
        matches = matches.filter(document__uploaded_at__gte=start)
    if date_to:
        end = datetime.combine(date_to, time.max, tzinfo=IST)
        matches = matches.filter(document__uploaded_at__lte=end)

    pages = (
        matches.annotate(
            kept=_joined("text", KEEP_HYPHEN),
            dropped=_joined("text", DROP_HYPHEN),
        )
        .filter(Q(kept__icontains=query) | Q(dropped__icontains=query))
        .select_related("document")
        .order_by("-document__uploaded_at", "-document_id", "number")[:limit]
    )
    return [Hit(page.document, page.number, make_snippet(page.text, query)) for page in pages]


def _joined(field, hyphen):
    """SQL: the text on one line, with "-\\n" replaced by `hyphen` first."""
    unwrapped = Replace(field, Value("-\n"), Value(hyphen), output_field=TextField())
    return Replace(unwrapped, Value("\n"), Value(" "), output_field=TextField())


def _join_lines(text, hyphen):
    """The same as _joined, in Python, plus squashing runs of whitespace."""
    return " ".join(text.replace("-\n", hyphen).split())


def make_snippet(text, query, radius=SNIPPET_RADIUS):
    # Cut the snippet from whichever form of the text the query was found in.
    for hyphen in (KEEP_HYPHEN, DROP_HYPHEN):
        joined = _join_lines(text, hyphen)
        match = re.search(re.escape(query), joined, re.IGNORECASE)
        if match is not None:
            break
    else:
        return " ".join(text[: radius * 2].split())

    start = max(match.start() - radius, 0)
    end = min(match.end() + radius, len(joined))
    snippet = joined[start:end].strip()
    if start > 0:
        snippet = "…" + snippet
    if end < len(joined):
        snippet += "…"
    return snippet
