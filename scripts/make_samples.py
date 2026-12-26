"""Regenerate the made-up notices and forms in samples/.

    pip install fpdf2 pillow pikepdf reportlab
    python scripts/make_samples.py

pikepdf is only used here, to add the structure tags to the tagged sample, to
finish the two forms, to lock the locked one and to name the ligature glyphs. reportlab draws the form with
fields, which fpdf2 can't make.

Everything in these notices and forms is invented. Real notices only go in the
test set if they were already published to all students (see CONTRIBUTING.md).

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
import pypdfium2 as pdfium
from fpdf import FPDF
from fpdf.fonts import FontFace
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from reportlab.lib.pagesizes import A4
from reportlab.lib.rl_accel import fp_str
from reportlab.pdfgen.canvas import Canvas

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "samples"
TABLES = ROOT / "backend" / "tests" / "tables"
TABLE_NOTICES = TABLES / "notices"
TABLE_PDFS = TABLES / "pdfs"
WORD_LABELS = TABLES / "word" / "labels.json"
CREATED = datetime(2026, 12, 1, tzinfo=timezone.utc)
FOOTER = "Sample notice for pdf-toolkit. Made up for testing; not a real notice."
FORM_FOOTER = "Sample form for pdf-toolkit. Made up for testing; not a real form."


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
    def __init__(self, office, footer_text=FOOTER):
        super().__init__(format="A4")
        self.office = office
        self.footer_text = footer_text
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
        # Rounded, so portrait pages keep the line they always had (A4 is a
        # little over 210 mm wide).
        right = round(self.w) - 22
        self.line(22, self.get_y() + 2, right, self.get_y() + 2)
        self.ln(8)

    def footer(self):
        self.set_y(-16)
        self.set_font("Helvetica", "I", 8)
        self.set_text_color(110)
        self.cell(0, 5, self.footer_text, align="L")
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


def save(pdf, name, title, dated, folder=OUT, labelled=True):
    """Writes the notice. It goes in labels.json unless labelled is False, as
    for the forms, which are for filling in, not for measuring tables."""
    pdf.set_title(title)
    pdf.output(folder / name)
    if labelled:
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


DEVANAGARI_FONT = ROOT / "viewer" / "assets" / "hindi" / "NotoSansDevanagari-Regular.ttf"


def scanned_bilingual_notice():
    """An image-only bilingual (Hindi + English) scanned notice."""
    draft = FPDF(format="A4")
    draft.set_margins(20, 18, 20)
    draft.set_auto_page_break(False)
    draft.add_font("Deva", "", str(DEVANAGARI_FONT))
    draft.set_text_shaping(True)
    draft.add_page()

    def bilingual_line(hi, en, size, h, align="C"):
        draft.set_font("Deva", "", size)
        w_hi = draft.get_string_width(hi)
        draft.set_font("Helvetica", "", size)
        w_en = draft.get_string_width(en)
        if align == "C":
            x = draft.l_margin + (draft.epw - w_hi - w_en) / 2
        elif align == "R":
            x = draft.w - draft.r_margin - w_hi - w_en
        else:
            x = draft.l_margin
        old_margin = draft.c_margin
        draft.c_margin = 0
        try:
            draft.set_x(x)
            draft.set_font("Deva", "", size)
            draft.cell(w_hi, h, hi, new_x="RIGHT", new_y="TOP")
            draft.set_font("Helvetica", "", size)
            draft.cell(w_en, h, en, new_x="LMARGIN", new_y="NEXT")
        finally:
            draft.c_margin = old_margin

    draft.set_font("Deva", "", 15)
    draft.cell(0, 8, "भारतीय प्रौद्योगिकी संस्थान रुड़की", align="C", new_x="LMARGIN", new_y="NEXT")
    draft.set_font("Helvetica", "B", 13)
    draft.cell(
        0, 7, "Indian Institute of Technology Roorkee", align="C", new_x="LMARGIN", new_y="NEXT"
    )
    bilingual_line("मुख्य वार्डन कार्यालय", " / Office of the Chief Warden", 11, 7)
    draft.line(20, draft.get_y() + 2, 190, draft.get_y() + 2)
    draft.ln(7)

    draft.set_font("Helvetica", "", 10)
    draft.cell(0, 6, "No. CW/MESS/2026/104", new_x="RIGHT")
    draft.cell(0, 6, "Dated: 8 December 2026", align="R", new_x="LMARGIN", new_y="NEXT")
    draft.ln(5)

    bilingual_line("सूचना", " / NOTICE", 13, 8)
    draft.ln(2)

    draft.set_font("Deva", "", 11)
    hindi_paras = [
        "समस्त छात्रावास निवासियों को सूचित किया जाता है कि शीतकालीन अवकाश के दौरान "
        "भोजनालय छूट के लिए आवेदन पोर्टल 10 दिसम्बर 2026 से खुला रहेगा।",
        "जो विद्यार्थी पाँच दिन या उससे अधिक समय के लिए परिसर से बाहर जा रहे हैं, वे "
        "प्रस्थान से कम से कम दो दिन पहले छात्रावास कार्यालय में आवेदन जमा करें।",
        "शीतकालीन अवकाश के समय भोजनालय सुबह 08:00 से 09:30 तथा रात 19:30 से 21:00 बजे तक खुला रहेगा।",
    ]
    for para in hindi_paras:
        draft.multi_cell(0, 7, para, new_x="LMARGIN", new_y="NEXT")
        draft.ln(2)

    draft.ln(4)
    draft.set_font("Helvetica", "", 11)
    english_paras = [
        "All hostel residents are informed that the mess rebate portal for the winter "
        "vacation will open on 10 December 2026.",
        "Students leaving the campus for five days or more must submit their rebate "
        "application at the bhawan office at least two days before departure.",
        "During the winter break, the dining hall will serve meals from 08:00 to 09:30 "
        "and from 19:30 to 21:00.",
    ]
    for para in english_paras:
        draft.multi_cell(0, 6.5, para, new_x="LMARGIN", new_y="NEXT")
        draft.ln(2)

    draft.ln(8)
    bilingual_line("मुख्य वार्डन", " / Chief Warden", 11, 7, align="R")
    draft.set_y(-18)
    draft.set_font("Helvetica", "I", 8)
    draft.set_text_color(110)
    draft.cell(0, 5, FOOTER, align="L")

    # Rasterize the rendered page so the final sample is a genuine scan (image-only PDF).
    raw_pdf = bytes(draft.output())
    doc = pdfium.PdfDocument(raw_pdf)
    try:
        bitmap = doc[0].render(scale=200 / 72)
        img = bitmap.to_pil().convert("L")
        bitmap.close()
    finally:
        doc.close()

    rng = random.Random(19)
    width, height = img.size
    for _ in range(2500):
        x, y = rng.randrange(width), rng.randrange(height)
        img.putpixel((x, y), rng.randrange(120, 200))
    img = img.rotate(0.6, resample=Image.BICUBIC, fillcolor=255).filter(
        ImageFilter.GaussianBlur(0.5)
    )

    scan = io.BytesIO()
    img.save(scan, format="JPEG", quality=75)

    pdf = FPDF(format="A4")
    pdf.set_creation_date(CREATED)
    pdf.set_creator("scripts/make_samples.py")
    pdf.add_page()
    pdf.image(scan, x=0, y=0, w=210, h=297)
    return save(
        pdf,
        "hostel-mess-bilingual-scan.pdf",
        "Mess rebate and winter schedule (bilingual notice)",
        "2026-12-08",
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


# The radio buttons' export values, and the words printed beside them.
PROGRAMMES = [("UG", "Undergraduate"), ("PG", "Postgraduate"), ("PHD", "PhD")]

# A4 in points, and the notices' 22 mm margin.
PAGE_W, PAGE_H = A4
MARGIN = 62.4


def form_page(c, page, pages, heading):
    """The notices' header and footer, drawn with reportlab."""
    c.setFont("Helvetica-Bold", 13)
    c.drawCentredString(PAGE_W / 2, PAGE_H - 70, "Indian Institute of Technology Roorkee")
    c.setFont("Helvetica", 11)
    c.drawCentredString(PAGE_W / 2, PAGE_H - 87, "Sports Office")
    c.line(MARGIN, PAGE_H - 96, PAGE_W - MARGIN, PAGE_H - 96)
    c.setFont("Helvetica-Bold", 12)
    c.drawCentredString(PAGE_W / 2, PAGE_H - 130, heading.upper())
    c.setFont("Helvetica-Oblique", 8)
    c.setFillGray(0.43)
    c.drawString(MARGIN, 34, FORM_FOOTER)
    c.drawRightString(PAGE_W - MARGIN, 34, f"Page {page} of {pages}")
    c.setFillGray(0)
    c.setFont("Helvetica", 11)


def circle_arcs(size, r, arcs=(0, 1, 2, 3), rotated=False):
    """reportlab's AcroForm.circleArcStream, without its size / 20 scaling.

    reportlab draws a radio button's circles scaled by size / 20, so they're
    only right at its default size of 20. A 14pt button's come out at 70%, in
    the lower-left corner, on top of the full-size circle forceBorder draws on
    the page: readers that show both draw two circles that don't line up. This
    draws them full size, around the button's centre.
    """
    centre = fp_str(size / 2)
    k = fp_str(0.55231 * r)
    r = fp_str(r)
    # Each quarter circle: where it starts, then its Bézier curve.
    quarters = [
        (f"{r} 0", f"{r} {k} {k} {r} 0 {r}"),
        (f"0 {r}", f"-{k} {r} -{r} {k} -{r} 0"),
        (f"-{r} 0", f"-{r} -{k} -{k} -{r} 0 -{r}"),
        (f"0 -{r}", f"{k} -{r} {r} -{k} {r} 0"),
    ]
    turn = "0.7071 0.7071 -0.7071 0.7071" if rotated else "1 0 0 1"
    ops = [f"{turn} {centre} {centre} cm"]
    for quarter, (start, curve) in enumerate(quarters):
        if quarter in arcs:
            if len(ops) == 1:
                ops.append(f"{start} m")
            ops.append(f"{curve} c")
    return "\n".join(ops)


def fillable_form():
    """A form with fields, to fill in with the viewer's fillable prop.

    It has text fields (one of several lines), a check box, radio buttons
    whose export values (UG, PG, PHD) aren't the words beside them, a
    dropdown, a name field with a widget on both pages, a total worked out by
    a calculate script, and an /OpenAction script that fills in the date. The
    viewer never runs the scripts, and a filled-in copy has none.

    Every field has a tooltip (/TU), which is what a screen reader says for it.
    """
    name = "sports-kit-loan-form.pdf"
    title = "Sports kit loan form"
    c = Canvas(str(OUT / name), pagesize=A4, invariant=1)
    c.setTitle(title)
    c.setCreator("scripts/make_samples.py")
    form = c.acroForm
    form.circleArcStream = circle_arcs
    box = {"borderWidth": 1, "forceBorder": True}

    def text(field, tooltip, y, width=300, height=20, flags=""):
        form.textfield(
            name=field,
            tooltip=tooltip,
            x=200,
            y=y,
            width=width,
            height=height,
            fontName="Helvetica",
            fontSize=11,
            fieldFlags=flags,
            maxlen=None,
            **box,
        )

    def label(words, y):
        c.drawString(MARGIN, y + 6, words)

    form_page(c, 1, 2, title)
    c.drawString(
        MARGIN, 680, "Fill in this form to borrow kit from the Sports Office for up to 7 days."
    )
    c.drawString(MARGIN, 664, "Kit is lent for Rs 10 a day, paid when it is returned.")

    label("Name", 620)
    text("name", "Name", 620)
    label("Department", 590)
    text("department", "Department", 590)

    label("Programme", 560)
    for i, (value, words) in enumerate(PROGRAMMES):
        x = 200 + i * 110
        form.radio(
            name="programme",
            tooltip=f"Programme: {words}",
            value=value,
            selected=False,
            x=x,
            y=562,
            size=14,
            fieldFlags="noToggleToOff radio",
            **box,
        )
        c.drawString(x + 20, 566, words)

    label("Kit", 530)
    form.choice(
        name="kit",
        tooltip="Kit",
        value="Football",
        options=["Badminton racket", "Cricket bat", "Football", "Table tennis bat"],
        x=200,
        y=530,
        width=180,
        height=20,
        fontName="Helvetica",
        fontSize=11,
        **box,
    )

    label("Days (1 to 7)", 500)
    text("days", "Days, 1 to 7", 500, width=60)
    label("Total fee (Rs)", 470)
    text("total", "Total fee in rupees, worked out from the days", 470, width=60, flags="readOnly")

    form.checkbox(
        name="agree",
        tooltip="I will return the kit within 7 days, as I received it",
        checked=False,
        x=MARGIN,
        y=432,
        size=14,
        fieldFlags="",
        **box,
    )
    c.drawString(MARGIN + 22, 435, "I will return the kit within 7 days, as I received it.")

    label("Address while on leave, if any", 390)
    text("address", "Address while on leave", 330, height=56, flags="multiline")
    label("Date", 290)
    text("date", "Date", 290, width=120)
    c.showPage()

    form_page(c, 2, 2, "Office copy")
    c.drawString(MARGIN, 680, "Kept at the counter until the kit is returned.")
    label("Name", 640)
    text("name-office", "Name", 640)
    label("Kit returned on", 610)
    text("returned", "Kit returned on", 610, width=120)
    c.showPage()
    c.save()

    with pikepdf.open(OUT / name, allow_overwriting_input=True) as pdf:
        acroform = pdf.Root.AcroForm
        fields = {str(field.T): field for field in acroform.Fields}

        # One name field with a widget on each page, as a form that asks for
        # the name twice would have. Typing on one page fills in both.
        widgets = [fields.pop("name"), fields.pop("name-office")]
        parent = pdf.make_indirect(
            pikepdf.Dictionary(T=pikepdf.String("name"), FT=pikepdf.Name.Tx, Kids=widgets)
        )
        for widget in widgets:
            for key in ("/T", "/FT", "/V", "/Ff"):
                if key in widget:
                    del widget[key]
            widget.Parent = parent
        fields["name"] = parent
        acroform.Fields = pikepdf.Array(fields.values())

        # reportlab puts a radio button's tooltip on the group, but each
        # button needs its own for a screen reader to tell them apart.
        programme = fields["programme"]
        programme.TU = pikepdf.String("Programme")
        for button, (_, words) in zip(programme.Kids, PROGRAMMES, strict=True):
            button.TU = pikepdf.String(f"Programme: {words}")

        # The total is worked out from the days by a calculate script.
        total = fields["total"]
        total.AA = pikepdf.Dictionary(
            C=pikepdf.Dictionary(
                S=pikepdf.Name.JavaScript,
                JS=pikepdf.String('event.value = Number(this.getField("days").value) * 10;'),
            )
        )
        acroform.CO = pikepdf.Array([total])

        # A script that fills in today's date when the file opens.
        pdf.Root.OpenAction = pikepdf.Dictionary(
            S=pikepdf.Name.JavaScript,
            JS=pikepdf.String(
                'this.getField("date").value = util.printd("dd/mm/yyyy", new Date());'
            ),
        )
        pdf.save(OUT / name, deterministic_id=True)
    return {"file": name, "title": title, "date": "2026-12-08", "pageCount": 2, "fillable": True}


def dotted_line(pdf, x1, y, x2):
    with pdf.local_context(dash_pattern={"dash": 0.4, "gap": 1.2}, line_width=0.3):
        pdf.line(x1, y, x2, y)


def write_on(pdf, label, width=0):
    """A label and a dotted line after it to write on, then the next line."""
    pdf.set_font("Helvetica", "", 11)
    pdf.cell(pdf.get_string_width(label) + 2, 9, label)
    end = pdf.l_margin + width if width else pdf.w - pdf.r_margin
    dotted_line(pdf, pdf.get_x(), pdf.get_y() + 7, end)
    pdf.ln(11)


def tick_boxes(pdf, label, options):
    pdf.set_font("Helvetica", "", 11)
    pdf.cell(pdf.get_string_width(label) + 6, 9, label)
    for option in options:
        pdf.rect(pdf.get_x(), pdf.get_y() + 2.5, 4, 4)
        pdf.set_x(pdf.get_x() + 6)
        pdf.cell(pdf.get_string_width(option) + 10, 9, option)
    pdf.ln(11)


def flat_form():
    """A printed form without fields, to fill in with added text and ticks.

    Page 1 has dotted lines to write on and boxes to tick. Page 2 is landscape.
    Page 3 is a landscape page stored sideways in a portrait page and turned
    upright with /Rotate 90, as scanners and some printers save them.
    """
    name = "tour-application-flat.pdf"
    title = "Application for an educational tour"
    pdf = Notice("Office of the Dean of Students' Welfare", footer_text=FORM_FOOTER)
    pdf.add_page()
    pdf.ref_line("DOSW/2026/TOUR/3", "9 December 2026")
    pdf.heading(title)
    pdf.para(
        "Students going on an educational tour in the winter vacation fill in this form and "
        "hand it in at the office by 23 December 2026. Write in capital letters."
    )
    write_on(pdf, "Name of the student")
    write_on(pdf, "Department")
    write_on(pdf, "Year of study", width=70)
    write_on(pdf, "Places to be visited")
    write_on(pdf, "From (date)", width=70)
    write_on(pdf, "To (date)", width=70)
    tick_boxes(pdf, "Travel by", ["Train", "Bus", "Other"])
    tick_boxes(pdf, "Staying in", ["Guest house", "Hostel", "Other"])
    pdf.ln(4)
    write_on(pdf, "Signature of the student", width=120)

    pdf.add_page(orientation="L")
    pdf.heading("Tour plan")
    widths = (25, 40, 60, 60, 68)
    pdf.set_font("Helvetica", "B", 10)
    for width, words in zip(widths, ("Day", "Date", "From", "To", "Staying at"), strict=True):
        pdf.cell(width, 8, words, border="B")
    pdf.ln(12)
    for day in range(1, 7):
        x = pdf.l_margin
        pdf.set_font("Helvetica", "", 10)
        pdf.cell(widths[0], 8, str(day))
        x += widths[0]
        for width in widths[1:]:
            dotted_line(pdf, x + 2, pdf.get_y() + 7, x + width - 4)
            x += width
        pdf.ln(12)

    pdf.add_page(orientation="L")
    pdf.heading("Undertaking")
    pdf.para(
        "I will follow the instructions of the faculty member in charge of the tour, and I "
        "will not leave the group without permission."
    )
    write_on(pdf, "Name of the student", width=200)
    write_on(pdf, "Signature", width=120)
    write_on(pdf, "Date", width=80)
    tick_boxes(pdf, "Parent or guardian informed", ["Yes", "No"])

    entry = save(pdf, name, title, "2026-12-09", labelled=False)
    store_sideways(OUT / name, page=2)
    return {**entry, "fillable": True}


def store_sideways(path, page):
    """Stores a landscape page as a portrait page turned with /Rotate 90.

    It shows the same, but the page's own coordinates run up the screen, which
    is what the viewer has to get right when placing text and ticks on it.
    """
    with pikepdf.open(path, allow_overwriting_input=True) as pdf:
        sideways = pdf.pages[page]
        _, _, width, height = (float(n) for n in sideways.mediabox)
        # Turn the drawing a quarter turn anticlockwise into a portrait page;
        # /Rotate 90 turns it back clockwise on screen.
        sideways.contents_add(
            pdf.make_stream(f"q 0 1 -1 0 {height:g} 0 cm\n".encode()), prepend=True
        )
        sideways.contents_add(pdf.make_stream(b"\nQ"))
        sideways.mediabox = [0, 0, height, width]
        sideways.Rotate = 90
        pdf.save(path, deterministic_id=True)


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
        label="mess-timings-locked",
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


# Stand-ins for the ligatures while fpdf2 lays out the text. They are as wide
# as "fi" and "fl" in Helvetica, so the lines break where they should.
FI, FL = "\u00fd", "\u00ff"


def with_ligatures(text):
    return text.replace("fi", FI).replace("fl", FL)


def ligature_notice():
    """A notice whose "fi" and "fl" are single glyphs, as Word and LaTeX draw
    them. The text read from it has the ligature characters, not the letters.

    fpdf2's built-in fonts can't name those glyphs, so the text is written
    with a stand-in for each and the font's encoding is changed afterwards.
    """
    pdf = Notice("Office of the Dean of Academic Affairs")
    pdf.add_page()
    pdf.ref_line("ACAD/REG/2026/141", "9 December 2026")
    pdf.heading("Late registration for the spring semester")
    paragraphs = [
        "This notification is for students who could not register for the spring semester "
        "2026-27 on the scheduled dates. Late registration will be open for five working "
        "days, from 4 January 2027 to 8 January 2027.",
        "A late fine of Rs. 500 will be charged. Students must bring the fee receipt and a "
        "filled registration form to the academic office between 10:00 and 16:00. The final "
        "list of registered students will be put up on 11 January 2027.",
        "Students whose flight or train was cancelled may ask for the fine to be waived. "
        "They should attach the ticket and an affidavit to the form. No registration will "
        "be accepted after the fifth working day.",
    ]
    for text in paragraphs:
        pdf.para(with_ligatures(text))
    pdf.signature("Dean of Academic Affairs", "IIT Roorkee")
    entry = save(
        pdf,
        "late-registration-ligatures.pdf",
        "Late registration for the spring semester",
        "2026-12-09",
    )
    path = OUT / entry["file"]
    with pikepdf.open(path, allow_overwriting_input=True) as drawn:
        encoding = pikepdf.Dictionary(
            Type=pikepdf.Name.Encoding,
            BaseEncoding=pikepdf.Name.WinAnsiEncoding,
            Differences=[ord(FI), pikepdf.Name("/fi"), ord(FL), pikepdf.Name("/fl")],
        )
        for font in drawn.pages[0].Resources.Font.values():
            if font.BaseFont == pikepdf.Name.Helvetica:
                font.Encoding = encoding
        drawn.save(path, deterministic_id=True)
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


def linked_notice():
    pdf = Notice("Academic Affairs Office")
    pdf.add_page()
    pdf.ref_line("AAO/2026/REG/15", "23 December 2026")
    pdf.heading("Workshop registration notice")

    pdf.set_font("Helvetica", "", 11)

    pdf.cell(
        0, 10, "Visit the registration website",
        link="https://example.com",
        new_x="LMARGIN", new_y="NEXT"
    )

    destination = pdf.add_link()

    pdf.cell(
        0, 10, "See Annexure II",
        link=destination,
        new_x="LMARGIN", new_y="NEXT"
    )

    pdf.cell(
        0, 10, "Unsafe link test",
        link="javascript:void(0)",
        new_x="LMARGIN", new_y="NEXT"
    )

    pdf.add_page()
    pdf.set_y(100)
    pdf.set_link(destination, page=2, y=100)
    pdf.heading("Annexure II")
    pdf.para("Workshop registration instructions.")

    return save(
        pdf,
        "workshop-links.pdf",
        "Workshop registration notice",
        "2026-12-23",
        labelled=False,
    )

def outlined_notice():
    """A handbook with an outline, which a PDF reader shows as a table of
    contents beside the pages: five chapters, most with sections, and one
    section with two more under it."""
    pdf = Notice("Office of the Dean of Students")
    chapters = [
        (
            "Hostel allotment",
            [
                (
                    "Who can apply",
                    (
                        "Every registered student can apply. First-year students are allotted rooms "
                        "after the counselling list is published; others apply on the hostel portal "
                        "between 1 and 10 July."
                    ),
                    [],
                ),
                (
                    "Documents to bring",
                    (
                        "Bring the institute identity card, the fee receipt and one passport-size "
                        "photograph on the day of reporting. Allotment is cancelled if the documents "
                        "are not shown within seven days."
                    ),
                    [],
                ),
            ],
        ),
        (
            "Mess rules",
            [
                (
                    "Meal timings",
                    (
                        "Breakfast is served from 7:30 to 9:30, lunch from 12:30 to 14:30 and dinner "
                        "from 19:30 to 21:30. The mess is closed between meals."
                    ),
                    [],
                ),
                (
                    "Guests and extra meals",
                    (
                        "A guest meal needs a coupon bought before 18:00 the day before. Extra "
                        "items are paid for at the counter on the day."
                    ),
                    [],
                ),
                (
                    "Rebate for absence",
                    (
                        "A student away for five or more days in a row may ask for a rebate on the "
                        "mess bill. The request must reach the mess secretary before leaving."
                    ),
                    [],
                ),
            ],
        ),
        (
            "Leave rules",
            [
                (
                    "Short leave",
                    (
                        "Leave of up to three nights needs the warden's approval on the hostel "
                        "portal at least one day ahead."
                    ),
                    [],
                ),
                (
                    "Long leave",
                    (
                        "Leave of more than three nights needs the warden's approval and a letter "
                        "from a parent or guardian."
                    ),
                    [
                        (
                            "Medical leave",
                            (
                                "A medical certificate from the institute hospital, or from "
                                "the treating doctor, must be shown on return."
                            ),
                        ),
                        (
                            "Home leave",
                            (
                                "The room is not reallotted while a student is on approved home "
                                "leave. The key is left with the warden."
                            ),
                        ),
                    ],
                ),
                (
                    "Leave without permission",
                    (
                        "A student found away without approval is fined Rs. 500 for each night, "
                        "and a repeat is reported to the Dean of Students."
                    ),
                    [],
                ),
            ],
        ),
        (
            "Fees and dues",
            [
                (
                    "Room rent and deposit",
                    (
                        "Room rent is paid with the semester fee. The one-time deposit of Rs. 5,000 "
                        "is returned after the no-dues certificate is issued."
                    ),
                    [],
                ),
                (
                    "Late payment",
                    "A fine of Rs. 100 a week is charged on dues unpaid after the last date.",
                    [],
                ),
            ],
        ),
        (
            "Complaints",
            [
                (
                    "Where to complain",
                    (
                        "Complaints about rooms, the mess or other residents go to the warden. "
                        "If nothing is done in a week, write to the Dean of Students."
                    ),
                    [],
                ),
            ],
        ),
    ]
    for number, (chapter, sections) in enumerate(chapters):
        pdf.add_page()
        if number == 0:
            pdf.ref_line("DOSW/2026/HOS/7", "26 December 2026")
            pdf.heading("Hostel and mess handbook 2026-27")
        pdf.start_section(chapter, level=0)
        pdf.set_font("Helvetica", "B", 14)
        pdf.cell(0, 9, chapter, new_x="LMARGIN", new_y="NEXT")
        pdf.ln(2)
        for name, text, parts in sections:
            pdf.start_section(name, level=1)
            # One size down from the chapter, so the heading levels read in order.
            pdf.set_font("Helvetica", "B", 13)
            pdf.cell(0, 7, name, new_x="LMARGIN", new_y="NEXT")
            pdf.para(text)
            for part, part_text in parts:
                pdf.start_section(part, level=2)
                pdf.set_font("Helvetica", "B", 12)
                pdf.cell(0, 7, part, new_x="LMARGIN", new_y="NEXT")
                pdf.para(part_text)
        if number == len(chapters) - 1:
            pdf.signature("Dean of Students", "IIT Roorkee")
    return save(
        pdf,
        "hostel-mess-handbook.pdf",
        "Hostel and mess handbook 2026-27",
        "2026-12-26",
        labelled=False,
    )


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
        fillable_form(),
        flat_form(),
        scanned_bilingual_notice(),
        locked_notice(),
        ligature_notice(),
        linked_notice(),
        outlined_notice(),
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
