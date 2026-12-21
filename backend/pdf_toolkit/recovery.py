"""Distinguish an abandoned extraction from a long, live OCR job."""

import logging
from contextlib import contextmanager
from datetime import timedelta
from threading import Event, Thread

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import DatabaseError, connection, connections
from django.db.models import Q
from django.utils import timezone

from .models import Document

logger = logging.getLogger(__name__)


def timeout_seconds():
    seconds = getattr(settings, "PDF_TOOLKIT_EXTRACTION_TIMEOUT", 1800)
    if not isinstance(seconds, int) or seconds < 1:
        raise ImproperlyConfigured("PDF_TOOLKIT_EXTRACTION_TIMEOUT must be positive seconds.")
    return seconds


def stuck_filter():
    cutoff = timezone.now() - timedelta(seconds=timeout_seconds())
    return Q(
        extraction_status=Document.ExtractionStatus.BEING_READ,
        extraction_started_at__lt=cutoff,
    ) & (Q(extraction_heartbeat_at__isnull=True) | Q(extraction_heartbeat_at__lt=cutoff))


@contextmanager
def keep_alive(pk, version):
    # In an admin transaction the claim isn't visible until commit, and
    # an independent heartbeat would wait for the lock held by this thread.
    if connection.in_atomic_block:
        yield
        return

    # A single page or a remote storage read can outlast the timeout.
    # Renew independently of page progress, and only for our own claim.
    stop = Event()
    interval = min(30, timeout_seconds() / 3)

    def renew():
        try:
            while not stop.wait(interval):
                try:
                    updated = Document.objects.filter(
                        pk=pk,
                        extraction_version=version,
                        extraction_status=Document.ExtractionStatus.BEING_READ,
                    ).update(extraction_heartbeat_at=timezone.now())
                    if not updated:
                        break
                except DatabaseError:
                    logger.exception("Could not renew extraction for document %s.", pk)
                    connections.close_all()
        finally:
            connections.close_all()

    worker = Thread(target=renew, daemon=True)
    worker.start()
    try:
        yield
    finally:
        stop.set()
        worker.join()
