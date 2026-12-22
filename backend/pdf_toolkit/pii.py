"""Detect personal details in PDF pages, locate their boxes, and remove them."""

from __future__ import annotations

import io
import logging
import re
from dataclasses import dataclass, field

from django.conf import settings
from pypdf import PdfReader, PdfWriter
from pypdf.generic import ContentStream, NameObject, NumberObject

from .models import PiiFinding

logger = logging.getLogger(__name__)

DEFAULT_ALLOWED_EMAILS = frozenset(
    {
        "registrar@iitr.ac.in",
        "dean.acad@iitr.ac.in",
        "dean.sw@iitr.ac.in",
        "dosw@iitr.ac.in",
        "academics@iitr.ac.in",
    }
)
DEFAULT_ALLOWED_PHONES = frozenset()

_VERHOEFF_D = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 2, 3, 4, 0, 6, 7, 8, 9, 5),
    (2, 3, 4, 0, 1, 7, 8, 9, 5, 6),
    (3, 4, 0, 1, 2, 8, 9, 5, 6, 7),
    (4, 0, 1, 2, 3, 9, 5, 6, 7, 8),
    (5, 9, 8, 7, 6, 0, 4, 3, 2, 1),
    (6, 5, 9, 8, 7, 1, 0, 4, 3, 2),
    (7, 6, 5, 9, 8, 2, 1, 0, 4, 3),
    (8, 7, 6, 5, 9, 3, 2, 1, 0, 4),
    (9, 8, 7, 6, 5, 4, 3, 2, 1, 0),
)
_VERHOEFF_P = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 5, 7, 6, 2, 8, 3, 0, 9, 4),
    (5, 8, 0, 3, 7, 9, 6, 1, 4, 2),
    (8, 9, 1, 6, 0, 4, 3, 5, 2, 7),
    (9, 4, 5, 3, 1, 2, 6, 8, 7, 0),
    (4, 2, 8, 6, 5, 7, 3, 9, 0, 1),
    (2, 7, 9, 3, 8, 0, 6, 4, 1, 5),
    (7, 0, 4, 6, 9, 1, 3, 2, 5, 8),
)


def verhoeff_valid(digits: str) -> bool:
    if not digits.isdigit() or len(digits) != 12 or digits[0] in {"0", "1"}:
        return False
    c = 0
    for i, ch in enumerate(reversed(digits)):
        c = _VERHOEFF_D[c][_VERHOEFF_P[i % 8][int(ch)]]
    return c == 0


def verhoeff_check_digit(partial_11: str) -> str:
    inv = (0, 4, 3, 2, 1, 5, 6, 7, 8, 9)
    c = 0
    for i, ch in enumerate(reversed(partial_11)):
        c = _VERHOEFF_D[c][_VERHOEFF_P[(i + 1) % 8][int(ch)]]
    return str(inv[c])


@dataclass
class DetectedMatch:
    page_number: int
    category: str
    matched_text: str
    context: str
    start: int = 0
    end: int = 0
    rects: list[list[float]] = field(default_factory=list)


def _allowed_emails() -> set[str]:
    configured = getattr(settings, "PDF_TOOLKIT_ALLOWED_EMAILS", DEFAULT_ALLOWED_EMAILS)
    return {addr.strip().lower() for addr in configured if addr.strip()}


def _allowed_phones() -> set[str]:
    configured = getattr(settings, "PDF_TOOLKIT_ALLOWED_PHONES", DEFAULT_ALLOWED_PHONES)
    return {re.sub(r"\D", "", p)[-10:] for p in configured if re.sub(r"\D", "", p)}


def _normalize_with_map(raw_text: str) -> tuple[str, list[int]]:
    out_chars: list[str] = []
    index_map: list[int] = []
    i = 0
    n = len(raw_text)
    while i < n:
        ch = raw_text[i]
        if ch == "-" and i + 1 < n and raw_text[i + 1] == "\n":
            i += 2
            continue
        if ch in {"\n", "\r"}:
            if out_chars and out_chars[-1] != " ":
                out_chars.append(" ")
                index_map.append(i)
            i += 1
            continue
        out_chars.append(ch)
        index_map.append(i)
        i += 1
    return "".join(out_chars), index_map


def _snippet(text: str, start: int, end: int, radius: int = 45) -> str:
    left = max(0, start - radius)
    right = min(len(text), end + radius)
    piece = " ".join(text[left:right].split())
    if left > 0:
        piece = "…" + piece
    if right < len(text):
        piece = piece + "…"
    return piece


_CURRENCY_BEFORE_RE = re.compile(r"(?:rs\.?|inr|₹|amount|fee|fine|dues|total)\s*[:\-]?\s*$", re.I)
_CURRENCY_AFTER_RE = re.compile(r"^\s*(?:/-|\.00\b|rupees\b|inr\b)", re.I)
_DATE_RE = re.compile(r"^(?:\d{1,2}[./\-]\d{1,2}[./\-]\d{2,4}|\d{4}[./\-]\d{1,2}[./\-]\d{1,2})$")
_OFFICE_PHONE_BEFORE_RE = re.compile(
    r"(?:tel|telephone|phone\s*\(office\)|office|helpdesk|control\s*room|extn?|extension)\s*[:.\-]?\s*$",
    re.I,
)  # noqa: E501
_ENROL_LABEL_RE = re.compile(
    r"\b(?:enrol(?:l)?(?:ment)?|roll|reg(?:istration)?|student)"
    r"(?:\s*(?:no\.?|number|id|code))?\s*[:.\-#]?\s*$",
    re.IGNORECASE,
)
_NOTICE_REF_BEFORE_RE = re.compile(
    r"(?:ref|memo|notice|circular|letter|order|acad|dosw|dean|file)\s*(?:no\.?|number)?\s*[:.\-/]?\s*[A-Za-z0-9/\-]*$",
    re.I,
)  # noqa: E501
_NON_AADHAAR_REF_RE = re.compile(
    r"(?:utr|txn|transaction|challan|dd|draft|receipt|reference|ref)\s*(?:no\.?|number|id)?\s*[:.\-#]?\s*$",
    re.I,
)  # noqa: E501
_BANK_LABEL_RE = re.compile(
    r"(?:a/c|acct|account|ifsc|bank|beneficiary|sb|savings|current)\s*(?:no\.?|number|details)?\s*[:.\-#]?\s*$",
    re.I,
)  # noqa: E501
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
_IFSC_RE = re.compile(r"\b[A-Z]{4}0[A-Z0-9]{6}\b")
_MOBILE_RE = re.compile(r"(?<!\d)(?:(?:\+91|91|0)[\s.-]?)?([6-9](?:[\s.-]?\d){9})(?!\d)")
_AADHAAR_RE = re.compile(r"(?<!\d)([2-9]\d{3}[\s\-]?\d{4}[\s\-]?\d{4})(?!\d)")
_BANK_ACCT_RE = re.compile(r"(?<!\d)(\d{9,18})(?!\d)")
_ENROL_RE = re.compile(r"(?<![A-Za-z0-9\-/])(\d{8})(?![A-Za-z0-9\-/])")


def _looks_like_date_8(digits: str) -> bool:
    if len(digits) != 8 or not digits.isdigit():
        return False
    y1, m1, d1 = int(digits[:4]), int(digits[4:6]), int(digits[6:8])
    if 1990 <= y1 <= 2099 and 1 <= m1 <= 12 and 1 <= d1 <= 31:
        return True
    d2, m2, y2 = int(digits[:2]), int(digits[2:4]), int(digits[4:8])
    return 1990 <= y2 <= 2099 and 1 <= m2 <= 12 and 1 <= d2 <= 31


def _has_student_table(raw_text: str) -> bool:
    lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
    student_cols = re.compile(r"\b(?:enrol(?:l)?(?:ment)?|roll|reg|student|name)\b", re.I)
    detail_cols = re.compile(r"\b(?:phone|mobile|contact|email|account|a/c|ifsc|aadhaar)\b", re.I)
    for idx, line in enumerate(lines):
        if student_cols.search(line) and detail_cols.search(line):
            data_rows = sum(1 for row in lines[idx + 1 : idx + 25] if re.search(r"\b\d{8}\b", row))
            if data_rows >= 3:
                return True
    return False


def detect_pii_in_text(raw_text: str, page_number: int = 1) -> list[DetectedMatch]:
    if not raw_text or not raw_text.strip():
        return []
    norm, _ = _normalize_with_map(raw_text)
    allowed_emails = _allowed_emails()
    allowed_phones = _allowed_phones()
    in_student_table = _has_student_table(raw_text)
    findings: list[DetectedMatch] = []
    occupied_spans: list[tuple[int, int]] = []

    def overlaps(s: int, e: int) -> bool:
        return any(not (e <= os or s >= oe) for os, oe in occupied_spans)

    def add(category: str, s: int, e: int, matched: str) -> None:
        if overlaps(s, e):
            return
        occupied_spans.append((s, e))
        findings.append(
            DetectedMatch(
                page_number=page_number,
                category=category,
                matched_text=matched,
                context=_snippet(norm, s, e),
                start=s,
                end=e,
            )
        )  # noqa: E501

    for m in _EMAIL_RE.finditer(norm):
        addr = m.group(0)
        if addr.lower() not in allowed_emails:
            add(PiiFinding.Category.EMAIL, m.start(), m.end(), addr)
    ifsc_positions: list[int] = []
    for m in _IFSC_RE.finditer(norm):
        ifsc_positions.append(m.start())
        add(PiiFinding.Category.IFSC, m.start(), m.end(), m.group(0))
    for m in _AADHAAR_RE.finditer(norm):
        raw_val = m.group(1)
        if verhoeff_valid(re.sub(r"\D", "", raw_val)):
            before = norm[max(0, m.start() - 32) : m.start()]
            if not _NON_AADHAAR_REF_RE.search(before):
                add(PiiFinding.Category.AADHAAR, m.start(), m.end(), raw_val)
    for m in _MOBILE_RE.finditer(norm):
        full_match = m.group(0)
        digits_10 = re.sub(r"\D", "", m.group(1))
        if len(digits_10) != 10 or digits_10 in allowed_phones:
            continue
        if (m.start() > 0 and norm[m.start() - 1].isdigit()) or (
            m.end() < len(norm) and norm[m.end()].isdigit()
        ):  # noqa: E501
            continue
        before = norm[max(0, m.start() - 32) : m.start()]
        after = norm[m.end() : min(len(norm), m.end() + 20)]
        if (
            _CURRENCY_BEFORE_RE.search(before)
            or _CURRENCY_AFTER_RE.search(after)
            or _DATE_RE.match(full_match.strip())
            or _OFFICE_PHONE_BEFORE_RE.search(before)
            or re.search(r"01332[\s.\-]*$", before)
        ):  # noqa: E501
            continue
        add(PiiFinding.Category.MOBILE, m.start(), m.end(), full_match.strip())
    for m in _BANK_ACCT_RE.finditer(norm):
        digits = m.group(1)
        s, e = m.start(), m.end()
        if overlaps(s, e):
            continue
        before = norm[max(0, s - 35) : s]
        after = norm[e : min(len(norm), e + 20)]
        if (
            _CURRENCY_BEFORE_RE.search(before)
            or _CURRENCY_AFTER_RE.search(after)
            or _NOTICE_REF_BEFORE_RE.search(before)
            or _NON_AADHAAR_REF_RE.search(before)
        ):  # noqa: E501
            continue
        if _BANK_LABEL_RE.search(before) or any(abs(pos - s) <= 90 for pos in ifsc_positions):
            add(PiiFinding.Category.BANK_ACCOUNT, s, e, digits)
    for m in _ENROL_RE.finditer(norm):
        digits = m.group(1)
        s, e = m.start(), m.end()
        if overlaps(s, e) or _looks_like_date_8(digits) or not (10 <= int(digits[:2]) <= 39):
            continue
        before = norm[max(0, s - 32) : s]
        after = norm[e : min(len(norm), e + 16)]
        if (
            _CURRENCY_BEFORE_RE.search(before)
            or _CURRENCY_AFTER_RE.search(after)
            or _NOTICE_REF_BEFORE_RE.search(before)
        ):  # noqa: E501
            continue
        if _ENROL_LABEL_RE.search(before) or in_student_table:
            add(PiiFinding.Category.ENROLMENT, s, e, digits)
    findings.sort(key=lambda item: item.start)
    return findings


def _char_boxes_from_pdfium(
    pdf_bytes: bytes, page_index: int, raw_text: str
) -> list[list[float] | None]:
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(pdf_bytes)
    try:
        page = pdf[page_index]
        textpage = page.get_textpage()
        try:
            pdfium_text = textpage.get_text_range()
            total_chars = textpage.count_chars()
            raw_boxes: list[list[float] | None] = []
            for idx in range(min(total_chars, len(pdfium_text))):
                try:
                    box = textpage.get_charbox(idx)
                    # pypdfium2 get_char_box returns (left, bottom, right, top)
                    x0, y0, x1, y1 = float(box[0]), float(box[1]), float(box[2]), float(box[3])
                    if x1 < x0:
                        x0, x1 = x1, x0
                    if y1 < y0:
                        y0, y1 = y1, y0
                    raw_boxes.append([x0, y0, max(x1, x0 + 1.0), max(y1, y0 + 1.0)])
                except Exception:
                    raw_boxes.append(None)

            aligned: list[list[float] | None] = [None] * len(raw_text)
            raw_non_ws = [k for k, ch in enumerate(raw_text) if not ch.isspace()]
            pdf_non_ws = [k for k, ch in enumerate(pdfium_text) if not ch.isspace()]
            for k in range(min(len(raw_non_ws), len(pdf_non_ws))):
                pj = pdf_non_ws[k]
                if pj < len(raw_boxes):
                    aligned[raw_non_ws[k]] = raw_boxes[pj]
            return aligned
        finally:
            textpage.close()
            page.close()
    finally:
        pdf.close()


def _merge_boxes(boxes: list[list[float] | None], pad: float = 1.5) -> list[list[float]]:
    valid = [b for b in boxes if b is not None]
    if not valid:
        return []
    lines: list[list[float]] = []
    for box in valid:
        x0, y0, x1, y1 = box
        if not lines:
            lines.append([x0 - pad, y0 - pad, x1 + pad, y1 + pad])
            continue
        prev = lines[-1]
        if abs(((y0 + y1) / 2) - ((prev[1] + prev[3]) / 2)) <= max(3.0, (y1 - y0) * 0.6):
            prev[0] = min(prev[0], x0 - pad)
            prev[1] = min(prev[1], y0 - pad)
            prev[2] = max(prev[2], x1 + pad)
            prev[3] = max(prev[3], y1 + pad)
        else:
            lines.append([x0 - pad, y0 - pad, x1 + pad, y1 + pad])
    return [[round(v, 2) for v in rect] for rect in lines]


def _ocr_word_boxes(pdf_bytes: bytes, page_index: int) -> list[tuple[str, list[float]]]:
    try:
        import pypdfium2 as pdfium
        import pytesseract
    except ImportError:
        return []
    scale = 200 / 72
    pdf = pdfium.PdfDocument(pdf_bytes)
    try:
        page = pdf[page_index]
        page_w, page_h = page.get_width(), page.get_height()
        bitmap = page.render(scale=scale)
        image = bitmap.to_pil()
        try:
            data = pytesseract.image_to_data(image, output_type=pytesseract.Output.DICT)
        finally:
            image.close()
            bitmap.close()
            page.close()
    except Exception:
        return []
    finally:
        pdf.close()
    words: list[tuple[str, list[float]]] = []
    for i in range(len(data.get("text", []))):
        word = (data["text"][i] or "").strip()
        if not word:
            continue
        left = float(data["left"][i]) / scale
        top = float(data["top"][i]) / scale
        width = float(data["width"][i]) / scale
        height = float(data["height"][i]) / scale
        x0 = max(0.0, left - 1.5)
        x1 = min(float(page_w), left + width + 1.5)
        y1 = min(float(page_h), float(page_h) - top + 1.5)
        y0 = max(0.0, float(page_h) - (top + height) - 1.5)
        words.append((word, [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)]))
    return words


def scan_pdf_pages(pdf_bytes: bytes, pages: list) -> list[DetectedMatch]:
    all_findings: list[DetectedMatch] = []
    for page_index, page in enumerate(pages):
        page_num = page_index + 1
        matches = detect_pii_in_text(page.text, page_number=page_num)
        if not matches:
            continue
        _, index_map = _normalize_with_map(page.text)
        is_ocr = getattr(page, "source", "") == "ocr"
        char_boxes = None
        ocr_words = None
        try:
            if is_ocr:
                ocr_words = _ocr_word_boxes(pdf_bytes, page_index)
            else:
                char_boxes = _char_boxes_from_pdfium(pdf_bytes, page_index, page.text)
        except Exception:
            logger.debug("Could not resolve bounding boxes on page %s", page_num, exc_info=True)
        for match in matches:
            if char_boxes and index_map:
                raw_start = index_map[min(match.start, len(index_map) - 1)]
                raw_end = index_map[min(max(match.end - 1, match.start), len(index_map) - 1)] + 1
                match.rects = _merge_boxes(char_boxes[raw_start:raw_end])
            elif ocr_words:
                compact_target = re.sub(r"\s+", "", match.matched_text)
                match.rects = [
                    box
                    for word, box in ocr_words
                    if word in match.matched_text or compact_target in re.sub(r"\s+", "", word)
                ]  # noqa: E501
            all_findings.append(match)
    return all_findings


def _rects_overlap(a: list[float], b: list[float], tol: float = 0.5) -> bool:
    return not (a[2] < b[0] - tol or a[0] > b[2] + tol or a[3] < b[1] - tol or a[1] > b[3] + tol)


def _build_token_patterns(sensitive_tokens: list[str]) -> list[re.Pattern[str]]:
    patterns: list[re.Pattern[str]] = []
    seen: set[str] = set()
    for tok in sorted(sensitive_tokens, key=len, reverse=True):
        stripped = tok.strip()
        if not stripped or stripped in seen:
            continue
        seen.add(stripped)
        parts = [re.escape(ch) for ch in stripped if not ch.isspace()]
        if not parts:
            continue
        patterns.append(re.compile(r"\s*".join(parts)))
    return patterns


def _scrub_sensitive_text(text_val: str, patterns: list[re.Pattern[str]]) -> str:
    cleaned = text_val
    for pat in patterns:
        cleaned = pat.sub("", cleaned)
    return cleaned


def _strip_redacted_text_from_page(
    writer: PdfWriter,
    out_page,
    rects: list[list[float]],
    sensitive_tokens: list[str],
    source_page=None,
) -> None:  # noqa: E501
    from pypdf.generic import TextStringObject

    content = out_page.get_contents() or (source_page.get_contents() if source_page else None)
    if content is None:
        return
    stream = ContentStream(content, writer)
    new_ops = []
    patterns = _build_token_patterns(sensitive_tokens)
    tokens_compact = [re.sub(r"\s+", "", t) for t in sensitive_tokens if t.strip()]

    def scrub_piece(text_val: str) -> str:
        scrubbed = _scrub_sensitive_text(text_val, patterns)
        compact = re.sub(r"\s+", "", scrubbed)
        if compact and any(tok and len(compact) >= 4 and compact in tok for tok in tokens_compact):
            return ""
        return scrubbed

    for operands, operator in stream.operations:
        if operator == b"Tj" and operands:
            orig = str(operands[0])
            scrubbed = scrub_piece(orig)
            if scrubbed != orig:
                if not scrubbed:
                    continue
                operands = [TextStringObject(scrubbed)]
        elif operator == b"TJ" and operands and isinstance(operands[0], list):
            joined = "".join(str(x) for x in operands[0] if isinstance(x, str))
            remove_mask = [False] * len(joined)
            for pat in patterns:
                for m in pat.finditer(joined):
                    for idx_ch in range(m.start(), m.end()):
                        remove_mask[idx_ch] = True
            if any(remove_mask):
                rebuilt = []
                cursor = 0
                for item in operands[0]:
                    if isinstance(item, str):
                        s_item = str(item)
                        kept_chars = [
                            ch
                            for offset, ch in enumerate(s_item)
                            if not remove_mask[cursor + offset]
                        ]
                        cursor += len(s_item)
                        piece = "".join(kept_chars)
                        if piece:
                            rebuilt.append(TextStringObject(piece))
                    else:
                        rebuilt.append(item)
                if not any(isinstance(x, str) for x in rebuilt):
                    continue
                operands = [rebuilt]
        elif operator in (b"'", b'"') and operands:
            orig = str(operands[-1])
            scrubbed = scrub_piece(orig)
            if scrubbed != orig:
                operands = [*operands[:-1], TextStringObject(scrubbed)]
        new_ops.append((operands, operator))

    for x0, y0, x1, y1 in rects:
        w = max(1.0, x1 - x0)
        h = max(1.0, y1 - y0)
        new_ops.append(([], b"q"))
        new_ops.append(([NumberObject(0), NumberObject(0), NumberObject(0)], b"rg"))
        new_ops.append(
            (
                [
                    NumberObject(round(x0, 2)),
                    NumberObject(round(y0, 2)),
                    NumberObject(round(w, 2)),
                    NumberObject(round(h, 2)),
                ],
                b"re",
            )
        )
        new_ops.append(([], b"f"))
        new_ops.append(([], b"Q"))
    stream.operations = new_ops
    out_page[NameObject("/Contents")] = writer._add_object(stream)


def redact_pdf_bytes(pdf_bytes: bytes, findings: list) -> bytes:
    active = [f for f in findings if not getattr(f, "is_fine", False)]
    if not active:
        return pdf_bytes
    by_page: dict[int, list] = {}
    for f in active:
        by_page.setdefault(f.page_number, []).append(f)

    reader = PdfReader(io.BytesIO(pdf_bytes))
    writer = PdfWriter()
    for idx, page in enumerate(reader.pages):
        page_num = idx + 1
        writer.add_page(page)
        out_page = writer.pages[-1]
        if page_num in by_page:
            page_findings = by_page[page_num]
            rects = [r for f in page_findings for r in (getattr(f, "rects", None) or [])]
            tokens = [f.matched_text for f in page_findings]
            _strip_redacted_text_from_page(writer, out_page, rects, tokens, source_page=page)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def render_page_preview_png(pdf_bytes: bytes, page_number: int, findings: list) -> bytes:
    import pypdfium2 as pdfium
    from PIL import ImageDraw

    pdf = pdfium.PdfDocument(pdf_bytes)
    try:
        if page_number < 1 or page_number > len(pdf):
            raise ValueError("Invalid page number")
        page = pdf[page_number - 1]
        page_h = page.get_height()
        scale = 1.5
        bitmap = page.render(scale=scale)
        image = bitmap.to_pil().convert("RGB")
        bitmap.close()
        page.close()
    finally:
        pdf.close()

    draw = ImageDraw.Draw(image)
    for f in findings:
        if f.page_number != page_number or getattr(f, "is_fine", False):
            continue
        rects = getattr(f, "rects", [])
        for x0, y0, x1, y1 in rects:
            draw.rectangle(
                [x0 * scale, (page_h - y1) * scale, x1 * scale, (page_h - y0) * scale],
                outline=(220, 38, 38),
                width=3,
            )

    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()
