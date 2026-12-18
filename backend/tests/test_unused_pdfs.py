import os
import time

import pytest
from django.core.files.base import ContentFile
from django.core.management import CommandError, call_command

from pdf_toolkit.models import Document

from .test_file_cleanup import MemoryStorage

PDF = b"%PDF-1.4 made up"
PNG = b"\x89PNG made up"


def storage():
    return Document._meta.get_field("file").storage


def put(name, hours_old=2, content=PDF):
    """Put a file straight into storage, with no document, `hours_old` hours old."""
    name = storage().save(name, ContentFile(content))
    if hours_old:
        then = time.time() - hours_old * 3600
        os.utime(storage().path(name), (then, then))
    return name


def run(capsys, *args):
    call_command("unused_pdfs", *args)
    return capsys.readouterr().out


@pytest.fixture
def files(db):
    document = Document(title="Used")
    document.file.save("used.pdf", ContentFile(PDF), save=True)
    return {
        "used": document.file.name,
        "unused": put("pdf_toolkit/2026/11/taken-down.pdf"),
        "unused_deeper": put("pdf_toolkit/2025/01/old.pdf"),
        "uploading": put("pdf_toolkit/2026/12/uploading.pdf", hours_old=0),
        "outside": put("other_app/unused.pdf"),
        "top_level": put("unused.pdf"),
        "thumbnail": put("pdf_toolkit/thumbnails/2026/11/taken-down.png", content=PNG),
    }


def test_lists_unused_files_without_deleting_them(capsys, files):
    out = run(capsys)

    assert out.splitlines() == [
        "pdf_toolkit/2025/01/old.pdf",
        "pdf_toolkit/2026/11/taken-down.pdf",
        "2 unused files. Run again with --delete to delete them.",
        "Left out 1 file changed in the last 60 minutes, which may still be uploading.",
    ]
    assert all(storage().exists(name) for name in files.values())


def test_delete_removes_only_unused_files_under_pdf_toolkit(capsys, files):
    out = run(capsys, "--delete")

    assert "Deleted pdf_toolkit/2026/11/taken-down.pdf" in out
    assert "Deleted 2 unused files, 0 failed." in out
    assert not storage().exists(files["unused"])
    assert not storage().exists(files["unused_deeper"])
    for kept in ("used", "uploading", "outside", "top_level", "thumbnail"):
        assert storage().exists(files[kept]), kept


def test_min_age(capsys, files):
    assert "pdf_toolkit/2026/12/uploading.pdf" in run(capsys, "--min-age", "0")
    assert "taken-down.pdf" not in run(capsys, "--min-age", "180")


def test_min_age_cant_be_negative(db):
    with pytest.raises(CommandError):
        call_command("unused_pdfs", "--min-age", "-1")


def test_nothing_uploaded_yet(capsys, db):
    assert run(capsys) == "No unused PDFs under pdf_toolkit/.\n"


def test_only_pdfs_are_listed_or_deleted(capsys, db):
    # Other apps keep files under pdf_toolkit/ too, like thumbnails. No
    # document's PDF ever uses them, but they aren't unused.
    others = [
        put("pdf_toolkit/thumbnails/2026/11/notice.png", content=PNG),
        put("pdf_toolkit/thumbnails/2026/11/notice.pdf.png", content=PNG),
        put("pdf_toolkit/2026/11/notes.txt", content=b"made up"),
        put("pdf_toolkit/2026/11/no-extension", content=b"made up"),
    ]
    assert run(capsys, "--min-age", "0") == "No unused PDFs under pdf_toolkit/.\n"

    scan = put("pdf_toolkit/2026/11/SCAN.PDF")
    out = run(capsys, "--delete", "--min-age", "0")

    assert out.splitlines() == [f"Deleted {scan}", "Deleted 1 unused file, 0 failed."]
    assert not storage().exists(scan)
    assert all(storage().exists(name) for name in others)


def test_delete_errors_are_reported_and_the_rest_still_deleted(capsys, files, monkeypatch):
    real_delete = storage().delete

    def delete(name):
        if name == files["unused"]:
            raise PermissionError("read-only")
        real_delete(name)

    monkeypatch.setattr(storage(), "delete", delete)
    call_command("unused_pdfs", "--delete")

    out, err = capsys.readouterr()
    assert "Couldn't delete pdf_toolkit/2026/11/taken-down.pdf: read-only" in err
    assert "Deleted 1 unused file, 1 failed." in out
    assert not storage().exists(files["unused_deeper"])


class ListableMemoryStorage(MemoryStorage):
    """An in-memory storage that can list files but not say when they changed."""

    def listdir(self, path):
        prefix = path.rstrip("/") + "/"
        dirs, files = set(), []
        for name in self.files:
            if name.startswith(prefix):
                head, _, tail = name[len(prefix) :].partition("/")
                if tail:
                    dirs.add(head)
                else:
                    files.append(head)
        return sorted(dirs), files


def test_works_with_any_storage(capsys, db, monkeypatch):
    memory = ListableMemoryStorage()
    monkeypatch.setattr(Document._meta.get_field("file"), "storage", memory)
    Document.objects.create(
        title="Used", file=memory.save("pdf_toolkit/used.pdf", ContentFile(PDF))
    )
    memory.save("pdf_toolkit/a/unused.pdf", ContentFile(PDF))
    memory.save("elsewhere/unused.pdf", ContentFile(PDF))

    # It can't tell how old the file is, so by default it leaves it alone.
    assert "the storage can't say when they changed" in run(capsys, "--delete")
    assert "pdf_toolkit/a/unused.pdf" in memory.files

    run(capsys, "--delete", "--min-age", "0")
    assert sorted(memory.files) == ["elsewhere/unused.pdf", "pdf_toolkit/used.pdf"]
