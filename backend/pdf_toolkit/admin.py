from django import forms
from django.contrib import admin, messages
from django.db.models import Count, Exists, OuterRef, Q

from .extraction import schedule_extraction, use_celery
from .models import Document, IndexedFile, Page
from .validators import validate_pdf_upload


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
            # Documents that couldn't be read have their own filter.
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
            # Documents with no text at all are in "No text found", and
            # documents that couldn't be read in "Failed".
            pages = Page.objects.filter(document=OuterRef("pk"))
            return queryset.filter(
                Exists(pages.filter(source=Page.Source.MISSING)),
                Exists(pages.exclude(text="")),
                index_error="",
            )
        return queryset


class PageInline(admin.TabularInline):
    model = Page
    fields = ["number", "source", "error", "text"]
    readonly_fields = ["number", "source", "error", "text"]
    extra = 0
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


class DocumentAdminForm(forms.ModelForm):
    class Meta:
        model = Document
        fields = ["title", "file"]

    def clean_file(self):
        file = self.cleaned_data["file"]
        # Only check a newly uploaded file, so a document that's already over
        # the limit can still have its title edited.
        if "file" in self.changed_data:
            validate_pdf_upload(file)
        return file


@admin.register(Document)
class DocumentAdmin(admin.ModelAdmin):
    form = DocumentAdminForm
    list_display = [
        "title",
        "extraction_status",
        "page_count",
        "pages_missing",
        "uploaded_at",
        "has_text",
    ]
    list_filter = [
        "extraction_status",
        ExtractionFailedFilter,
        NoTextFilter,
        SomePagesMissingFilter,
    ]
    search_fields = ["title"]
    readonly_fields = [
        "extraction_status",
        "extraction_version",
        "page_count",
        "uploaded_at",
        "indexed_at",
        "index_error",
        "file_sha256",
    ]
    inlines = [PageInline]
    actions = ["reindex"]

    def get_queryset(self, request):
        missing = Count("pages", filter=Q(pages__source=Page.Source.MISSING))
        return super().get_queryset(request).annotate(missing_count=missing)

    @admin.display(description="Pages without text", ordering="missing_count")
    def pages_missing(self, obj):
        return obj.missing_count or "-"

    @admin.display(boolean=True, description="Text found")
    def has_text(self, obj):
        return obj.has_text

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if "file" in form.changed_data:
            result = schedule_extraction(obj)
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
            missing = obj.pages.filter(source=Page.Source.MISSING).count()
            if missing:
                self.message_user(
                    request,
                    f"Saved, but {missing} of {obj.page_count} page(s) have no text. "
                    "The pages below say why.",
                    messages.WARNING,
                )

    @admin.action(description="Extract the text again")
    def reindex(self, request, queryset):
        if use_celery():
            count = 0
            for doc in queryset:
                schedule_extraction(doc)
                count += 1
            self.message_user(
                request,
                f"Queued text extraction for {count} document(s).",
                messages.INFO,
            )
            return

        failed = [doc.title for doc in queryset if not schedule_extraction(doc)]
        if failed:
            self.message_user(request, f"Failed: {', '.join(failed)}", messages.WARNING)
        else:
            self.message_user(request, f"Extracted text from {queryset.count()} document(s).")


@admin.register(IndexedFile)
class IndexedFileAdmin(admin.ModelAdmin):
    """The PDFs of registered app models. They're managed through those apps."""

    list_display = ["__str__", "field_name", "page_count", "date", "indexed_at", "failed"]
    list_filter = ["content_type"]
    readonly_fields = [
        "content_type",
        "object_id",
        "field_name",
        "file_name",
        "date",
        "page_count",
        "indexed_at",
        "index_error",
    ]

    @admin.display(boolean=True, description="Extraction failed")
    def failed(self, obj):
        return bool(obj.index_error)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
