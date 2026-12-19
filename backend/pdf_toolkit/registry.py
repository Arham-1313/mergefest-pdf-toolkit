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

from collections.abc import Callable
from dataclasses import dataclass

from django.core.exceptions import ImproperlyConfigured
from django.db import models, transaction
from django.db.models.signals import post_delete, post_save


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
    uid = f"pdf_toolkit:{registration.label}"
    post_save.connect(_saved, sender=model, weak=False, dispatch_uid=uid)
    post_delete.connect(_deleted, sender=model, weak=False, dispatch_uid=uid)
    return registration


def unregister(model):
    """Stop indexing `model`. Its existing index is kept until it's reindexed or deleted."""
    registration = _registry.pop(model, None)
    if registration:
        uid = f"pdf_toolkit:{registration.label}"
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


def _saved(sender, instance, raw=False, **kwargs):
    # Loading fixtures (raw) shouldn't read files.
    if raw:
        return
    from .extraction import index_object

    registration = _registry.get(sender)
    if registration is None:
        return
    # Only once the app's save has really happened, and never raising into it:
    # index_object logs and records failures instead.
    transaction.on_commit(lambda: index_object(instance, registration))


def _deleted(sender, instance, **kwargs):
    from .extraction import remove_index

    remove_index(instance)
