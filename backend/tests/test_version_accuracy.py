"""Measure how well duplicates and revisions are found on the labelled
notices in tests/versions/.

`pytest tests/test_version_accuracy.py -s` prints the numbers.
"""

import pytest

from pdf_toolkit import versions
from pdf_toolkit.models import Document, Page

from . import version_scores as scores

# (duplicates, revisions) found now. Raise these when detection improves;
# never lower them. Precision has to stay 1: nothing valid may be hidden.
RECALL = {
    "Families used to choose": (7 / 11, 20 / 22),
    "Held-out families": (5 / 7, 8 / 12),
}


@pytest.fixture(scope="module")
def entries():
    return scores.load()


@pytest.fixture(scope="module")
def groups(entries):
    return {
        name: scores.pairs([entry for entry in entries if entry["tune"] == tune])
        for name, tune in zip(RECALL, (True, False), strict=True)
    }


def test_the_set_is_big_enough(entries):
    assert len(entries) >= 40
    kinds = {entry["kind"] for entry in entries}
    assert kinds == {"original", "same-file", "export", "scan", "revision", "next-year", "other"}


def test_precision_and_recall_do_not_drop(groups):
    everything = [pair for found in groups.values() for pair in found]
    scans = [pair for pair in everything if pair.scan]
    print("\n| Notices | Kind | Precision | Recall | Reached the shortlist |")
    print("| --- | --- | --- | --- | --- |")
    for name, found in {**groups, "All": everything, "Scanned copies": scans}.items():
        for kind in ("duplicate", "revision"):
            s = scores.score(found, kind)
            print(
                f"| {name} | {kind} | {s.precision:.2f} ({s.right}/{s.linked}) "
                f"| {s.recall:.2f} ({s.right}/{s.true}) | {s.shortlisted}/{s.true} |"
            )
    print(f"Pairs for an admin to check: {len(scores.to_check(everything))}")

    for name, found in groups.items():
        for kind, recall in zip(("duplicate", "revision"), RECALL[name], strict=True):
            s = scores.score(found, kind)
            assert s.precision == 1
            assert s.recall >= recall


def test_no_valid_notice_would_be_hidden(entries):
    # Every pair, also from different families.
    assert scores.wrongly_hidden(scores.pairs(entries)) == []


def test_a_lower_threshold_would_hide_valid_notices(groups):
    """So the set can tell a good threshold from a bad one."""
    assert scores.wrongly_hidden(groups["Families used to choose"], threshold=0.5)


def test_all_notices_together_in_the_database(db, entries):
    """The same through the database: shortlist, chains and re-indexing."""
    ids = {}
    for entry in sorted(entries, key=lambda e: (e["uploaded"], e["notice"].pk)):
        notice = entry["notice"]
        document = Document.objects.create(title=notice.title, file_sha256=notice.file_sha256)
        Document.objects.filter(pk=document.pk).update(uploaded_at=notice.uploaded_at)
        Page.objects.bulk_create(
            Page(document=document, number=n, text=page["text"], source=page["source"])
            for n, page in enumerate(entry["pages"], start=1)
        )
        ids[document.pk] = entry
        versions.update_versions(document)

    def links():
        rows = Document.objects.filter(replaced_by__isnull=False)
        return dict(rows.values_list("pk", "replaced_by"))

    before = links()
    latest = versions.latest_versions(ids)
    assert before
    for older in before:
        newest = latest[older]
        assert newest not in before  # it's visible
        assert ids[older]["root"] == ids[newest]["root"]
        assert ids[older]["version"] <= ids[newest]["version"]

    for document in Document.objects.all():
        versions.update_versions(document)
    assert links().keys() == before.keys()
    assert versions.latest_versions(ids) == latest
