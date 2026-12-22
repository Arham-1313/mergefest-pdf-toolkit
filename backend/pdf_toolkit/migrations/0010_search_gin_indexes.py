from django.db import migrations

# PostgreSQL only, so written as SQL; SQLite has none of these.
# search_vector is filled in by PostgreSQL on every insert and update, so re-indexing
# can't leave it stale, and ranking doesn't have to parse the page text again.
# The trigram indexes serve substring matches (codes, Hindi, stop words). Their
# expression is what Django's icontains compiles to, or PostgreSQL won't use them.
FORWARD = [
    "CREATE EXTENSION IF NOT EXISTS pg_trgm",
    "ALTER TABLE pdf_toolkit_page ADD COLUMN search_vector tsvector "
    "GENERATED ALWAYS AS (to_tsvector('english'::regconfig, text)) STORED",
    "CREATE INDEX pdf_toolkit_page_search_gin ON pdf_toolkit_page USING gin (search_vector)",
    "CREATE INDEX pdf_toolkit_doc_title_fts_gin ON pdf_toolkit_document "
    "USING gin (to_tsvector('english'::regconfig, COALESCE(title, '')))",
    "CREATE INDEX pdf_toolkit_page_text_trgm ON pdf_toolkit_page "
    "USING gin (UPPER(text::text) gin_trgm_ops)",
    "CREATE INDEX pdf_toolkit_doc_title_trgm ON pdf_toolkit_document "
    "USING gin (UPPER(title::text) gin_trgm_ops)",
]
REVERSE = [
    "DROP INDEX pdf_toolkit_doc_title_trgm",
    "DROP INDEX pdf_toolkit_page_text_trgm",
    "DROP INDEX pdf_toolkit_doc_title_fts_gin",
    "ALTER TABLE pdf_toolkit_page DROP COLUMN search_vector",
]


def run_on_postgres(statements):
    def run(apps, schema_editor):
        if schema_editor.connection.vendor == "postgresql":
            for statement in statements:
                schema_editor.execute(statement)

    return run


class Migration(migrations.Migration):
    dependencies = [("pdf_toolkit", "0009_pii_review_and_findings")]

    operations = [migrations.RunPython(run_on_postgres(FORWARD), run_on_postgres(REVERSE))]
