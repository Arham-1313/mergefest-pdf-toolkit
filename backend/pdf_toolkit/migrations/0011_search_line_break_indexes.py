from django.db import migrations


FORWARD = [
    "CREATE INDEX pdf_toolkit_page_text_joined_keep_trgm ON pdf_toolkit_page "
    "USING gin (UPPER(replace(replace(text, E'-\\n', '-'), E'\\n', ' ')) gin_trgm_ops)",
    "CREATE INDEX pdf_toolkit_page_text_joined_drop_trgm ON pdf_toolkit_page "
    "USING gin (UPPER(replace(replace(text, E'-\\n', ''), E'\\n', ' ')) gin_trgm_ops)",
]
REVERSE = [
    "DROP INDEX pdf_toolkit_page_text_joined_drop_trgm",
    "DROP INDEX pdf_toolkit_page_text_joined_keep_trgm",
]


def run_on_postgres(statements):
    def run(apps, schema_editor):
        if schema_editor.connection.vendor == "postgresql":
            for statement in statements:
                schema_editor.execute(statement)

    return run


class Migration(migrations.Migration):
    dependencies = [("pdf_toolkit", "0010_search_gin_indexes")]

    operations = [migrations.RunPython(run_on_postgres(FORWARD), run_on_postgres(REVERSE))]
