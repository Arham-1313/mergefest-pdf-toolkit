"""Time search on 20,000 made-up pages, before and after, on an EMPTY PostgreSQL database.

From backend/, with the DB_* variables pointing at a throwaway database:

    python ../scripts/benchmark_search.py
"""

import os
import random
import statistics
import sys
import time
from pathlib import Path

import django

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "demo.settings")
django.setup()

from django.core.management import call_command  # noqa: E402
from django.db import connection  # noqa: E402
from django.test.utils import CaptureQueriesContext  # noqa: E402
from pdf_toolkit.models import Document, Page  # noqa: E402
from pdf_toolkit.search import search_pages  # noqa: E402

QUERIES = ["fee fine", "hostel", "applications", "scholarship interview", "CW/FEE/2026/77"]
COMMON = "the of to and students notice office date form submit before last department".split()
TOPICS = (
    "hostel fee fine exam library card internship application sports timing mess "
    "schedule registration deadline semester project seminar holiday result"
).split()
RARE = ["scholarship", "interview", "convocation"]


def old_search(query):
    """The query on main before this change."""
    return list(
        Page.objects.filter(text__icontains=query)
        .select_related("document")
        .order_by("-document__uploaded_at", "-document_id", "number")[:20]
    )


def load():
    random.seed(36)
    filler = [f"word{i}" for i in range(3000)]
    documents = Document.objects.bulk_create(
        Document(title=f"{random.choice(TOPICS)} notice {i}", file="x.pdf") for i in range(2000)
    )
    pages = []
    for document in documents:
        topics = random.sample(TOPICS, 3)
        for number in range(1, 11):
            words = random.choices(filler, k=170) + random.choices(COMMON, k=60)
            words += random.choices(topics, k=6)
            if random.random() < 0.005:
                words += RARE
            if random.random() < 0.001:
                words.append("CW/FEE/2026/77")
            random.shuffle(words)
            pages.append(Page(document=document, number=number, text=" ".join(words)))
    Page.objects.bulk_create(pages, batch_size=1000)


def run(label, search):
    with connection.cursor() as cursor:
        cursor.execute("VACUUM ANALYZE")
    print(f"\n===== {label} =====")
    for query in QUERIES:
        times = []
        for _ in range(5):
            start = time.perf_counter()
            results = search(query)
            times.append((time.perf_counter() - start) * 1000)
        print(f"{query!r}: {len(results)} results, median {statistics.median(times):.1f} ms")
        print(
            "  top 3:",
            [f"{r.document.title} p{getattr(r, 'page', None) or r.number}" for r in results[:3]],
        )
    for query in QUERIES:
        with CaptureQueriesContext(connection) as captured:
            search(query)
        sql = max(
            (q["sql"] for q in captured if "LIMIT 20" in q["sql"]),
            key=len,
        )
        with connection.cursor() as cursor:
            cursor.execute("EXPLAIN ANALYZE " + sql)
            print(f"\n--- EXPLAIN ANALYZE, {label}, {query!r} ---")
            print("\n".join(row[0][:200] for row in cursor.fetchall()))


if __name__ == "__main__":
    if connection.vendor != "postgresql":
        sys.exit("Point DB_ENGINE at PostgreSQL first.")
    call_command("migrate", verbosity=0)
    if Document.objects.exists():
        sys.exit("This database has documents. Use an empty, throwaway one.")
    call_command("migrate", "pdf_toolkit", "0009", verbosity=0)
    load()
    run("before", old_search)
    call_command("migrate", "pdf_toolkit", verbosity=0)
    run("after", search_pages)
