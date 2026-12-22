import time
from datetime import date, datetime, timezone

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection

from pdf_toolkit.extraction import index_document
from pdf_toolkit.models import Document, Page
from pdf_toolkit.search import (
    MAX_QUERY_WORDS,
    SNIPPET_RADIUS,
    TooManyWords,
    make_snippet,
    search_pages,
)

requires_postgres = pytest.mark.skipif(connection.vendor != "postgresql", reason="needs PostgreSQL")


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


@requires_postgres
def test_ignores_case_and_extra_spaces(notices):
    # The library page only has "later", which contains "late": a part of a word
    # matches, but ranks below the notice with the whole word.
    hits = search_pages("  LATE   fine ")

    assert [hit.document for hit in hits] == [notices["fee"], notices["library"]]


def test_extra_spaces_and_case_are_ignored(notices):
    hits = search_pages("  FINE   ")

    assert notices["library"] in [hit.document for hit in hits]
    assert notices["fee"] in [hit.document for hit in hits]


def test_returns_matching_documents(notices):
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


def test_exact_phrase_match_ranks_first(db):
    exact = Document.objects.create(
        title="Exact Match",
        file=SimpleUploadedFile("old.pdf", b"PDF"),
    )
    Page.objects.create(
        document=exact,
        number=1,
        text="A late fine will be charged.",
    )
    separate = Document.objects.create(
        title="New notice",
        file=SimpleUploadedFile("new.pdf", b"PDF"),
    )
    Page.objects.create(
        document=separate,
        number=1,
        text="Late applications are accepted. A fine may apply.",
    )
    hits = search_pages("late fine")

    assert hits[0].document == exact


def test_title_match_ranks_above_page_text_match(db):
    title_match = Document.objects.create(
        title="Late Fine Policy",
        file=SimpleUploadedFile("title.pdf", b"PDF"),
    )
    Page.objects.create(
        document=title_match,
        number=1,
        text="This notice contains general information.",
    )
    content_match = Document.objects.create(
        title="General Notice",
        file=SimpleUploadedFile("content.pdf", b"PDF"),
    )
    Page.objects.create(
        document=content_match,
        number=1,
        text="A late fine will be charged.",
    )
    hits = search_pages("late fine")

    assert hits[0].document == title_match


def test_snippet_includes_multiple_query_terms():
    text = "Introduction" * 20 + "The late application may attract a fine." + "Conclusion" * 20
    snippet = make_snippet(text, "late fine", radius=40)
    assert "late" in snippet.lower()
    assert "fine" in snippet.lower()


def test_snippet_handles_separated_query_terms():
    text = (
        "The late application deadline is approaching. "
        + "Some unrelated information. " * 30
        + "A fine may be charged for late submissions."
    )
    snippet = make_snippet(text, "late fine", radius=40)
    assert "late" in snippet.lower()
    assert "fine" in snippet.lower()


def test_query_matches_words_in_any_order(db):
    document = Document.objects.create(
        title="General Notice",
        file=SimpleUploadedFile("order.pdf", b"PDF"),
    )
    Page.objects.create(
        document=document,
        number=1,
        text="A fine may apply to late applications.",
    )
    hits = search_pages("late fine")
    assert len(hits) == 1
    assert hits[0].document == document


def test_query_requires_all_terms(db):
    document = Document.objects.create(
        title="General Notice",
        file=SimpleUploadedFile("partial.pdf", b"PDF"),
    )
    Page.objects.create(
        document=document,
        number=1,
        text="Late applications are accepted.",
    )
    assert search_pages("late fine") == []


@pytest.mark.skipif(
    connection.vendor != "postgresql",
    reason="PostgreSQL full-text search only ",
)
def test_postgres_search_matches_stemmed_words(db):
    document = Document.objects.create(
        title="General Notice",
        file=SimpleUploadedFile("stemming.pdf", b"PDF"),
    )
    Page.objects.create(
        document=document,
        number=1,
        text="Students submitting applications must pay a fine.",
    )
    hits = search_pages("fine application")
    assert len(hits) == 1
    assert hits[0].document == document


def test_snippet_picks_cluster_with_all_terms():
    filler = "filler " * 200
    text = "alpha " + filler + "alpha beta " + filler
    snippet = make_snippet(text, "alpha beta")
    assert "alpha beta" in snippet


def test_snippet_is_short_when_terms_are_far_apart():
    filler = "filler " * 500
    text = "alpha " + filler + "beta"
    snippet = make_snippet(text, "alpha beta")
    assert len(snippet) <= SNIPPET_RADIUS * 4 + 2
    assert "alpha" in snippet


def make_page(title, text):
    doc = Document.objects.create(title=title, file="pdf_toolkit/test.pdf")
    return Page.objects.create(document=doc, number=1, text=text)


@requires_postgres
@pytest.mark.django_db
def test_stop_word_term_still_matches():
    make_page("Notice", "the fee deadline")
    assert len(search_pages("the fee")) == 1


@requires_postgres
@pytest.mark.django_db
def test_exact_identifier_query_matches():
    make_page("Notice", "Pay under CW/FEE/2026/77 by Friday")
    assert len(search_pages("CW/FEE/2026/77")) == 1


@requires_postgres
@pytest.mark.django_db
def test_word_in_title_only_matches():
    make_page("Fee notice", "nothing relevant here")
    assert len(search_pages("fee")) == 1


@requires_postgres
@pytest.mark.django_db
def test_word_and_identifier_terms_combine():
    make_page("A", "deadline CW/FEE/2026/77")
    make_page("B", "deadline only")
    hits = search_pages("deadline CW/FEE/2026/77")
    assert [hit.document.title for hit in hits] == ["A"]


@pytest.mark.django_db
def test_phrase_split_across_lines_still_ranks_first():
    phrase = make_page("A", "A late\nfine applies.")
    make_page("B", "Late entries get a fine.")

    assert search_pages("late fine")[0].document == phrase.document


@requires_postgres
@pytest.mark.django_db
def test_better_match_beats_newer_one():
    better = make_page("A", "hostel fee. The hostel fee is due. Pay the hostel fee.")
    make_page("B", "Carry your card to the hostel. A fee applies.")
    better_more = search_pages("fee hostel")

    assert better_more[0].document == better.document


@requires_postgres
@pytest.mark.django_db
def test_snippet_shows_stemmed_match():
    make_page("Notice", "filler " * 100 + "Send your application today.")

    assert "application" in search_pages("applications")[0].snippet


@pytest.mark.django_db
def test_title_change_is_searchable():
    page = make_page("Old heading", "nothing relevant")
    page.document.title = "Scholarship"
    page.document.save()

    assert len(search_pages("scholarship")) == 1
    assert search_pages("heading") == []


@pytest.mark.django_db
def test_reindex_replaces_old_text(add_sample):
    document = add_sample("library-rules.pdf")
    document.pages.update(text="zebra crossing")
    assert search_pages("zebra")

    index_document(document)

    assert search_pages("zebra") == []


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


@pytest.mark.parametrize(
    ("text", "query"),
    [
        ("Internship schedule for the winter break", "intern"),
        ("Bring your identity card to the library", "identity ca"),
        ("A late fine is charged for the hostel", "late fin"),
        ("A late fine is charged for the hostel", "ate ine"),
    ],
)
def test_part_of_a_word_matches_on_every_database(db, text, query):
    make_page("Notice", text)

    assert len(search_pages(query)) == 1


@requires_postgres
def test_whole_words_rank_above_parts_of_words(db):
    make_page("Later notice", "Pay later, there is a fine.")
    make_page("Late notice", "A late fine is charged.")

    hits = search_pages("late fine")

    assert [hit.document.title for hit in hits] == ["Late notice", "Later notice"]


def test_repeated_words_count_once(db):
    make_page("Notice", "A late fine is charged.")

    assert len(search_pages("fine " * MAX_QUERY_WORDS * 5)) == 1
    assert len(search_pages("Fine FINE fine")) == 1


def test_too_many_different_words_are_refused(db):
    words = " ".join(f"word{number}" for number in range(MAX_QUERY_WORDS + 1))

    with pytest.raises(TooManyWords):
        search_pages(words)
    assert search_pages(" ".join(words.split()[:MAX_QUERY_WORDS])) == []


def test_exact_phrase_is_checked_with_repeated_words(db):
    # Dropping the repeated "day" would turn the phrase into "day to work", which
    # the newer page has. The older page has the phrase that was typed.
    make_page("Exact", "Day to day work is paid on Friday.")
    make_page("Newer", "Day to work every week, on any day.")

    hits = search_pages("day to day work")

    assert [hit.document.title for hit in hits] == ["Exact", "Newer"]


def test_snippet_of_a_page_full_of_matches_is_quick():
    text = "a b " * 2500
    started = time.perf_counter()

    snippet = make_snippet(text, "a b c d e f g h i j")

    assert time.perf_counter() - started < 1
    assert "a b" in snippet
