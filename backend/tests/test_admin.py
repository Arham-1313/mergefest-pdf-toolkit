import sys

import pytest
from django.contrib.admin.sites import site
from django.core.files import File
from django.core.files.base import ContentFile
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from pdf_toolkit.extraction import index_document
from pdf_toolkit.models import Document
from pdf_toolkit.search import search_pages
from pdf_toolkit.views import thumbnail_url

from . import pdfs
from .conftest import SAMPLES

NOT_A_PDF = b"%PDF-1.4 this is not really a pdf"


@pytest.fixture
def documents(add_sample, monkeypatch):
    """One document for each state the admin filters need to tell apart."""
    monkeypatch.setitem(sys.modules, "pytesseract", None)
    good = add_sample("library-rules.pdf")
    scan = add_sample("sports-winter-timings-scan.pdf")

    # One page of three can't be read, the others are fine.
    partial = Document(title="Partial")
    partial.file.save("partial.pdf", ContentFile(pdfs.one_broken_page()), save=True)
    assert index_document(partial) is True

    # Extraction really fails: nothing could be read, so there are no pages.
    broken = Document(title="Broken")
    broken.file.save("broken.pdf", ContentFile(NOT_A_PDF), save=True)
    assert index_document(broken) is False

    # Extraction worked once, then failed on a re-index of the same file
    # (say the extraction code changed): the old pages stay.
    stale = add_sample("hostel-fee-spring-2027.pdf")
    with monkeypatch.context() as m:
        m.setattr("pdf_toolkit.extraction._extract", _raise_broken)
        assert index_document(stale) is False
    assert stale.pages.exists()

    # Replaced with a file that can't be read: the old file's pages go.
    replaced = add_sample("internship-registration-2027.pdf")
    replaced.file.save("replaced.pdf", ContentFile(NOT_A_PDF), save=True)
    assert index_document(replaced) is False
    assert not replaced.pages.exists()

    # Never went through extraction at all.
    never_indexed = Document(title="Never indexed")
    never_indexed.file.save("waiting.pdf", ContentFile(NOT_A_PDF), save=True)

    return {
        "good": good,
        "scan": scan,
        "partial": partial,
        "broken": broken,
        "stale": stale,
        "replaced": replaced,
        "never_indexed": never_indexed,
    }


def _raise_broken(_pdf_bytes):
    raise ValueError("broken")


def listed(admin_client, **params):
    """The documents the admin's list page shows for these query parameters."""
    response = admin_client.get(reverse("admin:pdf_toolkit_document_changelist"), params)
    assert response.status_code == 200
    return set(response.context["cl"].queryset)


def test_changelist_without_filters_lists_everything(admin_client, documents):
    assert listed(admin_client) == set(documents.values())


def test_extraction_failed_filter(admin_client, documents):
    shown = listed(admin_client, extraction_failed="yes")

    assert shown == {documents["broken"], documents["stale"], documents["replaced"]}


def test_no_text_filter(admin_client, documents):
    shown = listed(admin_client, text_found="no")

    assert shown == {documents["scan"], documents["never_indexed"]}


def test_some_pages_missing_filter(admin_client, documents):
    shown = listed(admin_client, pages_missing="some")

    assert shown == {documents["partial"]}


def test_changelist_counts_pages_without_text(admin_client, documents):
    response = admin_client.get(reverse("admin:pdf_toolkit_document_changelist"))

    counts = {doc.title: doc.missing_count for doc in response.context["cl"].result_list}
    assert counts["Partial"] == 1
    assert counts["library-rules"] == 0
    assert counts["sports-winter-timings-scan"] == 1


def test_change_page_shows_how_each_page_was_read(admin_client, documents):
    url = reverse("admin:pdf_toolkit_document_change", args=[documents["partial"].pk])
    response = admin_client.get(url)

    content = response.content.decode()
    assert content.count("From the PDF") == 2
    assert "Missing" in content
    assert "Unsupported filter /NoSuchDecode" in content
    assert "file_sha256" not in response.context["adminform"].form.fields


def test_uploading_a_file_with_missing_pages_warns(admin_client, db, monkeypatch):
    monkeypatch.setitem(sys.modules, "pytesseract", None)
    upload = ContentFile(pdfs.one_broken_page(), name="upload.pdf")

    response = admin_client.post(
        reverse("admin:pdf_toolkit_document_add"),
        {
            "title": "Uploaded",
            "file": upload,
            "pages-TOTAL_FORMS": "0",
            "pages-INITIAL_FORMS": "0",
        },
        follow=True,
    )

    messages = [str(m) for m in response.context["messages"]]
    assert any("1 of 3 page(s) have no text" in m for m in messages), messages


def test_replacing_with_a_broken_file_removes_the_old_text_from_search(
    admin_client, add_sample, monkeypatch
):
    """Regression test for PR #84's review: upload a corrected file that can't
    be read, and the old file's text must stop showing up in search."""
    document = add_sample("library-rules.pdf")
    assert [hit.document for hit in search_pages("library")] == [document]
    pages = list(document.pages.all())
    data = {
        "title": document.title,
        "file": ContentFile(NOT_A_PDF, name="corrupted.pdf"),
        "pages-TOTAL_FORMS": str(len(pages)),
        "pages-INITIAL_FORMS": str(len(pages)),
    }
    for i, page in enumerate(pages):
        data[f"pages-{i}-id"] = str(page.pk)
        data[f"pages-{i}-document"] = str(document.pk)

    response = admin_client.post(
        reverse("admin:pdf_toolkit_document_change", args=[document.pk]), data
    )

    assert response.status_code == 302
    document.refresh_from_db()
    assert document.file.name.endswith("corrupted.pdf")
    assert document.index_error
    assert (document.page_count, document.pages.count()) == (0, 0)
    assert search_pages("library") == []


def changelist_html(admin_client):
    response = admin_client.get(reverse("admin:pdf_toolkit_document_changelist"))
    assert response.status_code == 200
    return response.content.decode()


def test_changelist_shows_a_thumbnail_for_each_document_that_has_one(admin_client, documents):
    content = changelist_html(admin_client)

    with_thumbnail = [doc for doc in documents.values() if doc.thumbnail]
    assert documents["good"] in with_thumbnail
    for doc in with_thumbnail:
        assert f'<img src="{thumbnail_url(doc)}"' in content
    assert content.count("/thumbnail/?v=") == len(with_thumbnail)


@pytest.mark.parametrize("name", ["broken", "never_indexed"])
def test_document_without_a_thumbnail_shows_a_dash(admin_client, documents, name):
    document = documents[name]
    assert not document.thumbnail
    model_admin = site._registry[Document]

    assert model_admin.thumbnail_small(document) == "-"
    assert model_admin.thumbnail_large(document) == "-"

    url = reverse("admin:pdf_toolkit_document_change", args=[document.pk])
    content = admin_client.get(url).content.decode()
    assert "/thumbnail/" not in content


def test_change_page_shows_a_bigger_thumbnail_that_opens_the_pdf(admin_client, documents):
    document = documents["good"]
    url = reverse("admin:pdf_toolkit_document_change", args=[document.pk])

    content = admin_client.get(url).content.decode()

    file_url = reverse("pdf_toolkit:document-file", args=[document.pk])
    assert f'<a href="{file_url}" target="_blank" rel="noopener">' in content
    assert f'<img src="{thumbnail_url(document)}"' in content


def test_thumbnail_comes_through_the_thumbnail_view(admin_client, documents):
    document = documents["good"]
    src = thumbnail_url(document)
    assert src.startswith(reverse("pdf_toolkit:document-thumbnail", args=[document.pk]))

    response = admin_client.get(src)

    assert response.status_code == 200
    assert response["Content-Type"] == "image/jpeg"


def test_replacing_the_file_changes_the_thumbnail_url(admin_client, add_sample):
    document = add_sample("library-rules.pdf")
    old_src = thumbnail_url(document)

    replacement = SAMPLES / "hostel-fee-spring-2027.pdf"
    with replacement.open("rb") as f:
        document.file.save(replacement.name, File(f), save=True)
    assert index_document(document)
    document.refresh_from_db()

    new_src = thumbnail_url(document)
    assert new_src != old_src
    content = changelist_html(admin_client)
    assert f'<img src="{new_src}"' in content
    assert old_src not in content


def test_thumbnails_do_not_add_a_query_per_row(admin_client, add_sample, django_assert_num_queries):
    add_sample("library-rules.pdf")
    with CaptureQueriesContext(connection) as one_document:
        changelist_html(admin_client)

    add_sample("hostel-fee-spring-2027.pdf")
    add_sample("internship-registration-2027.pdf")
    add_sample("exam-schedule-autumn-2026.pdf")

    with django_assert_num_queries(len(one_document)):
        content = changelist_html(admin_client)
    assert content.count("/thumbnail/?v=") == 4
