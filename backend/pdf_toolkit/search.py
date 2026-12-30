import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, time
from itertools import islice
from zoneinfo import ZoneInfo

from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.db.models import (
    Case,
    Count,
    F,
    FloatField,
    Func,
    IntegerField,
    Min,
    Model,
    Q,
    TextField,
    Value,
    When,
    Window,
)
from django.db.models.expressions import RawSQL
from django.db.models.functions import Coalesce, Greatest, Least, Replace, RowNumber

from . import registry
from .models import Document, IndexedFile, Page, PublishStatus, TableRow
from .text import split_ligatures
from .versions import not_superseded, shown_versions, superseded

PUBLISHED_STATUSES = (
    PublishStatus.CLEAN,
    PublishStatus.APPROVED,
    PublishStatus.REDACTED,
)

MIN_QUERY_LENGTH = 2
# Each different word adds work for the database. Past a few dozen, SQLite gives
# up ("Expression tree is too large") and PostgreSQL takes minutes.
MAX_QUERY_WORDS = 10
# Each notice shows this many of its pages before any notice shows more.
BEST_PAGES = 3
SNIPPET_RADIUS = 80
MAX_REPLACED = 100
# A snippet needs only the first matches of each word; a page full of "a" has thousands.
MAX_SNIPPET_MATCHES = 200
WORD_RE = re.compile(r"[A-Za-z]+")
# Dates in a search are days in Roorkee, whatever TIME_ZONE the host app uses.
IST = ZoneInfo("Asia/Kolkata")

# Page.text keeps the PDF's line breaks. A line can end in a hyphen that is
# either a real one ("make-" + "up") or only marks a split word ("examina-" +
# "tion"), and we can't tell which. So search looks at the text in both forms
# and the stored text is never changed.
KEEP_HYPHEN = "-"
DROP_HYPHEN = ""


class TooManyWords(ValueError):
    """The query has more different words than search can handle."""


@dataclass
class Hit:
    # A hit is on a Document, or on a registered app's object (source and obj).
    document: Document | None
    page: int
    snippet: str
    source: IndexedFile | None = None
    obj: Model | None = None
    # How many pages of the same notice match, including this one.
    matching_pages: int = 1


def search_pages(query, limit=20, date_from=None, date_to=None, user=None, include_replaced=False):
    """Find pages that have every word of the query, best matches first.

    Words can be in any order, and a word also matches inside a longer word
    ("intern" finds "internship"). A word repeated in the query, in any case,
    counts once, and more than MAX_QUERY_WORDS different words raise
    TooManyWords. Pages with the exact phrase come first. On
    PostgreSQL the rest are ranked by full-text relevance, with a match in the
    title counting for more than one in the text; on SQLite they come newest
    first. Ties go to the newest.

    So that one long notice doesn't fill the results, the best BEST_PAGES pages
    of every notice come first, in that order, and then the other pages, in that
    order too. A notice's pages with every word in their text come before its
    pages that matched only because of the title.

    Searches Documents and the PDFs of registered models (see registry.py)
    together. Each sorts by its own date: when a Document was uploaded, or the
    date its registration gives. Line breaks count as spaces, and a word split
    across two lines with a hyphen matches with or without that hyphen.

    `date_from` and `date_to` keep pages whose sort date falls on those days
    (Indian time), both included. That is the same date the results are sorted
    by, so a registered object is filtered by its own date, not the upload's.
    `user` is who's searching, for registrations with visible_to. Documents
    replaced by a newer published version are left out, unless `include_replaced`.
    """
    query = split_ligatures(unicodedata.normalize("NFC", " ".join(query.split())))
    words = _different_words(query)
    if len(query) < MIN_QUERY_LENGTH:
        return []
    if len(words) > MAX_QUERY_WORDS:
        raise TooManyWords(f"Use at most {MAX_QUERY_WORDS} different words.")

    postgres = connection.vendor == "postgresql"
    pages = (
        _match_every_word(words)
        .annotate(
            sort_date=Coalesce("document__uploaded_at", "indexed_file__date"),
            phrase_boost=_phrase_boost(query),
        )
        .filter(_visible_to(user))
    )
    if not include_replaced:
        pages = pages.filter(not_superseded("document_id"))
    # Nothing is uploaded before date.min, and it can't be converted to UTC.
    if date_from and date_from > date.min:
        start = datetime.combine(date_from, time.min, tzinfo=IST)
        pages = pages.filter(sort_date__gte=start)
    if date_to:
        end = datetime.combine(date_to, time.max, tzinfo=IST)
        pages = pages.filter(sort_date__lte=end)

    pages = _best_pages(pages, words, query if postgres else None, limit)

    objects = _objects_for(pages)
    words = _matched_words(pages, query) if postgres and pages else {}
    hits = []
    for page in pages:
        # Add the words PostgreSQL matched, so a snippet for "applications"
        # can show "application".
        snippet = make_snippet(page.text, " ".join([query, *words.get(page.pk, ())]))
        if page.document_id:
            hits.append(
                Hit(page.document, page.number, snippet, matching_pages=page.matching_pages)
            )
            continue
        indexed = page.indexed_file
        obj = objects.get((indexed.content_type_id, indexed.object_id))
        # Gone without a signal (a bulk delete, say): nothing to point to.
        if obj is not None:
            hits.append(
                Hit(
                    None,
                    page.number,
                    snippet,
                    source=indexed,
                    obj=obj,
                    matching_pages=page.matching_pages,
                )
            )
    return hits


def _best_pages(pages, words, rank_query, limit):
    """The first `limit` of the matching pages, each with `matching_pages`.

    Each notice's best BEST_PAGES pages come before any other page. The database
    does the grouping, so only the pages that are shown are loaded. `rank_query`
    is the query to rank by, on PostgreSQL only.
    """
    # One of the two is always null, so together they name the notice.
    notice = [F("document_id"), F("indexed_file_id")]
    best_first = ["title_only", "-phrase_boost", "number"]
    order = ["-phrase_boost", "-sort_date", "-document_id", "-indexed_file_id"]
    order += ["title_only", "number"]
    if rank_query is not None:
        pages = pages.annotate(text_words=_stored_vector())
    pages = pages.annotate(title_only=_title_only(words))
    if rank_query is not None:
        pages = pages.annotate(rank=_rank_postgres(rank_query))
        # A page can repeat one word of the query so often that it outranks a page
        # with all of them. Keep it below those pages of its own notice.
        text_rank = Case(When(title_only=0, then=F("rank")), output_field=FloatField())
        lowest = Window(Min(text_rank), partition_by=notice)
        # LEAST ignores nulls, so a notice with no such page keeps its rank.
        capped = Case(
            When(title_only=1, then=Least(F("rank"), lowest)),
            default=F("rank"),
            output_field=FloatField(),
        )
        pages = pages.annotate(capped_rank=capped)
        best_first.insert(2, "-rank")
        order.insert(1, "-capped_rank")

    position = Window(
        RowNumber(),
        partition_by=notice,
        order_by=[F(name[1:]).desc() if name[0] == "-" else F(name).asc() for name in best_first],
    )
    # BEST_PAGES for the best pages and one more for the rest. Django 4.1 can't
    # filter or compare on a window function, but it can calculate with one.
    turn = Least(Greatest(position, Value(BEST_PAGES)), Value(BEST_PAGES + 1))
    found = pages.annotate(
        turn=turn, matching_pages=Window(Count("pk"), partition_by=notice)
    ).order_by("turn", *order)
    counts = dict(found.values_list("pk", "matching_pages")[:limit])

    # Loaded apart, so the database doesn't sort and copy the text of every match.
    loaded = Page.objects.select_related(
        "document__signature_check", "indexed_file__content_type"
    ).in_bulk(counts)
    best = []
    for pk, matching_pages in counts.items():
        page = loaded.get(pk)
        # Deleted or re-indexed since the first query.
        if page is not None:
            page.matching_pages = matching_pages
            best.append(page)
    return best


def _title_only(words):
    """1 for a matching page that needs its title to have every word, else 0."""
    in_text = Q()
    for term in words:
        found = Q(kept__icontains=term) | Q(dropped__icontains=term)
        if connection.vendor == "postgresql" and WORD_RE.fullmatch(term):
            found |= _stemmed_in_text(term)
        in_text &= found
    return Case(When(in_text, then=Value(0)), default=Value(1), output_field=IntegerField())


def _stemmed_in_text(term):
    """Whether the page's own text has a form of the English word."""
    from django.contrib.postgres.search import SearchQuery

    return Q(text_words=SearchQuery(term, config="english"))


def _match_every_word(words):
    if connection.vendor == "postgresql":
        return _match_every_word_postgres(words)
    return _match_every_word_other(words)


def replaced_matches(query, date_from=None, date_to=None):
    """How many replaced documents match the query when the version shown in
    their place doesn't, so that leaving them out of the results isn't silent.
    Counts at most MAX_REPLACED. Matches as search_pages does."""
    query = split_ligatures(unicodedata.normalize("NFC", " ".join(query.split())))
    words = _different_words(query)
    if len(query) < MIN_QUERY_LENGTH:
        return 0
    if len(words) > MAX_QUERY_WORDS:
        raise TooManyWords(f"Use at most {MAX_QUERY_WORDS} different words.")
    # Only published documents on both sides, as in search_pages: one that's
    # waiting for a privacy review is neither counted nor counts as shown.
    published = _match_every_word(words).filter(document__publish_status__in=PUBLISHED_STATUSES)
    pages = _uploaded_between(
        published.filter(document_id__in=superseded()), "document", date_from, date_to
    )
    ids = pages.order_by().values_list("document_id", flat=True).distinct()[:MAX_REPLACED]
    shown = shown_versions(ids)
    matching = _uploaded_between(
        published.filter(document__in=set(shown.values())), "document", date_from, date_to
    )
    matching = set(matching.values_list("document_id", flat=True))
    return sum(newest not in matching for newest in shown.values())


def _different_words(query):
    """The words of the query, each once, in the order they were typed."""
    first_spelling = {}
    for word in query.split():
        first_spelling.setdefault(word.lower(), word)
    return list(first_spelling.values())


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


COMMON_TABLE_WORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "from",
        "that",
        "this",
        "are",
        "was",
        "were",
        "has",
        "have",
        "had",
        "not",
        "but",
        "all",
        "can",
        "per",
    }
)
# Token boundaries that work identically in SQLite REGEXP and PostgreSQL ~*.
_TOKEN_SEP = r"""(^|[\s.,;:!?()[\]{}"'/\-|])"""
_TOKEN_END = r"""($|[\s.,;:!?()[\]{}"'/\-|])"""


def _table_word_filter(term):
    """Build a Q filter for one query word inside TableRow.text.

    Pure numbers match at digit boundaries so "12" does not match "2012".
    Short tokens (<= 2 chars) and common filler words match as standalone tokens
    so "in", "to", "for", or "E1" do not match inside unrelated words.
    Longer words match case-insensitively anywhere in the row.
    """
    escaped = re.escape(term)
    if term.isdigit():
        return Q(text__iregex=rf"(^|[^0-9०-९]){escaped}([^0-9०-९]|$)")
    if len(term) <= 2 or term.lower() in COMMON_TABLE_WORDS:
        return Q(text__iregex=rf"{_TOKEN_SEP}{escaped}{_TOKEN_END}")
    return Q(text__icontains=term)


def search_table_rows(query, limit=20, date_from=None, date_to=None, include_replaced=False):
    """Find table rows matching the query, newest documents first, with the same
    dates as search_pages.

    Rows with the whole query inside one cell come first; when any exist, only
    those are returned. Otherwise, rows containing every query word across any
    cells in any order are returned. Tables we aren't sure about are never
    searched, nor are replaced documents unless `include_replaced`.
    """
    query = split_ligatures(unicodedata.normalize("NFC", " ".join(query.split())))
    if len(query) < MIN_QUERY_LENGTH:
        return []
    words = _different_words(query)
    if len(words) > MAX_QUERY_WORDS:
        raise TooManyWords(f"Use at most {MAX_QUERY_WORDS} different words.")

    rows = _uploaded_between(TableRow.objects.all(), "table__document", date_from, date_to)
    if not include_replaced:
        rows = rows.filter(not_superseded("table__document_id"))
    base = (
        rows.exclude(table__document__publish_status=PublishStatus.PENDING)
        .exclude(table__document__publish_status=PublishStatus.NEEDS_REVIEW)
        .filter(table__certain=True)
        .select_related("table__document__signature_check")
    )
    order = (
        "-table__document__uploaded_at",
        "-table__document_id",
        "table__number",
        "number",
    )

    # TableRow.text has a line break between cells and the query has none, so
    # text__icontains=query matches only when the whole query is in one cell.
    single_cell = list(base.filter(text__icontains=query).order_by(*order)[:limit])
    if single_cell or len(words) < 2:
        return single_cell

    multi_cell = base
    for term in words:
        multi_cell = multi_cell.filter(_table_word_filter(term))
    return list(multi_cell.order_by(*order)[:limit])


def _match_every_word_postgres(words):
    """Pages with every word, or with every word inside longer words.

    Like SQLite, a word matches anywhere in the text or title, so "intern"
    finds "internship". Trigram indexes make that fast. English words also
    match by full-text search, which finds other forms of them.
    """
    pages = Page.objects.annotate(
        kept=_joined("text", KEEP_HYPHEN),
        dropped=_joined("text", DROP_HYPHEN),
    )
    for term in words:
        if len(term) < 3:
            # Too short for a trigram index; only filters what else matched.
            pages = pages.filter(Q(text__icontains=term) | Q(document__title__icontains=term))
            continue
        matches = _substring_ids(term)
        if WORD_RE.fullmatch(term) and not _is_stop_word(term):
            # English stemming lets "applications" match "application".
            matches += _stemmed_ids(term)
        pages = pages.filter(pk__in=matches[0].union(*matches[1:]))
    return pages


def _substring_ids(term):
    """Pages with the term in their text, their title or across a line break.

    Codes, Hindi, stop words and parts of words match this way. Each query is
    kept separate so that both trigram indexes stay usable in the UNION.
    """
    in_text = Page.objects.filter(text__icontains=term).order_by().values("pk")
    documents = Document.objects.filter(title__icontains=term).values("pk")
    in_title = Page.objects.filter(document__in=documents).order_by().values("pk")
    # Normalized text catches words and codes split at the end of a PDF line.
    return [in_text, in_title, _wrapped_word_ids(term)]


def _stemmed_ids(term):
    """Pages with a form of the English word, from the full-text indexes."""
    from django.contrib.postgres.search import SearchQuery, SearchVector

    match = SearchQuery(term, config="english")
    # This generated column is maintained by PostgreSQL on every page update.
    in_text = Page.objects.alias(search=_stored_vector()).filter(search=match)
    titles = Document.objects.alias(search=SearchVector("title", config="english"))
    documents = titles.filter(search=match).values("pk")
    in_title = Page.objects.filter(document__in=documents)
    return [in_text.order_by().values("pk"), in_title.order_by().values("pk")]


def _stored_vector():
    from django.contrib.postgres.search import SearchVectorField

    return RawSQL("search_vector", [], output_field=SearchVectorField())


def _rank_postgres(query):
    """Relevance of the whole query, with title words (weight A) above page words (B)."""
    from django.contrib.postgres.search import (
        SearchQuery,
        SearchRank,
        SearchVector,
        SearchVectorField,
    )

    vector = Func(
        SearchVector("document__title", weight="A", config="english"),
        Func(_stored_vector(), template="setweight(%(expressions)s, 'B')"),
        arg_joiner=" || ",
        template="(%(expressions)s)",
        output_field=SearchVectorField(),
    )
    return SearchRank(vector, SearchQuery(query, config="english"))


def _match_every_word_other(words):
    """Pages with every word as a substring, on SQLite and anything else."""
    pages = Page.objects.annotate(
        kept=_joined("text", KEEP_HYPHEN),
        dropped=_joined("text", DROP_HYPHEN),
    )
    for term in words:
        pages = pages.filter(
            Q(kept__icontains=term)
            | Q(dropped__icontains=term)
            | Q(document__title__icontains=term)
        )
    return pages


def _phrase_boost(query):
    """Rank an exact title phrase above an exact page phrase."""
    phrase = r"\s+".join(re.escape(term) for term in query.split())
    return Case(
        When(document__title__iregex=phrase, then=Value(3)),
        When(Q(kept__iregex=phrase) | Q(dropped__iregex=phrase), then=Value(2)),
        default=Value(1),
        output_field=IntegerField(),
    )


def _is_stop_word(term):
    """True if PostgreSQL's English config throws this word away entirely."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT numnode(plainto_tsquery('english', %s))", [term])
        return cursor.fetchone()[0] == 0


def _wrapped_word_ids(term):
    """Pages with the term once their line breaks are joined, with or without a split hyphen."""
    pages = Page.objects.annotate(
        kept=_joined("text", KEEP_HYPHEN),
        dropped=_joined("text", DROP_HYPHEN),
    )
    return (
        pages.filter(Q(kept__icontains=term) | Q(dropped__icontains=term)).order_by().values("pk")
    )


def _matched_words(pages, query):
    """Return the page words PostgreSQL matched, including stemmed variants."""
    from django.contrib.postgres.search import SearchHeadline, SearchQuery

    headlines = Page.objects.filter(pk__in=[page.pk for page in pages]).annotate(
        headline=SearchHeadline(
            "text",
            SearchQuery(query, config="english"),
            config="english",
            start_sel="\x02",
            stop_sel="\x03",
            highlight_all=True,
        )
    )
    return {
        pk: set(re.findall("\x02(.*?)\x03", headline, re.DOTALL))
        for pk, headline in headlines.values_list("pk", "headline")
    }


def _joined(field, hyphen):
    """SQL: the text on one line, with "-\\n" replaced by `hyphen` first."""
    unwrapped = Replace(field, Value("-\n"), Value(hyphen), output_field=TextField())
    return Replace(unwrapped, Value("\n"), Value(" "), output_field=TextField())


def _join_lines(text, hyphen):
    """Python equivalent of _joined, also squashing repeated whitespace."""
    return " ".join(text.replace("-\n", hyphen).split())


def make_snippet(text, query, radius=SNIPPET_RADIUS):
    """Show a compact region around the densest cluster of matching words."""
    best = None
    for hyphen in (KEEP_HYPHEN, DROP_HYPHEN):
        joined = _join_lines(text, hyphen)
        matches = []
        for term in _different_words(query):
            found = re.finditer(re.escape(term), joined, re.IGNORECASE)
            for match in islice(found, MAX_SNIPPET_MATCHES):
                matches.append((match.start(), match.end(), term.lower()))
        matches.sort()
        best = _densest_window(matches, radius * 2, joined, best)

    if best is None:
        return " ".join(text[: radius * 2].split())

    _count, negative_start, match_end, joined = best
    match_start = -negative_start
    start = max(match_start - radius, 0)
    end = min(match_end + radius, len(joined))
    snippet = joined[start:end].strip()
    if start > 0:
        snippet = "…" + snippet
    if end < len(joined):
        snippet += "…"
    return snippet


def _densest_window(matches, width, joined, best):
    """The window of `width` characters with the most different words.

    `matches` are (start, end, word) sorted by start. Slides a window over them
    once, keeping count of the words inside it. A window beats the best so far
    only with more different words, so on a tie the earliest one stays.
    """
    inside = {}
    right = 0
    for left, (start, _end, word) in enumerate(matches):
        while right < len(matches) and matches[right][0] < start + width:
            inside[matches[right][2]] = inside.get(matches[right][2], 0) + 1
            right += 1
        candidate = (len(inside), -start)
        if best is None or candidate > best[:2]:
            match_end = max(end for _start, end, _word in matches[left:right])
            best = (*candidate, match_end, joined)
        inside[word] -= 1
        if not inside[word]:
            del inside[word]
    return best
