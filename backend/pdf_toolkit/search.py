import re
from dataclasses import dataclass

from django.contrib.contenttypes.models import ContentType
from django.db.models import Model, Q, TextField, Value
from django.db.models.functions import Coalesce, Replace

from . import registry
from .models import Document, IndexedFile, Page

MIN_QUERY_LENGTH = 2
SNIPPET_RADIUS = 80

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


def search_pages(query, limit=20, user=None):
    """Find pages whose text contains the query, newest first.

    Searches Documents and the PDFs of registered models (see registry.py)
    together. Each sorts by its own date: when a Document was uploaded, or the
    date its registration gives. Line breaks count as spaces, and a word split
    across two lines with a hyphen matches with or without that hyphen.

    `user` is who's searching, for registrations with visible_to.
    """
    query = " ".join(query.split())
    if len(query) < MIN_QUERY_LENGTH:
        return []

    pages = (
        Page.objects.annotate(
            kept=_joined("text", KEEP_HYPHEN),
            dropped=_joined("text", DROP_HYPHEN),
            sort_date=Coalesce("document__uploaded_at", "source__date"),
        )
        .filter(Q(kept__icontains=query) | Q(dropped__icontains=query))
        .filter(_visible_to(user))
        .select_related("document", "source__content_type")
        .order_by("-sort_date", "-document_id", "-source_id", "number")[:limit]
    )
    pages = list(pages)
    objects = _objects_for(pages)

    hits = []
    for page in pages:
        snippet = make_snippet(page.text, query)
        if page.document_id:
            hits.append(Hit(page.document, page.number, snippet))
            continue
        obj = objects.get((page.source.content_type_id, page.source.object_id))
        # Gone without a signal (a bulk delete, say): nothing to point to.
        if obj is not None:
            hits.append(Hit(None, page.number, snippet, source=page.source, obj=obj))
    return hits


def _visible_to(user):
    """Pages the user may find: every Document's, and registered models' where allowed.

    visible_to becomes a subquery, so it's applied in the database before the
    limit, not afterwards to whatever happened to come back.
    """
    allowed = Q(document__isnull=False)
    for registration in registry.registrations():
        content_type = ContentType.objects.get_for_model(registration.model)
        condition = Q(source__content_type=content_type)
        if registration.visible_to:
            visible = registration.visible_to(user, registration.model._default_manager.all())
            condition &= Q(source__object_id__in=visible.values("pk"))
        allowed |= condition
    return allowed


def _objects_for(pages):
    """The registered objects the pages belong to, keyed by (content type id, id)."""
    wanted = {}
    for page in pages:
        if page.source_id:
            source = page.source
            wanted.setdefault(source.content_type, set()).add(source.object_id)
    objects = {}
    for content_type, ids in wanted.items():
        model = content_type.model_class()
        for pk, obj in model._default_manager.in_bulk(ids).items():
            objects[(content_type.id, pk)] = obj
    return objects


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
