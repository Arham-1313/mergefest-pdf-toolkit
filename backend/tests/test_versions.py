"""Links between versions of a notice: finding, deleting, correcting, showing."""

from datetime import date, datetime, timedelta, timezone

import pytest
from django.core.files.base import ContentFile
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from pdf_toolkit import versions
from pdf_toolkit.extraction import index_document
from pdf_toolkit.models import Document, DocumentPair, Page, PublishStatus, Table, TableRow
from pdf_toolkit.search import search_pages

from . import pdfs
from .conftest import SAMPLES

START = datetime(2026, 12, 1, tzinfo=timezone.utc)
AUTO, INHERITED, ADMIN = Document.LinkSource.values
BODY = """Indian Institute of Technology Roorkee
No. {ref} Dated: {day} December 2026
All residents of the bhawans are informed that the hostel fee for the spring semester of the
session 2026-27 is to be paid online on the student portal before {last} January. Cash and
cheques will not be accepted at the bhawan offices. A fine will be charged for every day after
the last date. Residents who have applied for a waiver should send a copy of the application to
the bhawan office. {extra}"""


def body(day=1, last=5, ref="CW/FEE/2026/77", extra=""):
    return BODY.format(day=day, last=last, ref=ref, extra=extra)


@pytest.fixture
def add(db):
    """Add a document as if its text had just been extracted."""

    def add(text, title="Hostel fee", days=0, source=Page.Source.PDF, sha=""):
        document = Document.objects.create(title=title, file_sha256=sha)
        document.uploaded_at = START + timedelta(days=days)
        document.save()
        Page.objects.create(document=document, number=1, text=text, source=source)
        versions.update_versions(document)
        return document

    return add


@pytest.fixture
def chain(add):
    """A notice and two revisions: a, replaced by b, replaced by c."""
    return [add(body(day=day, last=day + 4), days=day) for day in (1, 4, 8)]


def link(document):
    document.refresh_from_db()
    return document.replaced_by_id, document.link_kind, document.link_source


def visible(query="hostel fee"):
    return {hit.document.pk for hit in search_pages(query)}


# ------------------------------------------------------ reading a notice


def test_hindi_words_are_not_split_at_vowel_signs():
    assert versions.words("विद्यार्थियों की फीस, सूचना।") == ["विद्यार्थियों", "की", "फीस", "सूचना"]


def test_words_ignore_case_spacing_and_line_end_hyphens():
    assert versions.words("Mid-Semester  EXAMINA-\ntion\n(2026)") == [
        "mid",
        "semester",
        "examination",
        "2026",
    ]


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Dated: 1 December 2026", date(2026, 12, 1)),
        ("Date: 01/12/2026", date(2026, 12, 1)),
        ("Dated 1st Dec, 2026", date(2026, 12, 1)),
        ("Dated: December 1, 2026", date(2026, 12, 1)),
        ("दिनांक: 4 दिसंबर 2026", date(2026, 12, 4)),
        ("Dated: 31 February 2026", None),
        ("Dated: soon", None),
    ],
)
def test_printed_dates(text, expected):
    assert versions._printed_date(text) == expected


@pytest.mark.parametrize(
    "reference, serial",
    [("CW/FEE/2026/77", True), ("ISC/2026-27", False), ("DOSW/MESS/2026", False)],
)
def test_a_reference_without_a_number_of_its_own_proves_nothing(reference, serial):
    assert versions._has_serial(reference) is serial


# ------------------------------------------------------------ finding


def test_the_same_file_is_a_duplicate_even_without_text(add):
    old = add("", sha="a" * 64)
    new = add("", days=400, sha="a" * 64)
    assert link(old) == (new.pk, "duplicate", AUTO)
    assert link(new)[0] is None


def test_the_same_text_is_a_duplicate(add):
    old = add(body())
    new = add(body().replace("\n", " ").upper(), title="Another title", days=2)
    assert link(old) == (new.pk, "duplicate", AUTO)


def test_a_stamp_on_two_scans_does_not_make_them_the_same(add):
    ones = [add("Page 1 of 1", days=day) for day in (0, 1)]
    assert [link(one)[0] for one in ones] == [None, None]


def test_a_document_with_an_unread_page_is_not_compared(add):
    old = add(body())
    new = Document.objects.create(title="Hostel fee")
    Page.objects.create(document=new, number=1, text=body())
    Page.objects.create(document=new, number=2, source=Page.Source.MISSING)
    versions.update_versions(new)
    assert link(old)[0] is None


def test_a_chain_of_revisions(chain):
    a, b, c = chain
    assert link(a) == (b.pk, "revision", AUTO)
    assert link(b) == (c.pk, "revision", AUTO)
    assert link(c)[0] is None
    assert versions.older_versions([c.pk, b.pk]) == {c.pk: [b.pk, a.pk], b.pk: [a.pk]}


def test_an_older_version_uploaded_last_does_not_replace_the_newer_one(add):
    newer = add(body(day=9, last=9))
    older = add(body(day=1), days=20)
    assert link(older)[0] == newer.pk
    assert link(newer)[0] is None


def test_the_same_title_alone_only_asks_an_admin(add):
    first = add(body())
    second = add(body(day=6, last=12, ref="CW/FEE/2026/80"), days=5)
    assert link(first)[0] is None
    [pair] = DocumentPair.objects.all()
    assert (pair.older, pair.newer, pair.status) == (first, second, "possible")


def test_documents_added_together_without_dates_are_not_ordered_by_a_guess(add):
    text = body().replace("Dated: 1 December 2026", "")
    first, second = add(text), add(text.replace("5 January", "9 January"))
    assert link(first)[0] is link(second)[0] is None
    assert DocumentPair.objects.count() == 1


def test_next_years_copy_is_neither_linked_nor_listed(add):
    old = add(body())
    add(body().replace("2026-27", "2027-28").replace("December 2026", "December 2027"), days=30)
    assert link(old)[0] is None
    assert not DocumentPair.objects.exists()


def test_a_failure_does_not_fail_the_indexing(add_sample, monkeypatch, caplog):
    def broken(pk):
        raise RuntimeError("broken")

    monkeypatch.setattr(versions, "_update_versions", broken)
    document = add_sample("library-rules.pdf")
    assert document.extraction_status == Document.ExtractionStatus.DONE
    assert "Could not look for other versions" in caplog.text


def test_a_file_replaced_by_an_unreadable_one_shows_the_older_version_again(add_sample):
    old, new = add_sample("library-rules.pdf"), add_sample("library-rules.pdf")
    assert link(old)[0] == new.pk
    new.file.save("broken.pdf", ContentFile(b"not a pdf"), save=True)
    assert index_document(new) is False
    assert link(old) == (None, "", "")
    assert not new.bands.exists()


def test_the_number_of_queries_does_not_grow(add):
    def cost():
        document = Document.objects.create(title="Hostel fee")
        Page.objects.create(document=document, number=1, text=body(ref="CW/FEE/2026/1"))
        with CaptureQueriesContext(
            connection,
        ) as queries:
            versions.update_versions(document)
        document.delete()
        return len(queries)

    # All on the same letterhead, and too different to link.
    for n in range(20):
        add(f"{body(ref=f'CW/X/2026/{n + 100}')[:200]} subject {n} " + f"word{n} " * 30)
    few = cost()
    for n in range(20, 150):
        add(f"{body(ref=f'CW/X/2026/{n + 100}')[:200]} subject {n} " + f"word{n} " * 30)
    assert cost() == few


# ------------------------------------------------------------ deleting


def test_deleting_the_middle_version(chain):
    a, b, c = chain
    b.delete()
    assert link(a) == (c.pk, "revision", INHERITED)


def test_deleting_the_latest_version_shows_the_one_before(chain):
    a, b, c = chain
    c.delete()
    assert link(a)[0] == b.pk
    assert link(b) == (None, "", "")


@pytest.mark.parametrize("order", [(1, 2), (2, 1)])
def test_deleting_the_last_two_versions_together(chain, order):
    a = chain[0]
    pks = [chain[i].pk for i in order]
    Document.objects.filter(pk__in=pks).order_by("pk" if order == (1, 2) else "-pk").delete()
    assert link(a) == (None, "", "")


@pytest.mark.parametrize("ordering", ["pk", "-pk"])
def test_deleting_two_in_the_middle_together(chain, add, ordering):
    a, b, c = chain
    d = add(body(day=12, last=16), days=12)
    Document.objects.filter(pk__in=[b.pk, c.pk]).order_by(ordering).delete()
    assert link(a)[0] == d.pk


def test_admin_bulk_delete(chain, admin_client):
    a, b, c = chain
    admin_client.post(
        reverse("admin:pdf_toolkit_document_changelist"),
        {"action": "delete_selected", "_selected_action": [b.pk], "post": "yes"},
    )
    assert link(a)[0] == c.pk


def test_api_delete(chain, admin_client):
    a, b, c = chain
    url = reverse("pdf_toolkit:document-detail", args=[b.pk])
    assert admin_client.delete(url).status_code == 204
    assert link(a)[0] == c.pk


def test_a_link_kept_after_a_delete_survives_reindexing(chain):
    a, b, c = chain
    b.delete()
    for document in (a, c):
        versions.update_versions(document)
    assert link(a) == (c.pk, "revision", INHERITED)


def test_an_admins_link_stays_theirs_when_a_version_is_deleted(chain):
    a, b, c = chain
    versions.link_by_admin(a, b)
    b.delete()
    assert link(a) == (c.pk, "revision", ADMIN)


# ----------------------------------------------- an admin's corrections


@pytest.fixture
def samples(add_sample):
    """The same file twice, as real documents that reindex can read."""
    return add_sample("library-rules.pdf"), add_sample("library-rules.pdf")


def change(client, document, **fields):
    data = {
        "title": document.title,
        "replaced_by": document.replaced_by_id or "",
        "link_kind": document.link_kind,
        "pages-TOTAL_FORMS": 0,
        "pages-INITIAL_FORMS": 0,
        **fields,
    }
    url = reverse("admin:pdf_toolkit_document_change", args=[document.pk])
    return client.post(url, data)


def test_a_wrong_link_an_admin_removes_does_not_come_back(samples, admin_client):
    old, new = samples
    old.refresh_from_db()
    assert old.replaced_by_id == new.pk

    assert change(admin_client, old, replaced_by="", link_kind="").status_code == 302
    assert link(old) == (None, "", "")
    call_command("reindex")
    assert link(old)[0] is link(new)[0] is None
    assert DocumentPair.objects.get().status == "different"


def test_a_link_an_admin_sets_is_kept(add_sample, admin_client):
    rules, exam = add_sample("library-rules.pdf"), add_sample("exam-schedule-autumn-2026.pdf")
    assert change(admin_client, rules, replaced_by=exam.pk).status_code == 302
    assert link(rules) == (exam.pk, "revision", ADMIN)
    call_command("reindex")
    assert link(rules) == (exam.pk, "revision", ADMIN)


def test_a_separated_notice_is_not_linked_to_other_versions_either(chain):
    a, b, c = chain
    versions.separate_by_admin(a.pk, b.pk)
    for document in chain:
        versions.update_versions(document)
    assert link(a)[0] is None
    assert link(b)[0] == c.pk


def test_an_admin_cannot_make_a_loop(chain, admin_client):
    a, b, c = chain
    response = change(admin_client, c, replaced_by=a.pk)
    assert response.status_code == 200
    assert "older version of it" in response.content.decode()
    assert link(c)[0] is None
    with pytest.raises(ValueError):
        versions.link_by_admin(c, a)


def test_saving_only_the_title_leaves_an_automatic_link_alone(samples, admin_client):
    old, new = samples
    old.refresh_from_db()
    assert change(admin_client, old, title="Renamed").status_code == 302
    assert link(old) == (new.pk, "duplicate", AUTO)


@pytest.mark.parametrize("action", ["link", "separate"])
def test_deciding_a_possible_duplicate(add, admin_client, action):
    first = add(body())
    second = add(body(day=6, last=12, ref="CW/FEE/2026/80"), days=5)
    pair = DocumentPair.objects.get()
    url = reverse("admin:pdf_toolkit_documentpair_changelist")
    assert "Hostel fee" in admin_client.get(url).content.decode()

    admin_client.post(url, {"action": action, "_selected_action": [pair.pk]})
    versions.update_versions(second)

    if action == "link":
        assert link(first) == (second.pk, "revision", ADMIN)
        assert not DocumentPair.objects.exists()
    else:
        assert link(first)[0] is None
        assert DocumentPair.objects.get().status == "different"


def test_admin_filter_by_version(chain, admin_client):
    url = reverse("admin:pdf_toolkit_document_changelist")
    shown = {
        value: set(admin_client.get(url, {"replaced": value}).context["cl"].queryset)
        for value in ("yes", "no")
    }
    assert shown == {"yes": set(chain[:2]), "no": {chain[2]}}


# ------------------------------------------------------------- showing


def test_search_shows_only_the_latest_version(chain, client):
    a, b, c = chain
    url = reverse("pdf_toolkit:search")
    data = client.get(url, {"q": "hostel fee"}).json()
    [hit] = data["results"]
    assert (hit["document"]["id"], hit["olderVersions"], hit["replaced"]) == (c.pk, 2, False)
    assert data["replacedMatches"] == 0

    data = client.get(url, {"q": "hostel fee", "all": "1"}).json()
    found = {hit["document"]["id"]: hit["replaced"] for hit in data["results"]}
    assert found == {a.pk: True, b.pk: True, c.pk: False}


def test_search_says_when_only_a_replaced_notice_matches(chain, client):
    data = client.get(reverse("pdf_toolkit:search"), {"q": "before 5 January"}).json()
    assert data["results"] == []
    assert data["replacedMatches"] == 1


def test_table_rows_of_replaced_notices_are_left_out(chain, client):
    for document in chain:
        table = Table.objects.create(
            document=document, number=1, first_page=1, last_page=1, certain=True, heading=[["Item"]]
        )
        TableRow.objects.create(table=table, number=1, page=1, cells=["Rent"], text="Rent")
    url = reverse("pdf_toolkit:search")
    rows = client.get(url, {"q": "Rent"}).json()["tableRows"]
    assert [row["document"]["id"] for row in rows] == [chain[2].pk]
    assert len(client.get(url, {"q": "Rent", "all": "1"}).json()["tableRows"]) == 3


def publish(document, status):
    Document.objects.filter(pk=document.pk).update(publish_status=status)


def search_json(client, query="hostel fee", **more):
    return client.get(reverse("pdf_toolkit:search"), {"q": query, **more}).json()


def found(data):
    return [hit["document"]["id"] for hit in data["results"]]


def test_an_approved_notice_stays_in_search_when_it_is_uploaded_again(db, client):
    """The copy has the same phone number, so it waits for a privacy review."""
    lines = ["Hostel fee for the spring semester", "Call the caretaker on 9876543210"]
    pdf = pdfs.build_pdf([pdfs.TextPage(lines)])

    def upload():
        document = Document(title="Hostel fee")
        document.file.save("hostel-fee.pdf", ContentFile(pdf), save=True)
        index_document(document)
        document.refresh_from_db()
        return document

    def approve(document):
        # A document's text is only stored once it's approved, so it's read again.
        publish(document, PublishStatus.APPROVED)
        index_document(document)

    first = upload()
    assert first.publish_status == PublishStatus.NEEDS_REVIEW
    approve(first)
    copy = upload()
    assert copy.publish_status == PublishStatus.NEEDS_REVIEW
    assert link(first)[0] == copy.pk

    assert found(search_json(client, "caretaker")) == [first.pk]
    approve(copy)
    assert found(search_json(client, "caretaker")) == [copy.pk]


def test_a_version_waiting_for_review_replaces_nothing_yet(chain, client):
    a, b, c = chain
    publish(c, PublishStatus.NEEDS_REVIEW)

    data = search_json(client)
    [hit] = data["results"]
    assert (hit["document"]["id"], hit["olderVersions"], hit["replaced"]) == (b.pk, 1, False)
    # a is still replaced, by b: it matches "before 5 January" and b doesn't.
    assert search_json(client, "before 5 January")["replacedMatches"] == 1
    assert search_json(client, "before 8 January")["replacedMatches"] == 0

    def detail(document):
        return client.get(reverse("pdf_toolkit:document-detail", args=[document.pk])).json()

    assert detail(b)["replacedBy"] is None
    assert detail(a)["replacedBy"]["id"] == b.pk

    publish(c, PublishStatus.REDACTED)
    assert found(search_json(client)) == [c.pk]
    assert detail(b)["replacedBy"]["id"] == c.pk


def test_a_published_version_replaces_those_below_one_that_is_waiting(chain, client):
    a, b, c = chain
    publish(b, PublishStatus.PENDING)

    [hit] = search_json(client)["results"]
    assert (hit["document"]["id"], hit["olderVersions"]) == (c.pk, 1)
    everything = search_json(client, all="1")
    assert {hit["document"]["id"]: hit["replaced"] for hit in everything["results"]} == {
        a.pk: True,
        c.pk: False,
    }


def test_table_rows_stay_while_the_newer_version_waits_for_review(chain, client):
    a, b, c = chain
    for document in chain:
        table = Table.objects.create(
            document=document, number=1, first_page=1, last_page=1, certain=True, heading=[["Item"]]
        )
        TableRow.objects.create(table=table, number=1, page=1, cells=["Rent"], text="Rent")
    publish(c, PublishStatus.NEEDS_REVIEW)
    rows = search_json(client, "Rent")["tableRows"]
    assert [row["document"]["id"] for row in rows] == [b.pk]


def test_a_replaced_notice_can_be_opened_and_says_so(chain, client):
    a, b, c = chain

    def detail(document):
        return client.get(reverse("pdf_toolkit:document-detail", args=[document.pk])).json()

    first = detail(a)
    assert (first["replacedBy"]["id"], first["replacedBy"]["kind"]) == (c.pk, "revision")
    assert first["replaces"] == []
    assert [older["id"] for older in detail(b)["replaces"]] == [a.pk]
    last = detail(c)
    assert last["replacedBy"] is None
    assert [older["id"] for older in last["replaces"]] == [b.pk, a.pk]


def test_uploading_says_what_it_replaces(add_sample, admin_client):
    old = add_sample("library-rules.pdf")
    with (SAMPLES / "library-rules.pdf").open("rb") as f:
        url = reverse("pdf_toolkit:document-list")
        data = admin_client.post(url, {"title": "Library rules", "file": f}).json()
    assert [older["id"] for older in data["replaces"]] == [old.pk]
    assert visible("library") == {data["id"]}
