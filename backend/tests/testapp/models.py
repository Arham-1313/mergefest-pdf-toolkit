"""A made-up noticeboard and placement app that keep their own PDFs."""

import uuid

from django.db import models
from django.utils import timezone


class Notice(models.Model):
    subject = models.CharField(max_length=200)
    attachment = models.FileField(upload_to="notices/", blank=True)
    published_at = models.DateTimeField(default=timezone.now)
    is_public = models.BooleanField(default=True)

    def __str__(self):
        return self.subject

    def get_absolute_url(self):
        return f"/noticeboard/{self.pk}/"


class JobDescription(models.Model):
    company = models.CharField(max_length=200)
    pdf = models.FileField(upload_to="jds/", blank=True)

    def __str__(self):
        return self.company


class Brochure(models.Model):
    """Has a UUID key, so it can't be registered with pdf_toolkit."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    file = models.FileField(upload_to="brochures/", blank=True)

    def __str__(self):
        return str(self.id)
