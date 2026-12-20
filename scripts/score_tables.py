"""Score table extraction libraries on the labelled notices.

    pip install pdfplumber camelot-py pymupdf img2table
    python scripts/score_tables.py [library ...] [-v]

Reads backend/tests/tables/labels.json. Each labelled table is scored page by
page, since joining a table that continues on the next page is up to us, not
the library. A cell is right only if its text is in the right row and column.
Of a merged cell, only its top left position is scored. Tables a library finds
that aren't labelled, as in the notices with no tables, are false tables.
"""

import json
import sys
import time
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LABELS = ROOT / "backend" / "tests" / "tables" / "labels.json"


def clean(rows):
    # An empty cell can be None, or NaN from pandas (NaN != NaN).
    return [
        [" ".join(str(c).split()) if c is not None and c == c else "" for c in row] for row in rows
    ]


def pdfplumber_tables(path):
    import pdfplumber

    with pdfplumber.open(path) as pdf:
        return [(p.page_number, clean(t)) for p in pdf.pages for t in p.extract_tables()]


def camelot_tables(path, flavor="lattice"):
    import camelot

    tables = camelot.read_pdf(str(path), pages="all", flavor=flavor)
    return [(int(t.page), clean(t.df.values.tolist())) for t in tables]


def pymupdf_tables(path):
    import pymupdf

    with pymupdf.open(path) as doc:
        return [(p.number + 1, clean(t.extract())) for p in doc for t in p.find_tables().tables]


def img2table_tables(path):
    from img2table.document import PDF

    found = PDF(str(path)).extract_tables()
    return [(i + 1, clean(t.df.values.tolist())) for i, ts in found.items() for t in ts]


LIBRARIES = {
    "pdfplumber": pdfplumber_tables,
    "camelot-lattice": camelot_tables,
    "camelot-stream": lambda path: camelot_tables(path, "stream"),
    "pymupdf": pymupdf_tables,
    "img2table": img2table_tables,
}


def parts(table):
    """Each page's piece of a labelled table: (id, page, rows, heading flags, scored cells)."""
    covered = {
        (s["row"] + dr, s["col"] + dc)
        for s in table["spans"]
        for dr in range(s["rowspan"])
        for dc in range(s["colspan"])
        if dr or dc
    }
    heading = list(range(table["headingRows"]))
    for i, part in enumerate(table["pageRows"]):
        index = list(range(part["from"], part["to"]))
        if i > 0 and table.get("headingRepeated"):
            index = heading + index
        cells = [
            (r, c)
            for r, row in enumerate(index)
            for c in range(len(table["rows"][row]))
            if (row, c) not in covered
        ]
        rows = [table["rows"][row] for row in index]
        is_heading = [row in heading for row in index]
        yield f"{table['id']} p{part['page']}", part["page"], rows, is_heading, cells


def right(truth, found, cells):
    def at(rows, r, c):
        return rows[r][c] if r < len(rows) and c < len(rows[r]) else None

    return {(r, c) for r, c in cells if at(found, r, c) == truth[r][c]}


def score(name, extract, documents, verbose):
    totals = dict(heading=[0, 0], body=[0, 0], exact=0, missed=0, false=0, tables=0, seconds=0.0)
    for doc in documents:
        start = time.perf_counter()
        found = extract(ROOT / doc["file"])
        totals["seconds"] += time.perf_counter() - start
        unused = list(range(len(found)))
        for label, page, rows, is_heading, cells in (p for t in doc["tables"] for p in parts(t)):
            totals["tables"] += 1
            candidates = [i for i in unused if found[i][0] == page]
            best = max(candidates, key=lambda i: len(right(rows, found[i][1], cells)), default=None)
            ok = right(rows, found[best][1], cells) if best is not None else set()
            if ok:
                unused.remove(best)
            else:
                totals["missed"] += 1
            if len(ok) == len(cells):
                totals["exact"] += 1
            for r, c in cells:
                kind = "heading" if is_heading[r] else "body"
                totals[kind][0] += (r, c) in ok
                totals[kind][1] += 1
            if verbose:
                print(f"  {name:16} {label:28} {len(ok):3}/{len(cells)} cells right")
        totals["false"] += len(unused)
        if verbose and unused:
            print(f"  {name:16} {doc['file']}: {len(unused)} false table(s)")
    return totals


def percent(pair):
    right_, total = pair
    return f"{right_}/{total} ({100 * right_ / total:.1f}%)"


def main(argv):
    verbose = "-v" in argv
    names = [a for a in argv if a != "-v"] or list(LIBRARIES)
    documents = json.loads(LABELS.read_text(encoding="utf-8"))["documents"]
    warnings.filterwarnings("ignore")

    print(
        "| Library | Heading cells right | Body cells right | All cells right "
        "| Tables exactly right | Tables missed | False tables | Seconds |"
    )
    print("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for name in names:
        t = score(name, LIBRARIES[name], documents, verbose)
        everything = [t["heading"][0] + t["body"][0], t["heading"][1] + t["body"][1]]
        print(
            f"| {name} | {percent(t['heading'])} | {percent(t['body'])} | {percent(everything)} "
            f"| {t['exact']}/{t['tables']} | {t['missed']} | {t['false']} | {t['seconds']:.1f} |"
        )


if __name__ == "__main__":
    main(sys.argv[1:])
