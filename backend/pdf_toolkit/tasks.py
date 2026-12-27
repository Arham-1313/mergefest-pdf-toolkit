import logging

from .models import Document

logger = logging.getLogger(__name__)

try:
    from celery import shared_task
except ImportError:

    def shared_task(func=None, **kwargs):
        if func is not None:
            return func
        return lambda f: f


@shared_task(acks_late=True, reject_on_worker_lost=True)
def index_document_task(document_id, expected_version):
    """Run text extraction for a document in a Celery worker."""
    from .extraction import SKIPPED, index_document, schedule_extraction
    from .recovery import timeout_seconds

    document = Document.objects.filter(pk=document_id).first()
    if document is None:
        logger.info("Document %s no longer exists; skipping extraction.", document_id)
        return False
    # Redelivery may happen immediately, before the dead worker's lease
    # expires. Don't steal a live job or silently acknowledge the only retry.
    request = getattr(index_document_task, "request", None)
    if (
        document.extraction_version == expected_version
        and document.extraction_status == Document.ExtractionStatus.BEING_READ
        and request
        and ((request.delivery_info or {}).get("redelivered") or request.retries)
    ):
        result = schedule_extraction(document, stuck_only=True)
        if result is SKIPPED:
            if request.retries:
                # A full timeout later the worker is still renewing, or
                # another recovery or replacement already took over.
                return False
            raise index_document_task.retry(countdown=timeout_seconds() + 1)
        return True
    return index_document(document, expected_version=expected_version)


@shared_task(acks_late=True, reject_on_worker_lost=True)
def index_object_task(label, object_id, expected_version, force=False):
    """Read the PDF of a registered app model's object in a Celery worker.

    It's given the model's label and the object's key, and reads the file the
    object has when it runs. expected_version is IndexedFile.extraction_version
    as it was when this was queued: if a later save has queued newer work, this
    task stores nothing and leaves it to that one.
    """
    from . import registry
    from .extraction import index_object

    registration = registry.get_by_label(label)
    if registration is None:
        logger.warning("%s isn't registered with pdf_toolkit; skipping indexing.", label)
        return False
    obj = registration.model._default_manager.filter(pk=object_id).first()
    if obj is None:
        logger.info("%s %s no longer exists; skipping indexing.", label, object_id)
        return False
    indexed = index_object(obj, registration, force=force, expected_version=expected_version)
    return indexed is not None
