import re
from datetime import date
from functools import wraps

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.paginator import EmptyPage, PageNotAnInteger, Paginator
from django.core.validators import FileExtensionValidator
from django.http import FileResponse, Http404, HttpResponse, JsonResponse, QueryDict
from django.http.multipartparser import MultiPartParserError
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils.datastructures import MultiValueDict
from django.utils.module_loading import import_string
from django.views.decorators.http import require_GET, require_http_methods

from . import registry
from .extraction import schedule_extraction
from .models import Document, PublishStatus
from .pdf_response import pdf_response
from .search import TooManyWords, replaced_matches, search_pages, search_table_rows
from .signatures import signature_json
from .validators import validate_pdf_upload
from .versions import older_versions, shown_versions

PUBLISHED_STATUSES = (
    PublishStatus.CLEAN,
    PublishStatus.APPROVED,
    PublishStatus.REDACTED,
)


def published_documents():
    return (
        Document.objects.exclude(publish_status=PublishStatus.PENDING)
        .exclude(publish_status=PublishStatus.NEEDS_REVIEW)
        .select_related("signature_check")
    )


PAGE_SIZE = 50
PDF_EXTENSION_VALIDATOR = FileExtensionValidator(["pdf"])


def default_can_manage(request):
    return request.user.is_staff


def _can_manage(request):
    check = getattr(settings, "PDF_TOOLKIT_CAN_MANAGE", None)
    if check is None:
        return default_can_manage(request)
    if isinstance(check, str):
        check = import_string(check)
    return bool(check(request))


def _check_manage_permission(request):
    if not request.user.is_authenticated:
        return JsonResponse({"error": "Log in to manage documents."}, status=401)
    if not _can_manage(request):
        return JsonResponse({"error": "You don't have permission to manage documents."}, status=403)
    return None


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
        "signature": signature_json(document),
    }


@login_required_if_set
def _document_list_get(request):
    page_size = getattr(settings, "PDF_TOOLKIT_PAGE_SIZE", PAGE_SIZE)
    paginator = Paginator(published_documents(), page_size)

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


def _clean_fields(data, files, fields):
    """Check the given fields of an upload or a change.

    Returns the values to save, and one error message for each wrong field.
    """
    values, errors = {}, {}
    if "title" in fields:
        title = data.get("title", "").strip()
        max_length = Document._meta.get_field("title").max_length
        if not title:
            errors["title"] = "This field is required."
        elif len(title) > max_length:
            errors["title"] = f"Ensure this value has at most {max_length} characters."
        else:
            values["title"] = title

    if "file" in fields:
        uploaded = files.get("file")
        if uploaded is None:
            errors["file"] = "This field is required."
        else:
            try:
                PDF_EXTENSION_VALIDATOR(uploaded)
                validate_pdf_upload(uploaded)
                values["file"] = uploaded
            except ValidationError as error:
                errors["file"] = " ".join(error.messages)
    return values, errors


def managed_document_json(pk):
    """A document as the people who manage it get it after an upload or a change."""
    # Reading the PDF also changes the thumbnail and the signature, so start afresh.
    document = Document.objects.select_related("signature_check").get(pk=pk)
    return {
        **document_json(document),
        **versions_json(document),
        "extractionStatus": document.extraction_status,
    }


def _document_create(request):
    denied = _check_manage_permission(request)
    if denied is not None:
        return denied

    values, errors = _clean_fields(request.POST, request.FILES, ["title", "file"])
    if errors:
        return JsonResponse({"errors": errors}, status=400)

    document = Document(**values)
    document.save()
    schedule_extraction(document)
    return JsonResponse(managed_document_json(document.pk), status=201)


@require_http_methods(["GET", "POST"])
def document_list(request):
    if request.method == "POST":
        return _document_create(request)
    return _document_list_get(request)


def versions_json(document):
    """What replaced a document, if anything did, and what it replaces."""
    shown = shown_versions([document.pk])[document.pk]
    older = older_versions([document.pk])[document.pk]
    # Versions waiting for a privacy review aren't named, like everywhere else.
    others = published_documents().in_bulk([shown, *older])
    replaced_by = None
    if shown != document.pk:
        # The newest published version, which isn't always the next one.
        replaced_by = {**document_json(others[shown]), "kind": document.link_kind}
    older = [pk for pk in older if pk in others]
    return {
        "replacedBy": replaced_by,
        "replaces": [
            {**document_json(others[pk]), "kind": others[pk].link_kind}
            for pk in sorted(older, key=lambda pk: (others[pk].uploaded_at, pk), reverse=True)
        ],
    }


@login_required_if_set
def _document_detail_get(request, pk):
    document = get_object_or_404(published_documents(), pk=pk)
    return JsonResponse({**document_json(document), **versions_json(document)})


def _read_form(request):
    """The form data and files of a PATCH, which Django only reads for a POST.

    Returns None if the body isn't a form.
    """
    if request.content_type == "multipart/form-data":
        return request.parse_file_upload(request.META, request)
    if request.content_type == "application/x-www-form-urlencoded":
        return QueryDict(request.body, encoding=request.encoding), MultiValueDict()
    return None


def _document_update(request, pk):
    denied = _check_manage_permission(request)
    if denied is not None:
        return denied
    document = get_object_or_404(Document, pk=pk)

    try:
        form = _read_form(request)
    except MultiPartParserError:
        return JsonResponse({"error": "The form data couldn't be read."}, status=400)
    if form is None:
        return JsonResponse({"error": "Send the changes as multipart/form-data."}, status=415)
    data, files = form
    sent = [field for field in ("title", "file") if field in data or field in files]
    if not sent:
        return JsonResponse({"error": "Send a title, a file, or both."}, status=400)
    values, errors = _clean_fields(data, files, sent)
    if errors:
        return JsonResponse({"errors": errors}, status=400)

    if "file" in values and document.publish_status in PUBLISHED_STATUSES:
        # Only the old file was checked, so the new one stays hidden until it is too.
        values["publish_status"] = PublishStatus.PENDING
    for field, value in values.items():
        setattr(document, field, value)
    # Only these fields: the PDF may be being read right now, which saves the others.
    document.save(update_fields=list(values))
    if "file" in values:
        schedule_extraction(document, replacement=True)
    return JsonResponse(managed_document_json(document.pk))


def _document_delete(request, pk):
    denied = _check_manage_permission(request)
    if denied is not None:
        return denied
    document = get_object_or_404(Document, pk=pk)
    document.delete()
    return HttpResponse(status=204)


@require_http_methods(["GET", "PATCH", "DELETE"])
def document_detail(request, pk):
    if request.method == "PATCH":
        return _document_update(request, pk)
    if request.method == "DELETE":
        return _document_delete(request, pk)
    return _document_detail_get(request, pk)


@require_GET
@login_required_if_set
def document_file(request, pk):
    document = get_object_or_404(published_documents(), pk=pk)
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
    document = get_object_or_404(published_documents(), pk=pk)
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


def published_older_versions(ids):
    """{id: ids of the published documents it replaces}, as documents/<id>/ lists them."""
    older = older_versions(ids)
    found = {pk for versions in older.values() for pk in versions}
    published = set(published_documents().filter(pk__in=found).values_list("pk", flat=True))
    return {
        pk: [other for other in versions if other in published] for pk, versions in older.items()
    }


def hit_json(hit, older, shown):
    if hit.document is not None:
        pk = hit.document.pk
        return {
            "document": document_json(hit.document),
            "page": hit.page,
            "snippet": hit.snippet,
            "olderVersions": len(older[pk]),
            "replaced": shown.get(pk, pk) != pk,
            "matchingPages": hit.matching_pages,
        }
    return {
        "object": object_json(hit),
        "page": hit.page,
        "snippet": hit.snippet,
        "matchingPages": hit.matching_pages,
    }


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
    document = get_object_or_404(published_documents(), pk=pk)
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
    dates = {"date_from": date_from, "date_to": date_to}
    everything = request.GET.get("all") == "1"
    try:
        hits = search_pages(query, **dates, user=request.user, include_replaced=everything)
    except TooManyWords as error:
        return JsonResponse({"error": str(error)}, status=400)
    rows = search_table_rows(query, **dates, include_replaced=everything)
    documents = [hit.document for hit in hits if hit.document is not None]
    older = published_older_versions({document.pk for document in documents})
    # Only a document with a newer version can have been replaced.
    shown = shown_versions({document.pk for document in documents if document.replaced_by_id})
    return JsonResponse(
        {
            "query": query,
            "results": [hit_json(hit, older, shown) for hit in hits],
            # Replaced documents that match when their latest version doesn't.
            "replacedMatches": 0 if everything else replaced_matches(query, **dates),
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
