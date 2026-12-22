import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from django.contrib.contenttypes.models import ContentType
from django.db.models import Model, Q, TextField, Value
from django.db.models.functions import Coalesce, Replace

from . import registry
from .models import Document, IndexedFile, Page, PublishStatus, TableRow
from .versions import latest_versions

PUBLISHED_STATUSES = (
    PublishStatus.CLEAN,
    PublishStatus.APPROVED,
    PublishStatus.REDACTED,
)

MIN_QUERY_LENGTH = 2
SNIPPET_RADIUS = 80
MAX_REPLACED = 100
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
    # A hit is on a Document, or on a registered app's object (source and obj).
    document: Document | None
    page: int
    snippet: str
    source: IndexedFile | None = None
    obj: Model | None = None


def search_pages(query, limit=20, date_from=None, date_to=None, user=None, include_replaced=False):
    """Find pages whose text contains the query, newest first.

    Searches Documents and the PDFs of registered models (see registry.py)
    together. Each sorts by its own date: when a Document was uploaded, or the
    date its registration gives. Line breaks count as spaces, and a word split
    across two lines with a hyphen matches with or without that hyphen.

    `date_from` and `date_to` keep pages whose sort date falls on those days
    (Indian time), both included. That is the same date the results are sorted
    by, so a registered object is filtered by its own date, not the upload's.
    `user` is who's searching, for registrations with visible_to. Documents
    replaced by a newer version are left out, unless `include_replaced`.
    """
    query = unicodedata.normalize("NFC", " ".join(query.split()))
    if len(query) < MIN_QUERY_LENGTH:
        return []

    pages = (
        _matching(Page.objects.all(), query)
        .annotate(sort_date=Coalesce("document__uploaded_at", "indexed_file__date"))
        .filter(_visible_to(user))
    )
    if not include_replaced:
        pages = pages.filter(document__replaced_by=None)
    # Nothing is uploaded before date.min, and it can't be converted to UTC.
    if date_from and date_from > date.min:
        start = datetime.combine(date_from, time.min, tzinfo=IST)
        pages = pages.filter(sort_date__gte=start)
    if date_to:
        end = datetime.combine(date_to, time.max, tzinfo=IST)
        pages = pages.filter(sort_date__lte=end)

    pages = list(
        pages.select_related("document", "indexed_file__content_type").order_by(
            "-sort_date", "-document_id", "-indexed_file_id", "number"
        )[:limit]
    )

    objects = _objects_for(pages)
    hits = []
    for page in pages:
        snippet = make_snippet(page.text, query)
        if page.document_id:
            hits.append(Hit(page.document, page.number, snippet))
            continue
        indexed = page.indexed_file
        obj = objects.get((indexed.content_type_id, indexed.object_id))
        # Gone without a signal (a bulk delete, say): nothing to point to.
        if obj is not None:
            hits.append(Hit(None, page.number, snippet, source=indexed, obj=obj))
    return hits


def _matching(pages, query):
    return pages.annotate(
        kept=_joined("text", KEEP_HYPHEN), dropped=_joined("text", DROP_HYPHEN)
    ).filter(Q(kept__icontains=query) | Q(dropped__icontains=query))


def replaced_matches(query, date_from=None, date_to=None):
    """How many replaced documents contain the query when their latest version
    doesn't, so that leaving them out of the results isn't silent. Counts at
    most MAX_REPLACED."""
    query = unicodedata.normalize("NFC", " ".join(query.split()))
    if len(query) < MIN_QUERY_LENGTH:
        return 0
    # Only published documents on both sides, as in search_pages: one that's
    # waiting for a privacy review is neither counted nor counts as shown.
    published = Page.objects.filter(document__publish_status__in=PUBLISHED_STATUSES)
    pages = _matching(published.filter(document__replaced_by__isnull=False), query)
    pages = _uploaded_between(pages, "document", date_from, date_to)
    ids = pages.order_by().values_list("document_id", flat=True).distinct()[:MAX_REPLACED]
    latest = latest_versions(ids)
    shown = _matching(published.filter(document__in=set(latest.values())), query)
    shown = _uploaded_between(shown, "document", date_from, date_to)
    shown = set(shown.values_list("document_id", flat=True))
    return sum(newest not in shown for newest in latest.values())


def _visible_to(user):
    # Pages the user may find: published Documents, and registered models where allowed.
    allowed = Q(document__isnull=False, document__publish_status__in=PUBLISHED_STATUSES)
    for registration in registry.registrations():
        content_type = ContentType.objects.get_for_model(registration.model)
        condition = Q(
            indexed_file__content_type=content_type,
            indexed_file__publish_status__in=PUBLISHED_STATUSES,
        )
        if registration.visible_to:
            visible = registration.visible_to(user, registration.model._default_manager.all())
            condition &= Q(indexed_file__object_id__in=visible.values("pk"))
        allowed |= condition
    return allowed


def _objects_for(pages):
    """The registered objects the pages belong to, keyed by (content type id, id)."""
    wanted = {}
    for page in pages:
        if page.indexed_file_id:
            indexed = page.indexed_file
            wanted.setdefault(indexed.content_type, set()).add(indexed.object_id)
    objects = {}
    for content_type, ids in wanted.items():
        model = content_type.model_class()
        for pk, obj in model._default_manager.in_bulk(ids).items():
            objects[(content_type.id, pk)] = obj
    return objects


def _uploaded_between(matches, document, date_from, date_to):
    """Keep matches whose `document` was uploaded on those days (Indian
    time), both included."""
    # Nothing is uploaded before date.min, and it can't be converted to UTC.
    if date_from and date_from > date.min:
        start = datetime.combine(date_from, time.min, tzinfo=IST)
        matches = matches.filter(**{f"{document}__uploaded_at__gte": start})
    if date_to:
        end = datetime.combine(date_to, time.max, tzinfo=IST)
        matches = matches.filter(**{f"{document}__uploaded_at__lte": end})
    return matches


def search_table_rows(query, limit=20, date_from=None, date_to=None, include_replaced=False):
    """Find table rows with a cell that contains the query, newest documents
    first, with the same dates as search_pages. Tables we aren't sure about
    are never searched, nor are replaced documents unless `include_replaced`."""
    query = " ".join(query.split())
    if len(query) < MIN_QUERY_LENGTH:
        return []

    # TableRow.text has a line break between cells and the query can't have
    # one, so a match is always inside one cell.
    rows = _uploaded_between(TableRow.objects.all(), "table__document", date_from, date_to)
    if not include_replaced:
        rows = rows.filter(table__document__replaced_by=None)
    return list(
        rows.exclude(table__document__publish_status=PublishStatus.PENDING)
        .exclude(table__document__publish_status=PublishStatus.NEEDS_REVIEW)
        .filter(
            table__certain=True,
            text__icontains=query,
        )
        .select_related("table__document")
        .order_by(
            "-table__document__uploaded_at", "-table__document_id", "table__number", "number"
        )[:limit]
    )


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
