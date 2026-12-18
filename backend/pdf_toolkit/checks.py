import importlib.util

from django.conf import settings
from django.core.checks import Error, register


@register()
def check_celery_dependency(app_configs, **kwargs):
    if (
        getattr(settings, "PDF_TOOLKIT_USE_CELERY", False)
        and importlib.util.find_spec("celery") is None
    ):
        return [
            Error(
                "PDF_TOOLKIT_USE_CELERY is True, but celery is not installed.",
                hint=(
                    "Install the optional Celery dependency: "
                    'pip install "django-pdf-toolkit[celery] @ '
                    "git+https://github.com/IMGIITRoorkee/mergefest-pdf-toolkit"
                    '#subdirectory=backend"'
                ),
                id="pdf_toolkit.E001",
            )
        ]
    return []
