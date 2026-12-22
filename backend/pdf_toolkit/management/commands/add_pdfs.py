from pathlib import Path

from django.core.exceptions import ValidationError
from django.core.files import File
from django.core.management.base import BaseCommand

from pdf_toolkit.extraction import SKIPPED, read_title, schedule_extraction
from pdf_toolkit.models import Document, Page
from pdf_toolkit.validators import validate_pdf_upload


class Command(BaseCommand):
    help = "Add PDF files (also from the folders) from disk as documents and extract their text."

    def add_arguments(self, parser):
        parser.add_argument("paths", nargs="+", type=Path)
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Print the PDFs that would be added, without adding anything.",
        )

    def collect_pdfs(self, paths):
        pdfs = []
        seen = set()
        skipped = 0
        for path in paths:
            if path.is_dir():
                candidates = sorted(
                    p for p in path.rglob("*") if p.is_file() and p.suffix.lower() == ".pdf"
                )
            elif path.is_file() and path.suffix.lower() == ".pdf":
                candidates = [path]
            else:
                self.stderr.write(
                    self.style.WARNING(f"{path.name}: skipped, not a PDF file or folder.")
                )
                skipped += 1
                continue

            for candidate in candidates:
                key = candidate.resolve()
                if key not in seen:
                    seen.add(key)
                    pdfs.append(candidate)
        return pdfs, skipped

    def handle(self, *args, paths, dry_run, **options):
        pdfs, skipped = self.collect_pdfs(paths)
        would_add = 0

        for path in pdfs:
            with path.open("rb") as f:
                # The same check as the admin, in a dry run too, so it lists
                # exactly the files a real run would add.
                try:
                    validate_pdf_upload(File(f))
                except ValidationError as error:
                    self.stderr.write(
                        self.style.WARNING(f"{path.name}: skipped. {error.messages[0]}")
                    )
                    skipped += 1
                    continue

                if dry_run:
                    self.stdout.write(f"Would add: {path}")
                    would_add += 1
                    continue

                title = read_title(f) or path.stem.replace("-", " ").replace("_", " ")
                f.seek(0)
                document = Document(title=title)
                document.file.save(path.name, File(f), save=True)

            try:
                result = schedule_extraction(document)
            except KeyboardInterrupt:
                self.stderr.write(
                    f"Interrupted after saving document {document.pk}. "
                    "Run 'python manage.py reindex --stuck' after the extraction timeout "
                    f"or 'python manage.py reindex {document.pk}' if still waiting."
                )
                raise
            if result is SKIPPED:
                self.stdout.write(f"{path.name}: added (already handled by another process).")
            elif result is None:
                self.stdout.write(f"{path.name}: added (extraction queued).")
            elif not result:
                self.stderr.write(f"{path.name}: added, but couldn't read it.")
                self.stderr.write(f"  {document.index_error}")
            elif not document.has_text:
                self.stdout.write(
                    self.style.WARNING(f"{path.name}: added, but no text found. Is it a scan?")
                )
                for page in document.pages.filter(source=Page.Source.MISSING):
                    self.stdout.write(self.style.WARNING(f"  page {page.number}: {page.error}"))
            else:
                self.stdout.write(f"{path.name}: added ({self.describe(document)})")
                for page in document.pages.filter(source=Page.Source.MISSING):
                    self.stdout.write(self.style.WARNING(f"  page {page.number}: {page.error}"))

        if dry_run:
            self.stdout.write(f"{would_add} PDF(s) would be added.")
        if skipped:
            self.stdout.write(self.style.WARNING(f"Skipped {_count(skipped, 'file')}."))

    def describe(self, document):
        """E.g. "3 pages, OCR used on 1 page, no text on 1 page"."""
        parts = [_count(document.page_count, "page")]
        ocr = document.pages.filter(source=Page.Source.OCR).count()
        if ocr:
            parts.append(f"OCR used on {_count(ocr, 'page')}")
        missing = document.pages.filter(source=Page.Source.MISSING).count()
        if missing:
            parts.append(f"no text on {_count(missing, 'page')}")
        return ", ".join(parts)


def _count(n, noun):
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"
