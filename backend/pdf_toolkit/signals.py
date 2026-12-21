"""Delete a document's PDF and thumbnail when nothing needs them any more.

Django leaves files behind on purpose, so this is careful about when a file
goes: only once the transaction that deleted or replaced the document has
committed, only if no other document uses the same file, and only through the
file's storage, so it works with any storage backend. If the file can't be
deleted, that is logged and the document stays deleted.

A thumbnail is drawn for one document and never shared, so it goes with it.
When the file is replaced, make_thumbnail() deletes the old thumbnail.

Before a document goes, its older versions are pointed at the next one, so a
notice hidden from search always has a latest version that isn't.
"""

import logging

from django.db import transaction
from django.db.models.signals import post_delete, post_save, pre_delete, pre_save
from django.dispatch import receiver

from .models import Document
from .versions import bridge_deleted

logger = logging.getLogger(__name__)


@receiver(pre_save, sender=Document)
def remember_old_file(sender, instance, raw=False, update_fields=None, using=None, **kwargs):
    """Note which file the document had, so post_save can tell it was replaced."""
    if raw or instance._state.adding:
        return
    if update_fields is not None and "file" not in update_fields:
        return  # e.g. extraction saving page_count: the file can't change
    old = sender._base_manager.using(using).filter(pk=instance.pk).values_list("file", flat=True)
    instance._pdf_toolkit_old_file = old.first()


@receiver(post_save, sender=Document)
def delete_replaced_file(sender, instance, raw=False, using=None, **kwargs):
    old_name = instance.__dict__.pop("_pdf_toolkit_old_file", None)
    if raw or not old_name or old_name == instance.file.name:
        return  # new document, title-only edit, or the same file saved again
    delete_file_when_unused(instance.file.storage, old_name, using)


@receiver(pre_delete, sender=Document)
def keep_older_versions_linked(sender, instance, using=None, **kwargs):
    bridge_deleted(instance, using)


@receiver(post_delete, sender=Document)
def delete_files_of_deleted_document(sender, instance, using=None, **kwargs):
    if instance.file.name:
        delete_file_when_unused(instance.file.storage, instance.file.name, using)
    if instance.thumbnail.name:
        storage, name = instance.thumbnail.storage, instance.thumbnail.name
        transaction.on_commit(lambda: delete_stored_file(storage, name, "thumbnail"), using=using)


def delete_file_when_unused(storage, name, using=None):
    """Delete `name` from `storage` once the current transaction commits,
    unless a document still uses it then. If the transaction is rolled back,
    nothing happens."""

    def delete():
        try:
            if Document._base_manager.using(using).filter(file=name).exists():
                return
        except Exception:
            logger.warning("Could not delete the PDF %s.", name, exc_info=True)
            return
        delete_stored_file(storage, name, "PDF")

    transaction.on_commit(delete, using=using)


def delete_stored_file(storage, name, kind):
    """Delete `name` from `storage`, logging it if that isn't possible."""
    try:
        if not storage.exists(name):
            logger.warning("The %s %s was already gone when its document went.", kind, name)
            return
        storage.delete(name)
    except Exception:
        logger.warning("Could not delete the %s %s.", kind, name, exc_info=True)
