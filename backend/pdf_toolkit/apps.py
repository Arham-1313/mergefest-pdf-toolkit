from django.apps import AppConfig


class PdfToolkitConfig(AppConfig):
    name = "pdf_toolkit"
    verbose_name = "PDF toolkit"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from . import signals  # noqa: F401  (connects the file clean-up)
