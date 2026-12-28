import io
from datetime import datetime, timezone

import pypdfium2 as pdfium
import pytest
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import override_settings
from django.urls import reverse
from pypdf import PdfReader

from pdf_toolkit import registry
from pdf_toolkit.admin import redact_and_publish_document
from pdf_toolkit.extraction import _extract, index_document, index_object
from pdf_toolkit.models import Document, PiiFinding, PublishStatus
from pdf_toolkit.pii import (
    detect_pii_in_text,
    redact_pdf_bytes,
    scan_pdf_pages,
    verhoeff_check_digit,
    verhoeff_valid,
)
from pdf_toolkit.search import search_pages
from tests.testapp.models import Notice


def _build_pdf_with_pages(page_texts: list[str]) -> bytes:
    from tests.pdfs import TextPage, build_pdf

    return build_pdf([TextPage(text.splitlines()) for text in page_texts])


def _extract_pdfium_text(pdf_bytes: bytes) -> str:
    pdf = pdfium.PdfDocument(pdf_bytes)
    try:
        chunks = []
        for idx in range(len(pdf)):
            page = pdf[idx]
            tp = page.get_textpage()
            chunks.append(tp.get_text_bounded())
            tp.close()
            page.close()
        return "\n".join(chunks)
    finally:
        pdf.close()


VALID_AADHAAR = "23456789012" + verhoeff_check_digit("23456789012")
INVALID_AADHAAR = "23456789012" + str((int(verhoeff_check_digit("23456789012")) + 1) % 10)


class TestVerhoeffAndDetector:
    def test_verhoeff_checksum_validation(self):
        assert verhoeff_valid(VALID_AADHAAR)
        assert not verhoeff_valid(INVALID_AADHAAR)
        assert not verhoeff_valid("123456789012")
        assert not verhoeff_valid("23456789012")

    @pytest.mark.parametrize(
        "text,expected_cats,expected_vals",
        [
            ("Contact student: 9876543210", ["mobile"], ["9876543210"]),
            ("Call +91 98765-43210 for hostel allotment", ["mobile"], ["+91 98765-43210"]),
            ("Phone: 091234.56789", ["mobile"], ["091234.56789"]),
            ("Enrolment No: 23115042", ["enrolment"], ["23115042"]),
            ("Roll No. 22114001 (B.Tech CSE)", ["enrolment"], ["22114001"]),
            ("Send form to rahul.sharma@ee.iitr.ac.in", ["email"], ["rahul.sharma@ee.iitr.ac.in"]),
            (
                f"Aadhaar: {VALID_AADHAAR[:4]} {VALID_AADHAAR[4:8]} {VALID_AADHAAR[8:]}",
                ["aadhaar"],
                [f"{VALID_AADHAAR[:4]} {VALID_AADHAAR[4:8]} {VALID_AADHAAR[8:]}"],
            ),
            (
                "Account No: 30987654321012, IFSC: SBIN0001069",
                ["bank_account", "ifsc"],
                ["30987654321012", "SBIN0001069"],
            ),
        ],
    )
    def test_true_positive_categories(self, text, expected_cats, expected_vals):
        matches = detect_pii_in_text(text)
        assert [m.category for m in matches] == expected_cats
        assert [m.matched_text for m in matches] == expected_vals

    @pytest.mark.parametrize(
        "clean_text",
        [
            "Hostel mess fee Rs. 9876543210/- must be paid before semester registration.",
            "Total project grant: INR 8765432100.00 sanctioned by the institute.",
            "Notice Ref: Acad/2026/23115042 issued on 20261201 (01.12.2026).",
            "Institute Pin Code: 247667, Course Code: CSN-201.",
            "Office Tel: 01332-285311, Helpdesk Ext. 5311.",
            "Write to registrar@iitr.ac.in or dean.acad@iitr.ac.in or dosw@iitr.ac.in.",
            f"Invalid checksum number {INVALID_AADHAAR} is not an Aadhaar.",
            f"UTR No: {VALID_AADHAAR} for online fee transfer.",
            "A random 8-digit number 23115042 in prose without enrolment label or student table.",
        ],
    )
    def test_false_alarm_guards(self, clean_text):
        assert detect_pii_in_text(clean_text) == []

    def test_allowed_emails_exact_match_only_no_prefix_wildcard(self):
        matches = detect_pii_in_text("CC registrar@iitr.ac.in and registrar.assistant@iitr.ac.in")
        assert len(matches) == 1
        assert matches[0].matched_text == "registrar.assistant@iitr.ac.in"

    @override_settings(
        PDF_TOOLKIT_ALLOWED_EMAILS={"warden.rajendra@iitr.ac.in"},
        PDF_TOOLKIT_ALLOWED_PHONES={"9876543210"},
    )
    def test_custom_allowed_lists_via_settings(self):
        matches = detect_pii_in_text(
            "Contact warden.rajendra@iitr.ac.in or +91 9876543210; student: 9123456789"
        )
        assert [m.matched_text for m in matches] == ["9123456789"]

    def test_student_table_rule_flags_unlabeled_8_digit_enrolments_with_3_plus_rows(self):
        table_text = (
            "Name | Enrolment | Mobile\n"
            "Aarav Kumar | 23115001 | 9876500001\n"
            "Priya Verma | 23115002 | 9876500002\n"
            "Rohan Singh | 23115003 | 9876500003\n"
        )
        matches = detect_pii_in_text(table_text)
        enrols = [m.matched_text for m in matches if m.category == PiiFinding.Category.ENROLMENT]
        mobiles = [m.matched_text for m in matches if m.category == PiiFinding.Category.MOBILE]
        assert enrols == ["23115001", "23115002", "23115003"]
        assert mobiles == ["9876500001", "9876500002", "9876500003"]

    def test_line_wrapped_and_repeated_matches_map_distinct_boxes(self):
        pdf_bytes = _build_pdf_with_pages(
            [
                "First student mobile: 9876543210\n"
                "Second student mobile: 9876543210\n"
                "Wrapped mobile: 98765-\n43211"
            ]
        )
        findings = scan_pdf_pages(pdf_bytes, _extract(pdf_bytes).pages)
        assert len(findings) == 3
        assert findings[0].rects and findings[1].rects
        assert findings[0].rects[0][1] != findings[1].rects[0][1]
        assert findings[2].rects


class TestSelectiveRedaction:
    def test_redaction_removes_matched_details_while_keeping_surrounding_text_selectable(self):
        pdf_bytes = _build_pdf_with_pages(
            [
                "Hostel Allotment List 2026\n"
                "Student Name: Aarav Sharma\n"
                "Enrolment No: 23115042\n"
                "Mobile: 9876543210\n"
                "Report to Bhawan Office at 10:00 AM"
            ]
        )
        findings = scan_pdf_pages(pdf_bytes, _extract(pdf_bytes).pages)
        redacted_bytes = redact_pdf_bytes(pdf_bytes, findings)
        extracted_after = _extract_pdfium_text(redacted_bytes)
        pypdf_after = "\n".join(
            p.extract_text() or "" for p in PdfReader(io.BytesIO(redacted_bytes)).pages
        )
        assert "23115042" not in extracted_after
        assert "9876543210" not in extracted_after
        assert "23115042" not in pypdf_after
        assert "9876543210" not in pypdf_after
        assert "Hostel Allotment List 2026" in extracted_after
        assert "Report to Bhawan Office at 10:00 AM" in extracted_after

    def test_redaction_skips_findings_marked_is_fine(self):
        pdf_bytes = _build_pdf_with_pages(
            ["Coordinator Mobile: 9876543210\nStudent Mobile: 9123456789"]
        )
        findings = scan_pdf_pages(pdf_bytes, _extract(pdf_bytes).pages)
        findings[0].is_fine = True  # type: ignore[attr-defined]
        redacted_bytes = redact_pdf_bytes(pdf_bytes, findings)
        text_after = _extract_pdfium_text(redacted_bytes)
        assert "9876543210" in text_after
        assert "9123456789" not in text_after


@pytest.mark.django_db
class TestWorkflowAdminSearchAndMigration:
    def test_flagged_document_held_from_search_and_api_until_redacted_or_approved(self, client):
        pdf_bytes = _build_pdf_with_pages(
            ["Hostel list\nEnrolment No: 23115042\nMobile: 9876543210"]
        )
        doc = Document.objects.create(
            title="Hostel List",
            file=ContentFile(pdf_bytes, name="hostel.pdf"),
            publish_status=PublishStatus.PENDING,
        )
        assert index_document(doc) is True
        doc.refresh_from_db()
        assert doc.publish_status == PublishStatus.NEEDS_REVIEW
        assert doc.pii_findings.count() == 2

        assert search_pages("Hostel") == []
        assert client.get(reverse("pdf_toolkit:document-list")).json()["count"] == 0
        assert client.get(reverse("pdf_toolkit:document-detail", args=[doc.pk])).status_code == 404
        assert client.get(reverse("pdf_toolkit:document-file", args=[doc.pk])).status_code == 404

        status = redact_and_publish_document(doc)
        assert status == PublishStatus.REDACTED
        doc.refresh_from_db()
        assert doc.publish_status == PublishStatus.REDACTED
        assert doc.pii_findings.count() == 0

        assert len(search_pages("Hostel")) == 1
        assert search_pages("23115042") == []
        assert search_pages("9876543210") == []
        resp = client.get(reverse("pdf_toolkit:document-file", args=[doc.pk]))
        assert resp.status_code == 200
        body = b"".join(resp.streaming_content)
        assert "23115042" not in _extract_pdfium_text(body)

    def test_failed_extraction_moves_pending_document_to_needs_review(self):
        doc = Document.objects.create(
            title="Broken PDF",
            file=ContentFile(b"not-a-valid-pdf", name="broken.pdf"),
            publish_status=PublishStatus.PENDING,
        )
        assert index_document(doc) is False
        doc.refresh_from_db()
        assert doc.extraction_status == Document.ExtractionStatus.FAILED
        assert doc.publish_status == PublishStatus.NEEDS_REVIEW

    def test_file_replacement_clears_old_findings_and_rescans(self):
        dirty_pdf = _build_pdf_with_pages(["Student Mobile: 9876543210"])
        clean_pdf = _build_pdf_with_pages(["General Academic Calendar 2026"])
        doc = Document.objects.create(
            title="Notice",
            file=ContentFile(dirty_pdf, name="v1.pdf"),
            publish_status=PublishStatus.PENDING,
        )
        index_document(doc)
        assert doc.publish_status == PublishStatus.NEEDS_REVIEW
        assert doc.pii_findings.count() == 1

        doc.file.save("v2.pdf", ContentFile(clean_pdf), save=True)
        index_document(doc)
        doc.refresh_from_db()
        assert doc.publish_status == PublishStatus.CLEAN
        assert doc.pii_findings.count() == 0

    def test_indexed_file_flagged_and_hidden_from_search_until_approved(self):
        dirty_pdf = _build_pdf_with_pages(
            ["Placement Drive 2026\nStudent Email: student23@me.iitr.ac.in"]
        )
        notice = Notice.objects.create(
            subject="Placement Notice",
            attachment=ContentFile(dirty_pdf, name="placement.pdf"),
            published_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
        )
        indexed = index_object(notice, registry.registration_for(Notice))
        assert indexed is not None
        assert indexed.publish_status == PublishStatus.NEEDS_REVIEW
        assert indexed.pii_findings.count() == 1
        assert search_pages("Placement") == []

        indexed.pii_findings.update(is_fine=True)
        indexed.publish_status = PublishStatus.APPROVED
        indexed.save(update_fields=["publish_status"])
        assert len(search_pages("Placement")) == 1

    def test_replacing_approved_file_with_pii_holds_notice_again(self, client):
        first_pdf = _build_pdf_with_pages(["Coordinator Mobile: 9876543210"])
        second_pdf = _build_pdf_with_pages(["Updated List Mobile: 9123456789"])
        doc = Document.objects.create(
            title="Approved Notice",
            file=ContentFile(first_pdf, name="v1.pdf"),
            publish_status=PublishStatus.PENDING,
        )
        index_document(doc)
        doc.pii_findings.update(is_fine=True)
        doc.publish_status = PublishStatus.APPROVED
        doc.save(update_fields=["publish_status"])

        doc.file.save("v2.pdf", ContentFile(second_pdf), save=True)
        assert index_document(doc) is True
        doc.refresh_from_db()

        assert doc.publish_status == PublishStatus.NEEDS_REVIEW
        assert doc.pii_findings.count() == 1
        assert doc.pii_findings.get().matched_text == "9123456789"
        assert search_pages("Updated List") == []
        assert client.get(reverse("pdf_toolkit:document-list")).json()["count"] == 0
        assert client.get(reverse("pdf_toolkit:document-detail", args=[doc.pk])).status_code == 404
        assert client.get(reverse("pdf_toolkit:document-file", args=[doc.pk])).status_code == 404

    def test_replacing_approved_file_with_clean_pdf_publishes_clean(self):
        first_pdf = _build_pdf_with_pages(["Coordinator Mobile: 9876543210"])
        clean_pdf = _build_pdf_with_pages(["General Academic Calendar 2026"])
        doc = Document.objects.create(
            title="Approved Notice",
            file=ContentFile(first_pdf, name="v1.pdf"),
            publish_status=PublishStatus.PENDING,
        )
        index_document(doc)
        doc.pii_findings.update(is_fine=True)
        doc.publish_status = PublishStatus.APPROVED
        doc.save(update_fields=["publish_status"])

        doc.file.save("v2.pdf", ContentFile(clean_pdf), save=True)
        assert index_document(doc) is True
        doc.refresh_from_db()

        assert doc.publish_status == PublishStatus.CLEAN
        assert doc.pii_findings.count() == 0
        assert len(search_pages("Academic Calendar")) == 1

    def test_reindexing_same_approved_file_keeps_approval(self):
        pdf_bytes = _build_pdf_with_pages(["Coordinator Mobile: 9876543210"])
        doc = Document.objects.create(
            title="Approved Notice",
            file=ContentFile(pdf_bytes, name="v1.pdf"),
            publish_status=PublishStatus.PENDING,
        )
        index_document(doc)
        doc.pii_findings.update(is_fine=True)
        doc.publish_status = PublishStatus.APPROVED
        doc.save(update_fields=["publish_status"])

        from pdf_toolkit.extraction import schedule_extraction

        assert schedule_extraction(doc) is True
        doc.refresh_from_db()
        assert doc.publish_status == PublishStatus.APPROVED
        assert len(search_pages("Coordinator")) == 1

    def test_admin_replace_approved_file_shows_held_message_and_hides_with_celery(
        self, admin_client, client, settings, monkeypatch, django_capture_on_commit_callbacks
    ):
        first_pdf = _build_pdf_with_pages(["Coordinator Mobile: 9876543210"])
        second_pdf = _build_pdf_with_pages(["Replacement Mobile: 9123456789"])
        doc = Document.objects.create(
            title="Approved Notice",
            file=ContentFile(first_pdf, name="v1.pdf"),
            publish_status=PublishStatus.PENDING,
        )
        index_document(doc)
        doc.pii_findings.update(is_fine=True)
        doc.publish_status = PublishStatus.APPROVED
        doc.save(update_fields=["publish_status"])

        def change_data(file_obj):
            pages = list(doc.pages.all())
            findings = list(doc.pii_findings.all())
            data = {
                "title": doc.title,
                "file": file_obj,
                "pages-TOTAL_FORMS": str(len(pages)),
                "pages-INITIAL_FORMS": str(len(pages)),
                "pii_findings-TOTAL_FORMS": str(len(findings)),
                "pii_findings-INITIAL_FORMS": str(len(findings)),
            }
            for i, page in enumerate(pages):
                data[f"pages-{i}-id"] = str(page.pk)
                data[f"pages-{i}-document"] = str(doc.pk)
            for i, finding in enumerate(findings):
                data[f"pii_findings-{i}-id"] = str(finding.pk)
                data[f"pii_findings-{i}-document"] = str(doc.pk)
                if finding.is_fine:
                    data[f"pii_findings-{i}-is_fine"] = "on"
            return data

        change_url = reverse("admin:pdf_toolkit_document_change", args=[doc.pk])
        response = admin_client.post(
            change_url,
            change_data(SimpleUploadedFile("v2.pdf", second_pdf, content_type="application/pdf")),
            follow=True,
        )
        assert response.status_code == 200
        assert "Held from publishing:" in response.content.decode()
        doc.refresh_from_db()
        assert doc.publish_status == PublishStatus.NEEDS_REVIEW

        # Now approve again and replace with Celery enabled: document becomes
        # PENDING immediately so the unscanned replacement isn't public.
        doc.pii_findings.update(is_fine=True)
        doc.publish_status = PublishStatus.APPROVED
        doc.save(update_fields=["publish_status"])

        delayed = []
        settings.PDF_TOOLKIT_USE_CELERY = True
        monkeypatch.setattr("pdf_toolkit.extraction.use_celery", lambda: True)
        monkeypatch.setattr(
            "pdf_toolkit.tasks.index_document_task.delay",
            lambda doc_id, version: delayed.append((doc_id, version)),
            raising=False,
        )
        third_pdf = _build_pdf_with_pages(["Third Mobile: 9988776655"])
        with django_capture_on_commit_callbacks(execute=True):
            response = admin_client.post(
                change_url,
                change_data(
                    SimpleUploadedFile("v3.pdf", third_pdf, content_type="application/pdf")
                ),
                follow=True,
            )
        assert response.status_code == 200
        assert len(delayed) == 1
        doc.refresh_from_db()
        assert doc.publish_status == PublishStatus.PENDING
        assert client.get(reverse("pdf_toolkit:document-file", args=[doc.pk])).status_code == 404
        assert search_pages("Coordinator") == []

    def test_redact_and_publish_with_celery_stays_redacted(
        self, settings, monkeypatch, django_capture_on_commit_callbacks
    ):
        dirty_pdf = _build_pdf_with_pages(["Hostel Notice\nStudent Mobile: 9876543210"])
        doc = Document.objects.create(
            title="Notice",
            file=ContentFile(dirty_pdf, name="v1.pdf"),
            publish_status=PublishStatus.PENDING,
        )
        index_document(doc)
        doc.refresh_from_db()
        assert doc.publish_status == PublishStatus.NEEDS_REVIEW

        queued = []
        settings.PDF_TOOLKIT_USE_CELERY = True
        monkeypatch.setattr("pdf_toolkit.extraction.use_celery", lambda: True)
        monkeypatch.setattr(
            "pdf_toolkit.tasks.index_document_task.delay",
            lambda doc_id, version: queued.append((doc_id, version)),
            raising=False,
        )
        with django_capture_on_commit_callbacks(execute=True):
            status = redact_and_publish_document(doc)

        assert status == PublishStatus.REDACTED
        assert len(queued) == 1
        doc_id, version = queued[0]
        assert index_document(Document.objects.get(pk=doc_id), expected_version=version) is True
        doc.refresh_from_db()
        assert doc.publish_status == PublishStatus.REDACTED
        assert search_pages("Hostel") != []
        assert search_pages("9876543210") == []

    def test_admin_replace_approved_file_with_corrupt_pdf_stays_needs_review(
        self, admin_client, client, settings
    ):
        settings.PDF_TOOLKIT_USE_CELERY = False
        first_pdf = _build_pdf_with_pages(["Coordinator Mobile: 9876543210"])
        doc = Document.objects.create(
            title="Approved Notice",
            file=ContentFile(first_pdf, name="v1.pdf"),
            publish_status=PublishStatus.PENDING,
        )
        index_document(doc)
        doc.pii_findings.update(is_fine=True)
        doc.publish_status = PublishStatus.APPROVED
        doc.save(update_fields=["publish_status"])

        pages = list(doc.pages.all())
        findings = list(doc.pii_findings.all())
        data = {
            "title": doc.title,
            "file": SimpleUploadedFile(
                "corrupt.pdf",
                b"%PDF-1.4 this is not really a pdf",
                content_type="application/pdf",
            ),
            "pages-TOTAL_FORMS": str(len(pages)),
            "pages-INITIAL_FORMS": str(len(pages)),
            "pii_findings-TOTAL_FORMS": str(len(findings)),
            "pii_findings-INITIAL_FORMS": str(len(findings)),
        }
        for i, page in enumerate(pages):
            data[f"pages-{i}-id"] = str(page.pk)
            data[f"pages-{i}-document"] = str(doc.pk)
        for i, finding in enumerate(findings):
            data[f"pii_findings-{i}-id"] = str(finding.pk)
            data[f"pii_findings-{i}-document"] = str(doc.pk)
            if finding.is_fine:
                data[f"pii_findings-{i}-is_fine"] = "on"

        response = admin_client.post(
            reverse("admin:pdf_toolkit_document_change", args=[doc.pk]),
            data,
            follow=True,
        )
        assert response.status_code == 200
        doc.refresh_from_db()
        assert doc.extraction_status == Document.ExtractionStatus.FAILED
        assert doc.publish_status == PublishStatus.NEEDS_REVIEW
        assert client.get(reverse("pdf_toolkit:document-file", args=[doc.pk])).status_code == 404
        assert search_pages("Coordinator") == []

    def test_admin_preview_png_and_check_pii_command(self, admin_client):
        pdf_bytes = _build_pdf_with_pages([f"Student Mobile: 9876543210\nAadhaar: {VALID_AADHAAR}"])
        doc = Document.objects.create(
            title="Audit Doc",
            file=ContentFile(pdf_bytes, name="audit.pdf"),
            publish_status=PublishStatus.PENDING,
        )
        index_document(doc)
        from pdf_toolkit.pii import render_page_preview_png

        with doc.file.open("rb") as f:
            png = render_page_preview_png(f.read(), 1, list(doc.pii_findings.all()))
        assert png.startswith(b"\x89PNG")

        out = io.StringIO()
        call_command("check_pii", stdout=out)
        output = out.getvalue()
        assert "Audit Doc" in output
        assert "mobile=1" in output
        assert "aadhaar=1" in output


@pytest.mark.django_db(transaction=True)
def test_migration_0007_marks_existing_documents_approved():
    executor = MigrationExecutor(connection)
    executor.migrate([("pdf_toolkit", "0007_tables")])
    try:
        old_doc_model = executor.loader.project_state(
            [("pdf_toolkit", "0007_tables")]
        ).apps.get_model("pdf_toolkit", "Document")
        existing = old_doc_model.objects.create(
            title="Legacy Exam Notice",
            file="pdf_toolkit/legacy.pdf",
            page_count=1,
        )
        executor.loader.build_graph()
        executor.migrate([("pdf_toolkit", "0009_pii_review_and_findings")])
        # The model as of that migration: today's has columns from later ones.
        migrated_model = executor.loader.project_state(
            [("pdf_toolkit", "0009_pii_review_and_findings")]
        ).apps.get_model("pdf_toolkit", "Document")
        migrated = migrated_model.objects.get(pk=existing.pk)
        assert migrated.publish_status == PublishStatus.APPROVED
    finally:
        executor.loader.build_graph()
        executor.migrate(executor.loader.graph.leaf_nodes())


class TestReviewerRegressionChecks:
    def test_charbox_coordinates_are_tight_and_preview_highlights_exact_region(self):
        from PIL import Image

        from pdf_toolkit.pii import render_page_preview_png

        pdf_bytes = _build_pdf_with_pages(
            ["Academic Notice\nStudent Mobile: 9876543210\nRoom 12 Block A"]
        )
        findings = scan_pdf_pages(pdf_bytes, _extract(pdf_bytes).pages)
        assert len(findings) == 1
        assert len(findings[0].rects) == 1
        x0, y0, x1, y1 = findings[0].rects[0]
        assert x0 < x1 and y0 < y1
        assert (x1 - x0) < 140
        assert (y1 - y0) < 30

        png = render_page_preview_png(pdf_bytes, 1, findings)
        img = Image.open(io.BytesIO(png))
        red_pixels = [
            (px, py)
            for py in range(img.height)
            for px in range(img.width)
            if img.getpixel((px, py)) == (220, 38, 38)
        ]
        assert red_pixels
        xs = [p[0] for p in red_pixels]
        ys = [p[1] for p in red_pixels]
        assert (max(xs) - min(xs)) < 220
        assert (max(ys) - min(ys)) < 50

    def test_black_box_re_operator_and_scanned_page_visual_redaction(self):

        from pdf_toolkit.pii import DetectedMatch

        pdf_bytes = _build_pdf_with_pages(["Student Mobile: 9876543210"])
        findings = scan_pdf_pages(pdf_bytes, _extract(pdf_bytes).pages)
        redacted = redact_pdf_bytes(pdf_bytes, findings)

        raw_stream = PdfReader(io.BytesIO(redacted)).pages[0].get_contents().get_data()
        assert b"0 0 0 rg" in raw_stream
        assert b" re" in raw_stream

        # Verify scanned/image page gets solid black pixels painted over the redacted box
        from tests.pdfs import ScanPage, build_pdf

        scanned_bytes = build_pdf([ScanPage(["Mobile: 9876543210"])])
        fake_rect = [70.0, 700.0, 220.0, 720.0]
        scanned_findings = [
            DetectedMatch(
                page_number=1,
                category=PiiFinding.Category.MOBILE,
                matched_text="9876543210",
                context="Mobile: 9876543210",
                rects=[fake_rect],
            )
        ]
        redacted_scan = redact_pdf_bytes(scanned_bytes, scanned_findings)
        pdf = pdfium.PdfDocument(redacted_scan)
        try:
            page = pdf[0]
            page_h = page.get_height()
            bmp = page.render(scale=1.0)
            pil = bmp.to_pil().convert("RGB")
            bmp.close()
            page.close()
        finally:
            pdf.close()

        cx = int((fake_rect[0] + fake_rect[2]) / 2)
        cy = int(page_h - (fake_rect[1] + fake_rect[3]) / 2)
        assert pil.getpixel((cx, cy)) == (0, 0, 0)

    def test_single_line_keeps_surrounding_text_across_pypdf_pdfium_and_pdfjs(self):
        import shutil
        import subprocess
        from pathlib import Path

        pdf_bytes = _build_pdf_with_pages(["Mobile: 9876543210 Room 12 Block A"])
        findings = scan_pdf_pages(pdf_bytes, _extract(pdf_bytes).pages)
        redacted = redact_pdf_bytes(pdf_bytes, findings)

        pdfium_text = _extract_pdfium_text(redacted)
        pypdf_text = PdfReader(io.BytesIO(redacted)).pages[0].extract_text() or ""

        for extracted in (pdfium_text, pypdf_text):
            assert "9876543210" not in extracted
            assert "Mobile:" in extracted
            assert "Room 12 Block A" in extracted

        pdfjs_module = (
            Path(__file__).resolve().parents[2]
            / "viewer"
            / "node_modules"
            / "pdfjs-dist"
            / "legacy"
            / "build"
            / "pdf.mjs"
        )
        node_bin = shutil.which("node")
        if node_bin and pdfjs_module.exists():
            script = (
                "import fs from 'node:fs';"
                "import { getDocument } from '" + pdfjs_module.as_uri() + "';"
                "const data = new Uint8Array(fs.readFileSync(0));"
                "const doc = await getDocument({ data, disableWorker: true }).promise;"
                "const page = await doc.getPage(1);"
                "const content = await page.getTextContent();"
                "console.log(content.items.map((i) => i.str).join(' '));"
            )
            proc = subprocess.run(
                [node_bin, "--input-type=module", "-e", script],
                input=redacted,
                capture_output=True,
                check=True,
            )
            pdfjs_text = proc.stdout.decode("utf-8")
            assert "9876543210" not in pdfjs_text
            assert "Mobile:" in pdfjs_text
            assert "Room 12 Block A" in pdfjs_text

    def test_benchmark_36_made_up_pages_caught_missed_false_alarms(self):
        dirty_pages: list[tuple[str, list[str]]] = [
            ("Student Mobile: 9876543210 Room 12 Block A", ["9876543210"]),
            ("Call +91 9811122233 for mess refund", ["+91 9811122233"]),
            ("Emergency phone: 09123456789", ["09123456789"]),
            ("Enrolment No: 23115042 (ECE)", ["23115042"]),
            ("Roll No. 22114009 B.Tech CSE", ["22114009"]),
            ("Student ID: 21116015", ["21116015"]),
            ("Email: ananya.verma@cs.iitr.ac.in", ["ananya.verma@cs.iitr.ac.in"]),
            ("Personal email: dev.patel@gmail.com", ["dev.patel@gmail.com"]),
            (f"Aadhaar Number: {VALID_AADHAAR}", [VALID_AADHAAR]),
            (
                f"UID: {VALID_AADHAAR[:4]} {VALID_AADHAAR[4:8]} {VALID_AADHAAR[8:]}",
                [f"{VALID_AADHAAR[:4]} {VALID_AADHAAR[4:8]} {VALID_AADHAAR[8:]}"],
            ),
            ("Account No: 30987654321012 IFSC: SBIN0001069", ["30987654321012", "SBIN0001069"]),
            ("Beneficiary A/C: 123456789012 IFSC: HDFC0000240", ["123456789012", "HDFC0000240"]),
            (
                "Name | Enrolment | Mobile\n"
                "Aarav | 23115001 | 9876500001\n"
                "Diya | 23115002 | 9876500002\n"
                "Kabir | 23115003 | 9876500003",
                ["23115001", "9876500001", "23115002", "9876500002", "23115003", "9876500003"],
            ),
            ("Hostel Warden Student Rep: 9988776655", ["9988776655"]),
            ("Thesis submission by Roll 23115033", ["23115033"]),
            (
                "Scholarship form for Enrolment 23118011 (mobile 9123456780)",
                ["23118011", "9123456780"],
            ),
            ("Contact candidate: rohan_k@me.iitr.ac.in", ["rohan_k@me.iitr.ac.in"]),
            ("Selected student mobile: 8899776655", ["8899776655"]),
            ("Registration No: 24111007", ["24111007"]),
            ("Bank Account No: 50100234567890", ["50100234567890"]),
        ]
        clean_pages = [
            "Semester fee Rs. 9876543210/- payable online.",
            "Total grant sanctioned: INR 8765432100.00.",
            "Notice Ref: Acad/2026/23115042 dated 01.12.2026.",
            "Date of Exam: 20261215 at LHC.",
            "Campus Pin Code: 247667, Roorkee.",
            "Office Tel: 01332-285311, Extn 5311.",
            "Registrar Office Ext: 01332-285001.",
            "Official query: registrar@iitr.ac.in and dean.acad@iitr.ac.in.",
            "Academic office: academics@iitr.ac.in and dosw@iitr.ac.in.",
            f"Invalid Verhoeff checksum {INVALID_AADHAAR} must be ignored.",
            f"Fee UTR No: {VALID_AADHAAR} paid via SBI collect.",
            "Library receipt number: 123456 for fine payment.",
            "Circular No. 23115042 issued by Dean Office.",
            "Random 8-digit number 23115042 in prose without label.",
            "Course codes CSN-201, ECN-302, and MAN-101.",
            "Convocation Hall seating capacity 1500.",
        ]
        assert len(dirty_pages) + len(clean_pages) == 36

        caught = 0
        missed = 0
        false_alarm_items: list[str] = []

        for text, expected in dirty_pages:
            found = [m.matched_text for m in detect_pii_in_text(text)]
            for item in expected:
                if item in found:
                    caught += 1
                else:
                    missed += 1
            for item in found:
                if item not in expected:
                    false_alarm_items.append(f"{text!r} -> {item!r}")

        for text in clean_pages:
            for m in detect_pii_in_text(text):
                false_alarm_items.append(f"{text!r} -> {m.matched_text!r}")

        assert caught == 28
        assert missed == 0
        assert len(false_alarm_items) == 0, f"Unexpected false alarms: {false_alarm_items}"
