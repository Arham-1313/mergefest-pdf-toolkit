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


@shared_task
def index_document_task(document_id, expected_version):
    """Run text extraction for a document in a Celery worker."""
    from .extraction import index_document

    document = Document.objects.filter(pk=document_id).first()
    if document is None:
        logger.info("Document %s no longer exists; skipping extraction.", document_id)
        return False
    return index_document(document, expected_version=expected_version)
