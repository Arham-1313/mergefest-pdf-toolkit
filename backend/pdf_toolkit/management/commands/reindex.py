from django.core.management.base import BaseCommand, CommandError

from pdf_toolkit import registry
from pdf_toolkit.extraction import (
    KEPT_OCR_NOTE,
    QUEUED,
    SKIPPED,
    schedule_extraction,
    schedule_object_index,
    use_celery,
)
from pdf_toolkit.models import Document, IndexedFile, Page
from pdf_toolkit.recovery import stuck_filter


class Command(BaseCommand):
    help = (
        "Extract the text of documents again, e.g. after the extraction code changed. "
        "With --model, the PDFs of a registered app model instead."
    )

    def add_arguments(self, parser):
        parser.add_argument("ids", nargs="*", type=int, help="IDs. Leave out for all.")
        parser.add_argument(
            "--model",
            metavar="APP.MODEL",
            help="A model registered with pdf_toolkit.registry, e.g. noticeboard.notice. "
            "Also catches up on changes made without signals, like queryset.update().",
        )
        parser.add_argument(
            "--stuck", action="store_true", help="Only retry documents with an expired heartbeat."
        )

    def handle(self, *args, ids, model=None, stuck=False, **options):
        if model:
            if stuck:
                raise CommandError("--stuck only applies to documents, not --model.")
            self.reindex_model(model, ids)
            return

        documents = Document.objects.all()
        if ids:
            documents = documents.filter(pk__in=ids)

        if stuck:
            documents = documents.filter(stuck_filter())

        done = failed = queued = kept = 0
        for document in documents.iterator():
            result = schedule_extraction(document, stuck_only=stuck)
            if result is SKIPPED:
                self.stdout.write(f"Skipped active or changed document {document.pk}.")
                continue
            if stuck:
                self.stdout.write(f"Retried stuck document {document.pk} ({document.title}).")
            if result is None:
                queued += 1
            elif result:
                done += 1
                kept += document.pages.filter(
                    source=Page.Source.OCR, error__startswith=KEPT_OCR_NOTE
                ).count()
            else:
                failed += 1
                self.stderr.write(f"{document.pk} {document.title}: {document.index_error}")

        if queued:
            self.stdout.write(f"Queued extraction for {queued} document(s).")
        else:
            self.stdout.write(f"Re-indexed {done} document(s), {failed} failed.")
            if kept:
                self.stdout.write(
                    self.style.WARNING(
                        f"OCR isn't available, so {kept} page(s) kept the text OCR found earlier."
                    )
                )

    def reindex_model(self, label, ids):
        registration = registry.get_by_label(label)
        if registration is None:
            raise CommandError(f"{label} isn't registered with pdf_toolkit.")

        objects = registration.model._default_manager.all()
        if ids:
            objects = objects.filter(pk__in=ids)

        # Say so now if Celery is turned on but missing, instead of once per object in the log.
        use_celery()
        done = failed = queued = 0
        seen = set()
        for obj in objects.iterator():
            seen.add(obj.pk)
            indexed = schedule_object_index(obj, registration, force=True)
            if indexed is QUEUED:
                queued += 1
            elif indexed is not None and indexed.index_error:
                failed += 1
                self.stderr.write(f"{obj.pk} {registration.title(obj)}: {indexed.index_error}")
            elif indexed is not None:
                done += 1

        # Objects deleted without a signal (bulk deletes) still have an index.
        if not ids:
            from django.contrib.contenttypes.models import ContentType

            content_type = ContentType.objects.get_for_model(registration.model)
            stale = IndexedFile.objects.filter(content_type=content_type).exclude(
                object_id__in=seen
            )
            removed, _ = stale.delete()
        else:
            removed = 0

        if queued:
            summary = f"Queued indexing for {queued} {registration.label} file(s)"
        else:
            summary = f"Re-indexed {done} {registration.label} file(s), {failed} failed"
        self.stdout.write(
            summary + (f", removed {removed} for deleted objects." if removed else ".")
        )
