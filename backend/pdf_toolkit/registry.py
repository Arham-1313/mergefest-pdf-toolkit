"""Make the PDFs on another app's models searchable, where they are.

An app registers a model and its file field, usually in AppConfig.ready():

    from pdf_toolkit import registry

    registry.register(
        Notice,
        file_field="attachment",
        title=lambda notice: notice.subject,
        url=lambda notice: notice.get_absolute_url(),
        date=lambda notice: notice.published_at,
        file_url=lambda notice: reverse("noticeboard:attachment", args=[notice.pk]),
        visible_to=lambda user, notices: notices.filter(is_public=True),
    )

From then on the file is indexed whenever it's added or changed, its index
is removed when the file is cleared or the object deleted, and search finds
it next to Documents. See the README for what each option does.
"""

import hashlib
from collections.abc import Callable
from dataclasses import dataclass

from django.core.exceptions import ImproperlyConfigured
from django.core.files import File
from django.db import models, transaction
from django.db.models.signals import post_delete, post_save, pre_save

# Set on an object until its next post_save: the hash of a file stored for it since the last one.
_UPLOAD = "_pdf_toolkit_uploaded_sha256"
# The class each registered field made its files with before it was registered.
_file_classes: dict[type[models.Model], type] = {}


@dataclass(frozen=True)
class Registration:
    model: type[models.Model]
    file_field: str
    title: Callable
    url: Callable | None
    date: Callable | None
    file_url: Callable | None
    visible_to: Callable | None

    @property
    def label(self):
        return self.model._meta.label_lower


_registry: dict[type[models.Model], Registration] = {}


def _has_integer_key(model):
    field = model._meta.pk
    # A child in multi-table inheritance has its parent's key as its own.
    while field.is_relation:
        field = field.target_field
    return isinstance(field, models.IntegerField)


def register(
    model,
    *,
    file_field,
    title=str,
    url=None,
    date=None,
    file_url=None,
    visible_to=None,
):
    """Index `model`'s PDFs in `file_field` and include them in search.

    title(obj), url(obj) and file_url(obj) say what search results show for
    an object. date(obj) is what results are sorted by, newest first; without
    it, the time the file was first indexed is used. visible_to(user,
    queryset) returns the objects that user may find; without it, anyone who
    can use the API can find them.
    """
    if model in _registry:
        raise ImproperlyConfigured(f"{model._meta.label} is already registered with pdf_toolkit.")
    try:
        field = model._meta.get_field(file_field)
    except Exception:
        label = model._meta.label
        raise ImproperlyConfigured(f"{label} has no field called {file_field!r}.") from None
    if not isinstance(field, models.FileField):
        raise ImproperlyConfigured(f"{model._meta.label}.{file_field} is not a FileField.")
    # IndexedFile.object_id is an integer, so that searches can filter by it.
    if not _has_integer_key(model):
        raise ImproperlyConfigured(
            f"{model._meta.label} can't be registered with pdf_toolkit: its primary key "
            "isn't an integer."
        )

    registration = Registration(model, file_field, title, url, date, file_url, visible_to)
    _registry[model] = registration
    _file_classes[model] = field.attr_class
    field.attr_class = _noting_stored_files(field.attr_class)
    uid = f"pdf_toolkit:{registration.label}"
    pre_save.connect(_saving, sender=model, weak=False, dispatch_uid=uid)
    post_save.connect(_saved, sender=model, weak=False, dispatch_uid=uid)
    post_delete.connect(_deleted, sender=model, weak=False, dispatch_uid=uid)
    return registration


def unregister(model):
    """Stop indexing `model`. Its existing index is kept until it's reindexed or deleted."""
    registration = _registry.pop(model, None)
    if registration:
        model._meta.get_field(registration.file_field).attr_class = _file_classes.pop(model)
        uid = f"pdf_toolkit:{registration.label}"
        pre_save.disconnect(sender=model, dispatch_uid=uid)
        post_save.disconnect(sender=model, dispatch_uid=uid)
        post_delete.disconnect(sender=model, dispatch_uid=uid)


def registration_for(model):
    return _registry.get(model)


def registrations():
    return list(_registry.values())


def get_by_label(label):
    """The registration for "app_label.modelname", or None."""
    label = label.lower()
    return next((r for r in _registry.values() if r.label == label), None)


def _saving(sender, instance, raw=False, update_fields=None, **kwargs):
    """Note the hash of a file this save uploads, while it's still on this machine.

    With Celery on, that's how the request can tell a replaced file from the same
    one saved again without reading anything back from storage, also when
    storage keeps the name of a file it overwrites.
    """
    from .extraction import use_celery

    registration = _registry.get(sender)
    if raw or registration is None:
        return
    # save(update_fields=...) without the file field doesn't store a new file.
    if update_fields is not None and registration.file_field not in update_fields:
        return
    try:
        fieldfile = getattr(instance, registration.file_field)
        # Django saves a FieldFile to storage in this save only if it isn't committed.
        # One stored earlier with attachment.save() has left its own note already.
        if not fieldfile or getattr(fieldfile, "_committed", True) or not use_celery():
            return
        instance.__dict__[_UPLOAD] = _sha256(fieldfile.file)
    except Exception:
        # Not knowing means the file counts as new, and is read and checked again.
        instance.__dict__[_UPLOAD] = ""


def _noting_stored_files(file_class):
    """A FieldFile class that notes the hash of what `attachment.save(name, content)` stores.

    That call writes to storage at once, so by the time the object is saved
    the file looks like the one already there, and where storage keeps the
    name of a file it overwrites, the name is the same too.
    """

    class NotingFieldFile(file_class):
        def save(self, name, content, save=True):
            from .extraction import use_celery

            try:
                if use_celery():
                    self.instance.__dict__[_UPLOAD] = _sha256(content)
            except Exception:
                self.instance.__dict__[_UPLOAD] = ""
            return super().save(name, content, save=save)

        def __reduce__(self):
            # This class is made here, so pickle can't find it by name. The field can be
            # found, and says which class its files are made with where this is loaded.
            return _file_of, (self.field,), self.__getstate__()

    NotingFieldFile.__name__ = file_class.__name__
    NotingFieldFile.__qualname__ = file_class.__qualname__
    return NotingFieldFile


def _file_of(field):
    """An empty file object of `field`'s class, for pickle to put the state back into."""
    return field.attr_class.__new__(field.attr_class)


def _sha256(upload):
    if not hasattr(upload, "chunks"):
        upload = File(upload)
    # Reading a stream that can't go back to its start, like File(urlopen(url)), would
    # leave nothing for storage to save. This raises for one, before anything is read.
    if not upload.seekable():
        raise ValueError("The file can't be rewound, so it isn't hashed.")
    upload.seek(0)
    digest = hashlib.sha256()
    for chunk in upload.chunks():
        digest.update(chunk)
    upload.seek(0)
    return digest.hexdigest()


def _saved(sender, instance, raw=False, **kwargs):
    # Loading fixtures (raw) shouldn't read files.
    if raw:
        return
    from .extraction import schedule_object_index

    registration = _registry.get(sender)
    if registration is None:
        return
    uploaded = instance.__dict__.pop(_UPLOAD, None)
    # Only once the app's save has really happened, and never raising into it:
    # schedule_object_index logs and records failures instead.
    transaction.on_commit(
        lambda: schedule_object_index(instance, registration, uploaded_sha256=uploaded)
    )


def _deleted(sender, instance, **kwargs):
    from .extraction import remove_index

    remove_index(instance)
