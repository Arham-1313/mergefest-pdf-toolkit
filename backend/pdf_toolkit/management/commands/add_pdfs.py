from pathlib import Path

from django.core.files import File
from django.core.management.base import BaseCommand, CommandError

from pdf_toolkit.extraction import index_document, read_title
from pdf_toolkit.models import Document, Page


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
        for path in paths:
            if path.is_dir():
                candidates = sorted(
                    p for p in path.rglob("*") if p.is_file() and p.suffix.lower() == ".pdf"
                )
            elif path.is_file() and path.suffix.lower() == ".pdf":
                candidates = [path]
            else:
                raise CommandError(f"Not a PDF file or folder: {path}")

            for candidate in candidates:
                key = candidate.resolve()
                if key not in seen:
                    seen.add(key)
                    pdfs.append(candidate)
        return pdfs

    def handle(self, *args, paths, **options):
        pdfs = self.collect_pdfs(paths)

        if options["dry_run"]:
            for path in pdfs:
                self.stdout.write(f"Would add: {path}")
            self.stdout.write(f"{len(pdfs)} PDF(s) would be added.")
            return

        for path in pdfs:
            with path.open("rb") as f:
                title = read_title(f) or path.stem.replace("-", " ").replace("_", " ")
                f.seek(0)
                document = Document(title=title)
                document.file.save(path.name, File(f), save=True)

            if not index_document(document):
                self.stderr.write(f"{path.name}: added, but couldn't read it.")
                self.stderr.write(f"  {document.index_error}")
            elif not document.has_text:
                self.stdout.write(
                    self.style.WARNING(f"{path.name}: added, but no text found. Is it a scan?")
                )
            else:
                self.stdout.write(f"{path.name}: added ({self.describe(document)})")
                for page in document.pages.filter(source=Page.Source.MISSING):
                    self.stdout.write(self.style.WARNING(f"  page {page.number}: {page.error}"))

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
