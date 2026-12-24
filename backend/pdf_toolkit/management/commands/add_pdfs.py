import re
from datetime import date, datetime, time
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files import File
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from pdf_toolkit.extraction import SKIPPED, read_title, schedule_extraction
from pdf_toolkit.models import Document, Page
from pdf_toolkit.search import IST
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
        dates = parser.add_mutually_exclusive_group()
        dates.add_argument(
            "--uploaded-on",
            metavar="YYYY-MM-DD",
            help="The day the notices were put up, for all the files in this run.",
        )
        dates.add_argument(
            "--date-from-name",
            action="store_true",
            help="Take each notice's day from the start of its file name, "
            "e.g. 2025-07-14-hostel-fee.pdf.",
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

    def handle(self, *args, paths, dry_run, uploaded_on, date_from_name, **options):
        # Checked first, so a bad date stops the command before anything is added.
        day = None
        if uploaded_on is not None:
            try:
                day = parse_day(uploaded_on)
            except ValueError as error:
                raise CommandError(f"--uploaded-on: {error}") from None

        pdfs, skipped = self.collect_pdfs(paths)
        would_add = 0

        for path in pdfs:
            if date_from_name:
                try:
                    day = day_from_name(path.name)
                except ValueError as error:
                    self.stderr.write(self.style.WARNING(f"{path.name}: skipped. {error}"))
                    skipped += 1
                    continue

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
                    dated = f" (uploaded on {day})" if day else ""
                    self.stdout.write(f"Would add: {path}{dated}")
                    would_add += 1
                    continue

                name = path.stem
                if date_from_name:
                    # Keep the date out of the title, unless the name is only a date.
                    name = name[10:].lstrip(" -_") or name
                title = read_title(f) or name.replace("-", " ").replace("_", " ")
                f.seek(0)
                document = Document(title=title)
                document.file.save(path.name, File(f), save=True)
                if day:
                    # Before extraction, which uses the date to compare versions.
                    set_uploaded_on(document, day)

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


def parse_day(text):
    """The date written as YYYY-MM-DD, if it isn't after today in Roorkee."""
    # fromisoformat alone also takes forms like 20250714 on Python 3.11+.
    try:
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
            raise ValueError
        day = date.fromisoformat(text)
    except ValueError:
        raise ValueError(f"'{text}' isn't a date like 2025-07-14.") from None
    if day > timezone.now().astimezone(IST).date():
        raise ValueError(f"{text} is in the future.")
    return day


def day_from_name(name):
    """The date at the start of a file name like 2025-07-14-hostel-fee.pdf."""
    match = re.match(r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?![0-9])", name)
    if not match:
        raise ValueError("The file name doesn't start with a date like 2025-07-14.")
    return parse_day(match.group())


def set_uploaded_on(document, day):
    # Noon in Roorkee is the same day in UTC too. For today it may not have come yet.
    value = min(datetime.combine(day, time(12), tzinfo=IST), timezone.now())
    if not settings.USE_TZ:
        value = timezone.make_naive(value, timezone.get_default_timezone())
    # auto_now_add overrides a value set before the first save, so update the row.
    Document.objects.filter(pk=document.pk).update(uploaded_at=value)
    # Later saves of this object must not write the old time back.
    document.uploaded_at = value


def _count(n, noun):
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"
