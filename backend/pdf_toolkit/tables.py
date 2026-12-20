"""Read the tables in a PDF that are drawn with lines.

A wrong exam date is worse than none, so a table that fails any check here is
marked uncertain, with the reasons, and must not be shown as data. Tables
without lines are not looked for at all.
"""

import logging
import re
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

# In points (1/72 inch).
RULE_WIDTH = 2  # a filled box thinner than this is a drawn line, not shading
WORD_TOLERANCE = 1  # how far a word may stick out of its cell
COLUMN_TOLERANCE = 2  # how far column lines may move between two pages

DATE = (
    r"\d\s*(st|nd|rd|th)?[\s-]*(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)|\d[/.-]\d+[/.-]\d"
)
TIME = r"\d[:.]\d\d|\d\s*[ap]\.?m"

NO_HEADING = "Could not tell which row is the heading."
IRREGULAR = "The lines do not make a regular grid."
OPEN_SIDE = "Some lines run past the edge of the table."
WORD_ACROSS = "A word is not inside exactly one cell."
UNREADABLE = "Some of the text could not be read."
MERGED_ROWS = "Several rows may have been read as one."
SPLIT_ROW = "A row may be split across two pages."
MAYBE_CONTINUED = "This may be the rest of the table on the page before."


@dataclass
class ExtractedTable:
    """`grid` has the heading rows first, and a merged cell's text in every
    position it covers. `spans` says which cells were merged."""

    pages: list
    grid: list
    heading_rows: int
    spans: list
    row_pages: list
    reasons: list = field(default_factory=list)

    @property
    def certain(self):
        return not self.reasons


@dataclass
class Piece:
    """A table, or the part of one, on a single page."""

    page: int
    columns: list  # x of every column line
    grid: list
    spans: list
    heading_rows: int = 0  # 0 if we can't tell
    reasons: list = field(default_factory=list)
    # The lines of text on the page, as (top, text).
    above: list = field(default_factory=list)
    below: list = field(default_factory=list)
    page_lines: list = field(default_factory=list)
    reaches_bottom: bool = False


def extract_tables(fileobj):
    """The tables of a PDF in order, or None if pdfplumber isn't installed."""
    try:
        import pdfplumber
        import pypdfium2
    except ImportError:
        logger.debug("pdfplumber is not installed; skipping tables.")
        return None

    fileobj.seek(0)
    with pypdfium2.PdfDocument(fileobj.read()) as pdf:
        numbers = [n for n, page in enumerate(pdf, start=1) if _may_have_table(page)]
    if not numbers:
        return []

    pieces = []
    with pdfplumber.open(fileobj, pages=numbers) as pdf:
        for page in pdf.pages:
            pieces.extend(_read_page(page))
            page.close()  # or every page stays in memory
    return join_pieces(pieces)


# Reading one page


def _may_have_table(page):
    """False if nothing drawn on the page has any height, so it has no lines
    down between columns. pdfplumber is slow, and most pages are only text."""
    from pypdfium2.raw import FPDF_PAGEOBJ_PATH

    drawn = page.get_objects(filter=[FPDF_PAGEOBJ_PATH])
    return any(top - bottom > 3 for _, bottom, _, top in (o.get_bounds() for o in drawn))


def _is_shading(obj):
    return (
        obj["object_type"] == "rect"
        and not obj["stroke"]
        and obj["width"] > RULE_WIDTH
        and obj["height"] > RULE_WIDTH
    )


def _read_page(page):
    ruled = page.filter(lambda obj: not _is_shading(obj))
    if not ruled.edges:
        return []
    # Word shades each cell, and the text in it, with boxes whose edges look
    # like extra columns. Only those on a column line drawn elsewhere count.
    rules = {round(e["x0"]) for e in ruled.vertical_edges}
    shading = [r for r in page.rects if _is_shading(r)]
    shading_edges = [
        e
        for e in page.rect_edges
        if e["orientation"] == "v"
        and any(_is_edge_of(e, r) for r in shading)
        and any(abs(e["x0"] - x) <= WORD_TOLERANCE for x in rules)
    ]
    found = ruled.find_tables({"explicit_vertical_lines": shading_edges})
    if not found:
        return []

    words = page.extract_words(return_chars=True)
    page_lines = _lines(words)
    pieces = []
    for table in sorted(found, key=lambda t: (t.bbox[1], t.bbox[0])):
        piece = _read_table(page.page_number, table, words, shading, ruled.edges)
        _, top, _, bottom = table.bbox
        piece.page_lines = page_lines
        piece.above = [line for line in page_lines if line[0] < top]
        piece.below = [line for line in page_lines if line[0] >= bottom - WORD_TOLERANCE]
        floor = min([line[0] for line in piece.below], default=page.bbox[3])
        piece.reaches_bottom = floor - bottom <= page.height / 4
        pieces.append(piece)
    return pieces


def _is_edge_of(edge, rect):
    return edge["top"] == rect["top"] and edge["x0"] in (rect["x0"], rect["x1"])


def _lines(words):
    """Words grouped into lines, as (top, text)."""
    lines = []
    for word in sorted(words, key=lambda w: (w["top"], w["x0"])):
        if lines and word["top"] - lines[-1][0] <= 3:
            lines[-1][1].append(word)
        else:
            lines.append((word["top"], [word]))
    return [
        (top, " ".join(w["text"] for w in sorted(line, key=lambda w: w["x0"])))
        for top, line in lines
    ]


def _positions(values):
    """Sorted values, with those less than a point apart taken as one."""
    positions = []
    for value in sorted(values):
        if not positions or value - positions[-1] > 1:
            positions.append(value)
    return positions


def _nearest(positions, value):
    return min(range(len(positions)), key=lambda i: abs(positions[i] - value))


def _read_table(page_number, table, words, shading, edges):
    xs = _positions(x for cell in table.cells for x in (cell[0], cell[2]))
    ys = _positions(y for cell in table.cells for y in (cell[1], cell[3]))
    height, width = len(ys) - 1, len(xs) - 1
    reasons = []

    left, top, right, bottom = table.bbox
    inside = [
        w
        for w in words
        if w["x1"] > left and w["x0"] < right and top < (w["top"] + w["bottom"]) / 2 < bottom
    ]
    in_cell = [[] for _ in table.cells]
    for word in inside:
        middle = (word["top"] + word["bottom"]) / 2
        homes = [
            i
            for i, (x0, y0, x1, y1) in enumerate(table.cells)
            if x0 - WORD_TOLERANCE <= word["x0"]
            and word["x1"] <= x1 + WORD_TOLERANCE
            and y0 < middle < y1
        ]
        if len(homes) == 1:
            in_cell[homes[0]].append(word)
        else:
            reasons.append(WORD_ACROSS)
        unreadable = "(cid:" in word["text"] or not word["text"].isprintable()
        if unreadable or not all(c["upright"] for c in word["chars"]):
            reasons.append(UNREADABLE)

    grid = [[None] * width for _ in range(height)]
    bold = [[True] * width for _ in range(height)]
    shade = [[None] * width for _ in range(height)]
    line_counts = [[] for _ in range(height)]
    spans = []
    for cell, cell_words in zip(table.cells, in_cell, strict=True):
        x0, y0, x1, y1 = cell
        row, col = _nearest(ys, y0), _nearest(xs, x0)
        rowspan, colspan = _nearest(ys, y1) - row, _nearest(xs, x1) - col
        if rowspan > 1 or colspan > 1:
            spans.append({"row": row, "col": col, "rowspan": rowspan, "colspan": colspan})
        lines = _lines(cell_words)
        if lines and rowspan == 1:
            line_counts[row].append(len(lines))
        for r in range(row, row + rowspan):
            for c in range(col, col + colspan):
                if grid[r][c] is not None:
                    reasons.append(IRREGULAR)
                grid[r][c] = " ".join(text for _, text in lines)
                bold[r][c] = bool(cell_words) and all(_is_bold(w) for w in cell_words)
                shade[r][c] = _shade_at((x0 + x1) / 2, (y0 + y1) / 2, shading)
    if any(text is None for row in grid for text in row):
        reasons.append(IRREGULAR)
        grid = [[text or "" for text in row] for row in grid]
    # With a line missing between rows, every cell holds several lines.
    if any(len(counts) > 1 and min(counts) > 1 for counts in line_counts):
        reasons.append(MERGED_ROWS)
    if _has_open_side(table.bbox, edges):
        reasons.append(OPEN_SIDE)

    piece = Piece(page_number, xs, grid, sorted(spans, key=lambda s: (s["row"], s["col"])))
    piece.reasons = list(dict.fromkeys(reasons))
    piece.heading_rows = find_heading(grid, piece.spans, bold, shade)
    return piece


def _is_bold(word):
    return all(re.search("bold|black|heavy", c["fontname"], re.I) for c in word["chars"])


def _shade_at(x, y, shading):
    """The colour behind a point, or None if it's plain or white."""
    colour = None
    for rect in shading:
        if rect["x0"] <= x <= rect["x1"] and rect["top"] <= y <= rect["bottom"]:
            colour = rect["non_stroking_color"]
    return None if colour is None or set(colour) == {1} else tuple(colour)


def _has_open_side(bbox, edges):
    """True if a line of the table carries on past it, so a column or row at
    its edge has no border and was not read."""
    left, top, right, bottom = bbox

    def runs_past(start, end, low, high):
        touches = start <= high + 1 and end >= low - 1
        return touches and (start < low - 3 or end > high + 3)

    return any(
        top - 1 <= e["top"] <= bottom + 1 and runs_past(e["x0"], e["x1"], left, right)
        if e["orientation"] == "h"
        else left - 1 <= e["x0"] <= right + 1 and runs_past(e["top"], e["bottom"], top, bottom)
        for e in edges
    )


# Finding the heading


def find_heading(grid, spans, bold, shade):
    """How many rows at the top are the heading, or 0 if we can't tell."""
    # A cell merged downwards from the first row says how deep the heading is.
    count = max([s["rowspan"] for s in spans if s["row"] == 0], default=1)
    heading, body = grid[:count], grid[count:]
    if not body or not all(text for row in heading for text in row):
        return 0
    if any(s["row"] < count < s["row"] + s["rowspan"] for s in spans):
        return 0
    # A title over the whole table, or a heading whose second row we missed.
    if any(s["row"] + s["rowspan"] == count and s["colspan"] > 1 for s in spans):
        return 0
    # "19 Dec 2026" above "20 Dec 2026" is data, however it's styled.
    for c in range(len(grid[0])):
        if any(_looks_like(row[c], below[c]) for row in heading for below in body):
            return 0

    shades = {colour for row in shade[:count] for colour in row}
    is_bold = all(all(row) for row in bold[:count]) and not all(bold[count])
    is_shaded = (
        len(shades) == 1
        and None not in shades
        and len(body) > 1
        and not any(set(row) == shades for row in shade[count:])
    )
    if is_bold or is_shaded or _is_plain_heading(heading, body):
        return count
    return 0


def _is_plain_heading(heading, body):
    """A heading in ordinary text needs a column whose data proves it: numbers
    in every row below, like dates, but none in the heading."""
    names = heading[-1]
    if len(body) < 2 or len(set(names)) < len(names):
        return False
    return any(not any(_has_digit(row[c]) for row in heading) for c in _number_columns(body))


def _number_columns(rows):
    """Columns with a number in every row."""
    return [c for c in range(len(rows[0])) if all(_has_digit(row[c]) for row in rows)]


def _has_digit(text):
    return any(char.isdigit() for char in text)


def _looks_like(a, b):
    """Both dates, both times, or both the same mix of numbers and words."""
    if not (_has_digit(a) and _has_digit(b)):
        return False
    return _shape(a) == _shape(b) or any(
        re.search(kind, a, re.I) and re.search(kind, b, re.I) for kind in (DATE, TIME)
    )


def _shape(text):
    """ "19 Dec 2026" and "9 Jan 2027" both become "9 a 9"."""
    return re.sub(r"[^\W\d_]+", "a", re.sub(r"\d+", "9", text))


# Joining tables that continue on the next page


def join_pieces(pieces):
    tables = []
    previous = None
    for piece in pieces:
        joins, reasons = _continues(previous, piece)
        if joins:
            table = tables[-1]
            # A repeated heading is dropped.
            skip = piece.heading_rows
            offset = len(table.grid) - skip
            table.grid += piece.grid[skip:]
            table.row_pages += [piece.page] * (len(piece.grid) - skip)
            table.spans += [
                {**span, "row": span["row"] + offset} for span in piece.spans if span["row"] >= skip
            ]
            table.pages.append(piece.page)
            table.reasons += piece.reasons + reasons
            # The next page is compared with the whole table so far.
            piece.grid = table.grid
            piece.heading_rows = table.heading_rows
        else:
            heading = [] if piece.heading_rows else [NO_HEADING]
            tables.append(
                ExtractedTable(
                    pages=[piece.page],
                    grid=list(piece.grid),
                    heading_rows=piece.heading_rows,
                    spans=list(piece.spans),
                    row_pages=[piece.page] * len(piece.grid),
                    reasons=piece.reasons + heading + reasons,
                )
            )
        previous = piece
    for table in tables:
        table.reasons = list(dict.fromkeys(table.reasons))
    return [
        t
        for t in tables
        if len(t.grid[0]) > 1 and (len(t.grid) > 1 or MAYBE_CONTINUED in t.reasons)
    ]


def _continues(first, second):
    """Whether `second` is the rest of `first`, and any reasons for doubt."""
    if first is None or second.page != first.page + 1:
        return False, []
    if len(first.columns) != len(second.columns) or any(
        abs(a - b) > COLUMN_TOLERANCE for a, b in zip(first.columns, second.columns, strict=True)
    ):
        return False, []
    # Only the page's own header and footer may come between them.
    if not (
        _only_repeated(first.below, second.page_lines)
        and _only_repeated(second.above, first.page_lines)
    ):
        return False, []

    heading = first.grid[: first.heading_rows]
    if second.heading_rows and second.grid[: second.heading_rows] != heading:
        return False, []
    if not (first.heading_rows and first.reaches_bottom):
        return False, [] if second.heading_rows else [MAYBE_CONTINUED]

    body = first.grid[first.heading_rows :]
    rest = second.grid[second.heading_rows :]
    always_filled = [c for c in range(len(body[0])) if all(row[c] for row in body)]
    if not all(rest[0][c] for c in always_filled):
        return True, [SPLIT_ROW]
    if not second.heading_rows:
        numbers = _number_columns(body)
        if not numbers or not set(numbers) <= set(_number_columns(rest)):
            return False, [MAYBE_CONTINUED]
    return True, []


def _only_repeated(lines, other_page):
    """True if every line is at the same height on the other page too, taking
    "Page 1" and "Page 2" as the same."""

    def same(a, b):
        return abs(a[0] - b[0]) <= COLUMN_TOLERANCE and _shape(a[1]) == _shape(b[1])

    return all(any(same(line, other) for other in other_page) for line in lines)
