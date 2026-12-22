import django
from django.db import migrations, models
import django.db.models.deletion


def mark_existing_published(apps, schema_editor):
    Document = apps.get_model("pdf_toolkit", "Document")
    IndexedFile = apps.get_model("pdf_toolkit", "IndexedFile")
    Document.objects.all().update(publish_status="approved")
    IndexedFile.objects.all().update(publish_status="approved")


def noop(apps, schema_editor):
    pass


def _check_constraint():
    condition = (
        models.Q(document__isnull=False, indexed_file__isnull=True)
        | models.Q(document__isnull=True, indexed_file__isnull=False)
    )
    if django.VERSION >= (5, 1):
        return models.CheckConstraint(
            condition=condition,
            name="pdf_toolkit_pii_finding_exactly_one_parent",
        )
    return models.CheckConstraint(
        check=condition,
        name="pdf_toolkit_pii_finding_exactly_one_parent",
    )


class Migration(migrations.Migration):
    dependencies = [
        ("pdf_toolkit", "0008_extraction_times"),
    ]

    operations = [
        migrations.AddField(
            model_name="document",
            name="publish_status",
            field=models.CharField(
                choices=[
                    ("pending", "Pending scan"),
                    ("clean", "Clean"),
                    ("needs_review", "Needs review"),
                    ("approved", "Approved"),
                    ("redacted", "Redacted"),
                ],
                db_index=True,
                default="clean",
                max_length=16,
            ),
        ),
        migrations.AddField(
            model_name="indexedfile",
            name="publish_status",
            field=models.CharField(
                choices=[
                    ("pending", "Pending scan"),
                    ("clean", "Clean"),
                    ("needs_review", "Needs review"),
                    ("approved", "Approved"),
                    ("redacted", "Redacted"),
                ],
                db_index=True,
                default="clean",
                max_length=16,
            ),
        ),
        migrations.CreateModel(
            name="PiiFinding",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("page_number", models.PositiveIntegerField()),
                (
                    "category",
                    models.CharField(
                        choices=[
                            ("mobile", "Mobile number"),
                            ("enrolment", "Enrolment number"),
                            ("email", "Email address"),
                            ("aadhaar", "Aadhaar number"),
                            ("bank_account", "Bank account number"),
                            ("ifsc", "IFSC code"),
                        ],
                        max_length=20,
                    ),
                ),
                ("matched_text", models.CharField(max_length=255)),
                ("context", models.TextField(blank=True)),
                ("rects_json", models.TextField(blank=True, default="[]")),
                ("is_fine", models.BooleanField(default=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "document",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="pii_findings",
                        to="pdf_toolkit.document",
                    ),
                ),
                (
                    "indexed_file",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="pii_findings",
                        to="pdf_toolkit.indexedfile",
                    ),
                ),
            ],
            options={
                "ordering": ["page_number", "id"],
                "constraints": [_check_constraint()],
            },
        ),
        migrations.RunPython(mark_existing_published, noop),
    ]
