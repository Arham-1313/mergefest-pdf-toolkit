from django.core.management.base import BaseCommand, CommandError

from pdf_toolkit.models import Document
from pdf_toolkit.signatures import available, check_document, trust_version


class Command(BaseCommand):
    help = (
        "Check digital signatures again, without reading the text again. By default only "
        "documents never checked, replaced since, or checked against other trust settings."
    )

    def add_arguments(self, parser):
        parser.add_argument("ids", nargs="*", type=int, help="IDs. Leave out for all.")
        parser.add_argument("--all", action="store_true", help="Check even up to date results.")

    def handle(self, *args, ids, all=False, **options):
        if not available():
            raise CommandError("Install the signatures extra to check signatures.")
        documents = Document.objects.select_related("signature_check")
        if ids:
            documents = documents.filter(pk__in=ids)
        version = trust_version()

        checked = failed = 0
        for document in documents.iterator():
            old = getattr(document, "signature_check", None)
            if (
                not (all or ids)
                and old
                and old.extraction_version == document.extraction_version
                and old.trust_version == version
            ):
                continue
            try:
                with document.file.open("rb") as f:
                    pdf_bytes = f.read()
            except OSError as exc:
                failed += 1
                self.stderr.write(f"{document.pk} {document.title}: {exc}")
                continue
            pages = list(document.pages.order_by("number").values_list("text", "source"))
            if check_document(document, pdf_bytes, pages) is None:
                failed += 1
                self.stderr.write(f"{document.pk} {document.title}: could not be checked")
            else:
                checked += 1
        self.stdout.write(f"Checked {checked} document(s), {failed} failed.")
