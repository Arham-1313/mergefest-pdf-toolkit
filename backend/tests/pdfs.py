"""Build made-up PDFs for the extraction tests, so no real notice is committed.

Each page is described by a small spec and drawn with pypdf alone. Scanned
pages are a picture of the notice; when Pillow is installed the picture has
real lettering that Tesseract can read, otherwise it is a blank sheet (the
tests fake OCR, so they don't need the lettering).

To write the PDFs to a folder, e.g. to try them with add_pdfs (the pages of
ocr-rule-pages.pdf are RULE_PAGES, in order):

    python tests/pdfs.py ../pdfs-for-76
"""

import io
import sys
import zlib
from dataclasses import dataclass, field
from pathlib import Path

from pypdf import PdfWriter
from pypdf.generic import (
    ArrayObject,
    DecodedStreamObject,
    DictionaryObject,
    NameObject,
    NumberObject,
    StreamObject,
)

# A4 in PDF points, and the size scans are drawn at (150 dpi).
WIDTH, HEIGHT = 595, 842
SCAN_SIZE = (1240, 1754)
FOOTER = "Sample notice for pdf-toolkit. Made up for testing; not a real notice."


@dataclass
class TextPage:
    """A page with a real text layer, like one exported from a word processor.

    `images` are (x, y, width, height) boxes in points, from the bottom left,
    filled with a picture: a logo, a seal, or a letterhead behind the text.
    """

    lines: list
    images: list = field(default_factory=list)


@dataclass
class ScanPage:
    """A scanned page: a picture of `lines`, plus any `overlay` text typed on top.

    The overlay is what a signing tool or a scanner adds as real text, such as
    "Digitally signed by ...", a page number or a header. The overlay is
    typed at the bottom right, the header across the top.
    """

    lines: list
    overlay: list = field(default_factory=list)
    header: list = field(default_factory=list)


@dataclass
class BrokenPage:
    """A page pypdf can't read: it has a content stream with a filter pypdf
    doesn't support. Viewers skip that stream and still draw the rest of the
    page, which is `inner` (a scan by default, so OCR can still read it)."""

    inner: object = None


def build_pdf(pages, title=None):
    """The bytes of a PDF with one page per spec in `pages`."""
    writer = PdfWriter()
    font = writer._add_object(
        DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
                NameObject("/Encoding"): NameObject("/WinAnsiEncoding"),
            }
        )
    )
    for spec in pages:
        _add_page(writer, font, spec)
    if title:
        writer.add_metadata({"/Title": title})
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _add_page(writer, font, spec):
    page = writer.add_blank_page(WIDTH, HEIGHT)
    resources = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
    page[NameObject("/Resources")] = resources

    broken = isinstance(spec, BrokenPage)
    if broken:
        spec = spec.inner or ScanPage(["This page was scanned.", "Its text is in the picture."])

    streams = []
    if isinstance(spec, TextPage):
        streams.extend(
            _draw_images(writer, resources, [_logo_image()] * len(spec.images), spec.images)
        )
        # Start the text below any logo at the top of the page.
        top = min([y - 20 for _x, y, _w, _h in spec.images if y > 500] + [770])
        placed = [(72, top - 18 * i, 12, line) for i, line in enumerate(spec.lines)]
        streams.append(_text_ops(placed))
    elif isinstance(spec, ScanPage):
        box = (0, 0, WIDTH, HEIGHT)
        streams.extend(_draw_images(writer, resources, [_scan_image(spec.lines)], [box]))
        if spec.header:
            streams.append(
                _text_ops([(72, 825 - 11 * i, 8, line) for i, line in enumerate(spec.header)])
            )
        if spec.overlay:
            streams.append(
                _text_ops([(330, 60 - 11 * i, 8, line) for i, line in enumerate(spec.overlay)])
            )
    else:
        raise TypeError(f"Not a page spec: {spec!r}")

    contents = []
    for data in streams:
        stream = DecodedStreamObject()
        stream.set_data(data)
        contents.append(writer._add_object(stream))
    if broken:
        bad = StreamObject()
        bad._data = b"BT ET"
        bad[NameObject("/Filter")] = NameObject("/NoSuchDecode")
        contents.append(writer._add_object(bad))
    page[NameObject("/Contents")] = contents[0] if len(contents) == 1 else ArrayObject(contents)


def _draw_images(writer, resources, images, boxes):
    """Add the image XObjects to the page's resources and return the
    operators that draw each one in its (x, y, width, height) box."""
    xobjects = resources.setdefault(NameObject("/XObject"), DictionaryObject())
    ops = []
    for n, (image, (x, y, w, h)) in enumerate(zip(images, boxes, strict=True), start=1):
        xobjects[NameObject(f"/Im{n}")] = writer._add_object(image)
        ops.append(f"q {w} 0 0 {h} {x} {y} cm /Im{n} Do Q".encode())
    return ops


def _text_ops(placed):
    """Content stream operators that write each (x, y, size, text) in Helvetica."""
    ops = ["BT"]
    for x, y, size, text in placed:
        escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        ops.append(f"/F1 {size} Tf 1 0 0 1 {x} {y} Tm ({escaped}) Tj")
    ops.append("ET")
    return "\n".join(ops).encode("cp1252")


def _scan_image(lines):
    """A grey image XObject of the lines, drawn like a printed notice."""
    width, height = SCAN_SIZE
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        pixels = bytes([246]) * (width * height)
    else:
        img = Image.new("L", SCAN_SIZE, 246)
        draw = ImageDraw.Draw(img)
        font = ImageFont.load_default(size=27)
        y = 150
        for line in lines:
            draw.text((150, y), line, fill=30, font=font)
            y += 46
        draw.text((150, height - 120), FOOTER, fill=90, font=ImageFont.load_default(size=19))
        pixels = img.tobytes()
    return _gray_image(pixels, width, height)


def _logo_image():
    """A small grey picture with a ring in it, standing in for a logo or seal."""
    size = 120
    pixels = bytearray()
    for y in range(size):
        for x in range(size):
            r = ((x - 60) ** 2 + (y - 60) ** 2) ** 0.5
            pixels.append(60 if 40 < r < 52 else 235)
    return _gray_image(bytes(pixels), size, size)


def _gray_image(pixels, width, height):
    image = StreamObject()
    image._data = zlib.compress(pixels)
    image.update(
        {
            NameObject("/Type"): NameObject("/XObject"),
            NameObject("/Subtype"): NameObject("/Image"),
            NameObject("/Width"): NumberObject(width),
            NameObject("/Height"): NumberObject(height),
            NameObject("/ColorSpace"): NameObject("/DeviceGray"),
            NameObject("/BitsPerComponent"): NumberObject(8),
            NameObject("/Filter"): NameObject("/FlateDecode"),
        }
    )
    return image


# The PDFs the issue's evidence is about.

FEE_LINES = [
    "Indian Institute of Technology Roorkee",
    "Office of the Dean of Students Welfare",
    "No. DOSW/2026/88          Dated: 9 December 2026",
    "",
    "REVISED DATES FOR THE COMMON ROOM BOOKING",
    "",
    "Clubs may book the common room of the Students Activity",
    "Centre from 4 January 2027 through the club portal.",
    "Bookings close two days before the event.",
]

STAMP = [
    "Digitally signed by Assistant Registrar",
    "Date: 2026.12.09 16:42:10 +05:30",
]


def one_broken_page():
    """Three pages; pypdf can't read the middle one, which is a scan."""
    return build_pdf(
        [
            TextPage(["Hostel night canteen timings", "Open from 22:00 to 02:00 on all days."]),
            BrokenPage(ScanPage(["Annexure: canteen menu", "Maggi, parathas, tea and coffee."])),
            TextPage(["Payments by UPI only.", "Complaints to the bhawan secretary."]),
        ],
        title="Night canteen timings with a broken page",
    )


def stamped_scan():
    """A one-page scan with a digital signature stamp typed on top as text."""
    return build_pdf(
        [ScanPage(FEE_LINES, overlay=STAMP)],
        title="Common room booking, signed scan",
    )


# Pages for showing when OCR runs on a page that already has some text.
# Each is (name, page, whether OCR should run on it). Scans with a little text
# typed on top should go through OCR; short notices with a real text layer
# should keep it as it is.

SCAN_LINES = [
    "Indian Institute of Technology Roorkee",
    "Sports Section",
    "",
    "The inter-bhawan football league begins on",
    "10 January 2027. Team lists are due by 5 January.",
    "Matches are played at the main ground at 16:00.",
]
LOGO = (250, 720, 95, 95)
SEAL = (420, 90, 80, 80)
LETTERHEAD = (0, 0, WIDTH, HEIGHT)
LONG_NOTICE = [
    f"{n}. Students must return the library books issued for the winter break."
    for n in range(1, 31)
]

RULE_PAGES = [
    ("scan, no text layer", ScanPage(SCAN_LINES), True),
    ("scan + signature stamp", ScanPage(SCAN_LINES, overlay=STAMP), True),
    ("scan + page number", ScanPage(SCAN_LINES, overlay=["Page 1 of 2"]), True),
    ("scan + typed header", ScanPage(SCAN_LINES, header=["Copy for the noticeboard"]), True),
    (
        "scan + stamp + page number",
        ScanPage(SCAN_LINES, overlay=[*STAMP, "Page 2 of 2"]),
        True,
    ),
    ("scan + scanner app footer", ScanPage(SCAN_LINES, overlay=["Scanned with an app"]), True),
    (
        "scan + header + stamp",
        ScanPage(SCAN_LINES, header=["SPO/2026/40"], overlay=STAMP),
        True,
    ),
    (
        "two lines under a logo",
        TextPage(["The library stays closed on 26 January.", "Librarian"], images=[LOGO]),
        False,
    ),
    ("one line, no picture", TextPage(["Classes are suspended tomorrow."]), False),
    (
        "short notice + signature",
        TextPage(["Mess timings unchanged during exams.", "Chief Warden"], images=[SEAL]),
        False,
    ),
    (
        "short notice + logo + seal",
        TextPage(["Convocation rehearsal at 09:00 on 3 Feb.", "Registrar"], images=[LOGO, SEAL]),
        False,
    ),
    ("page left blank on purpose", TextPage(["This page is intentionally left blank."]), False),
    ("long notice on a letterhead", TextPage(LONG_NOTICE, images=[LETTERHEAD]), False),
    (
        "short notice on a letterhead",
        TextPage(["Hostel day on 14 February.", "All are invited."], images=[LETTERHEAD]),
        True,
    ),
]


EVIDENCE = {
    "one-broken-page.pdf": one_broken_page,
    "stamped-scan.pdf": stamped_scan,
}


def main(out_dir):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, make in EVIDENCE.items():
        (out_dir / name).write_bytes(make())
        print(out_dir / name)
    rule_pages = out_dir / "ocr-rule-pages.pdf"
    rule_pages.write_bytes(build_pdf([page for _name, page, _ocr in RULE_PAGES]))
    print(rule_pages)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else ".")
