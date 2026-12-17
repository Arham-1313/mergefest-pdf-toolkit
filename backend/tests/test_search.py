from datetime import date, datetime, timezone

import pytest

from pdf_toolkit.models import Document, Page
from pdf_toolkit.search import make_snippet, search_pages


@pytest.fixture
def notices(add_sample):
    return {
        "exam": add_sample("exam-schedule-autumn-2026.pdf"),
        "fee": add_sample("hostel-fee-spring-2027.pdf"),
        "library": add_sample("library-rules.pdf"),
    }


def test_finds_the_right_page(notices):
    hits = search_pages("make-up examinations")

    assert [(hit.document, hit.page) for hit in hits] == [(notices["exam"], 2)]


def test_ignores_case_and_extra_spaces(notices):
    assert len(search_pages("  LATE   fine ")) == 1


def test_newest_document_first(notices):
    hits = search_pages("identity card")

    assert [hit.document for hit in hits] == [notices["library"], notices["exam"]]


def test_short_or_empty_query_finds_nothing(notices):
    assert search_pages("") == []
    assert search_pages("a") == []


def test_no_match(notices):
    assert search_pages("convocation dress code") == []


def test_limit(notices):
    assert len(search_pages("the", limit=2)) == 2


def test_snippet_around_match():
    text = "word " * 50 + "deadline is 20 December" + " word" * 50

    assert make_snippet(text, "DEADLINE", radius=10) == "…word word deadline is 20 Dec…"


def test_snippet_at_start_has_no_leading_ellipsis():
    assert make_snippet("Hostel fee notice", "hostel") == "Hostel fee notice"


@pytest.fixture
def wrapped_page(db):
    document = Document.objects.create(title="Wrapped notice", file="wrapped.pdf")
    text = (
        "The make-\nup examinations and the end semester examina-\n"
        "tion will be held in January.\nSeating plans follow."
    )
    Page.objects.create(document=document, number=1, text=text)
    return document, text


def test_finds_phrase_across_line_break(notices):
    hits = search_pages("autumn semester 2026-27 will be held")

    assert [(hit.document, hit.page) for hit in hits] == [(notices["exam"], 1)]
    assert "autumn semester 2026-27 will be held" in hits[0].snippet
    assert "\n" not in hits[0].snippet


def test_finds_word_hyphenated_across_line_break(wrapped_page):
    document, _ = wrapped_page

    hits = search_pages("semester examination will")

    assert [(hit.document, hit.page) for hit in hits] == [(document, 1)]
    assert "examination will be held" in hits[0].snippet


def test_finds_compound_hyphenated_across_line_break(wrapped_page):
    document, _ = wrapped_page

    hits = search_pages("Make-Up examinations")

    assert [(hit.document, hit.page) for hit in hits] == [(document, 1)]
    assert "make-up examinations" in hits[0].snippet.lower()


def test_search_does_not_change_stored_text(wrapped_page):
    document, text = wrapped_page

    search_pages("semester examination will")
    search_pages("make-up examinations")

    assert Page.objects.get(document=document).text == text


def test_snippet_joins_lines_and_hyphenated_words():
    text = "x " * 30 + "end semester examina-\ntion will be held\nin January" + " y" * 30

    snippet = make_snippet(text, "examination will", radius=9)

    assert snippet == "…semester examination will be held…"


def test_snippet_keeps_hyphen_of_compound_split_across_lines():
    snippet = make_snippet("The make-\nup exam", "make-up")

    assert snippet == "The make-up exam"


def test_snippet_matches_other_capitalisation():
    text = "word " * 30 + "Late Fine applies\nafter the due date" + " word" * 30

    snippet = make_snippet(text, "LATE FINE APPLIES AFTER", radius=12)

    assert "Late Fine applies after" in snippet
    assert snippet.startswith("…") and snippet.endswith("…")


# Midnight in India is 18:30 UTC the day before.
BOUNDARIES = {
    "before start": datetime(2026, 11, 30, 18, 29, tzinfo=timezone.utc),
    "after start": datetime(2026, 11, 30, 18, 31, tzinfo=timezone.utc),
    "before end": datetime(2026, 12, 31, 18, 29, tzinfo=timezone.utc),
    "after end": datetime(2026, 12, 31, 18, 31, tzinfo=timezone.utc),
}


def add_notice(title, uploaded_at):
    document = Document.objects.create(title=title, file="notice.pdf")
    Document.objects.filter(pk=document.pk).update(uploaded_at=uploaded_at)
    Page.objects.create(document=document, number=1, text="exam notice")


@pytest.mark.parametrize(
    ("date_from", "date_to", "expected"),
    [
        (date(2026, 12, 1), date(2026, 12, 31), ["before end", "after start"]),
        (date(2026, 12, 1), None, ["after end", "before end", "after start"]),
        (None, date(2026, 12, 31), ["before end", "after start", "before start"]),
        (date.min, date.max, ["after end", "before end", "after start", "before start"]),
    ],
)
def test_date_range_uses_indian_days(db, date_from, date_to, expected):
    for title, uploaded_at in BOUNDARIES.items():
        add_notice(title, uploaded_at)

    hits = search_pages("exam", date_from=date_from, date_to=date_to)

    assert [hit.document.title for hit in hits] == expected


def test_limit_applies_after_date_filter(db):
    add_notice("old", datetime(2025, 1, 1, tzinfo=timezone.utc))
    for number in range(3):
        add_notice(f"new {number}", datetime(2026, 1, 1, tzinfo=timezone.utc))

    hits = search_pages("exam", limit=2, date_to=date(2025, 12, 31))

    assert [hit.document.title for hit in hits] == ["old"]
