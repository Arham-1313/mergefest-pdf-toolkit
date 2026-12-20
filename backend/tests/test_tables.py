import io
import sys

import pytest

from pdf_toolkit import tables
from pdf_toolkit.tables import extract_tables

from .conftest import SAMPLES

HEADING = ["Date", "Slot", "Room"]
ROWS = [["12 Dec 2026", "Slot A1", "LHC 1"], ["13 Dec 2026", "Slot B2", "LHC 2"]]
MORE = [["14 Dec 2026", "Slot C3", "LHC 3"], ["15 Dec 2026", "Slot D3", "LHC 4"]]
TOP, BOTTOM, PAGE_HEIGHT = 100, 700, 842


def text(x, top, value, bold=False):
    value = value.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
    font = "B" if bold else "R"
    return f"BT /{font} 10 Tf {x} {PAGE_HEIGHT - top - 10} Td ({value}) Tj ET\n"


def line(x0, y0, x1, y1):
    return f"{x0} {PAGE_HEIGHT - y0} m {x1} {PAGE_HEIGHT - y1} l S\n"


def shade(x, top, width, height, colour="0.8 0.9 1"):
    box = f"{x} {PAGE_HEIGHT - top - height} {width} {height}"
    return f"q {colour} rg {box} re f Q\n"


def table(rows, top=TOP, x=60, widths=None, bold_rows=1, height=20):
    """Draw a ruled table. A None cell has no line on its left: it's merged
    with the one before it. A cell can hold several lines of text."""
    widths = widths or [120] * len(rows[0])
    xs = [x + sum(widths[:i]) for i in range(len(widths) + 1)]
    out = ""
    for r, row in enumerate(rows):
        y = top + r * height
        out += line(xs[0], y, xs[-1], y)
        for c, cell in enumerate(row):
            if cell is not None:
                out += line(xs[c], y, xs[c], y + height)
                for i, part in enumerate(cell.split("\n")):
                    out += text(xs[c] + 4, y + 4 + 12 * i, part, bold=r < bold_rows)
        out += line(xs[-1], y, xs[-1], y + height)
    end = top + len(rows) * height
    return out + line(xs[0], end, xs[-1], end)


def at_bottom(rows, **kwargs):
    """A table that ends where the page does."""
    return table(rows, top=BOTTOM + 80 - 20 * len(rows), **kwargs)


def pdf(*pages):
    """A PDF with these pages, each a string of drawing commands."""
    fonts = "/Font << /R 3 0 R /B 4 0 R >>"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Count {len(pages)} /Kids ["
        + " ".join(f"{5 + 2 * i} 0 R" for i in range(len(pages)))
        + "] >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>",
    ]
    for i, content in enumerate(pages):
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 {PAGE_HEIGHT}] "
            f"/Resources << {fonts} >> /Contents {6 + 2 * i} 0 R >>"
        )
        objects.append(f"<< /Length {len(content)} >>\nstream\n{content}endstream")
    out, offsets = "%PDF-1.4\n", []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n"
    out += "".join(f"{offset:010} 00000 n \n" for offset in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    return io.BytesIO(out.encode("latin-1"))


def read(*pages):
    return extract_tables(pdf(*pages))


def read_one(*pages):
    found = read(*pages)
    assert len(found) == 1
    return found[0]


def test_simple_table():
    found = read_one(table([HEADING, *ROWS]))
    assert found.certain
    assert found.heading_rows == 1
    assert found.grid == [HEADING, *ROWS]
    assert found.spans == []
    assert found.row_pages == [1, 1, 1]


# Headings


def test_plain_heading_is_accepted_when_a_column_proves_it():
    found = read_one(table([HEADING, *ROWS], bold_rows=0))
    assert found.certain
    assert found.heading_rows == 1


@pytest.mark.parametrize(
    "rows",
    [
        pytest.param([*ROWS, *MORE], id="no heading"),
        pytest.param([["Block", "Warden"], ["Ganga", "Office"], ["Rajiv", "Gate"]], id="all text"),
        pytest.param([["Date", "", "Room"], *ROWS], id="partly empty"),
        pytest.param([["Date", "Slot", "Slot"], *ROWS], id="repeated name"),
        pytest.param([["Exam dates", None, None], HEADING, *ROWS], id="title row"),
        pytest.param(
            [["Date", "Place", None], ["", "Slot", "Room"], *ROWS], id="missed second row"
        ),
        pytest.param([HEADING, ["12 Dec 2026", "Slot A1", "LHC 1"]], id="one row proves nothing"),
    ],
)
def test_unclear_plain_heading_is_uncertain(rows):
    found = read_one(table(rows, bold_rows=0))
    assert found.heading_rows == 0
    assert found.reasons == [tables.NO_HEADING]


@pytest.mark.parametrize(
    "rows",
    [
        pytest.param([*ROWS, *MORE], id="first row of data"),
        pytest.param([["Date", "", "Room"], *ROWS], id="partly empty"),
        pytest.param([["Exam dates", None, None], HEADING, *ROWS], id="title row"),
    ],
)
def test_bold_first_row_is_not_always_a_heading(rows):
    assert read_one(table(rows)).reasons == [tables.NO_HEADING]


@pytest.mark.parametrize(
    "dates",
    [
        ["2 January 2027, 10:00", "5 January 2027", "9 January 2027"],
        ["2nd Jan", "5 January 2027", "9 January 2027"],
        ["02/01/2027", "5.1.2027", "9.1.2027"],
        ["9 am", "10:30 to 12:30", "2 pm to 5 pm"],
    ],
)
def test_date_or_time_above_others_is_data_even_in_bold(dates):
    found = read_one(table([[date, f"Event {date}"[:5]] for date in dates], widths=[200, 100]))
    assert found.reasons == [tables.NO_HEADING]


def test_time_in_a_heading_above_other_data_is_fine():
    rows = [
        ["Date", "Forenoon (09:30-12:30)"],
        ["12 Dec 2026", "Slot A1"],
        ["13 Dec 2026", "Slot B2"],
    ]
    assert read_one(table(rows, widths=[120, 180])).certain


def test_all_bold_table_without_heading_is_uncertain():
    assert read_one(table([*ROWS, *MORE], bold_rows=4)).reasons == [tables.NO_HEADING]


def test_shaded_heading():
    rows = [["Block", "Warden"], ["Ganga", "Office"], ["Rajiv", "Gate"]]
    assert read_one(shade(60, TOP, 240, 20) + table(rows, bold_rows=0)).certain


def test_striped_rows_are_not_a_heading():
    rows = [["Ganga", "Office"], ["Rajiv", "Gate"], ["Kasturba", "Desk"]]
    stripes = shade(60, TOP, 240, 20) + shade(60, TOP + 40, 240, 20)
    assert read_one(stripes + table(rows, bold_rows=0)).reasons == [tables.NO_HEADING]


# Cells


def test_merged_and_empty_cells_are_told_apart():
    rows = [HEADING, ["12 Dec 2026", "Holiday", None], ["13 Dec 2026", "", "LHC 2"]]
    found = read_one(table(rows))
    assert found.certain
    assert found.grid[1:] == [["12 Dec 2026", "Holiday", "Holiday"], ["13 Dec 2026", "", "LHC 2"]]
    assert found.spans == [{"row": 1, "col": 1, "rowspan": 1, "colspan": 2}]


def test_repeated_text_is_not_a_merged_cell():
    rows = [HEADING, ["12 Dec 2026", "Closed 1", "Closed 1"], ["13 Dec 2026", "", ""]]
    found = read_one(table(rows))
    assert found.certain
    assert found.spans == []


def test_wrapped_text_is_joined():
    rows = [
        HEADING,
        ["12 Dec 2026", "Slot A1\nand A2", "LHC 1"],
        ["13 Dec 2026", "Slot B2", "LHC 2"],
    ]
    found = read_one(table(rows, height=30))
    assert found.certain
    assert found.grid[1] == ["12 Dec 2026", "Slot A1 and A2", "LHC 1"]


def test_number_close_to_the_line_stays_in_its_column():
    # "1,000" is 25 pt wide, so it ends 0.5 pt before the line at 300.
    drawn = table([HEADING, ["12 Dec 2026", "", "LHC 1"], ROWS[1]])
    drawn += text(300 - 25.5, TOP + 24, "1,000")
    found = read_one(drawn)
    assert found.certain
    assert found.grid[1] == ["12 Dec 2026", "1,000", "LHC 1"]


@pytest.mark.parametrize("x", [290, 176])
def test_word_across_a_line_is_uncertain(x):
    drawn = table([HEADING, ["12 Dec", "", ""], ["13 Dec", "", "LHC 2"]]) + text(
        x, TOP + 24, "1,000"
    )
    assert tables.WORD_ACROSS in read_one(drawn).reasons


def test_missing_lines_between_rows_are_uncertain():
    joined = ["12 Dec 2026\n13 Dec 2026", "Slot A1\nSlot B2", "LHC 1\nLHC 2"]
    found = read_one(table([HEADING, joined], height=40))
    assert tables.MERGED_ROWS in found.reasons


def test_missing_outer_line_is_uncertain():
    """Without its left border the date column isn't read at all."""
    rows = [["Slot", "Room", "Seat"], ["Slot A1", "LHC 1", "11"], ["Slot B2", "LHC 2", "12"]]
    drawn = table(rows, x=160, widths=[100] * 3)
    for r in range(4):
        drawn += line(60, TOP + 20 * r, 160, TOP + 20 * r)
    assert tables.OPEN_SIDE in read_one(drawn).reasons


def test_sideways_text_is_uncertain():
    drawn = table([HEADING, ["", "Slot A1", "LHC 1"], ROWS[1]])
    drawn += f"BT /R 8 Tf 0 1 -1 0 80 {PAGE_HEIGHT - TOP - 38} Tm (12) Tj ET\n"
    assert tables.UNREADABLE in read_one(drawn).reasons


# Things that aren't tables


@pytest.mark.parametrize(
    "drawing",
    [
        pytest.param(text(60, 100, "Only text here"), id="text only"),
        pytest.param(table([["Read this notice with care"]]), id="box around a paragraph"),
        pytest.param(table([["Name", "Roll number"]]), id="one row"),
        pytest.param(table([["Rules"], ["Keep quiet"], ["No food"]]), id="one column"),
        pytest.param(line(60, 90, 500, 90) + line(60, 95, 500, 95), id="decorative lines"),
        pytest.param(
            "".join(line(60, 100 + 20 * i, 400, 100 + 20 * i) for i in range(4))
            + text(64, 104, "Date")
            + text(200, 104, "Slot"),
            id="only lines between rows",
        ),
        pytest.param("", id="blank page"),
    ],
)
def test_not_a_table(drawing):
    assert read(drawing) == []


def test_scanned_page_has_no_tables():
    with (SAMPLES / "sports-winter-timings-scan.pdf").open("rb") as f:
        assert extract_tables(f) == []


def test_pages_without_tables_do_not_change_page_numbers():
    letterhead = line(60, 50, 500, 50) + text(60, 30, "IIT Roorkee")
    found = read_one(letterhead, letterhead + table([HEADING, *ROWS]), letterhead)
    assert found.pages == [2]
    assert found.row_pages == [2, 2, 2]


def test_two_tables_on_a_page_stay_apart():
    found = read(table([HEADING, *ROWS]) + table([HEADING, *MORE], top=300))
    assert [t.grid for t in found] == [[HEADING, *ROWS], [HEADING, *MORE]]
    assert all(t.certain for t in found)


# Tables that continue on the next page


@pytest.mark.parametrize("repeated", [True, False])
def test_continued_table(repeated):
    rest = [HEADING, *MORE] if repeated else MORE
    found = read_one(at_bottom([HEADING, *ROWS]), table(rest, bold_rows=int(repeated)))
    assert found.certain
    assert found.grid == [HEADING, *ROWS, *MORE]
    assert found.pages == [1, 2]
    assert found.row_pages == [1, 1, 1, 2, 2]


def test_continued_past_a_header_and_page_number():
    def page(number, drawn):
        return text(60, 40, "IIT Roorkee") + drawn + text(280, 810, f"Page {number} of 2")

    found = read_one(page(1, at_bottom([HEADING, *ROWS])), page(2, table(MORE, bold_rows=0)))
    assert found.certain
    assert found.row_pages == [1, 1, 1, 2, 2]


def test_continued_over_three_pages():
    middle = [[f"{day} Jan 2027", "Slot E1", "LHC 5"] for day in range(1, 31)]
    found = read_one(
        at_bottom([HEADING, *ROWS]), at_bottom(middle, bold_rows=0), table(MORE, bold_rows=0)
    )
    assert found.certain
    assert found.grid == [HEADING, *ROWS, *middle, *MORE]
    assert found.row_pages == [1] * 3 + [2] * 30 + [3] * 2


def test_one_row_left_for_the_next_page():
    found = read_one(at_bottom([HEADING, *ROWS]), table(MORE[:1], bold_rows=0))
    assert found.certain
    assert found.grid == [HEADING, *ROWS, MORE[0]]


def test_merged_cell_after_the_page_break_keeps_its_place():
    rest = [HEADING, ["14 Dec 2026", "Holiday 1", None], MORE[1]]
    found = read_one(at_bottom([HEADING, *ROWS]), table(rest))
    assert found.grid[3] == ["14 Dec 2026", "Holiday 1", "Holiday 1"]
    assert found.spans == [{"row": 3, "col": 1, "rowspan": 1, "colspan": 2}]


def test_columns_can_move_a_little_between_pages():
    assert read_one(at_bottom([HEADING, *ROWS]), table([HEADING, *MORE], x=61)).certain


def test_only_the_last_table_on_a_page_continues():
    first = table([["Hall", "Seats"], ["LHC 1", "90"], ["LHC 2", "80"]])
    found = read(first + at_bottom([HEADING, *ROWS]), table(MORE, bold_rows=0))
    assert [t.pages for t in found] == [[1], [1, 2]]
    assert found[1].grid == [HEADING, *ROWS, *MORE]


def test_different_heading_is_a_different_table():
    other = ["Day", "Bus", "Stop"]
    found = read(at_bottom([HEADING, *ROWS]), table([other, *MORE]))
    assert [t.pages for t in found] == [[1], [2]]
    assert found[1].grid[0] == other


@pytest.mark.parametrize(
    "second",
    [
        pytest.param(table([r[:2] for r in MORE], bold_rows=0), id="fewer columns"),
        pytest.param(table(MORE, widths=[150, 90, 120], bold_rows=0), id="other widths"),
        pytest.param(text(60, 60, "Fees") + table(MORE, bold_rows=0), id="text in between"),
        pytest.param(
            table([["Block", "Warden", "Desk"], ["Ganga", "Office", "Gate"]], bold_rows=0),
            id="other kind of data",
        ),
    ],
)
def test_unrelated_table_on_the_next_page_is_not_joined(second):
    first, other = read(at_bottom([HEADING, *ROWS]), second)
    assert first.certain
    assert first.grid == [HEADING, *ROWS]
    assert not other.certain


def test_table_that_ends_mid_page_is_not_joined():
    first, other = read(table([HEADING, *ROWS]), table(MORE, bold_rows=0))
    assert first.certain
    assert tables.MAYBE_CONTINUED in other.reasons


@pytest.mark.parametrize("repeated", [True, False])
def test_row_split_across_pages_is_uncertain(repeated):
    rest = [["", "and A2", ""], *MORE]
    rest = [HEADING, *rest] if repeated else rest
    found = read_one(at_bottom([HEADING, *ROWS]), table(rest, bold_rows=int(repeated)))
    assert found.reasons == [tables.SPLIT_ROW]


def test_doubt_about_one_page_covers_the_whole_table():
    rest = table([HEADING, ["14 Dec", "", ""], MORE[1]]) + text(290, TOP + 24, "1,000")
    found = read_one(at_bottom([HEADING, *ROWS]), rest)
    assert found.pages == [1, 2]
    assert not found.certain


def test_without_pdfplumber_tables_are_not_read(monkeypatch):
    monkeypatch.setitem(sys.modules, "pdfplumber", None)
    assert read(table([HEADING, *ROWS])) is None
