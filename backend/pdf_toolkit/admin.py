from django import forms
from django.contrib import admin, messages
from django.core.files.base import ContentFile
from django.db.models import Count, Exists, OuterRef, Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html
from django.utils.timesince import timesince

from .extraction import SKIPPED, schedule_extraction, use_celery
from .models import Document, DocumentPair, IndexedFile, Page, PiiFinding, PublishStatus
from .pii import redact_pdf_bytes, render_page_preview_png
from .recovery import timeout_seconds
from .validators import validate_pdf_upload
from .versions import family, link_by_admin, separate_by_admin, would_loop
from .views import thumbnail_url


class ExtractionFailedFilter(admin.SimpleListFilter):
    title = "Text extraction"
    parameter_name = "extraction_failed"

    def lookups(self, request, model_admin):
        return [("yes", "Failed")]

    def queryset(self, request, queryset):
        if self.value() == "yes":
            return queryset.exclude(index_error="")
        return queryset


class NoTextFilter(admin.SimpleListFilter):
    title = "Extracted text"
    parameter_name = "text_found"

    def lookups(self, request, model_admin):
        return [("no", "No text found")]

    def queryset(self, request, queryset):
        if self.value() == "no":
            pages_with_text = Page.objects.filter(document=OuterRef("pk")).exclude(text="")
            return queryset.filter(index_error="").exclude(Exists(pages_with_text))
        return queryset


class SomePagesMissingFilter(admin.SimpleListFilter):
    title = "Pages without text"
    parameter_name = "pages_missing"

    def lookups(self, request, model_admin):
        return [("some", "Only some pages")]

    def queryset(self, request, queryset):
        if self.value() == "some":
            pages = Page.objects.filter(document=OuterRef("pk"))
            return queryset.filter(
                Exists(pages.filter(source=Page.Source.MISSING)),
                Exists(pages.exclude(text="")),
                index_error="",
            )
        return queryset


class ReplacedFilter(admin.SimpleListFilter):
    title = "Version"
    parameter_name = "replaced"

    def lookups(self, request, model_admin):
        return [("no", "Latest"), ("yes", "Replaced by a newer one")]

    def queryset(self, request, queryset):
        if self.value() in ("yes", "no"):
            return queryset.filter(replaced_by__isnull=self.value() == "no")
        return queryset


class PageInline(admin.TabularInline):
    model = Page
    fields = ["number", "source", "error", "text"]
    readonly_fields = ["number", "source", "error", "text"]
    extra = 0
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


class DocumentPiiFindingInline(admin.TabularInline):
    model = PiiFinding
    fields = ["page_number", "category", "matched_text", "context", "is_fine", "page_preview"]
    readonly_fields = ["page_number", "category", "matched_text", "context", "page_preview"]
    extra = 0
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False

    @admin.display(description="Page preview")
    def page_preview(self, obj):
        if not obj or not obj.pk or not obj.document_id:
            return "-"
        url = reverse(
            "admin:pdf_toolkit_document_pii_preview",
            args=[obj.document_id, obj.page_number],
        )
        lt, gt = chr(60), chr(62)
        tpl = (
            lt
            + 'a href="{}" target="_blank" rel="noopener"'
            + gt
            + lt
            + 'img src="{}" alt="Page {} preview" style="max-height:140px;border:1px solid #ccc;" /'
            + gt  # noqa: E501
            + lt
            + "/a"
            + gt
        )
        return format_html(tpl, url, url, obj.page_number)


class IndexedFilePiiFindingInline(admin.TabularInline):
    model = PiiFinding
    fields = ["page_number", "category", "matched_text", "context", "is_fine"]
    readonly_fields = ["page_number", "category", "matched_text", "context", "is_fine"]
    extra = 0
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


class DocumentAdminForm(forms.ModelForm):
    class Meta:
        model = Document
        fields = ["title", "file", "replaced_by", "link_kind"]

    def clean_replaced_by(self):
        newer = self.cleaned_data["replaced_by"]
        if newer and self.instance.pk and would_loop(self.instance.pk, newer.pk):
            raise forms.ValidationError("That is this document, or an older version of it.")
        return newer

    def clean_file(self):
        file = self.cleaned_data["file"]
        if "file" in self.changed_data:
            validate_pdf_upload(file)
        return file


def _missing_ocr_note(document):
    page = document.pages.filter(
        source=Page.Source.MISSING, error__contains="missing OCR language data"
    ).first()
    return page.error if page else ""


def redact_and_publish_document(document: Document) -> str:
    active_findings = list(document.pii_findings.filter(is_fine=False))
    if not active_findings:
        document.publish_status = PublishStatus.APPROVED
        document.save(update_fields=["publish_status"])
        schedule_extraction(document)
        return PublishStatus.APPROVED

    with document.file.open("rb") as f:
        original_bytes = f.read()

    redacted_bytes = redact_pdf_bytes(original_bytes, active_findings)
    orig_name = document.file.name.rsplit("/", 1)[-1] or "document.pdf"
    document.publish_status = PublishStatus.REDACTED
    document.file.save(orig_name, ContentFile(redacted_bytes), save=True)
    schedule_extraction(document)
    document.pii_findings.filter(is_fine=False).delete()
    document.publish_status = PublishStatus.REDACTED
    document.save(update_fields=["publish_status"])
    return PublishStatus.REDACTED


@admin.register(Document)
class DocumentAdmin(admin.ModelAdmin):
    form = DocumentAdminForm
    list_display = [
        "thumbnail_small",
        "title",
        "publish_status",
        "extraction_status",
        "reading_time",
        "page_count",
        "pages_missing",
        "uploaded_at",
        "has_text",
        "replaced_by",
    ]
    list_select_related = ["replaced_by"]
    autocomplete_fields = ["replaced_by"]
    list_filter = [
        ReplacedFilter,
        "publish_status",
        "extraction_status",
        ExtractionFailedFilter,
        NoTextFilter,
        SomePagesMissingFilter,
    ]
    search_fields = ["title"]
    readonly_fields = [
        "publish_status",
        "thumbnail_large",
        "extraction_status",
        "extraction_version",
        "extraction_started_at",
        "reading_time",
        "page_count",
        "uploaded_at",
        "indexed_at",
        "index_error",
        "file_sha256",
        "link_source",
    ]
    inlines = [PageInline]
    actions = ["publish_redacted", "approve_without_redacting", "reindex"]

    def get_inlines(self, request, obj=None):
        if obj is not None and obj.pii_findings.exists():
            return [DocumentPiiFindingInline, PageInline]
        return [PageInline]

    def get_urls(self):
        lt, gt = chr(60), chr(62)
        custom = [
            path(
                lt + "int:document_id" + gt + "/pii-preview/" + lt + "int:page_number" + gt + "/",
                self.admin_site.admin_view(self.pii_preview_view),
                name="pdf_toolkit_document_pii_preview",
            ),
        ]
        return custom + super().get_urls()

    def pii_preview_view(self, request, document_id, page_number):
        document = get_object_or_404(Document, pk=document_id)
        try:
            with document.file.open("rb") as f:
                pdf_bytes = f.read()
            png = render_page_preview_png(
                pdf_bytes,
                page_number,
                list(document.pii_findings.filter(page_number=page_number)),
            )
        except Exception:
            raise Http404("Could not render page preview.") from None
        return HttpResponse(png, content_type="image/png")

    @admin.display(description="Reading time", ordering="extraction_started_at")
    def reading_time(self, obj):
        start = obj.extraction_started_at
        if obj.extraction_status != Document.ExtractionStatus.BEING_READ or not start:
            return None
        now = timezone.now()
        last_seen = obj.extraction_heartbeat_at or start
        elapsed = timesince(start, now)
        if (now - last_seen).total_seconds() > timeout_seconds():
            return f"{elapsed} (stuck)"
        return elapsed

    def get_queryset(self, request):
        missing = Count("pages", filter=Q(pages__source=Page.Source.MISSING))
        pages_with_text = Page.objects.filter(document=OuterRef("pk")).exclude(text="")
        return (
            super()
            .get_queryset(request)
            .annotate(missing_count=missing, text_found=Exists(pages_with_text))
        )

    @admin.display(description="Pages without text", ordering="missing_count")
    def pages_missing(self, obj):
        return obj.missing_count or "-"

    @admin.display(description="Page 1")
    def thumbnail_small(self, obj):
        url = thumbnail_url(obj)
        if not url:
            return "-"
        return format_html('<img src="{}" alt="" style="height: 60px">', url)

    @admin.display(description="Page 1")
    def thumbnail_large(self, obj):
        url = thumbnail_url(obj)
        if not url:
            return "-"
        file_url = reverse("pdf_toolkit:document-file", args=[obj.pk])
        return format_html(
            '<a href="{}" target="_blank" rel="noopener">'
            '<img src="{}" alt="Page 1 of {}" style="max-width: 240px; border: 1px solid #ccc">'
            "</a>",
            file_url,
            url,
            obj.title,
        )

    @admin.display(boolean=True, description="Text found", ordering="text_found")
    def has_text(self, obj):
        return obj.text_found

    def save_model(self, request, obj, form, change):
        relinked = bool({"replaced_by", "link_kind"} & set(form.changed_data))
        before = form.initial.get("replaced_by") if change else None
        if relinked:
            # Never changed by detection from now on (see versions.py).
            obj.link_source = Document.LinkSource.ADMIN if obj.replaced_by_id else ""
            obj.link_kind = obj.replaced_by_id and (obj.link_kind or Document.LinkKind.REVISION)
            obj.link_kind = obj.link_kind or ""
        super().save_model(request, obj, form, change)
        if relinked:
            if obj.replaced_by_id:
                link_by_admin(obj, obj.replaced_by, obj.link_kind)
            if before and before != obj.replaced_by_id and before not in family(obj.pk):
                separate_by_admin(obj.pk, before)
        if "file" in form.changed_data:
            result = schedule_extraction(obj, replacement=change)
            if result is None:
                self.message_user(
                    request,
                    "Saved. Text extraction is running in the background.",
                    messages.INFO,
                )
            elif not result:
                self.message_user(
                    request,
                    f"Saved, but the text couldn't be read: {obj.index_error}",
                    messages.WARNING,
                )
                return
            if obj.publish_status == PublishStatus.NEEDS_REVIEW:
                count = obj.pii_findings.count()
                self.message_user(
                    request,
                    f"Held from publishing: found {count} possible personal detail(s). Review them below.",  # noqa: E501
                    messages.WARNING,
                )
            ocr_note = _missing_ocr_note(obj)
            if ocr_note:
                self.message_user(
                    request,
                    f"Saved, but OCR couldn't run: {ocr_note}",
                    messages.WARNING,
                )
                return
            missing = obj.pages.filter(source=Page.Source.MISSING).count()
            if missing:
                self.message_user(
                    request,
                    f"Saved, but {missing} of {obj.page_count} page(s) have no text.",
                    messages.WARNING,
                )

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        doc = form.instance
        if (
            doc.publish_status == PublishStatus.NEEDS_REVIEW
            and doc.extraction_status != Document.ExtractionStatus.FAILED
            and not doc.pii_findings.filter(is_fine=False).exists()
        ):
            doc.publish_status = PublishStatus.APPROVED
            doc.save(update_fields=["publish_status"])

    @admin.action(description="Publish redacted copy")
    def publish_redacted(self, request, queryset):
        redacted_count = 0
        approved_count = 0
        for doc in queryset:
            status = redact_and_publish_document(doc)
            if status == PublishStatus.REDACTED:
                redacted_count += 1
            else:
                approved_count += 1
        self.message_user(
            request,
            f"Published {redacted_count} redacted document(s) and approved {approved_count} document(s).",  # noqa: E501
        )

    @admin.action(description="Approve without redacting")
    def approve_without_redacting(self, request, queryset):
        updated = 0
        for doc in queryset:
            doc.pii_findings.update(is_fine=True)
            doc.publish_status = PublishStatus.APPROVED
            doc.save(update_fields=["publish_status"])
            updated += 1
        self.message_user(request, f"Approved {updated} document(s) without redacting.")

    @admin.action(description="Extract the text again")
    def reindex(self, request, queryset):
        count = skipped = 0
        failed = []
        ocr_warnings = []
        for doc in queryset:
            result = schedule_extraction(doc)
            if result is SKIPPED:
                skipped += 1
            elif result is False:
                failed.append(doc.title)
            else:
                count += 1
                if result is True:
                    note = _missing_ocr_note(doc)
                    if note and note not in ocr_warnings:
                        ocr_warnings.append(note)
        if skipped:
            self.message_user(request, f"Skipped {skipped} active or changed document(s).")
        if failed:
            self.message_user(request, f"Failed: {', '.join(failed)}", messages.WARNING)
        elif count:
            action = "Queued text extraction for" if use_celery() else "Extracted text from"
            self.message_user(request, f"{action} {count} document(s).")
        for note in ocr_warnings:
            self.message_user(request, f"OCR couldn't run: {note}", messages.WARNING)


@admin.register(DocumentPair)
class DocumentPairAdmin(admin.ModelAdmin):
    """Similar documents that weren't linked, for a person to decide."""

    list_display = ["__str__", "older_link", "newer_link", "similarity", "reason", "status"]
    list_display_links = None
    list_filter = ["status"]
    list_select_related = ["first", "second"]
    search_fields = ["first__title", "second__title"]
    actions = ["link", "separate"]

    @admin.display(description="Older")
    def older_link(self, obj):
        return self._document_link(obj.older)

    @admin.display(description="Newer")
    def newer_link(self, obj):
        return self._document_link(obj.newer)

    def _document_link(self, document):
        url = reverse("admin:pdf_toolkit_document_change", args=[document.pk])
        return format_html('<a href="{}">{}</a>', url, document)

    @admin.action(
        description="Same notice: the newer one replaces the older", permissions=["change"]
    )
    def link(self, request, queryset):
        linked = 0
        for pair in queryset.select_related("first", "second"):
            try:
                link_by_admin(pair.older, pair.newer, pair.link_kind)
                linked += 1
            except ValueError as error:
                self.message_user(request, str(error), messages.WARNING)
        self.message_user(request, f"Linked {linked} pair(s).")

    @admin.action(description="Not the same notice: never link them", permissions=["change"])
    def separate(self, request, queryset):
        pairs = list(queryset)
        for pair in pairs:
            separate_by_admin(pair.first_id, pair.second_id)
        self.message_user(request, f"Marked {len(pairs)} pair(s) as different notices.")

    def has_add_permission(self, request):
        return False


@admin.register(IndexedFile)
class IndexedFileAdmin(admin.ModelAdmin):
    list_display = [
        "__str__",
        "publish_status",
        "field_name",
        "page_count",
        "date",
        "indexed_at",
        "failed",
    ]
    list_filter = ["publish_status", "content_type"]
    readonly_fields = [
        "publish_status",
        "content_type",
        "object_id",
        "field_name",
        "file_name",
        "date",
        "page_count",
        "indexed_at",
        "index_error",
    ]
    inlines = [IndexedFilePiiFindingInline]
    actions = ["approve_indexed_files"]

    @admin.action(description="Approve without redacting")
    def approve_indexed_files(self, request, queryset):
        for indexed in queryset:
            indexed.pii_findings.update(is_fine=True)
            indexed.publish_status = PublishStatus.APPROVED
            indexed.save(update_fields=["publish_status"])
        self.message_user(request, f"Approved {queryset.count()} indexed file(s).")

    @admin.display(boolean=True, description="Extraction failed")
    def failed(self, obj):
        return bool(obj.index_error)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
