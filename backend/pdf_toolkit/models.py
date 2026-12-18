from django.core.validators import FileExtensionValidator
from django.db import models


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
    # SHA-256 of the file the pages were extracted from, so a re-index can
    # tell an unchanged file from a replaced one. Blank if never read.
    file_sha256 = models.CharField("SHA-256 of the indexed file", max_length=64, blank=True)

    class Meta:
        ordering = ["-uploaded_at", "-id"]

    def __str__(self):
        return self.title

    @property
    def has_text(self):
        return self.pages.exclude(text="").exists()


class Page(models.Model):
    class Source(models.TextChoices):
        PDF = "pdf", "From the PDF"
        OCR = "ocr", "From OCR"
        MISSING = "missing", "Missing"

    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name="pages")
    number = models.PositiveIntegerField()
    text = models.TextField(blank=True)
    # How the text was found, and why it couldn't be if it's missing.
    source = models.CharField(max_length=10, choices=Source.choices, default=Source.PDF)
    error = models.TextField(blank=True)

    class Meta:
        ordering = ["document", "number"]
        constraints = [
            models.UniqueConstraint(fields=["document", "number"], name="pdf_toolkit_unique_page"),
        ]

    def __str__(self):
        return f"{self.document}, page {self.number}"
