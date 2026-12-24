"""Writes colour-notice.pdf, a made-up notice for the "Dim pages" checks in
dim.e2e.js: a red logo and a colour photo (images), red and blue text, a table
with a light yellow header and zebra rows, a highlight annotation and a red
box annotation on page 1, and a scanned page (one page-sized image) as page 2.

Written by hand, so it needs nothing but Python:

    python3 e2e/fixtures/make_colour_notice.py e2e/fixtures/colour-notice.pdf

The positions here (in points, from the bottom left) are the ones the checks
look at, so keep them in step with dim.e2e.js.
"""

import random
import sys
import zlib

WIDTH, HEIGHT = 595, 842

LOGO = (50, 752, 96, 64)  # x, y, width, height
PHOTO = (50, 300, 200, 125)
TABLE_LEFT, TABLE_RIGHT, TABLE_TOP, ROW = 50, 400, 642, 22
RED_TEXT_Y = 720
HIGHLIGHT = (48, 672, 300, 690)  # x1, y1, x2, y2
BOX = (330, 300, 450, 380)


def rgb(hex_colour):
    return " ".join(f"{int(hex_colour[i:i + 2], 16) / 255:.3f}" for i in (0, 2, 4))


def text(x, y, string, colour="000000", size=12, font="F1"):
    return f"BT /{font} {size} Tf {rgb(colour)} rg {x} {y} Td ({string}) Tj ET"


def rect(x, y, w, h, fill=None, stroke=None):
    ops = []
    if fill:
        ops.append(f"{rgb(fill)} rg {x} {y} {w} {h} re f")
    if stroke:
        ops.append(f"0.5 w {rgb(stroke)} RG {x} {y} {w} {h} re S")
    return "\n".join(ops)


def image(width, height, pixel):
    data = bytearray()
    for y in range(height):
        for x in range(width):
            data += bytes(pixel(x, y))
    return width, height, zlib.compress(bytes(data))


def logo_pixel(x, y):
    # A red badge with a white bar and a white dot, on white.
    w, h = LOGO[2], LOGO[3]
    inside = 4 <= x < w - 4 and 4 <= y < h - 4
    if not inside:
        return (255, 255, 255)
    if 26 <= y < 38 and 16 <= x < w - 16:
        return (255, 255, 255)
    if (x - w // 2) ** 2 + (y - 16) ** 2 < 36:
        return (255, 255, 255)
    return (200, 16, 46)


def photo_pixel(x, y):
    # Sky, a sun and grass.
    if (x - 150) ** 2 + (y - 32) ** 2 < 400:
        return (255, 210, 40)
    if y < 75:
        return (90 + y, 150 + y // 2, 235)
    return (40, 120 + (y - 75), 40)


def scan_pixel(rng):
    lines = {y for top in range(60, 380, 26) for y in range(top, top + 7)}

    def pixel(x, y):
        if y in lines and 40 <= x < 258 - (y % 3) * 20:
            return (45, 45, 50)
        if rng.random() < 0.004:
            return (170, 170, 170)
        return (236, 234, 228)

    return pixel


def page_one():
    ops = [
        "q {2} 0 0 {3} {0} {1} cm /Logo Do Q".format(*LOGO),
        text(170, 790, "Hostel notice: test page", size=16, font="F2"),
        text(50, RED_TEXT_Y, "URGENT: fee deadline 5 December", "d00000", 14, "F2"),
        text(50, 698, "Details: https://example.org/hostel-fees", "0645ad"),
        text(50, 676, "The hostel office is open from 9 to 5 on weekdays."),
    ]
    rows = ["Room type", "Single", "Double", "Triple", "Dormitory", "Guest room"]
    for i, label in enumerate(rows):
        y = TABLE_TOP - ROW * (i + 1)
        fill = "fff2cc" if i == 0 else ("f2f2f2" if i % 2 == 1 else None)
        ops.append(rect(TABLE_LEFT, y, TABLE_RIGHT - TABLE_LEFT, ROW, fill, "000000"))
        ops.append(text(TABLE_LEFT + 6, y + 7, label, size=11))
    ops.append("q {2} 0 0 {3} {0} {1} cm /Photo Do Q".format(*PHOTO))
    ops.append(text(50, 280, "Photo of the hostel lawns.", size=11))
    return "\n".join(ops).encode()


def build():
    rng = random.Random(101)
    objects = []

    def add(body):
        objects.append(body)
        return len(objects)

    def stream(header, data):
        return b"<< " + header + b" /Length %d >>\nstream\n" % len(data) + data + b"\nendstream"

    catalog = add(None)
    pages = add(None)
    helvetica = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    bold = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>")

    def image_object(width, height, data):
        header = b"/Type /XObject /Subtype /Image /Width %d /Height %d " % (width, height)
        header += b"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /FlateDecode"
        return add(stream(header, data))

    logo = image_object(*image(LOGO[2], LOGO[3], logo_pixel))
    photo = image_object(*image(PHOTO[2], PHOTO[3], photo_pixel))
    scan = image_object(*image(298, 421, scan_pixel(rng)))

    content = add(stream(b"", page_one()))
    box_width, box_height = BOX[2] - BOX[0], BOX[3] - BOX[1]
    box_look = add(
        stream(
            b"/Type /XObject /Subtype /Form /BBox [0 0 %d %d]" % (box_width, box_height),
            b"2 w 1 0 0 RG 1 1 %d %d re S" % (box_width - 2, box_height - 2),
        )
    )
    multiply = add(b"<< /Type /ExtGState /CA 0.5 /ca 0.5 /BM /Multiply >>")
    hl_width, hl_height = HIGHLIGHT[2] - HIGHLIGHT[0], HIGHLIGHT[3] - HIGHLIGHT[1]
    highlight_look = add(
        stream(
            b"/Type /XObject /Subtype /Form /BBox [0 0 %d %d] " % (hl_width, hl_height)
            + b"/Resources << /ExtGState << /GS1 %d 0 R >> >>" % multiply,
            b"/GS1 gs 1 1 0 rg 0 0 %d %d re f" % (hl_width, hl_height),
        )
    )
    box_annotation = add(
        b"<< /Type /Annot /Subtype /Square /Rect [%d %d %d %d] /C [1 0 0] " % BOX
        + b"/AP << /N %d 0 R >> >>" % box_look
    )
    x1, y1, x2, y2 = HIGHLIGHT
    highlight_annotation = add(
        b"<< /Type /Annot /Subtype /Highlight /Rect [%d %d %d %d] /C [1 1 0] " % HIGHLIGHT
        + b"/QuadPoints [%d %d %d %d %d %d %d %d] " % (x1, y2, x2, y2, x1, y1, x2, y1)
        + b"/AP << /N %d 0 R >> >>" % highlight_look
    )
    fonts = b"/Font << /F1 %d 0 R /F2 %d 0 R >>" % (helvetica, bold)
    first = add(
        b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 %d %d] " % (pages, WIDTH, HEIGHT)
        + b"/Resources << " + fonts + b" /XObject << /Logo %d 0 R /Photo %d 0 R >> >> " % (logo, photo)
        + b"/Contents %d 0 R /Annots [%d 0 R %d 0 R] >>" % (content, box_annotation, highlight_annotation)
    )
    scan_content = add(stream(b"", b"q %d 0 0 %d 0 0 cm /Scan Do Q" % (WIDTH, HEIGHT)))
    second = add(
        b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 %d %d] " % (pages, WIDTH, HEIGHT)
        + b"/Resources << /XObject << /Scan %d 0 R >> >> /Contents %d 0 R >>" % (scan, scan_content)
    )
    objects[catalog - 1] = b"<< /Type /Catalog /Pages %d 0 R >>" % pages
    objects[pages - 1] = b"<< /Type /Pages /Kids [%d 0 R %d 0 R] /Count 2 >>" % (first, second)

    out = bytearray(b"%PDF-1.7\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        catalog,
        xref,
    )
    return bytes(out)


if __name__ == "__main__":
    with open(sys.argv[1], "wb") as file:
        file.write(build())
