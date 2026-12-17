from django.contrib import admin, messages
from django.db.models import Exists, OuterRef

from .extraction import index_document
from .models import Document, IndexedFile, Page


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


class PageInline(admin.TabularInline):
    model = Page
    fields = ["number", "text"]
    readonly_fields = ["number", "text"]
    extra = 0
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Document)
class DocumentAdmin(admin.ModelAdmin):
    list_display = ["title", "page_count", "uploaded_at", "has_text"]
    list_filter = [ExtractionFailedFilter, NoTextFilter]
    search_fields = ["title"]
    readonly_fields = ["page_count", "uploaded_at", "indexed_at", "index_error"]
    inlines = [PageInline]
    actions = ["reindex"]

    @admin.display(boolean=True, description="Text found")
    def has_text(self, obj):
        return obj.has_text

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if "file" in form.changed_data:
            if not index_document(obj):
                self.message_user(
                    request,
                    f"Saved, but the text couldn't be read: {obj.index_error}",
                    messages.WARNING,
                )

    @admin.action(description="Extract the text again")
    def reindex(self, request, queryset):
        failed = [doc.title for doc in queryset if not index_document(doc)]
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
