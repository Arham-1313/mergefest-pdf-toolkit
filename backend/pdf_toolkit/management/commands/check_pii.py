from collections import Counter

from django.core.management.base import BaseCommand

from pdf_toolkit.models import Document, IndexedFile, PiiFinding
from pdf_toolkit.pii import detect_pii_in_text


class Command(BaseCommand):
    help = "Scan existing documents and indexed files for personal details and print per-category counts."  # noqa: E501

    def add_arguments(self, parser):
        parser.add_argument(
            "--rescan",
            action="store_true",
            help="Re-run detection over stored page text and refresh findings.",
        )

    def handle(self, *args, **options):
        rescan = options["rescan"]
        category_counts: Counter[str] = Counter()
        flagged_docs = 0
        flagged_indexed = 0

        for doc in Document.objects.prefetch_related("pages", "pii_findings"):
            if rescan:
                doc.pii_findings.all().delete()
                created = [
                    PiiFinding(
                        document=doc,
                        page_number=match.page_number,
                        category=match.category,
                        matched_text=match.matched_text,
                        context=match.context,
                    )
                    for page in doc.pages.all()
                    for match in detect_pii_in_text(page.text, page_number=page.number)
                ]
                if created:
                    PiiFinding.objects.bulk_create(created)
                findings = created
            else:
                findings = list(doc.pii_findings.filter(is_fine=False))

            if findings:
                flagged_docs += 1
                per_doc = Counter(f.category for f in findings)
                category_counts.update(per_doc)
                breakdown = ", ".join(f"{k}={v}" for k, v in sorted(per_doc.items()))
                self.stdout.write(
                    f"Document #{doc.pk} ({doc.title}) [{doc.publish_status}]: {breakdown}"
                )  # noqa: E501

        for indexed in IndexedFile.objects.prefetch_related("pages", "pii_findings"):
            if rescan:
                indexed.pii_findings.all().delete()
                created = [
                    PiiFinding(
                        indexed_file=indexed,
                        page_number=match.page_number,
                        category=match.category,
                        matched_text=match.matched_text,
                        context=match.context,
                    )
                    for page in indexed.pages.all()
                    for match in detect_pii_in_text(page.text, page_number=page.number)
                ]
                if created:
                    PiiFinding.objects.bulk_create(created)
                findings = created
            else:
                findings = list(indexed.pii_findings.filter(is_fine=False))

            if findings:
                flagged_indexed += 1
                per_idx = Counter(f.category for f in findings)
                category_counts.update(per_idx)
                breakdown = ", ".join(f"{k}={v}" for k, v in sorted(per_idx.items()))
                self.stdout.write(
                    f"IndexedFile #{indexed.pk} ({indexed}) [{indexed.publish_status}]: {breakdown}"
                )  # noqa: E501

        if not category_counts:
            self.stdout.write("No personal details found.")
            return

        summary = ", ".join(
            f"{cat}: {category_counts[cat]}"
            for cat in PiiFinding.Category.values
            if category_counts[cat]
        )
        self.stdout.write(
            f"Summary: {flagged_docs} document(s), {flagged_indexed} indexed file(s) flagged ({summary})."  # noqa: E501
        )
