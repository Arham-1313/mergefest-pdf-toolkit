from django.apps import AppConfig


class TestappConfig(AppConfig):
    name = "tests.testapp"
    label = "testapp"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        # Registered the way a real app would: in ready(), once models are loaded.
        from pdf_toolkit import registry

        from .models import JobDescription, Notice

        registry.register(
            Notice,
            file_field="attachment",
            title=lambda notice: notice.subject,
            url=lambda notice: notice.get_absolute_url(),
            date=lambda notice: notice.published_at,
            # Staff see every notice, everyone else only public ones.
            visible_to=lambda user, notices: (
                notices if user is not None and user.is_staff else notices.filter(is_public=True)
            ),
        )
        registry.register(
            JobDescription,
            file_field="pdf",
            # Served through the app's own view, which checks who's asking.
            file_url=lambda jd: f"/placement/jd/{jd.pk}/file/",
        )
