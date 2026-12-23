"""Time the search for other versions when a document is added to a big database.

    cd backend && python ../scripts/benchmark_versions.py

Fills a temporary SQLite database with made-up documents and times
`update_versions` for documents added after them, with few documents and
with 50,000. The made-up documents are hard on purpose: they come from 2,000
notices, each written out about 25 times with other numbers, dates and years,
on eight letterheads. So every new document has many near-copies to tell apart.
"""

import argparse
import os
import random
import statistics
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "tests.settings")

OFFICES = ["Chief Warden", "Dean of Students' Welfare", "Academic Affairs", "Central Library"]
OFFICES += ["Institute Hospital", "Sports Council", "Estate and Works", "Computer Centre"]
MONTHS = ["January", "March", "May", "July", "August", "October", "November", "December"]
NOTICES = 2000
NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


def text_of(number):
    """Document `number`: one of the 2,000 notices, with its own details."""
    notice = number % NOTICES
    words = random.Random(notice)
    vocabulary = [f"w{words.randrange(3000)}" for _ in range(110)]
    own = random.Random(number)
    year = 2001 + own.randrange(26)
    sentences = []
    for start in range(0, 110, 22):
        sentence = " ".join(vocabulary[start : start + 22])
        sentences.append(f"{sentence} {own.randrange(1, 29)} {own.choice(MONTHS)} {year}.")
    office = OFFICES[notice % len(OFFICES)]
    return (
        f"Indian Institute of Technology Roorkee\nOffice of the {office}\n"
        f"No. OFF{notice % len(OFFICES)}/{notice}/{year}/{own.randrange(1, 400)} "
        f"Dated: {own.randrange(1, 29)} {own.choice(MONTHS)} {year}\n" + "\n".join(sentences)
    )


def setup():
    import django

    django.setup()


def prepare(number):
    from pdf_toolkit import versions

    text = text_of(number)
    notice = versions.Notice(title=f"Notice {number % NOTICES}", text=text, uploaded_at=NOW)
    signature = versions.signature(notice)
    return notice.title, text, notice.text_sha256, signature, versions.band_keys(signature)


def fill(numbers, pool):
    from pdf_toolkit.models import Document, DocumentBand, Page

    batch = 2000
    for start in range(0, len(numbers), batch):
        made = list(pool.map(prepare, numbers[start : start + batch], chunksize=100))
        documents = Document.objects.bulk_create(
            Document(title=title, text_sha256=sha, signature=signature)
            for title, _, sha, signature, _ in made
        )
        Page.objects.bulk_create(
            Page(document=document, number=1, text=text)
            for document, (_, text, *_) in zip(documents, made, strict=True)
        )
        DocumentBand.objects.bulk_create(
            DocumentBand(document=document, key=key)
            for document, (*_, keys) in zip(documents, made, strict=True)
            for key in keys
        )


def measure(numbers):
    """Add each document, and time the search for its other versions."""
    from django.db import connection, reset_queries
    from django.test.utils import CaptureQueriesContext

    from pdf_toolkit import versions
    from pdf_toolkit.models import Document, Page

    times, queries, shortlists = [], [], []
    for number in numbers:
        document = Document.objects.create(title=f"Notice {number % NOTICES}")
        Page.objects.create(document=document, number=1, text=text_of(number))
        reset_queries()  # the log is limited, and filling the database fills it
        with CaptureQueriesContext(connection) as captured:
            start = time.perf_counter()
            versions.update_versions(document)
            times.append((time.perf_counter() - start) * 1000)
        queries.append(len(captured))
        shortlists.append(len(versions.shortlist(document)))
    return times, queries, shortlists


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--documents", type=int, default=50_000)
    parser.add_argument("--added", type=int, default=200, help="Documents to time at each size")
    args = parser.parse_args()

    from django.conf import settings
    from django.core.management import call_command

    with tempfile.TemporaryDirectory() as folder:
        settings.DATABASES["default"]["NAME"] = str(Path(folder) / "benchmark.sqlite3")
        setup()
        call_command("migrate", verbosity=0)

        print("| Documents stored | Median | 95th percentile | Slowest | Queries | Shortlist |")
        print("| --- | --- | --- | --- | --- | --- |")
        filled = 0
        with ProcessPoolExecutor(
            max_workers=min(8, os.cpu_count() or 1), initializer=setup
        ) as pool:
            for size in (500, args.documents):
                fill(list(range(filled, size)), pool)
                filled = size
                # Numbers no stored document has, so the new ones aren't exact copies.
                new = [10_000_000 + size * 1000 + n for n in range(args.added)]
                times, queries, shortlists = measure(new)
                p95 = statistics.quantiles(times, n=20)[-1]
                print(
                    f"| {size:,} | {statistics.median(times):.1f} ms | {p95:.1f} ms "
                    f"| {max(times):.1f} ms | {min(queries)} to {max(queries)} "
                    f"| {statistics.median(shortlists):.0f} documents |"
                )


if __name__ == "__main__":
    main()
