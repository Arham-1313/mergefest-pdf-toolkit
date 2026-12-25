"""Time search with and without grouping by notice, on 5,000 made-up pages.

Compares search.py with an older copy of it. From backend/, with DB_NAME (and the
other DB_* variables, for PostgreSQL) pointing at an EMPTY, throwaway database:

    git show main:backend/pdf_toolkit/search.py > /tmp/search_before.py
    DB_NAME=/tmp/search.sqlite3 python ../scripts/benchmark_search_grouping.py /tmp/search_before.py
"""

import importlib.util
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
from pdf_toolkit import search  # noqa: E402
from pdf_toolkit.models import Document, Page  # noqa: E402

RUNS = 15
# What each query matches is printed with its times.
QUERIES = ["notice", "hostel", "hostel fee", "submit the form", "convocation"]
COMMON = "the of to and students notice office date form submit before last department".split()


def load():
    """100 notices of 30 pages and 500 of 4, half of them with a hostel fee title."""
    random.seed(169)
    filler = [f"word{i}" for i in range(3000)]
    sizes = [30] * 100 + [4] * 500
    random.shuffle(sizes)
    documents = Document.objects.bulk_create(
        Document(title=f"Hostel fee {i}" if i % 2 else f"Exam dates {i}", file="x.pdf")
        for i in range(len(sizes))
    )
    pages = []
    for document, size in zip(documents, sizes, strict=True):
        for number in range(1, size + 1):
            words = random.choices(filler, k=170) + random.choices(COMMON, k=60)
            if random.random() < 0.3:
                words += ["hostel", "fee"]
            if random.random() < 0.01:
                words.append("convocation")
            random.shuffle(words)
            pages.append(Page(document=document, number=number, text=" ".join(words)))
    Page.objects.bulk_create(pages, batch_size=500)
    with connection.cursor() as cursor:
        cursor.execute("ANALYZE")
    return len(pages)


def load_old_search(path):
    spec = importlib.util.spec_from_file_location("pdf_toolkit.search_before", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def timed(module, query):
    started = time.perf_counter()
    hits = module.search_pages(query)
    return (time.perf_counter() - started) * 1000, hits


def main(old_path):
    call_command("migrate", verbosity=0)
    if Document.objects.exists():
        sys.exit("This database has documents. Use an empty, throwaway one.")
    before = load_old_search(old_path)
    print(f"{connection.vendor}, {load()} pages, median of {RUNS} searches")
    for query in QUERIES:
        times = {before: [], search: []}
        notices = {}
        # Taking turns, so that nothing else going on slows only one of them.
        for _ in range(RUNS):
            for module, taken in times.items():
                milliseconds, hits = timed(module, query)
                taken.append(milliseconds)
                notices[module] = len({hit.document.pk for hit in hits})
        matches = search._match_every_word(search._different_words(query)).count()
        old, new = (statistics.median(times[module]) for module in (before, search))
        print(
            f"{query!r}: {matches} pages match, {old:.0f} -> {new:.0f} ms, "
            f"notices in the first 20: {notices[before]} -> {notices[search]}"
        )


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
