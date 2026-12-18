import posixpath
from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from pdf_toolkit.models import Document

# Documents' files are uploaded under here (see Document.file's upload_to).
# Nothing outside it is ever listed or deleted.
ROOT = "pdf_toolkit"
# Only PDFs are documents' files. Anything else under ROOT, like thumbnails,
# belongs to something else and is never listed or deleted.
EXTENSION = ".pdf"


class Command(BaseCommand):
    help = (
        "List PDF files in storage under pdf_toolkit/ that no document uses, "
        "e.g. left behind before files were deleted with their documents. "
        "Deletes them only with --delete."
    )

    def add_arguments(self, parser):
        parser.add_argument("--delete", action="store_true", help="Delete the files listed.")
        parser.add_argument(
            "--min-age",
            type=int,
            default=60,
            metavar="MINUTES",
            help="Leave out files changed in the last MINUTES minutes, which may still be "
            "uploading (default: 60).",
        )

    def handle(self, *args, delete, min_age, **options):
        if min_age < 0:
            raise CommandError("--min-age can't be negative.")
        storage = Document._meta.get_field("file").storage
        used = set(Document._base_manager.values_list("file", flat=True))
        cutoff = timezone.now() - timedelta(minutes=min_age)

        unused, recent, unknown_age = [], [], []
        for name in _walk(storage, ROOT):
            if not name.lower().endswith(EXTENSION) or name in used:
                continue
            if min_age:
                try:
                    modified = storage.get_modified_time(name)
                except (NotImplementedError, OSError):
                    unknown_age.append(name)
                    continue
                if modified > cutoff:
                    recent.append(name)
                    continue
            unused.append(name)

        deleted = failed = 0
        for name in unused:
            if not delete:
                self.stdout.write(name)
            # A document may have been given the file since the listing.
            elif Document._base_manager.filter(file=name).exists():
                continue
            else:
                try:
                    storage.delete(name)
                except Exception as exc:
                    failed += 1
                    self.stderr.write(f"Couldn't delete {name}: {exc}")
                else:
                    deleted += 1
                    self.stdout.write(f"Deleted {name}")

        if not unused:
            self.stdout.write(f"No unused PDFs under {ROOT}/.")
        elif delete:
            self.stdout.write(f"Deleted {_count(deleted, 'unused file')}, {failed} failed.")
        else:
            self.stdout.write(
                f"{_count(len(unused), 'unused file')}. Run again with --delete to delete them."
            )
        if recent:
            self.stdout.write(
                f"Left out {_count(len(recent), 'file')} changed in the last {min_age} minutes, "
                "which may still be uploading."
            )
        if unknown_age:
            self.stdout.write(
                f"Left out {_count(len(unknown_age), 'file')}: the storage can't say when "
                "they changed. Use --min-age 0 to include them."
            )


def _walk(storage, path):
    """Every file name under `path` in `storage`, through the storage API only."""
    try:
        dirs, files = storage.listdir(path)
    except FileNotFoundError:
        return  # nothing has been uploaded yet
    for name in sorted(files):
        yield posixpath.join(path, name)
    for name in sorted(dirs):
        yield from _walk(storage, posixpath.join(path, name))


def _count(n, noun):
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"
