"""Measure table extraction on the labelled notices in tests/tables/.

`pytest tests/test_table_accuracy.py -s` prints the numbers.
"""

import json
from pathlib import Path

import pytest

from pdf_toolkit.tables import extract_tables

ROOT = Path(__file__).resolve().parents[2]
LABELS = ROOT / "backend" / "tests" / "tables" / "labels.json"

# What we get now. Raise these when extraction improves; never lower them.
HEADING_CELLS_RIGHT = 85
BODY_CELLS_RIGHT = 1007
TABLES_EXACTLY_RIGHT = 24


def scored_cells(label):
    """Every position, but only the top left one of a merged cell."""
    covered = {
        (s["row"] + r, s["col"] + c)
        for s in label["spans"]
        for r in range(s["rowspan"])
        for c in range(s["colspan"])
        if r or c
    }
    rows = label["rows"]
    return [(r, c) for r in range(len(rows)) for c in range(len(rows[0])) if (r, c) not in covered]


def cells_right(label, table):
    def at(r, c):
        return table.grid[r][c] if r < len(table.grid) and c < len(table.grid[r]) else None

    return [(r, c) for r, c in scored_cells(label) if at(r, c) == label["rows"][r][c]]


def exactly_right(label, table):
    """Every cell, merged cell and page is right. So is the heading, unless
    the table is marked uncertain, when its heading isn't used."""
    row_pages = [p["page"] for p in label["pageRows"] for _ in range(p["from"], p["to"])]
    return (table.grid, table.spans, table.row_pages) == (
        label["rows"],
        label["spans"],
        row_pages,
    ) and (table.heading_rows == label["headingRows"] or not table.certain)


@pytest.fixture(scope="module")
def results():
    """(label, the table found for it or None), and the tables with no label."""
    pairs, false = [], []
    for document in json.loads(LABELS.read_text(encoding="utf-8"))["documents"]:
        with (ROOT / document["file"]).open("rb") as f:
            found = extract_tables(f)
        for label in document["tables"]:
            near = [t for t in found if t.pages[0] == label["pages"][0] and cells_right(label, t)]
            best = max(near, key=lambda t: len(cells_right(label, t)), default=None)
            if best:
                found.remove(best)
            pairs.append((label, best))
        false += [(document["file"], table) for table in found]
    return pairs, false


def summary(pairs):
    right = {"heading": 0, "body": 0}
    total = {"heading": 0, "body": 0}
    for label, table in pairs:
        ok = set(cells_right(label, table)) if table else set()
        for cell in scored_cells(label):
            kind = "heading" if cell[0] < label["headingRows"] else "body"
            total[kind] += 1
            right[kind] += cell in ok
    exact = [(label, t) for label, t in pairs if t and exactly_right(label, t)]
    return right, total, exact


def test_accuracy_does_not_drop(results):
    pairs, false = results
    groups = {
        "All tables": pairs,
        "Drawn with lines": [p for p in pairs if p[0]["borders"] == "all"],
        "Exported from Word": [p for p in pairs if p[0]["id"].startswith("word-")],
        "Plain heading": [p for p in pairs if "plain-heading" in p[0]["features"]],
    }
    columns = ["Tables", "Heading cells right", "Body cells right", "Exactly right", "Left out"]
    columns.append("Right but marked uncertain")
    print("\n| " + " | ".join(columns) + " |\n|" + " --- |" * len(columns))
    for name, group in groups.items():
        right, total, exact = summary(group)
        left_out = sum(table is None for _, table in group)
        unsure = sum(not table.certain for _, table in exact)
        print(
            f"| {name} | {right['heading']}/{total['heading']} | {right['body']}/{total['body']} "
            f"| {len(exact)}/{len(group)} | {left_out} | {unsure} |"
        )
    print(f"False tables: {len(false)}")

    right, _, exact = summary(pairs)
    assert right["heading"] >= HEADING_CELLS_RIGHT
    assert right["body"] >= BODY_CELLS_RIGHT
    assert len(exact) >= TABLES_EXACTLY_RIGHT


def test_no_false_tables(results):
    _, false = results
    assert false == []


def test_no_wrong_table_is_certain(results):
    pairs, _ = results
    wrong = [label["id"] for label, t in pairs if t and t.certain and not exactly_right(label, t)]
    assert wrong == []


def test_correct_tables_are_not_marked_uncertain_needlessly(results):
    pairs, _ = results
    unsure = [label["id"] for label, t in pairs if t and not t.certain]
    # Nothing but the words themselves says which row is this one's heading.
    assert unsure == ["word-quiz-contacts"]
