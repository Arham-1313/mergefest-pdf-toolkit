"""Words drawn with ligatures, like the "ﬁ" in "ﬁne", are found by their letters."""

import pytest
from django.urls import reverse
from pypdf import PdfReader

from pdf_toolkit.extraction import _store_tables, clean_text
from pdf_toolkit.models import Document, Page
from pdf_toolkit.search import replaced_matches, search_pages, search_table_rows
from pdf_toolkit.tables import ExtractedTable
from pdf_toolkit.text import split_ligatures

from .conftest import SAMPLES

SAMPLE = "late-registration-ligatures.pdf"


def test_the_sample_is_drawn_with_ligatures():
    text = PdfReader(SAMPLES / SAMPLE).pages[0].extract_text()
    assert "ﬁve working days" in text
    assert "ﬂight" in text
    assert "five" not in text and "flight" not in text


@pytest.mark.parametrize(
    "ligature, letters",
    [("ﬀ", "ff"), ("ﬁ", "fi"), ("ﬂ", "fl"), ("ﬃ", "ffi"), ("ﬄ", "ffl"), ("ﬅ", "st"), ("ﬆ", "st")],
)
def test_every_latin_ligature_is_written_as_its_letters(ligature, letters):
    assert split_ligatures(f"a{ligature}b") == f"a{letters}b"


def test_clean_text_splits_ligatures():
    assert clean_text("Late ﬁne:  oﬃce\nﬂight") == "Late fine: office\nflight"


@pytest.mark.parametrize("text", ["120 m²", "½ day", "H₂O", "Ｆｅｅ", "№ 12", "…", "™", "ĳ"])
def test_other_characters_are_left_as_they_are(text):
    """NFKC would turn these into "120 m2", "1⁄2 day" and so on."""
    assert clean_text(text) == text


@pytest.mark.parametrize(
    "query", ["five", "fine", "fine of Rs", "office", "notification", "final", "flight", "fifth"]
)
def test_the_sample_is_found_by_ordinary_words(add_sample, query):
    document = add_sample(SAMPLE)
    text = document.pages.get().text
    assert not any(chr(code) in text for code in range(0xFB00, 0xFB07))
    [hit] = search_pages(query)
    assert hit.document == document
    assert query.lower() in hit.snippet.lower()


def test_search_api_shows_plain_letters_in_the_snippet(add_sample, client):
    add_sample(SAMPLE)
    data = client.get(reverse("pdf_toolkit:search"), {"q": "five"}).json()
    [result] = data["results"]
    assert "five working days" in result["snippet"]
    assert "ﬁ" not in result["snippet"]


def test_a_query_pasted_with_a_ligature_finds_it_too(add_sample):
    document = add_sample(SAMPLE)
    assert [hit.document for hit in search_pages("late ﬁne")] == [document]


def test_table_cells_are_stored_and_found_without_ligatures(db):
    document = Document.objects.create(title="Fines", file="fines.pdf")
    table = ExtractedTable(
        pages=[1],
        grid=[["Item", "Late ﬁne"], ["Oﬃce copy", "Rs. 50"]],
        heading_rows=1,
        spans=[],
        row_pages=[1, 1],
    )
    _store_tables(document, [table])
    stored = document.tables.get()
    assert stored.heading == [["Item", "Late fine"]]
    assert stored.rows.get().cells == ["Office copy", "Rs. 50"]
    assert [row.cells for row in search_table_rows("office copy")] == [["Office copy", "Rs. 50"]]
    assert [row.cells for row in search_table_rows("oﬃce")] == [["Office copy", "Rs. 50"]]


def test_a_query_with_a_ligature_counts_replaced_notices_too(db, client):
    """Only the replaced notice says "fine": the one shown in its place says "fee"."""
    newer = Document.objects.create(title="Late fee", file="fee.pdf")
    Page.objects.create(document=newer, number=1, text="Late fee of Rs. 50")
    older = Document.objects.create(title="Late fine", file="fine.pdf", replaced_by=newer)
    Page.objects.create(document=older, number=1, text="Late fine of Rs. 50")

    assert replaced_matches("late fine") == 1
    assert replaced_matches("late ﬁne") == 1
    data = client.get(reverse("pdf_toolkit:search"), {"q": "late ﬁne"}).json()
    assert (data["results"], data["replacedMatches"]) == ([], 1)
