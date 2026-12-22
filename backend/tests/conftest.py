from pathlib import Path

import pytest
from django.core.files import File
from django.core.signals import request_finished
from django.db import close_old_connections

from pdf_toolkit.extraction import index_document
from pdf_toolkit.models import Document

SAMPLES = Path(__file__).resolve().parents[2] / "samples"


@pytest.fixture(autouse=True)
def media_root(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"


@pytest.fixture(autouse=True)
def keep_database_connection_open():
    """Closing a response sends request_finished, which closes an idle connection.

    On SQLite in memory that does nothing. On PostgreSQL it ends the test's own
    connection and transaction. Django's test client does the same while it
    handles a request.
    """
    request_finished.disconnect(close_old_connections)
    yield
    request_finished.connect(close_old_connections)


@pytest.fixture
def add_sample(db):
    """Add one of the PDFs in samples/ as an indexed document."""

    def add(name, title=None):
        path = SAMPLES / name
        document = Document(title=title or path.stem)
        with path.open("rb") as f:
            document.file.save(path.name, File(f), save=True)
        index_document(document)
        return document

    return add
