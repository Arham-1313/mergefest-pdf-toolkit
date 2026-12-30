from datetime import date, datetime, timezone

import pytest
from django.db import connection
from django.urls import reverse

from pdf_toolkit.models import Document, Table, TableRow
from pdf_toolkit.search import search_pages, search_table_rows

from .conftest import SAMPLES
from .test_registry import notice
from .test_table_index import UNCERTAIN, add
from .test_tables import HEADING, MORE, ROWS, at_bottom, pdf, table

TABLE_PDFS = SAMPLES.parent / "backend" / "tests" / "tables" / "pdfs"


def add_rows(rows, heading=("Item", "Note"), certain=True, title="Notice"):
    """A document with one table, without going through a PDF."""
    document = Document.objects.create(title=title, page_count=1)
    found = Table.objects.create(
        document=document,
        number=1,
        first_page=1,
        last_page=1,
        certain=certain,
        heading=[list(heading)],
    )
    for number, cells in enumerate(rows, start=1):
        TableRow.objects.create(
            table=found, number=number, page=1, cells=cells, text="\n".join(cells)
        )
    return document


def found_cells(query, **kwargs):
    return [row.cells for row in search_table_rows(query, **kwargs)]


def get_tables(client, document):
    return client.get(reverse("pdf_toolkit:document-tables", args=[document.pk]))


# /search/


def test_slot_d3_gives_its_date_time_and_page(client, add_sample):
    exam = add_sample("exam-schedule-autumn-2026.pdf")

    data = client.get(reverse("pdf_toolkit:search"), {"q": "Slot D3"}).json()

    [row] = data["tableRows"]
    assert row["document"]["id"] == exam.pk
    assert row["page"] == 1
    assert dict(zip(row["columns"], row["cells"], strict=True)) == {
        "Date": "19 Dec 2026",
        "Forenoon (09:30-12:30)": "Slot C2",
        "Afternoon (14:30-17:30)": "Slot D3",
    }


def test_page_results_are_the_same_as_before(client, add_sample):
    add_sample("exam-schedule-autumn-2026.pdf")

    [hit] = search_pages("Slot D3")
    [result] = client.get(reverse("pdf_toolkit:search"), {"q": "Slot D3"}).json()["results"]

    assert set(result) == {
        "document",
        "page",
        "snippet",
        "olderVersions",
        "replaced",
        "matchingPages",
    }
    assert (result["page"], result["snippet"]) == (hit.page, hit.snippet)


def test_row_on_the_second_page_links_there(db):
    add(pdf(at_bottom([HEADING, *ROWS]), table(MORE, bold_rows=0)).getvalue())

    assert [row.page for row in search_table_rows("Slot A1")] == [1]
    assert [row.page for row in search_table_rows("Slot D3")] == [2]


def test_both_rows_of_a_heading_are_given(db):
    add((TABLE_PDFS / "academic-fee-spring-2027.pdf").read_bytes())

    [row] = search_table_rows("Tuition fee")
    assert row.table.columns[0] == "Item"
    assert all(name.startswith("Fee per semester") for name in row.table.columns[1:])
    assert " – B.Tech." in row.table.columns[1]


def test_never_matches_across_two_cells(db):
    add_rows([["Slot", "D3"], ["Slot D3", ""]])

    assert found_cells("Slot D3") == [["Slot D3", ""]]
    assert found_cells("Slot\nD3") == [["Slot D3", ""]]


def test_ignores_case_and_extra_spaces(db):
    add_rows([["Slot D3", ""]])
    assert found_cells("  sLoT   d3 ") == [["Slot D3", ""]]


def test_all_matching_rows_in_table_order(db):
    add_rows([["Slot D3", "12 Dec"], ["Slot E1", "13 Dec"], ["Slot D3", "14 Dec"]])
    assert [cells[1] for cells in found_cells("slot d3")] == ["12 Dec", "14 Dec"]


@pytest.mark.parametrize("query, match", [("5%", "5% extra"), ("a_b", "a_b"), ("%%", None)])
def test_percent_and_underscore_are_plain_text(db, query, match):
    add_rows([["5% extra", ""], ["50 extra", ""], ["a_b", ""], ["axb", ""]])
    assert found_cells(query) == ([[match, ""]] if match else [])


@pytest.mark.parametrize("query", ["", "  ", "D", " D "])
def test_short_or_empty_query_finds_nothing(db, query):
    add_rows([["Slot D3", ""]])
    assert found_cells(query) == []


def test_newest_document_first(db):
    for title in ["Old", "New"]:
        add_rows([["Slot D3", title]], title=title)
    assert [cells[1] for cells in found_cells("Slot D3")] == ["New", "Old"]


def uploaded(document, when):
    Document.objects.filter(pk=document.pk).update(uploaded_at=when)


@pytest.mark.parametrize(
    ("uploaded_at", "found"),
    [
        # 1 and 31 December 2026, Indian time
        (datetime(2026, 11, 30, 18, 29, tzinfo=timezone.utc), False),
        (datetime(2026, 11, 30, 18, 31, tzinfo=timezone.utc), True),
        (datetime(2026, 12, 31, 18, 29, tzinfo=timezone.utc), True),
        (datetime(2026, 12, 31, 18, 31, tzinfo=timezone.utc), False),
    ],
)
def test_dates_limit_rows_like_pages(client, add_sample, uploaded_at, found):
    uploaded(add_sample("exam-schedule-autumn-2026.pdf"), uploaded_at)
    params = {"q": "Slot D3", "from": "2026-12-01", "to": "2026-12-31"}

    data = client.get(reverse("pdf_toolkit:search"), params).json()

    assert bool(data["tableRows"]) is found
    assert bool(data["results"]) is found


@pytest.mark.parametrize(
    ("date_from", "date_to", "expected"),
    [
        (date(2026, 6, 1), None, ["New"]),
        (None, date(2026, 5, 31), ["Old"]),
        # The two newest rows fill the limit.
        (date.min, date.max, ["New"]),
    ],
)
def test_limit_applies_after_dates(db, date_from, date_to, expected):
    old = add_rows([["Slot D3", "Old"]], title="Old")
    uploaded(old, datetime(2026, 1, 1, tzinfo=timezone.utc))
    for _ in range(3):
        uploaded(
            add_rows([["Slot D3", "New"]], title="New"), datetime(2026, 12, 1, tzinfo=timezone.utc)
        )

    rows = search_table_rows("Slot D3", limit=2, date_from=date_from, date_to=date_to)

    assert sorted({row.cells[1] for row in rows}, reverse=True) == expected


def test_rows_have_their_own_limit(client, db):
    add_rows([[f"Slot {n}", ""] for n in range(30)])

    assert len(found_cells("Slot")) == 20
    assert len(found_cells("Slot", limit=3)) == 3
    data = client.get(reverse("pdf_toolkit:search"), {"q": "Slot"}).json()
    assert (len(data["results"]), len(data["tableRows"])) == (0, 20)


def test_uncertain_tables_are_not_searched(client, db):
    add(pdf(UNCERTAIN).getvalue())
    # Even if their cells were somehow saved.
    add_rows([["Slot D3", ""]], certain=False)

    data = client.get(reverse("pdf_toolkit:search"), {"q": "Slot D3"}).json()
    assert data["tableRows"] == []
    assert len(data["results"]) == 1


def test_search_does_not_query_for_every_row(client, db, django_assert_max_num_queries):
    for _ in range(5):
        add_rows([["Slot D3", ""], ["Slot D3", ""]])
    # The pages, the rows, and the replaced documents that match. PostgreSQL asks
    # fixed questions on top: which words are stop words, and which words matched,
    # for the snippets. None of it depends on the number of rows.
    queries = 7 if connection.vendor == "postgresql" else 3
    with django_assert_max_num_queries(queries):
        client.get(reverse("pdf_toolkit:search"), {"q": "Slot D3"})


# /documents/<id>/tables/


def test_tables_of_a_document(client, db):
    document = add(pdf(at_bottom([HEADING, *ROWS]), table(MORE, bold_rows=0)).getvalue())

    response = get_tables(client, document)

    assert response.status_code == 200
    assert response.json() == {
        "results": [
            {
                "firstPage": 1,
                "lastPage": 2,
                "certain": True,
                "columns": HEADING,
                "rows": [
                    {"page": 1, "cells": ROWS[0]},
                    {"page": 1, "cells": ROWS[1]},
                    {"page": 2, "cells": MORE[0]},
                    {"page": 2, "cells": MORE[1]},
                ],
            }
        ]
    }


def test_uncertain_table_gives_only_its_place_and_reasons(client, db):
    document = add(pdf(UNCERTAIN).getvalue())

    [found] = get_tables(client, document).json()["results"]

    assert set(found) == {"firstPage", "lastPage", "certain", "reasons"}
    assert found["certain"] is False
    assert found["reasons"]


def test_document_without_tables(client, add_sample):
    assert get_tables(client, add_sample("library-rules.pdf")).json() == {"results": []}


def test_tables_of_missing_document(client, db):
    assert client.get(reverse("pdf_toolkit:document-tables", args=[999])).status_code == 404


def test_registered_pdfs_give_pages_but_no_table_rows(
    client, add_sample, django_capture_on_commit_callbacks
):
    """Tables are read only for uploaded documents, not other apps' PDFs."""

    def save(obj):
        with django_capture_on_commit_callbacks(execute=True):
            obj.save()
        return obj

    exam = add_sample("exam-schedule-autumn-2026.pdf")
    notice(save)

    data = client.get(reverse("pdf_toolkit:search"), {"q": "Slot D3"}).json()

    assert sorted("object" in result for result in data["results"]) == [False, True]
    assert [row["document"]["id"] for row in data["tableRows"]] == [exam.pk]
    assert Table.objects.count() == 1


def test_matches_words_across_different_cells_in_any_order(client, add_sample):
    exam = add_sample("exam-schedule-autumn-2026.pdf")

    data = client.get(reverse("pdf_toolkit:search"), {"q": "15 Dec 2026 Slot E1"}).json()

    [row] = data["tableRows"]
    assert row["document"]["id"] == exam.pk
    assert row["page"] == 1
    assert dict(zip(row["columns"], row["cells"], strict=True)) == {
        "Date": "15 Dec 2026",
        "Forenoon (09:30-12:30)": "Slot E1",
        "Afternoon (14:30-17:30)": "Slot F1",
    }
    assert found_cells("Slot E1 2026 Dec 15") == [row["cells"]]


def test_short_words_and_numbers_do_not_match_unrelated_rows(db):
    add_rows(
        [
            ["12 Dec 2026", "Slot E1"],
            ["15 Dec 2012", "Slot E1"],
            ["15 Dec 2026", "Slot E10"],
            ["All hostels", "23114001"],
            ["Information", "Mathematics"],
            ["१२ नियम", "छात्रावास"],
            ["२०१२", "छात्रावास"],
        ]
    )

    # Single-cell searches stay unchanged, including common words and digits inside longer tokens.
    assert found_cells("all") == [["All hostels", "23114001"]]
    assert found_cells("2311") == [["All hostels", "23114001"]]
    assert found_cells("12") == [["12 Dec 2026", "Slot E1"], ["15 Dec 2012", "Slot E1"]]

    # Multi-cell searches do not match numbers inside longer ASCII or Hindi numbers.
    assert found_cells("12 Slot E1") == [["12 Dec 2026", "Slot E1"]]
    assert found_cells("१२ छात्रावास") == [["१२ नियम", "छात्रावास"]]
    assert found_cells("15 E1") == [["15 Dec 2012", "Slot E1"]]
    assert found_cells("for the") == []
    assert found_cells("in Slot") == []


def test_both_ways_of_typing_hindi_ra_find_the_same_rows(db):
    add_rows([["सड़क सुरक्षा", "नियम 12"]])

    assert found_cells("स\u095cक 12") == [["सड़क सुरक्षा", "नियम 12"]]
    assert found_cells("स\u0921\u093cक 12") == [["सड़क सुरक्षा", "नियम 12"]]


def test_multi_cell_search_keeps_uncertain_held_and_replaced_out(db):
    from pdf_toolkit.models import PublishStatus

    add_rows([["15 Dec 2026", "Slot E1"]], certain=False, title="Uncertain")
    pending = add_rows([["15 Dec 2026", "Slot E1"]], title="Pending")
    Document.objects.filter(pk=pending.pk).update(publish_status=PublishStatus.PENDING)
    review = add_rows([["15 Dec 2026", "Slot E1"]], title="Review")
    Document.objects.filter(pk=review.pk).update(publish_status=PublishStatus.NEEDS_REVIEW)

    old_doc = add_rows([["15 Dec 2026", "Slot E1"]], title="Replaced")
    new_doc = add_rows([["16 Dec 2026", "Slot F1"]], title="Current")
    Document.objects.filter(pk=old_doc.pk).update(replaced_by=new_doc)

    valid = add_rows([["15 Dec 2026", "Slot E1"]], title="Valid")
    uploaded(valid, datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc))

    rows = search_table_rows(
        "15 Dec 2026 Slot E1",
        date_from=date(2026, 12, 1),
        date_to=date(2026, 12, 31),
        limit=1,
    )
    assert [row.table.document.title for row in rows] == ["Valid"]
