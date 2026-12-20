"""Regenerate the made-up notices in samples/.

    pip install fpdf2 pillow pikepdf
    python scripts/make_samples.py

pikepdf is only used here, to add the structure tags to the tagged sample and
to lock the locked one.

Everything in these notices is invented. Real notices only go in the test set
if they were already published to all students (see CONTRIBUTING.md).

It also draws the notices described in backend/tests/tables/notices/*.json,
which are only for measuring table extraction, into backend/tests/tables/pdfs/,
and writes backend/tests/tables/labels.json with what every table in every
notice really contains. A label is written from the same rows that draw its
table, so the two can't disagree.

The PDFs in backend/tests/tables/word/ were exported from Word by hand, so that
not every table is drawn by fpdf2. They are never rewritten here; their labels,
in word/labels.json, are copied into labels.json.
"""

import io
import json
import random
import re
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import pikepdf
from fpdf import FPDF
from fpdf.fonts import FontFace
from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "samples"
TABLES = ROOT / "backend" / "tests" / "tables"
TABLE_NOTICES = TABLES / "notices"
TABLE_PDFS = TABLES / "pdfs"
WORD_LABELS = TABLES / "word" / "labels.json"
CREATED = datetime(2026, 12, 1, tzinfo=timezone.utc)
FOOTER = "Sample notice for pdf-toolkit. Made up for testing; not a real notice."


@dataclass
class Span:
    """A table cell that covers more than one row or column."""

    text: str
    rowspan: int = 1
    colspan: int = 1


def place(rows):
    """Where each cell of a table drawn from `rows` lands in the full grid.

    Returns {(row, column): text} for every position, and the merged cells as
    a list of {"row", "col", "rowspan", "colspan"}.
    """
    taken, spans = {}, []
    for r, row in enumerate(rows):
        c = 0
        for cell in row:
            cell = cell if isinstance(cell, Span) else Span(cell)
            while (r, c) in taken:
                c += 1
            if cell.rowspan > 1 or cell.colspan > 1:
                spans.append({"row": r, "col": c, "rowspan": cell.rowspan, "colspan": cell.colspan})
            for dr in range(cell.rowspan):
                for dc in range(cell.colspan):
                    taken[(r + dr, c + dc)] = " ".join(cell.text.split())
            c += cell.colspan
    return taken, spans


def expand(rows):
    """The table as a full grid: a merged cell's text is repeated in every
    row and column it covers, and line breaks inside a cell become spaces."""
    taken, _ = place(rows)
    width = max(c for _, c in taken) + 1
    return [[taken.get((r, c), "") for c in range(width)] for r in range(len(rows))]


class Notice(FPDF):
    def __init__(self, office):
        super().__init__(format="A4")
        self.office = office
        self.tables = []
        self.set_margins(22, 20, 22)
        self.set_auto_page_break(True, margin=24)
        self.set_creation_date(CREATED)
        self.set_creator("scripts/make_samples.py")

    def header(self):
        self.set_font("Helvetica", "B", 13)
        self.cell(
            0, 7, "Indian Institute of Technology Roorkee", align="C", new_x="LMARGIN", new_y="NEXT"
        )
        self.set_font("Helvetica", "", 11)
        self.cell(0, 6, self.office, align="C", new_x="LMARGIN", new_y="NEXT")
        self.line(22, self.get_y() + 2, 188, self.get_y() + 2)
        self.ln(8)

    def footer(self):
        self.set_y(-16)
        self.set_font("Helvetica", "I", 8)
        self.set_text_color(110)
        self.cell(0, 5, FOOTER, align="L")
        self.cell(0, 5, f"Page {self.page_no()} of {{nb}}", align="R")
        self.set_text_color(0)

    def ref_line(self, ref, date):
        self.set_font("Helvetica", "", 10)
        self.cell(0, 6, f"No. {ref}", new_x="RIGHT")
        self.cell(0, 6, f"Dated: {date}", align="R", new_x="LMARGIN", new_y="NEXT")
        self.ln(4)

    def heading(self, text):
        self.set_font("Helvetica", "BU", 12)
        self.cell(0, 8, text.upper(), align="C", new_x="LMARGIN", new_y="NEXT")
        self.ln(3)

    def para(self, text):
        self.set_font("Helvetica", "", 11)
        self.multi_cell(0, 6, text, new_x="LMARGIN", new_y="NEXT")
        self.ln(2.5)

    def numbered(self, items):
        self.set_font("Helvetica", "", 11)
        for i, item in enumerate(items, start=1):
            self.cell(8, 6, f"{i}.")
            self.multi_cell(0, 6, item, new_x="LMARGIN", new_y="NEXT")
            self.ln(1)
        self.ln(2)

    def grid(self, rows, widths, label=None, borders="ALL", features=(), heading_rows=1, **kw):
        """Draw a table that fits on the current page, and label it."""
        page = self.page_no()
        self._draw(rows, widths, borders, heading_rows, **kw)
        self._label(label, rows, heading_rows, borders, features, [(page, 0, len(rows))])
        self.ln(4)

    def continued_grid(
        self, label, heading, body, widths, split, repeat_heading, features=(), **kw
    ):
        """Draw a table whose first `split` body rows end the current page and
        whose other rows go on the next, with or without the heading again."""
        page = self.page_no()
        self._draw(heading + body[:split], widths, "ALL", len(heading), **kw)
        self.add_page()
        rest = (heading if repeat_heading else []) + body[split:]
        self._draw(rest, widths, "ALL", len(heading) if repeat_heading else 0, **kw)
        h = len(heading)
        pages = [(page, 0, h + split), (page + 1, h + split, h + len(body))]
        features = [*features, "continued" if repeat_heading else "continued-no-heading"]
        self._label(label, heading + body, h, "ALL", features, pages, repeat_heading)
        self.ln(4)

    def _draw(
        self,
        rows,
        widths,
        borders,
        heading_rows,
        size=10,
        align="LEFT",
        line_height=6,
        heading_style=None,
    ):
        self.set_font("Helvetica", "", size)
        page = self.page_no()
        options = {}
        if heading_style is not None:
            options["headings_style"] = heading_style
        if heading_rows != 1:
            options["num_heading_rows"] = heading_rows
        if heading_rows == 0:
            options["first_row_as_headings"] = False
        if borders != "ALL":
            options["borders_layout"] = borders
        with super().table(
            col_widths=widths, text_align=align, line_height=line_height, **options
        ) as t:
            for row in rows:
                cells = t.row()
                for cell in row:
                    if isinstance(cell, Span):
                        cells.cell(cell.text, rowspan=cell.rowspan, colspan=cell.colspan)
                    else:
                        cells.cell(cell)
        if self.page_no() != page:
            raise RuntimeError(f"A table on page {page} ran onto the next page; make it shorter.")

    def _label(self, label, rows, heading_rows, borders, features, pages, repeated=None):
        if label is None:
            return
        entry = {
            "id": label,
            "pages": sorted({p for p, _, _ in pages}),
            "borders": borders.lower().replace("_", "-"),
            "features": sorted(set(features)),
            "headingRows": heading_rows,
            "rows": expand(rows),
            "spans": place(rows)[1],
            # Which rows of `rows` are drawn on which page.
            "pageRows": [{"page": p, "from": a, "to": b} for p, a, b in pages],
        }
        if repeated is not None:
            entry["headingRepeated"] = repeated
        self.tables.append(entry)

    def box(self, text):
        """A bold paragraph with a line all round it, which is not a table."""
        self.set_font("Helvetica", "B", 11)
        top = self.get_y()
        self.set_x(28)
        self.multi_cell(154, 6, text, new_x="LMARGIN", new_y="NEXT")
        self.rect(25, top - 3, 160, self.get_y() - top + 6)
        self.ln(8)

    def signature(self, name, post):
        self.ln(6)
        self.set_font("Helvetica", "B", 11)
        self.cell(0, 6, name, align="R", new_x="LMARGIN", new_y="NEXT")
        self.set_font("Helvetica", "", 10)
        self.cell(0, 5, post, align="R", new_x="LMARGIN", new_y="NEXT")


# What every notice really contains, for backend/tests/tables/labels.json.
LABELS = []


def save(pdf, name, title, dated, folder=OUT):
    pdf.set_title(title)
    pdf.output(folder / name)
    LABELS.append(
        {
            "file": (folder / name).relative_to(ROOT).as_posix(),
            "pageCount": pdf.pages_count,
            "tables": getattr(pdf, "tables", []),
        }
    )
    return {"file": name, "title": title, "date": dated, "pageCount": pdf.pages_count}


def exam_schedule():
    pdf = Notice("Academic Affairs Office")
    pdf.add_page()
    pdf.ref_line("AAO/2026/EXAM/418", "28 November 2026")
    pdf.heading("End semester examination schedule, autumn semester 2026-27")
    pdf.para(
        "The end semester examinations for all UG and PG courses of the autumn semester "
        "2026-27 will be held from 12 December 2026 to 22 December 2026. Students must "
        "check the slot of every course they are registered for. Clashes, if any, must be "
        "reported to the Academic Affairs Office by 5 December 2026."
    )
    rows = [("Date", "Forenoon (09:30-12:30)", "Afternoon (14:30-17:30)")]
    days = [
        ("12 Dec 2026", "Slot A1, A2", "Slot B1"),
        ("13 Dec 2026", "Slot C1", "Slot D1, D2"),
        ("15 Dec 2026", "Slot E1", "Slot F1"),
        ("16 Dec 2026", "Slot G1, G2", "Slot H1"),
        ("17 Dec 2026", "Slot A3", "Slot B2, B3"),
        ("19 Dec 2026", "Slot C2", "Slot D3"),
        ("20 Dec 2026", "Slot E2, E3", "Slot F2"),
        ("22 Dec 2026", "Slot G3", "Slot H2, H3"),
    ]
    pdf.grid(rows + days, (40, 63, 63), label="exam-slots")
    pdf.heading("Instructions for students")
    pdf.numbered(
        [
            "Carry your institute identity card to every examination. Students without it "
            "will not be allowed into the examination hall.",
            "Report to the examination hall 15 minutes before the start of the examination.",
            "Mobile phones, smart watches and other electronic devices are not allowed inside "
            "the hall, even if switched off.",
            "Students with a medical emergency must inform the course coordinator and submit "
            "a medical certificate within three days of the missed examination.",
            "Seating plans will be put up outside each lecture hall complex one day before "
            "each examination.",
        ]
    )
    pdf.add_page()
    pdf.heading("Make-up examinations")
    pdf.para(
        "Make-up examinations for students who miss an end semester examination for a "
        "genuine reason will be held on 4 and 5 January 2027. Applications with supporting "
        "documents must reach the Academic Affairs Office by 26 December 2026. Late "
        "applications will not be considered."
    )
    pdf.para(
        "Grades for the autumn semester will be visible on the academic portal by "
        "10 January 2027. The spring semester begins on 5 January 2027 with registration "
        "on the same day."
    )
    pdf.signature("Assistant Registrar (Academics)", "For Dean, Academic Affairs")
    return save(
        pdf,
        "exam-schedule-autumn-2026.pdf",
        "End semester examination schedule, autumn 2026-27",
        "2026-11-28",
    )


def hostel_fee():
    pdf = Notice("Office of the Chief Warden")
    pdf.add_page()
    pdf.ref_line("CW/FEE/2026/77", "1 December 2026")
    pdf.heading("Payment of hostel and mess fee for the spring semester")
    pdf.para(
        "All residents of the bhawans are informed that the hostel and mess fee for the "
        "spring semester 2026-27 must be paid online through the institute fee portal. "
        "The last date for payment without fine is 20 December 2026."
    )
    pdf.grid(
        [
            ("Item", "Amount (Rs.)"),
            ("Hostel seat rent", "12,500"),
            ("Mess advance", "24,000"),
            ("Electricity and water", "3,200"),
            ("Bhawan maintenance", "1,800"),
            ("Total", "41,500"),
        ],
        (110, 56),
        label="hostel-fee",
    )
    pdf.para(
        "A late fine of Rs. 100 per day will be charged from 21 December 2026 to "
        "31 December 2026. Residents who have not paid by 31 December 2026 will not be "
        "allotted a room for the spring semester."
    )
    pdf.para(
        "Students who have applied for a fee waiver should wait for the result of their "
        "application before paying. Queries may be sent to the bhawan office."
    )
    pdf.signature("Chief Warden", "IIT Roorkee")
    return save(
        pdf,
        "hostel-fee-spring-2027.pdf",
        "Hostel and mess fee for the spring semester",
        "2026-12-01",
    )


def placement_registration():
    pdf = Notice("Training and Placement Cell")
    pdf.add_page()
    pdf.ref_line("TPC/2026/REG/12", "3 December 2026")
    pdf.heading("Registration for the summer internship season 2027")
    pdf.para(
        "Pre-final year students of B.Tech., B.Arch., Integrated M.Tech. and Integrated "
        "M.Sc. programmes who wish to take part in the summer internship season 2027 must "
        "register on the placement portal."
    )
    pdf.numbered(
        [
            "Registration opens on 8 December 2026 at 10:00 and closes on 18 December 2026 "
            "at 23:59. The portal will not accept registrations after that.",
            "Upload your resume in the format given on the portal. Each student may upload "
            "at most three resumes.",
            "A pre-placement talk on how the season works will be held on 16 December 2026 "
            "at 18:00 in the Convocation Hall. Attendance is compulsory for first-time "
            "registrants.",
            "Online assessments for the first set of companies are expected from 6 January 2027.",
        ]
    )
    pdf.para(
        "Students who registered for the previous season need to update their CGPA and "
        "resume but do not need to register again."
    )
    pdf.signature("Head, Training and Placement", "IIT Roorkee")
    return save(
        pdf,
        "internship-registration-2027.pdf",
        "Registration for the summer internship season 2027",
        "2026-12-03",
    )


def library_rules():
    pdf = Notice("Mahatma Gandhi Central Library")
    pdf.add_page()
    pdf.ref_line("MGCL/2026/GEN/5", "25 November 2026")
    pdf.heading("Library rules and services for students")
    sections = [
        (
            "Membership",
            "All registered students are members of the library. The institute identity "
            "card is the library card. Members must not lend their card to anyone else.",
        ),
        (
            "Borrowing",
            "UG students may borrow four books and PG students six books at a time, each "
            "for fourteen days. A book may be renewed twice if nobody has reserved it. "
            "Reference books, theses and journals cannot be borrowed.",
        ),
        (
            "Overdue books",
            "A fine of Rs. 2 per book per day is charged for overdue books. Members with "
            "unpaid fines cannot borrow more books. Fines must be cleared before the "
            "no-dues certificate is issued at the end of the programme.",
        ),
        (
            "Lost books",
            "A lost book must be replaced with a copy of the same or a later edition, or "
            "paid for at twice its current price, along with any overdue fine.",
        ),
        (
            "Reading halls",
            "The ground floor reading hall is open round the clock during the examination "
            "weeks. Silence must be kept in all reading halls. Food is not allowed beyond "
            "the entrance lobby.",
        ),
        (
            "E-resources",
            "Journals, standards and e-books subscribed by the library can be read from the "
            "campus network, or from outside through the remote access service using the "
            "institute email ID.",
        ),
        (
            "Inter-library loan",
            "Books not in the collection can be requested from other libraries through the "
            "circulation desk. Requests usually take two to three weeks.",
        ),
        (
            "Book suggestions",
            "Students may suggest books for purchase through the form on the library "
            "website. Suggestions are reviewed by the library committee every month.",
        ),
    ]
    for heading, body in sections:
        pdf.set_font("Helvetica", "B", 11)
        pdf.cell(0, 7, heading, new_x="LMARGIN", new_y="NEXT")
        pdf.para(body)
    pdf.signature("Librarian", "Mahatma Gandhi Central Library")
    return save(pdf, "library-rules.pdf", "Library rules and services for students", "2026-11-25")


def scanned_timings():
    """An image-only PDF, like a notice that was printed, signed and scanned."""
    rng = random.Random(7)
    width, height = 1240, 1754  # A4 at 150 dpi
    img = Image.new("L", (width, height), 246)
    draw = ImageDraw.Draw(img)
    big = ImageFont.load_default(size=34)
    body = ImageFont.load_default(size=27)

    y = 130
    for text, font in [
        ("Indian Institute of Technology Roorkee", big),
        ("Sports Section", body),
    ]:
        w = draw.textlength(text, font=font)
        draw.text(((width - w) / 2, y), text, fill=25, font=font)
        y += 52
    draw.line((150, y + 10, width - 150, y + 10), fill=40, width=3)
    y += 60
    draw.text((150, y), "No. SPO/2026/31", fill=30, font=body)
    draw.text((width - 470, y), "Dated: 2 December 2026", fill=30, font=body)
    y += 90
    title = "WINTER TIMINGS OF THE SWIMMING POOL AND GYM"
    w = draw.textlength(title, font=body)
    draw.text(((width - w) / 2, y), title, fill=20, font=body)
    y += 80
    lines = [
        "From 7 December 2026 the sports facilities will follow winter timings:",
        "",
        "    Swimming pool: 07:00 to 09:00 and 16:00 to 19:00",
        "    Gymnasium: 06:00 to 10:00 and 15:00 to 21:30",
        "    Badminton hall: 06:00 to 22:00",
        "",
        "The swimming pool will stay closed on Mondays for cleaning.",
        "Students must carry their identity card and sports membership",
        "card. Guests are not allowed during the winter session.",
        "",
        "These timings remain in force until 28 February 2027.",
    ]
    for line in lines:
        draw.text((150, y), line, fill=30, font=body)
        y += 46
    draw.text((width - 420, y + 120), "Sports Officer", fill=30, font=body)
    draw.text((150, height - 120), FOOTER, fill=90, font=ImageFont.load_default(size=19))

    for _ in range(2500):
        x, y = rng.randrange(width), rng.randrange(height)
        img.putpixel((x, y), rng.randrange(120, 200))
    img = img.rotate(0.7, resample=Image.BICUBIC, fillcolor=246).filter(
        ImageFilter.GaussianBlur(0.6)
    )

    scan = io.BytesIO()
    img.save(scan, format="JPEG", quality=70)

    pdf = FPDF(format="A4")
    pdf.set_creation_date(CREATED)
    pdf.set_creator("scripts/make_samples.py")
    pdf.add_page()
    pdf.image(scan, x=0, y=0, w=210, h=297)
    return save(
        pdf,
        "sports-winter-timings-scan.pdf",
        "Winter timings of the swimming pool and gym",
        "2026-12-02",
    )


# Notices with tables, for measuring table extraction. Each is drawn from a JSON
# file in backend/tests/tables/notices/. Between them they cover tables without
# borders or with only some lines, merged cells, cells of several lines, two
# tables on a page, tables that continue on the next page with and without
# their heading repeated, and notices with no table at all.
#
# A notice file has the notice's title, office, ref, dated, heading and
# signature, and a list of blocks, each one of:
#   {"para": text}, {"numbered": [text, ...]}, {"box": text} (a paragraph in a
#   box, which is not a table), or {"table": {...}}.
# A table has a label (its id in labels.json), widths in mm and rows. A cell is
# text ("\n" breaks the line) or {"text", "rowspan", "colspan"} for a merged
# cell, which is left out of the rows below or beside it that it covers.
# Optional: headingRows (default 1), borders (an fpdf2 TableBordersLayout,
# default ALL), features (tags for the results table), size, align,
# headingStyle ("shaded"), and breakAfterRow with repeatHeading for a table
# that ends the page after that many body rows and continues on the next.

SHADED = FontFace(emphasis="BOLD", fill_color=(220, 220, 220))


def table_notice(path):
    spec = json.loads(path.read_text(encoding="utf-8"))
    pdf = Notice(spec["office"])
    pdf.add_page()
    pdf.ref_line(spec["ref"], spec["dated"])
    pdf.heading(spec["heading"])
    for block in spec["blocks"]:
        ((kind, value),) = block.items()
        if kind == "para":
            pdf.para(value)
        elif kind == "numbered":
            pdf.numbered(value)
        elif kind == "box":
            pdf.box(value)
        elif kind == "table":
            draw_table(pdf, value)
        else:
            raise ValueError(f"{path.name}: unknown block {kind!r}")
    pdf.signature(spec["signature"]["name"], spec["signature"]["post"])
    return save(pdf, f"{path.stem}.pdf", spec["title"], None, folder=TABLE_PDFS)


def draw_table(pdf, spec):
    rows = [[c if isinstance(c, str) else Span(**c) for c in row] for row in spec["rows"]]
    heading_rows = spec.get("headingRows", 1)
    features = spec.get("features", ())
    options = {}
    if "size" in spec:
        options["size"] = spec["size"]
    if "align" in spec:
        options["align"] = tuple(spec["align"])
    if spec.get("headingStyle") == "shaded":
        options["heading_style"] = SHADED
    if "breakAfterRow" in spec:
        pdf.continued_grid(
            spec["label"],
            rows[:heading_rows],
            rows[heading_rows:],
            spec["widths"],
            spec["breakAfterRow"],
            spec["repeatHeading"],
            features,
            **options,
        )
    else:
        pdf.grid(
            rows,
            spec["widths"],
            label=spec["label"],
            borders=spec.get("borders", "ALL"),
            features=features,
            heading_rows=heading_rows,
            **options,
        )


def write_labels():
    tables = sum(len(doc["tables"]) for doc in LABELS)
    labels = {
        "about": (
            "What every table in the sample notices really contains, written by "
            "scripts/make_samples.py. `file` is relative to the repo. `rows` is the whole "
            "table, heading rows first; a merged cell's text is repeated in every row and "
            "column it covers, and `spans` says which cells were merged (row and col of "
            "the top left one, counted from 0). `pageRows` says which rows are drawn on "
            "which page. A notice with no tables has an empty list."
        ),
        "tableCount": tables,
        "documents": LABELS,
    }
    write_json(TABLES / "labels.json", labels)
    return tables


def write_json(path, data):
    """Indented JSON, with each table row and other short list on one line."""
    inline = {}

    def mark(value):
        key = f"@@{len(inline)}@@"
        inline[key] = json.dumps(value, ensure_ascii=False)
        return key

    for doc in data["documents"]:
        for table in doc["tables"]:
            for key in ("pages", "features"):
                table[key] = mark(table[key])
            for key in ("rows", "spans", "pageRows"):
                table[key] = [mark(item) for item in table[key]]
    text = json.dumps(data, indent=2, ensure_ascii=False)
    for key, value in inline.items():
        text = text.replace(f'"{key}"', value)
    path.write_text(text + "\n", encoding="utf-8", newline="\n")


def two_column_notice():
    """Plain text in two columns, untagged, like a newsletter-style circular.

    Both columns use the same font and line height, so their lines sit on the
    same baselines. A screen reader must still read the left column first, and
    must not mistake the two columns for a table.
    """
    pdf = Notice("Office of the Dean of Students' Welfare")
    pdf.add_page()
    pdf.ref_line("DOSW/2026/CIR/31", "5 December 2026")
    pdf.heading("Guidelines for the winter vacation")
    left = (
        "Students who are leaving the campus for the winter vacation must lock their "
        "rooms and hand the keys to the bhawan office before they leave. Rooms left "
        "unlocked will be locked by the bhawan staff, and the keys can be collected "
        "from the office after the vacation. Electrical appliances such as heaters "
        "and kettles must be switched off and unplugged. Students staying on the "
        "campus must register at the bhawan office by 15 December 2026, so that the "
        "mess can plan the number of meals."
    )
    right = (
        "The central library, the student activity centre and the sports complex "
        "will stay open during the vacation with shorter timings, which will be put "
        "up on the notice boards. The hospital will run as usual. Students travelling "
        "by the institute buses to the railway station should book their seats at "
        "the transport office at least two days before. Any damage found in a room "
        "after the vacation will be charged to the student who was allotted it."
    )
    pdf.set_font("Helvetica", "", 11)
    top = pdf.get_y()
    pdf.set_xy(22, top)
    pdf.multi_cell(78, 6, left, new_x="LMARGIN", new_y="NEXT")
    left_end = pdf.get_y()
    pdf.set_xy(110, top)
    pdf.multi_cell(78, 6, right, new_x="LMARGIN", new_y="NEXT")
    pdf.set_y(max(left_end, pdf.get_y()) + 4)
    pdf.para("We wish everyone a safe journey and a happy new year.")
    pdf.signature("Dean of Students' Welfare", "IIT Roorkee")
    return save(
        pdf, "winter-vacation-two-columns.pdf", "Guidelines for the winter vacation", "2026-12-05"
    )


# A text object in a content stream that draws some text.
TEXT_OBJECT = re.compile(rb"BT\b(?:(?!\bET\b).)*?\bT[jJ]\b(?:(?!\bET\b).)*?\bET\b", re.S)


class Tagger:
    """Records which structure element each piece of text drawn belongs to.

    fpdf2 can't write a structure tree with headings, lists and tables, so
    tag_pdf() adds one afterwards from what this recorded.
    """

    def __init__(self, pdf):
        self.pdf = pdf
        self.root = {"role": "Document", "children": []}
        self.stack = [self.root]

    def _count(self):
        return len(TEXT_OBJECT.findall(bytes(self.pdf.pages[self.pdf.page].contents)))

    @contextmanager
    def group(self, role):
        node = {"role": role, "children": []}
        self.stack[-1]["children"].append(node)
        self.stack.append(node)
        yield
        self.stack.pop()

    @contextmanager
    def leaf(self, role):
        before = self._count()
        yield
        objects = list(range(before, self._count()))
        self.stack[-1]["children"].append({"role": role, "objects": objects})


def tag_pdf(path, tree, lang="en-IN"):
    """Wraps the recorded text in marked content and adds the structure tree."""
    with pikepdf.open(path, allow_overwriting_input=True) as pdf:
        page = pdf.pages[0]
        owner = {}

        def collect(node):
            for obj in node.get("objects", []):
                owner[obj] = node
            for child in node.get("children", []):
                collect(child)

        collect(tree)

        # Number the tagged text objects in the order they're drawn.
        ops = pikepdf.parse_content_stream(page)
        out, text_object, mcid, pending = [], 0, 0, None
        mcids = {}
        for operands, operator in ops:
            name = str(operator)
            if name == "BT":
                pending = [(operands, operator)]
                continue
            if pending is not None:
                pending.append((operands, operator))
                if name != "ET":
                    continue
                draws_text = any(str(op) in ("Tj", "TJ") for _, op in pending)
                node = owner.get(text_object) if draws_text else None
                if node is not None:
                    out.append(
                        (
                            [pikepdf.Name("/Span"), pikepdf.Dictionary(MCID=mcid)],
                            pikepdf.Operator("BDC"),
                        )
                    )
                    out.extend(pending)
                    out.append(([], pikepdf.Operator("EMC")))
                    mcids.setdefault(id(node), []).append(mcid)
                    mcid += 1
                else:
                    out.extend(pending)
                if draws_text:
                    text_object += 1
                pending = None
                continue
            out.append((operands, operator))
        page.Contents = pdf.make_stream(pikepdf.unparse_content_stream(out))

        root = pdf.make_indirect(pikepdf.Dictionary(Type=pikepdf.Name.StructTreeRoot))
        parent_tree = [None] * mcid

        def build(node, parent):
            elem = pdf.make_indirect(
                pikepdf.Dictionary(
                    Type=pikepdf.Name.StructElem,
                    S=pikepdf.Name("/" + node["role"]),
                    P=parent,
                    Pg=page.obj,
                )
            )
            kids = []
            for m in mcids.get(id(node), []):
                kids.append(m)
                parent_tree[m] = elem
            for child in node.get("children", []):
                kids.append(build(child, elem))
            elem.K = pikepdf.Array(kids)
            return elem

        document = build(tree, root)
        root.K = pikepdf.Array([document])
        root.ParentTree = pdf.make_indirect(
            pikepdf.Dictionary(Nums=pikepdf.Array([0, pikepdf.Array(parent_tree)]))
        )
        root.ParentTreeNextKey = 1
        page.obj.StructParents = 0
        pdf.Root.StructTreeRoot = root
        pdf.Root.MarkInfo = pikepdf.Dictionary(Marked=True)
        pdf.Root.Lang = pikepdf.String(lang)
        pdf.save(path, deterministic_id=True)


def tagged_notice():
    """A tagged PDF: headings, a table and a list are in its structure tree."""
    pdf = Notice("Office of the Chief Warden, Rajendra Bhawan")
    pdf.add_page()
    tags = Tagger(pdf)
    pdf.ref_line("RJB/2026/EV/9", "6 December 2026")

    with tags.leaf("H1"):
        pdf.heading("Bhawan day 2026")
    with tags.leaf("P"):
        pdf.para(
            "Rajendra Bhawan day will be held on Saturday, 19 December 2026. All residents "
            "and their guests are invited. The programme for the evening is given below."
        )

    with tags.leaf("H2"):
        pdf.set_font("Helvetica", "B", 11)
        pdf.cell(0, 8, "Programme", new_x="LMARGIN", new_y="NEXT")
    widths = (30, 80, 56)
    rows = [
        ("Time", "Event", "Venue"),
        ("17:00", "Opening and welcome", "Bhawan lawns"),
        ("17:30", "Quiz for first year students", "Common room"),
        ("19:00", "Cultural programme", "Bhawan lawns"),
        ("20:30", "Dinner", "Bhawan mess"),
    ]
    # Drawn cell by cell to tag it, so label it here for labels.json.
    pdf.tables = [
        {
            "id": "bhawan-day-programme",
            "pages": [1],
            "borders": "all",
            "features": [],
            "headingRows": 1,
            "rows": [list(row) for row in rows],
            "spans": [],
            "pageRows": [{"page": 1, "from": 0, "to": len(rows)}],
        }
    ]
    with tags.group("Table"):
        for r, row in enumerate(rows):
            with tags.group("TR"):
                pdf.set_font("Helvetica", "B" if r == 0 else "", 10)
                for c, (width, text) in enumerate(zip(widths, row, strict=True)):
                    with tags.leaf("TH" if r == 0 else "TD"):
                        last = c == len(row) - 1
                        pdf.cell(
                            width,
                            7,
                            text,
                            border=1,
                            new_x="LMARGIN" if last else "RIGHT",
                            new_y="NEXT" if last else "TOP",
                        )
    pdf.ln(4)

    with tags.leaf("H2"):
        pdf.set_font("Helvetica", "B", 11)
        pdf.cell(0, 8, "Please note", new_x="LMARGIN", new_y="NEXT")
    notes = [
        "Guests must leave the bhawan by 22:30.",
        "Entry to the dinner is by coupon, which residents can collect from the office.",
        "Volunteers for the evening should meet the cultural secretary on 15 December.",
    ]
    pdf.set_font("Helvetica", "", 11)
    with tags.group("L"):
        for i, note in enumerate(notes, start=1):
            with tags.leaf("LI"):
                pdf.cell(8, 6, f"{i}.")
                pdf.multi_cell(0, 6, note, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)
    with tags.leaf("P"):
        pdf.signature("Chief Warden", "Rajendra Bhawan")

    entry = save(pdf, "bhawan-day-tagged.pdf", "Bhawan day 2026", "2026-12-06")
    tag_pdf(OUT / entry["file"], tags.root)
    return entry


def locked_notice():
    """A notice locked against editing, as "restrict editing" in Acrobat or
    "Protect document" in Word saves it: an owner password, no password to
    open, and AES-256 encryption. It should be read like any other notice.

    The encryption uses a random key, so the file's bytes differ on every run.
    """
    pdf = Notice("Office of the Dean of Students' Welfare")
    pdf.add_page()
    pdf.ref_line("DOSW/MESS/2026/58", "7 December 2026")
    pdf.heading("Mess timings during the end semester examinations")
    pdf.para(
        "All residents are informed that the bhawan messes will follow the timings below "
        "from 12 December 2026 to 22 December 2026, so that students with a forenoon "
        "paper can have breakfast before leaving for the examination hall."
    )
    pdf.grid(
        [
            ("Meal", "Timing"),
            ("Breakfast", "07:00 to 09:00"),
            ("Lunch", "12:30 to 14:15"),
            ("Evening snacks", "17:30 to 18:15"),
            ("Dinner", "19:30 to 21:30"),
        ],
        (80, 86),
    )
    pdf.para(
        "Packed lunch will be given on request to students who have papers in both "
        "sessions on the same day. The request must reach the mess manager by 20:00 on "
        "the previous day."
    )
    pdf.signature("Dean of Students' Welfare", "IIT Roorkee")
    entry = save(
        pdf,
        "mess-timings-locked.pdf",
        "Mess timings during the end semester examinations",
        "2026-12-07",
    )
    path = OUT / entry["file"]
    with pikepdf.open(path, allow_overwriting_input=True) as locked:
        locked.save(
            path,
            encryption=pikepdf.Encryption(
                owner="not-needed-to-read",
                user="",
                R=6,
                allow=pikepdf.Permissions(modify_other=False, modify_annotation=False),
            ),
        )
    return entry


def save_to(pdf, directory, name, title):
    pdf.set_title(title)
    pdf.output(directory / name)


def make_compare_pairs():
    compare_dir = OUT / "compare"
    compare_dir.mkdir(exist_ok=True)
    pairs = []

    def build_pair(pair_id, label, expected_changes, make_old, make_new):
        old_name = f"{pair_id}-old.pdf"
        new_name = f"{pair_id}-new.pdf"
        save_to(make_old(), compare_dir, old_name, f"{label} (Old)")
        save_to(make_new(), compare_dir, new_name, f"{label} (New)")
        pairs.append(
            {
                "id": pair_id,
                "label": label,
                "oldFile": f"compare/{old_name}",
                "newFile": f"compare/{new_name}",
                "expectedChanges": expected_changes,
            }
        )

    # 1. Date change
    def date_notice(deadline):
        pdf = Notice("Office of the Chief Warden")
        pdf.add_page()
        pdf.ref_line("CW/FEE/2026/77", "1 December 2026")
        pdf.heading("Hostel fee payment deadline")
        pdf.para(
            f"All residents must pay the hostel and mess fee online by {deadline}. "
            "Late payments will attract a fine of Rs. 100 per day."
        )
        pdf.signature("Chief Warden", "IIT Roorkee")
        return pdf

    build_pair(
        "date-change",
        "Changed deadline date",
        1,
        lambda: date_notice("20 December 2026"),
        lambda: date_notice("24 December 2026"),
    )

    # 2. Table row change
    def fee_table_notice(mess_amount):
        pdf = Notice("Office of the Chief Warden")
        pdf.add_page()
        pdf.ref_line("CW/FEE/2026/80", "2 December 2026")
        pdf.heading("Revised hostel and mess charges")
        pdf.grid(
            [
                ("Item", "Amount (Rs.)"),
                ("Hostel seat rent", "12,500"),
                ("Mess advance", mess_amount),
                ("Electricity and water", "3,200"),
            ],
            (110, 56),
        )
        pdf.signature("Chief Warden", "IIT Roorkee")
        return pdf

    build_pair(
        "table-row-change",
        "Changed table row",
        1,
        lambda: fee_table_notice("24,000"),
        lambda: fee_table_notice("26,500"),
    )

    # 3. Removed paragraph
    def rules_notice(include_guest_rule):
        pdf = Notice("Mahatma Gandhi Central Library")
        pdf.add_page()
        pdf.ref_line("MGCL/2026/GEN/9", "3 December 2026")
        pdf.heading("Reading hall rules")
        pdf.para("The ground floor reading hall is open round the clock during examination weeks.")
        if include_guest_rule:
            pdf.para("External visitors are not permitted inside the reading hall after 20:00.")
        pdf.para("Silence must be kept in all reading halls at all times.")
        pdf.signature("Librarian", "IIT Roorkee")
        return pdf

    build_pair(
        "removed-paragraph",
        "Removed paragraph",
        1,
        lambda: rules_notice(True),
        lambda: rules_notice(False),
    )

    # 4. Text that only moved to the next page (0 real changes)
    def moved_notice(split_before_second):
        pdf = Notice("Academic Affairs Office")
        pdf.add_page()
        pdf.ref_line("AAO/2026/12", "4 December 2026")
        pdf.heading("Course registration instructions")
        pdf.para("Students must verify their registered courses on the academic portal.")
        if split_before_second:
            pdf.add_page()
        pdf.para("Any discrepancy must be reported to the department office before Friday.")
        pdf.signature("Assistant Registrar", "IIT Roorkee")
        return pdf

    build_pair(
        "moved-text",
        "Paragraph moved to next page (no real change)",
        0,
        lambda: moved_notice(False),
        lambda: moved_notice(True),
    )

    # 5. No change at all (0 real changes)
    build_pair(
        "no-change",
        "Identical notices (no change)",
        0,
        lambda: date_notice("20 December 2026"),
        lambda: date_notice("20 December 2026"),
    )

    (compare_dir / "manifest.json").write_text(json.dumps(pairs, indent=2) + "\n")
    print(f"Generated {len(pairs)} comparison pairs in {compare_dir}")


def main():
    OUT.mkdir(exist_ok=True)
    TABLE_PDFS.mkdir(parents=True, exist_ok=True)
    notices = [
        exam_schedule(),
        hostel_fee(),
        placement_registration(),
        library_rules(),
        scanned_timings(),
        two_column_notice(),
        tagged_notice(),
        locked_notice(),
    ]
    for i, notice in enumerate(notices, start=1):
        notice["id"] = i
    (OUT / "index.json").write_text(json.dumps(notices, indent=2) + "\n", newline="\n")
    for notice in notices:
        print(f"{notice['file']}: {notice['pageCount']} page(s)")
    make_compare_pairs()

    files = sorted(TABLE_NOTICES.glob("*.json"))
    for path in files:
        table_notice(path)
    LABELS.extend(json.loads(WORD_LABELS.read_text(encoding="utf-8"))["documents"])
    tables = write_labels()
    print(f"{TABLE_PDFS.relative_to(ROOT).as_posix()}: {len(files)} notices")
    print(f"{tables} labelled tables in all")


if __name__ == "__main__":
    main()
