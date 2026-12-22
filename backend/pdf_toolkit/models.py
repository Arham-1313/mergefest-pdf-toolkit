import django
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.validators import FileExtensionValidator
from django.db import models
from django.db.models import Q


def check_constraint(condition, name):
    """A CheckConstraint on every Django version we support.

    Django 5.1 renamed the argument from `check` to `condition`, and 6.0
    removes `check`. Omniport is on 4.1, so we need both.
    """
    if django.VERSION >= (5, 1):
        return models.CheckConstraint(condition=condition, name=name)
    return models.CheckConstraint(check=condition, name=name)


class PublishStatus(models.TextChoices):
    PENDING = "pending", "Pending scan"
    CLEAN = "clean", "Clean"
    NEEDS_REVIEW = "needs_review", "Needs review"
    APPROVED = "approved", "Approved"
    REDACTED = "redacted", "Redacted"


class Document(models.Model):
    class ExtractionStatus(models.TextChoices):
        WAITING = "waiting", "Waiting"
        BEING_READ = "being_read", "Being read"
        DONE = "done", "Done"
        FAILED = "failed", "Failed"

    title = models.CharField(max_length=255)
    file = models.FileField(
        upload_to="pdf_toolkit/%Y/%m/",
        validators=[FileExtensionValidator(["pdf"])],
    )
    thumbnail = models.FileField(
        upload_to="pdf_toolkit/thumbnails/%Y/%m/",
        blank=True,
        editable=False,
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)
    page_count = models.PositiveIntegerField(default=0)
    # When text extraction last ran, and why it failed if it did.
    indexed_at = models.DateTimeField(null=True, blank=True)
    index_error = models.TextField(blank=True)
    extraction_status = models.CharField(
        max_length=16,
        choices=ExtractionStatus.choices,
        default=ExtractionStatus.WAITING,
        db_index=True,
    )
    extraction_version = models.PositiveIntegerField(default=0)
    extraction_started_at = models.DateTimeField(null=True, editable=False)
    extraction_heartbeat_at = models.DateTimeField(null=True, editable=False)
    # SHA-256 of the file the pages were extracted from, so a re-index can
    # tell an unchanged file from a replaced one. Blank if never read.
    file_sha256 = models.CharField("SHA-256 of the indexed file", max_length=64, blank=True)
    publish_status = models.CharField(
        max_length=16,
        choices=PublishStatus.choices,
        default=PublishStatus.CLEAN,
        db_index=True,
    )

    class Meta:
        ordering = ["-uploaded_at", "-id"]

    def __str__(self):
        return self.title

    @property
    def rects(self):
        import json

        return json.loads(self.rects_json or "[]")

    @property
    def has_text(self):
        return self.pages.exclude(text="").exists()


class IndexedFile(models.Model):
    """A PDF stored on another app's object, such as a notice's attachment.

    Apps register their models with pdf_toolkit.registry, and the file stays
    where it is. This keeps what's needed to search it: its pages' text,
    which file it was, and when.
    """

    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    # Registered models must have an integer primary key (registry.register checks).
    object_id = models.PositiveBigIntegerField()
    content_object = GenericForeignKey("content_type", "object_id")
    field_name = models.CharField(max_length=100)
    # The file's name when it was indexed, so saving the object again with the
    # same file doesn't extract the text again.
    file_name = models.CharField(max_length=500)
    # SHA-256 of the file the pages came from. Storage that overwrites files (S3 does by default)
    # keeps the name when the content changes, so the name alone can't say the file is unchanged.
    file_sha256 = models.CharField("SHA-256 of the indexed file", max_length=64, blank=True)
    # What search sorts by, newest first, next to Document.uploaded_at.
    date = models.DateTimeField()
    page_count = models.PositiveIntegerField(default=0)
    indexed_at = models.DateTimeField(null=True, blank=True)
    index_error = models.TextField(blank=True)
    publish_status = models.CharField(
        max_length=16,
        choices=PublishStatus.choices,
        default=PublishStatus.CLEAN,
        db_index=True,
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["content_type", "object_id", "field_name"],
                name="pdf_toolkit_unique_indexed_file",
            ),
        ]
        indexes = [models.Index(fields=["content_type", "object_id"])]

    def __str__(self):
        return f"{self.content_type.app_label}.{self.content_type.model} {self.object_id}"


class Page(models.Model):
    class Source(models.TextChoices):
        PDF = "pdf", "From the PDF"
        OCR = "ocr", "From OCR"
        MISSING = "missing", "Missing"

    # A page belongs to a Document, or to an IndexedFile: exactly one of them.
    document = models.ForeignKey(
        Document, on_delete=models.CASCADE, related_name="pages", null=True, blank=True
    )
    indexed_file = models.ForeignKey(
        IndexedFile, on_delete=models.CASCADE, related_name="pages", null=True, blank=True
    )
    number = models.PositiveIntegerField()
    text = models.TextField(blank=True)
    # How the text was found, and why it couldn't be if it's missing.
    source = models.CharField(max_length=10, choices=Source.choices, default=Source.PDF)
    error = models.TextField(blank=True)

    class Meta:
        ordering = ["document", "number"]
        constraints = [
            models.UniqueConstraint(fields=["document", "number"], name="pdf_toolkit_unique_page"),
            models.UniqueConstraint(
                fields=["indexed_file", "number"], name="pdf_toolkit_unique_indexed_page"
            ),
            check_constraint(
                Q(document__isnull=False, indexed_file__isnull=True)
                | Q(document__isnull=True, indexed_file__isnull=False),
                name="pdf_toolkit_page_has_one_owner",
            ),
        ]

    def __str__(self):
        owner = self.document if self.document_id else self.indexed_file
        return f"{owner}, page {self.number}"


class PiiFinding(models.Model):
    """A personal detail found on a page of a Document or IndexedFile."""

    class Category(models.TextChoices):
        MOBILE = "mobile", "Mobile number"
        ENROLMENT = "enrolment", "Enrolment number"
        EMAIL = "email", "Email address"
        AADHAAR = "aadhaar", "Aadhaar number"
        BANK_ACCOUNT = "bank_account", "Bank account number"
        IFSC = "ifsc", "IFSC code"

    document = models.ForeignKey(
        Document,
        on_delete=models.CASCADE,
        related_name="pii_findings",
        null=True,
        blank=True,
    )
    indexed_file = models.ForeignKey(
        IndexedFile,
        on_delete=models.CASCADE,
        related_name="pii_findings",
        null=True,
        blank=True,
    )
    page_number = models.PositiveIntegerField()
    category = models.CharField(max_length=20, choices=Category.choices)
    matched_text = models.CharField(max_length=255)
    context = models.TextField(blank=True)
    # List of [x0, y0, x1, y1] boxes in PDF user-space points (bottom-left origin).
    rects_json = models.TextField(default="[]", blank=True)
    is_fine = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["page_number", "id"]
        constraints = [
            check_constraint(
                Q(document__isnull=False, indexed_file__isnull=True)
                | Q(document__isnull=True, indexed_file__isnull=False),
                name="pdf_toolkit_pii_finding_exactly_one_parent",
            ),
        ]

    def __str__(self):
        return f"Page {self.page_number}: {self.get_category_display()} ({self.matched_text})"


class Table(models.Model):
    """A table in a document. If it isn't `certain`, only where it is and why
    it's uncertain are kept, never its cells."""

    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name="tables")
    number = models.PositiveIntegerField()
    first_page = models.PositiveIntegerField()
    last_page = models.PositiveIntegerField()
    certain = models.BooleanField()
    reasons = models.JSONField(default=list, blank=True)
    heading = models.JSONField(default=list, blank=True)
    spans = models.JSONField(default=list, blank=True)

    class Meta:
        required_db_features = {"supports_json_field"}
        ordering = ["document", "number"]
        constraints = [
            models.UniqueConstraint(fields=["document", "number"], name="pdf_toolkit_unique_table"),
        ]

    def __str__(self):
        return f"{self.document}, table {self.number}"

    @property
    def columns(self):
        """Each column's full heading. With two heading rows, "Fee" over
        "B.Tech." is "Fee – B.Tech."."""
        return [" – ".join(dict.fromkeys(names)) for names in zip(*self.heading, strict=True)]


class TableRow(models.Model):
    table = models.ForeignKey(Table, on_delete=models.CASCADE, related_name="rows")
    number = models.PositiveIntegerField()
    page = models.PositiveIntegerField()
    cells = models.JSONField()
    text = models.TextField()

    class Meta:
        required_db_features = {"supports_json_field"}
        ordering = ["table", "number"]
        constraints = [
            models.UniqueConstraint(
                fields=["table", "number"], name="pdf_toolkit_unique_table_row"
            ),
        ]

    def __str__(self):
        return f"{self.table}, row {self.number}"
