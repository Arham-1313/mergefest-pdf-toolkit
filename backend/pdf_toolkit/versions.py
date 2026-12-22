"""Find duplicate and revised notices, and keep track of which is the latest.

After a document's text is stored, `update_versions` looks for other versions
of the same notice. `Document.replaced_by` then points from the older one to
the newer one, and search leaves the older one out.

Hiding a valid notice is worse than showing a duplicate, so similar text is
never enough to link two documents (see `judge`). When the signs disagree,
nothing is hidden, and the pair goes to "Possible duplicates" in the admin.

What an admin decides is stored apart from what is worked out here: a link
with the source ADMIN is never changed, and two documents an admin has said
are different are never linked.
"""

import difflib
import hashlib
import logging
import random
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

from django.db import connection, transaction
from django.db.models import Q
from django.db.models.expressions import RawSQL

from .models import Document, DocumentBand, DocumentPair, Page, PublishStatus

logger = logging.getLogger(__name__)

IST = ZoneInfo("Asia/Kolkata")

# Similarity is the share of 3-word runs two notices have in common.
# 0.7 is the highest value that loses no recall on the families of notices it
# was chosen on; at 0.5, valid notices are hidden. scripts/score_versions.py
# shows what other values do, and tests/test_version_accuracy.py guards this one.
SIMILAR = 0.7
RUN = 3
# With fewer words than this the text says too little: a scan with only a
# "Page 1 of 1" stamp has the same text as every other such scan.
MIN_WORDS = 20
# A revision comes days or weeks after the notice it replaces, next year's
# copy about a year after.
MAX_GAP = timedelta(days=120)
# Documents added together, by add_pdfs say, can be in any order.
SAME_TIME = timedelta(hours=1)

# 64 numbers in 16 bands of 4: two notices sharing 80% of their runs share a
# band 99.9% of the time, and two sharing 30% about 12% of the time.
HASHES = 64
BAND_SIZE = 4
SHORTLIST = 50
# How many of the shortlist have their real text compared.
COMPARE = 10
# Comparing word by word is slow on very long documents.
MAX_DIFF_WORDS = 5000

_PRIME = (1 << 61) - 1
_random = random.Random(49)
# Changing these, or how words are split, needs a reindex.
_PERMUTATIONS = [(_random.randrange(1, _PRIME), _random.randrange(_PRIME)) for _ in range(HASHES)]


# --- Reading a notice's text ---


@lru_cache(maxsize=4096)
def _word_char(char):
    """The character if it's part of a word, "" if it's invisible, else a space.

    `\\w` isn't used because it leaves out the vowel signs of Devanagari, and
    so splits Hindi words in the middle.
    """
    category = unicodedata.category(char)
    if category[0] in "LMN":
        return char
    return "" if category == "Cf" else " "


def words(text):
    text = unicodedata.normalize("NFKC", text.replace("-\n", "")).casefold()
    return "".join(map(_word_char, text)).split()


REVISED = re.compile(
    r"\b(?:revised|revision|corrigendum|amended|amendment|modified|supersed\w*|supersession)\b"
    r"|संशोधित|संशोधन|शुद्धिपत्र|शुद्धि पत्र",
    re.IGNORECASE,
)
# "No. CW/FEE/2026/77": letters first, then parts after a slash.
REFERENCE = re.compile(r"(?<![\w/.])[A-Za-z][A-Za-z.&()-]*(?:/[A-Za-z0-9.&()-]+)+")
SESSION = re.compile(r"(?<!\d)(20\d\d)\s?[-–/]\s?(?:20)?(\d\d)(?!\d|[-/.]\d)")
YEAR = re.compile(r"(?<![\d/])20\d\d(?!\d)")

_MONTHS = {
    name: number
    for number, names in enumerate(
        [
            "jan january जनवरी",
            "feb february फरवरी फ़रवरी",
            "mar march मार्च",
            "apr april अप्रैल",
            "may मई",
            "jun june जून",
            "jul july जुलाई",
            "aug august अगस्त",
            "sep sept september सितंबर सितम्बर",
            "oct october अक्टूबर अक्तूबर",
            "nov november नवंबर नवम्बर",
            "dec december दिसंबर दिसम्बर",
        ],
        start=1,
    )
    for name in names.split()
}
DATED = re.compile(
    r"(?:\bdated?|दिनांक|दिनाँक)\s*[:.\-–]*\s*"
    r"(?:(?P<d>\d{1,2})\s*(?:st|nd|rd|th)?[\s,./-]+(?P<m>\d{1,2}|[^\s\d,./-]+)[\s,./-]+(?P<y>\d{4})"
    r"|(?P<m2>[a-z]+)\s+(?P<d2>\d{1,2})(?:st|nd|rd|th)?,?\s+(?P<y2>\d{4}))",
    re.IGNORECASE,
)
# Where a notice's own number, date and "Revised" are.
HEADER = 600

# Words in a title that don't say which notice it is.
_TITLE_NOISE = set(
    "revised revision corrigendum amended amendment modified updated update new latest final "
    "corrected correction copy scan scanned notice regarding reg the a an of for in on and to "
    "pdf version v2 v3 second third संशोधित संशोधन शुद्धिपत्र सूचना".split()
)


@dataclass
class Notice:
    """What `judge` needs to know about a document."""

    title: str
    text: str
    uploaded_at: datetime
    file_sha256: str = ""
    # Not every page has text, so the text can't show that two are the same.
    incomplete: bool = False
    ocr: bool = False
    pk: int | None = None

    words: list = field(init=False, repr=False)
    text_sha256: str = field(init=False, repr=False)
    runs: set = field(init=False, repr=False)
    dated: date | None = field(init=False)
    reference: str = field(init=False)
    cited: set = field(init=False, repr=False)
    years: set = field(init=False)
    revised: bool = field(init=False)
    title_words: frozenset = field(init=False, repr=False)

    def __post_init__(self):
        self.words = words(self.text)
        self.runs = {tuple(self.words[i : i + RUN]) for i in range(len(self.words) - RUN + 1)}
        enough = len(self.words) >= MIN_WORDS and not self.incomplete
        self.text_sha256 = (
            hashlib.sha256("".join(self.words).encode()).hexdigest() if enough else ""
        )
        header = self.text[:HEADER]
        self.dated = _printed_date(header)
        found = [match.group().rstrip(".-(") for match in REFERENCE.finditer(self.text)]
        # Only a reference with a number can tell notices apart.
        found = [ref for ref in found if any(c.isdigit() for c in ref)]
        self.reference = found[0] if found and found[0] in header else ""
        self.cited = {_plain_reference(ref) for ref in found if ref != self.reference}
        self.years = _main_years(self.text, self.reference)
        self.revised = bool(REVISED.search(self.title) or REVISED.search(header))
        self.title_words = frozenset(words(self.title)) - _TITLE_NOISE

    @property
    def comparable(self):
        return bool(self.text_sha256)


def _printed_date(header):
    match = DATED.search(header)
    if not match:
        return None
    day, month, year = (match[a] or match[b] for a, b in (("d", "d2"), ("m", "m2"), ("y", "y2")))
    try:
        number = int(month) if month.isdigit() else _MONTHS[month.casefold()]
        return date(int(year), number, int(day))
    except (KeyError, ValueError):
        return None


def _plain_reference(reference):
    """The reference without what OCR often gets wrong: O for 0, l or I for 1."""
    return reference.upper().translate(str.maketrans("OILSB", "01158", " .-()"))


def _has_serial(reference):
    """Whether the reference numbers one notice. "DOSW/MESS/2026-27" is on
    every mess notice of the year; "DOSW/MESS/2026/14" is on one."""
    parts = re.split(r"[/-]", reference)
    return any(part.isdigit() and not re.fullmatch(r"20\d\d", part) for part in _no_session(parts))


def _no_session(parts):
    """Leave out the "27" of "2026-27"."""
    return [
        part
        for i, part in enumerate(parts)
        if not (
            i and re.fullmatch(r"20\d\d", parts[i - 1]) and part == f"{int(parts[i - 1]) + 1}"[2:]
        )
    ]


def _main_years(text, reference):
    """The year or years a notice is about: its session if it names one, else
    the year it mentions most, leaving out its date and reference if it can."""
    body = DATED.sub(" ", text.replace(reference, " ") if reference else text)
    for source in (body, text):
        sessions = Counter(
            int(m[1]) for m in SESSION.finditer(source) if (int(m[1]) + 1) % 100 == int(m[2])
        )
        years = sessions or Counter(int(m.group()) for m in YEAR.finditer(source))
        if years:
            most = max(years.values())
            return {year for year, count in years.items() if count == most}
    return set()


# --- Comparing two notices ---


def similarity(a, b):
    if not a.runs or not b.runs:
        return 0.0
    return len(a.runs & b.runs) / len(a.runs | b.runs)


def changed(a, b):
    """Whether the words differ by more than OCR's misreadings.

    A changed number counts, and so do words added or removed. "l4" for "14"
    or "rness" for "mess" doesn't.
    """
    if max(len(a.words), len(b.words)) > MAX_DIFF_WORDS:
        return True
    ocr = a.ocr or b.ocr
    matcher = difflib.SequenceMatcher(None, a.words, b.words, autojunk=False)
    for tag, a0, a1, b0, b1 in matcher.get_opcodes():
        if tag == "equal":
            continue
        old, new = "".join(a.words[a0:a1]), "".join(b.words[b0:b1])
        if old == new:
            continue  # only split differently
        if not ocr:
            return True
        if old.isdigit() and new.isdigit():
            return True
        # OCR drops or invents a stray mark now and then, but not whole words.
        if len(old) <= 2 and len(new) <= 2:
            continue
        if difflib.SequenceMatcher(None, old, new, autojunk=False).ratio() < 0.6:
            return True
    return False


@dataclass
class Verdict:
    # A Document.LinkKind, or "" if the two shouldn't be linked.
    kind: str = ""
    # For a person to check; `likely` is the kind to use if they link them.
    possible: bool = False
    likely: str = ""
    newer: Notice | None = None
    similarity: float = 0.0
    reason: str = ""


DUPLICATE = Document.LinkKind.DUPLICATE
REVISION = Document.LinkKind.REVISION


def judge(a, b, threshold=SIMILAR):
    """Whether two notices are the same one, a revision, or different.

    Needs nothing from the database, so it can be measured on its own.
    """
    by_upload = b if (b.uploaded_at, b.pk or 0) >= (a.uploaded_at, a.pk or 0) else a
    if a.file_sha256 and a.file_sha256 == b.file_sha256:
        return Verdict(DUPLICATE, newer=by_upload, similarity=1.0, reason="the same file")
    if not a.comparable or not b.comparable:
        return Verdict()
    if a.text_sha256 == b.text_sha256:
        return Verdict(DUPLICATE, newer=by_upload, similarity=1.0, reason="the same text")

    alike = similarity(a, b)
    if alike < threshold:
        return Verdict(similarity=alike)
    # The same notice for another year.
    if a.years and b.years and not a.years & b.years:
        return Verdict(similarity=alike, reason="for different years")
    if _gap(a, b) > MAX_GAP:
        return Verdict(similarity=alike, reason="too far apart")

    newer, sure = _newer(a, b, by_upload)
    older = a if newer is b else b
    same_reference = _plain_reference(a.reference) == _plain_reference(b.reference) != ""
    strong_reference = same_reference and _has_serial(a.reference)
    cites = _plain_reference(older.reference) in newer.cited if older.reference else False
    same_title = a.title_words == b.title_words and bool(a.title_words)
    differs = changed(a, b)
    likely = REVISION if differs else DUPLICATE

    def verdict(kind, reason):
        return Verdict(kind, not kind, likely, newer=newer, similarity=alike, reason=reason)

    if not differs and strong_reference:
        return verdict(DUPLICATE, "the same text, give or take OCR, and reference number")
    if older.revised and not newer.revised:
        if same_reference or same_title or cites:
            return verdict("", 'the older one is the one marked "Revised"')
        return Verdict(similarity=alike)
    if differs and strong_reference and (newer.revised or same_title):
        if not sure:
            return verdict("", "can't tell which is newer")
        if (a.ocr or b.ocr) and a.dated == b.dated:
            # A table OCR couldn't read looks the same in a scan of the old
            # version and of the new one.
            return verdict("", "can't tell a scan's misreadings from changes")
        return verdict(REVISION, "the same reference number")
    if differs and newer.revised and cites and _has_serial(older.reference):
        return verdict(REVISION, "it names the older one's reference number")
    if differs and newer.revised and not older.revised and same_title:
        return verdict(REVISION, 'marked "Revised", with the same title')
    if same_reference or same_title or cites or not differs:
        return verdict("", "similar text, but not enough to be sure")
    return Verdict(similarity=alike)


def _gap(a, b):
    if a.dated and b.dated:
        return abs(a.dated - b.dated)
    return abs(a.uploaded_at - b.uploaded_at)


def _newer(a, b, by_upload):
    """The newer notice, and whether that's certain enough to hide the other.

    The printed dates count only if both have one: an old notice without a
    date that's uploaded today mustn't replace the current one.
    """
    if a.dated and b.dated and a.dated != b.dated:
        return (a if a.dated > b.dated else b), True
    if a.revised != b.revised:
        marked = a if a.revised else b
        together = abs(a.uploaded_at - b.uploaded_at) <= SAME_TIME
        return (marked if together else by_upload), True
    return by_upload, abs(a.uploaded_at - b.uploaded_at) > SAME_TIME


# --- Finding candidates among many documents ---


def signature(notice):
    """The MinHash signature: 64 numbers of 4 bytes. The share of them two
    notices have in common estimates their similarity."""
    if not notice.comparable:
        return b""
    hashes = [
        int.from_bytes(hashlib.blake2b(" ".join(run).encode(), digest_size=7).digest(), "big")
        for run in notice.runs
    ]
    return b"".join(
        (min((a * h + b) % _PRIME for h in hashes) & 0xFFFFFFFF).to_bytes(4, "big")
        for a, b in _PERMUTATIONS
    )


def band_keys(sig):
    """One 64-bit number per band. The band's position is part of it, so all
    bands can share one indexed column."""
    size = BAND_SIZE * 4
    return [
        int.from_bytes(
            hashlib.blake2b(bytes([i // size]) + sig[i : i + size], digest_size=8).digest(),
            "big",
            signed=True,
        )
        for i in range(0, len(sig), size)
    ]


def estimate(a, b):
    return sum(a[i : i + 4] == b[i : i + 4] for i in range(0, len(a), 4)) / HASHES


def shortlist(document):
    """Ids of documents that may be a version of this one, at most SHORTLIST.

    Each lookup reads a few rows from an index, so this takes as long with
    50,000 documents as with 50. A letterhead shared by thousands of notices
    can fill a band, so those sharing most bands come first, then the newest.
    """
    others = Document.objects.exclude(pk=document.pk)
    exact = []
    if document.file_sha256:
        same = others.filter(file_sha256=document.file_sha256).order_by("-pk")
        exact += same.values_list("pk", flat=True)[:SHORTLIST]
    if document.text_sha256:
        same = others.filter(text_sha256=document.text_sha256).order_by("-pk")
        exact += same.values_list("pk", flat=True)[:SHORTLIST]
    shared = Counter()
    for key in band_keys(bytes(document.signature)):
        rows = DocumentBand.objects.filter(key=key).order_by("-document")
        # One more than the limit, as the document itself may be there.
        shared.update(rows.values_list("document_id", flat=True)[: SHORTLIST + 1])
    shared.pop(document.pk, None)
    by_bands = sorted(shared, key=lambda pk: (-shared[pk], -pk))
    return list(dict.fromkeys(exact + by_bands))[:SHORTLIST]


def read_notices(documents):
    """The documents as Notices, with all their text in one query."""
    pages = {document.pk: [] for document in documents}
    rows = Page.objects.filter(document__in=pages).order_by("document_id", "number")
    for pk, text, source in rows.values_list("document_id", "text", "source"):
        pages[pk].append((text, source))
    return [
        Notice(
            title=document.title,
            text="\n".join(text for text, _ in pages[document.pk]),
            uploaded_at=document.uploaded_at,
            file_sha256=document.file_sha256,
            incomplete=any(source == Page.Source.MISSING for _, source in pages[document.pk]),
            ocr=any(source == Page.Source.OCR for _, source in pages[document.pk]),
            pk=document.pk,
        )
        for document in documents
    ]


def _candidates(document):
    """The shortlisted documents worth comparing in full."""
    found = Document.objects.in_bulk(shortlist(document))
    sig = bytes(document.signature)

    def closeness(other):
        if other.file_sha256 and other.file_sha256 == document.file_sha256:
            return 2.0
        return estimate(sig, bytes(other.signature)) if sig and other.signature else 0.0

    best = sorted(found.values(), key=lambda other: (-closeness(other), -other.pk))
    return best[:COMPARE]


# --- Links ---


def latest_versions(ids):
    """{id: id of the last version}, following the links. It may not be
    published yet: see shown_versions for what search shows."""
    latest = {pk: pk for pk in ids}
    passed = {pk: {pk} for pk in latest}
    moving = set(latest)
    while moving:
        tips = {latest[pk] for pk in moving}
        rows = Document.objects.filter(pk__in=tips, replaced_by__isnull=False)
        step = dict(rows.values_list("pk", "replaced_by"))
        # Stops at the end of a chain, and if links ever went round in a circle.
        moving = {pk for pk in moving if step.get(latest[pk], pk) not in passed[pk]}
        for pk in moving:
            latest[pk] = step[latest[pk]]
            passed[pk].add(latest[pk])
    return latest


# A version replaces an older one in search only once people can see it: not
# while it waits for a privacy review (see pii.py).
PUBLISHED = (PublishStatus.CLEAN, PublishStatus.APPROVED, PublishStatus.REDACTED)


def superseded():
    """SQL: the ids of documents that search leaves out, because a newer
    version of them is published. A newer version that isn't published yet
    hides nothing, but one above it that is published does."""
    table = connection.ops.quote_name(Document._meta.db_table)
    marks = ", ".join(["%s"] * len(PUBLISHED))
    return RawSQL(
        f"""
        WITH RECURSIVE superseded(id) AS (
            SELECT older.id FROM {table} older
            JOIN {table} newer ON older.replaced_by_id = newer.id
            WHERE newer.publish_status IN ({marks})
            UNION
            SELECT older.id FROM {table} older
            JOIN superseded ON older.replaced_by_id = superseded.id
        )
        SELECT id FROM superseded
        """,
        [str(status) for status in PUBLISHED],
    )


def not_superseded(document_id):
    """A filter that keeps rows whose document search shows. `document_id` is
    the lookup for it, such as "document_id"; rows without a document are kept."""
    return Q(**{f"{document_id}__isnull": True}) | ~Q(**{f"{document_id}__in": superseded()})


def shown_versions(ids):
    """{id: id of the version search shows in its place}: the newest published
    version above it, or itself when there is none."""
    shown = {pk: pk for pk in ids}
    tip = dict(shown)
    passed = {pk: {pk} for pk in shown}
    moving = set(shown)
    while moving:
        rows = Document.objects.filter(
            pk__in={tip[pk] for pk in moving}, replaced_by__isnull=False
        ).values_list("pk", "replaced_by", "replaced_by__publish_status")
        step = {pk: (newer, status) for pk, newer, status in rows}
        # Stops at the end of a chain, and if links ever went round in a circle.
        moving = {pk for pk in moving if step.get(tip[pk], (pk,))[0] not in passed[pk]}
        for pk in moving:
            tip[pk], status = step[tip[pk]]
            passed[pk].add(tip[pk])
            if status in PUBLISHED:
                shown[pk] = tip[pk]
    return shown


def older_versions(ids):
    """{id: ids of every document it replaces, directly or through others},
    the nearest first."""
    result = {pk: [] for pk in ids}
    # Which of `ids` each document reached so far is an older version of.
    owners = {pk: [pk] for pk in ids}
    while owners:
        rows = Document.objects.filter(replaced_by__in=owners).order_by("-pk")
        below = {}
        for pk, newer in rows.values_list("pk", "replaced_by"):
            for owner in owners[newer]:
                if pk != owner and pk not in result[owner]:
                    result[owner].append(pk)
                    below.setdefault(pk, []).append(owner)
        owners = below
    return result


def family(pk):
    """The ids of every version of a document, itself included."""
    top = latest_versions([pk])[pk]
    return {top, *older_versions([top])[top]}


def would_loop(older_pk, newer_pk):
    """Whether `newer_pk` already leads to `older_pk`."""
    seen, pk = set(), newer_pk
    while pk is not None and pk not in seen:
        if pk == older_pk:
            return True
        seen.add(pk)
        pk = Document.objects.filter(pk=pk).values_list("replaced_by", flat=True).first()
    return False


def _pair(a, b):
    return {"first_id": min(a, b), "second_id": max(a, b)}


def _said_different(a, b):
    """Whether an admin has separated these two notices, or other versions of
    them: linking them would hide one behind the other all the same."""
    ones, others = family(a), family(b)
    return DocumentPair.objects.filter(
        Q(first__in=ones, second__in=others) | Q(first__in=others, second__in=ones),
        status=DocumentPair.Status.DIFFERENT,
    ).exists()


def _clear_links(documents):
    documents.update(replaced_by=None, link_kind="", link_source="")


def forget(document):
    """Undo what was worked out from a file whose text is gone."""
    worked_out = Document.objects.exclude(link_source=Document.LinkSource.ADMIN)
    _clear_links(worked_out.filter(Q(pk=document.pk) | Q(replaced_by=document.pk)))
    document.bands.all().delete()
    _possible_pairs(document.pk).delete()
    Document.objects.filter(pk=document.pk).update(text_sha256="", signature=b"")


def _possible_pairs(pk):
    return DocumentPair.objects.filter(
        Q(first=pk) | Q(second=pk), status=DocumentPair.Status.POSSIBLE
    )


def update_versions(document):
    """Compare a document whose text was just stored with the others, and link
    it to its older and newer versions. Never raises: a failure here is
    logged, and the document is searchable like any other."""
    try:
        with transaction.atomic():
            _update_versions(document.pk)
    except Exception:
        logger.exception("Could not look for other versions of document %s.", document.pk)
        return
    document.refresh_from_db(
        fields=["text_sha256", "signature", "replaced_by", "link_kind", "link_source"]
    )


def _update_versions(pk):
    document = Document.objects.select_for_update().filter(pk=pk).first()
    if document is None:
        return
    [notice] = read_notices([document])
    old_text = document.text_sha256
    document.text_sha256 = notice.text_sha256
    document.signature = signature(notice)
    document.save(update_fields=["text_sha256", "signature"])
    document.bands.all().delete()
    DocumentBand.objects.bulk_create(
        DocumentBand(document=document, key=key) for key in band_keys(document.signature)
    )

    # Work the automatic links out again. An inherited link can't be, because
    # the version in between is gone, so it stays unless the text is new.
    outdated = [Document.LinkSource.AUTO]
    if old_text != document.text_sha256:
        outdated.append(Document.LinkSource.INHERITED)
    links = Document.objects.filter(Q(pk=pk) | Q(replaced_by=pk), link_source__in=outdated)
    linked = set(links.exclude(pk=pk).values_list("pk", flat=True))
    _clear_links(links)
    _possible_pairs(pk).delete()

    newer_ones = []
    # Those linked before come first. If an admin separated two of the
    # candidates, the one that was linked stays, not whichever comes first.
    others = sorted(read_notices(_candidates(document)), key=lambda other: other.pk not in linked)
    for other in others:
        verdict = judge(notice, other)
        if not verdict.kind and not verdict.possible:
            continue
        if _said_different(pk, other.pk):
            continue
        if verdict.possible:
            _add_possible(verdict, notice, other)
        elif verdict.newer is notice:
            _link(other.pk, pk, verdict.kind)
        else:
            newer_ones.append((other, verdict))
    # Of several newer versions, the oldest is the next one in the chain.
    newer_ones.sort(key=lambda found: (_when(found[0]), found[0].uploaded_at, found[0].pk))
    for other, verdict in newer_ones:
        if _link(pk, other.pk, verdict.kind):
            break


def _when(notice):
    return notice.dated or notice.uploaded_at.astimezone(IST).date()


def _link(older_pk, newer_pk, kind):
    """Link two documents, unless the older one already has a newer version."""
    if would_loop(older_pk, newer_pk):
        return False
    return bool(
        Document.objects.filter(pk=older_pk, replaced_by=None).update(
            replaced_by=newer_pk, link_kind=kind, link_source=Document.LinkSource.AUTO
        )
    )


def _add_possible(verdict, a, b):
    if b.pk in family(a.pk):
        return
    DocumentPair.objects.update_or_create(
        **_pair(a.pk, b.pk),
        defaults={
            "status": DocumentPair.Status.POSSIBLE,
            "newer_is_second": verdict.newer.pk == max(a.pk, b.pk),
            "link_kind": verdict.likely,
            "similarity": round(verdict.similarity, 3),
            "reason": verdict.reason,
        },
    )


# --- An admin's decisions ---


def link_by_admin(older, newer, kind=REVISION):
    """Say that `newer` replaces `older`. Raises ValueError if that would
    make a loop."""
    with transaction.atomic():
        if would_loop(older.pk, newer.pk):
            raise ValueError(f"{newer} is already an older version of {older}.")
        Document.objects.filter(pk=older.pk).update(
            replaced_by=newer.pk,
            link_kind=kind or REVISION,
            link_source=Document.LinkSource.ADMIN,
        )
        DocumentPair.objects.filter(**_pair(older.pk, newer.pk)).delete()


def separate_by_admin(a_pk, b_pk):
    """Say that two documents are different notices, and unlink them."""
    with transaction.atomic():
        _clear_links(
            Document.objects.filter(Q(pk=a_pk, replaced_by=b_pk) | Q(pk=b_pk, replaced_by=a_pk))
        )
        DocumentPair.objects.update_or_create(
            **_pair(a_pk, b_pk), defaults={"status": DocumentPair.Status.DIFFERENT}
        )


def bridge_deleted(document, using=None):
    """Before a document is deleted, point its older versions at the next one.

    Without a next one they become visible again. The link is read from the
    database, not from `document`: when several versions are deleted together,
    it may have been re-pointed since `document` was loaded.
    """
    documents = Document._base_manager.using(using)
    row = documents.filter(pk=document.pk).values_list("replaced_by", "link_kind").first()
    if row is None:
        return
    newer_pk, kind = row
    older = documents.filter(replaced_by=document.pk)
    if newer_pk is None:
        _clear_links(older)
        return
    if kind == REVISION:
        older.update(link_kind=REVISION)
    # An admin's link stays the admin's.
    older.exclude(link_source=Document.LinkSource.ADMIN).update(
        link_source=Document.LinkSource.INHERITED
    )
    older.update(replaced_by=newer_pk)
