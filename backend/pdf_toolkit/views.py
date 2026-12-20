import re
from datetime import date
from functools import wraps

from django.conf import settings
from django.core.paginator import EmptyPage, PageNotAnInteger, Paginator
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.views.decorators.http import require_GET

from . import registry
from .models import Document
from .pdf_response import pdf_response
from .search import search_pages, search_table_rows

PAGE_SIZE = 50


def thumbnail_version(document):
    if not document.indexed_at:
        return None
    return str(int(document.indexed_at.timestamp() * 1_000_000))


def login_required_if_set(view):
    """Apps that only show documents to logged-in users set PDF_TOOLKIT_LOGIN_REQUIRED."""

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if getattr(settings, "PDF_TOOLKIT_LOGIN_REQUIRED", False):
            if not request.user.is_authenticated:
                return JsonResponse({"error": "Log in to see documents."}, status=401)
        return view(request, *args, **kwargs)

    return wrapper


def thumbnail_url(document):
    if not document.thumbnail:
        return None
    url = reverse("pdf_toolkit:document-thumbnail", args=[document.pk])
    version = thumbnail_version(document)
    if version:
        # A new version number in the URL makes browsers fetch a replaced image.
        return f"{url}?v={version}"
    return url


def document_json(document):
    return {
        "id": document.pk,
        "title": document.title,
        "uploadedAt": document.uploaded_at.isoformat(),
        "pageCount": document.page_count,
        "fileUrl": reverse("pdf_toolkit:document-file", args=[document.pk]),
        "thumbnailUrl": thumbnail_url(document),
    }


@require_GET
@login_required_if_set
def document_list(request):
    page_size = getattr(settings, "PDF_TOOLKIT_PAGE_SIZE", PAGE_SIZE)
    paginator = Paginator(Document.objects.all(), page_size)

    try:
        page = paginator.page(request.GET.get("page", 1))
    except PageNotAnInteger:
        return JsonResponse({"error": "The page must be a whole number."}, status=400)
    except EmptyPage:
        return JsonResponse({"error": "That page does not exist."}, status=404)

    url = reverse("pdf_toolkit:document-list")
    next_url = f"{url}?page={page.next_page_number()}" if page.has_next() else None
    previous_url = f"{url}?page={page.previous_page_number()}" if page.has_previous() else None

    return JsonResponse(
        {
            "count": paginator.count,
            "next": next_url,
            "previous": previous_url,
            "results": [document_json(d) for d in page.object_list],
        }
    )


@require_GET
@login_required_if_set
def document_detail(request, pk):
    document = get_object_or_404(Document, pk=pk)
    return JsonResponse(document_json(document))


@require_GET
@login_required_if_set
def document_file(request, pk):
    document = get_object_or_404(Document, pk=pk)
    try:
        return pdf_response(request, document)
    except FileNotFoundError:
        raise Http404("The file for this document is missing.") from None


def table_json(table):
    data = {
        "firstPage": table.first_page,
        "lastPage": table.last_page,
        "certain": table.certain,
    }
    if not table.certain:
        return {**data, "reasons": table.reasons}
    rows = [{"page": row.page, "cells": row.cells} for row in table.rows.all()]
    return {**data, "columns": table.columns, "rows": rows}


@require_GET
@login_required_if_set
def document_tables(request, pk):
    document = get_object_or_404(Document, pk=pk)
    tables = document.tables.prefetch_related("rows")
    return JsonResponse({"results": [table_json(table) for table in tables]})


def object_json(hit):
    """A search hit on a registered app's object, pointing back to that object."""
    registration = registry.registration_for(type(hit.obj))
    obj = hit.obj
    if registration.file_url:
        file_url = registration.file_url(obj)
    else:
        # A plain /media/ link: fine for public files, but it isn't protected
        # by visible_to, so apps with private files should pass file_url.
        file_url = getattr(obj, registration.file_field).url
    return {
        "type": registration.label,
        "id": obj.pk,
        "title": str(registration.title(obj)),
        "url": registration.url(obj) if registration.url else None,
        "fileUrl": file_url,
        "date": hit.source.date.isoformat(),
    }


def hit_json(hit):
    if hit.document is not None:
        return {"document": document_json(hit.document), "page": hit.page, "snippet": hit.snippet}
    return {"object": object_json(hit), "page": hit.page, "snippet": hit.snippet}


def parse_date(request, name):
    """The date in the `name` parameter, or None if it's missing or empty."""
    value = request.GET.get(name, "")
    if not value:
        return None
    # fromisoformat alone also accepts forms like 20261201 on Python 3.11+.
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    raise ValueError(f"'{name}' must be a date like 2026-12-01.")


@require_GET
@login_required_if_set
def document_thumbnail(request, pk):
    document = get_object_or_404(Document, pk=pk)
    if not document.thumbnail:
        raise Http404("This document has no thumbnail.")
    try:
        f = document.thumbnail.open("rb")
    except FileNotFoundError:
        raise Http404("The thumbnail for this document is missing.") from None
    response = FileResponse(f, content_type="image/jpeg")
    if getattr(settings, "PDF_TOOLKIT_LOGIN_REQUIRED", False):
        # Images behind a login must not be kept by browser or shared caches.
        response["Cache-Control"] = "private, no-store"
    else:
        version = thumbnail_version(document)
        if version is not None and request.GET.get("v") == version:
            response["Cache-Control"] = "public, max-age=31536000, immutable"
        else:
            response["Cache-Control"] = "public, max-age=0, must-revalidate"
    return response


@require_GET
@login_required_if_set
def search(request):
    query = request.GET.get("q", "")
    try:
        date_from = parse_date(request, "from")
        date_to = parse_date(request, "to")
        if date_from and date_to and date_from > date_to:
            raise ValueError("'from' must not be later than 'to'.")
    except ValueError as error:
        return JsonResponse({"error": str(error)}, status=400)
    hits = search_pages(query, date_from=date_from, date_to=date_to, user=request.user)
    rows = search_table_rows(query, date_from=date_from, date_to=date_to)
    return JsonResponse(
        {
            "query": query,
            "results": [hit_json(hit) for hit in hits],
            "tableRows": [
                {
                    "document": document_json(row.table.document),
                    "page": row.page,
                    "columns": row.table.columns,
                    "cells": row.cells,
                }
                for row in rows
            ],
        }
    )
