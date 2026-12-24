"""Step 01 contract freeze tests for AksharBuddy offline OCR and structure APIs.

Freezes the active response shapes, naming conventions (internal ``structure``,
external ``structuredContent``, simplification ``structured_content``), block
schemas, flat-text separators, PDF native/scanned paths, progress events, and
cancellation semantics without inventing response keys.
"""

from __future__ import annotations

import io
import time
import threading
import unittest
from unittest.mock import patch

import pymupdf as fitz
from PIL import Image

from app import app
from input_processing.ocr_service import (
    extract_document_from_bytes,
    set_ocr_router_for_testing,
)
from input_processing.structure_analyzer import analyze_structure, render_structure
from ocr_providers.base import OCRCancelledError, OCRProvider, OCRResult
from ocr_providers.config import load_ocr_config
from ocr_providers.router import HybridOCRRouter


def _make_png_bytes(width: int = 80, height: int = 40, color=(255, 255, 255)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color=color).save(buf, format="PNG")
    return buf.getvalue()


def _make_native_pdf_bytes(pages: list[str]) -> bytes:
    doc = fitz.open()
    for text in pages:
        page = doc.new_page(width=400, height=300)
        if text:
            page.insert_text((36, 72), text, fontsize=14)
    data = doc.tobytes()
    doc.close()
    return data


def _make_scanned_pdf_bytes() -> bytes:
    doc = fitz.open()
    page = doc.new_page(width=200, height=200)
    # Draw high-contrast non-blank shapes without embedded text so native text is empty.
    page.draw_rect(fitz.Rect(20, 20, 180, 80), color=(0, 0, 0), fill=(0, 0, 0))
    data = doc.tobytes()
    doc.close()
    return data


class _StubLocalProvider(OCRProvider):
    name = "local"

    def __init__(self, result: OCRResult | None = None, on_call=None):
        self._result = result
        self._on_call = on_call

    def extract_document(self, image_input, language: str = "en", **options) -> OCRResult:
        if self._on_call is not None:
            return self._on_call(image_input, language, **options)
        assert self._result is not None
        return self._result


def _local_router(provider: OCRProvider) -> HybridOCRRouter:
    cfg = load_ocr_config({"OCR_PROVIDER": "local", "AKSHARBUDDY_OCR_PIPELINE": "legacy"}, strict_cloud_key=False)
    return HybridOCRRouter(cfg, local_provider=provider, cloud_provider=None)


class BlockSchemaAndSeparatorContractTests(unittest.TestCase):
    def test_table_block_required_fields_and_pipe_separator(self):
        detections = [
            {"text": "Item", "left": 20, "top": 10, "width": 40, "height": 18, "confidence": 99},
            {"text": "Qty", "left": 120, "top": 10, "width": 35, "height": 18, "confidence": 99},
            {"text": "Price", "left": 220, "top": 10, "width": 45, "height": 18, "confidence": 99},
            {"text": "Rice", "left": 20, "top": 60, "width": 40, "height": 18, "confidence": 99},
            {"text": "₹80", "left": 220, "top": 60, "width": 40, "height": 18, "confidence": 99},
        ]
        grid = {"xLines": [0, 100, 200, 300], "yLines": [0, 45, 95]}
        structure = analyze_structure((120, 320), detections, grid, "Item Qty Price\nRice ₹80")
        self.assertEqual(structure["type"], "document")
        self.assertEqual(len(structure["blocks"]), 1)
        table = structure["blocks"][0]
        self.assertEqual(
            set(table.keys()),
            {"type", "headers", "rows", "columnCount", "hasEmptyCells", "headerText"},
        )
        self.assertEqual(table["type"], "table")
        self.assertEqual(table["headers"], ["Item", "Qty", "Price"])
        self.assertEqual(table["rows"], [["Rice", "", "₹80"]])
        self.assertEqual(table["columnCount"], 3)
        self.assertTrue(table["hasEmptyCells"])
        self.assertEqual(table["headerText"], "item qty price")
        self.assertEqual(render_structure(structure), "Item | Qty | Price\nRice |  | ₹80")

    def test_menu_section_required_fields_and_emdash_separator(self):
        structure = {
            "type": "document",
            "blocks": [
                {
                    "type": "menu_section",
                    "title": "SNACKS",
                    "items": [
                        {"name": "Dosa", "description": "Crispy crepe", "price": "₹80"},
                        {"name": "Idli", "description": "", "price": "₹50"},
                    ],
                }
            ],
        }
        block = structure["blocks"][0]
        self.assertEqual(set(block.keys()), {"type", "title", "items"})
        for item in block["items"]:
            self.assertEqual(set(item.keys()), {"name", "description", "price"})
        self.assertEqual(
            render_structure(structure),
            "SNACKS\nDosa — ₹80\nCrispy crepe\nIdli — ₹50",
        )

    def test_columns_section_and_paragraph_render_order(self):
        structure = {
            "type": "document",
            "blocks": [
                {"type": "section", "title": "NOTES", "lines": ["First line", "Second line"]},
                {"type": "columns", "columns": [["Left 1", "Left 2"], ["Right 1"]]},
                {"type": "paragraph", "text": "Footer text."},
            ],
        }
        self.assertEqual(
            render_structure(structure),
            "NOTES\nFirst line\nSecond line\nLeft 1\nLeft 2\nRight 1\nFooter text.",
        )


class ActiveEndpointAndNamingContractTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def tearDown(self):
        set_ocr_router_for_testing(None)

    def _poll_until_done(self, job_id: str, timeout: float = 5.0) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            resp = self.client.get(f"/api/extraction-jobs/{job_id}")
            self.assertEqual(resp.status_code, 200)
            data = resp.get_json()
            if data["state"] in ("complete", "failed", "cancelled"):
                return data
            time.sleep(0.02)
        self.fail("Job did not finish within timeout")

    def test_naming_contract_internal_external_and_simplification(self):
        doc_structure = {
            "type": "document",
            "blocks": [
                {
                    "type": "table",
                    "headers": ["Item", "Price"],
                    "rows": [["Dosa", "₹80"]],
                    "columnCount": 2,
                    "hasEmptyCells": False,
                    "headerText": "item price",
                }
            ],
        }
        stub = _StubLocalProvider(
            OCRResult(
                text="Item | Price\nDosa | ₹80",
                detections=[],
                structure=doc_structure,
                provider="local",
                engine="tesseract",
            )
        )
        set_ocr_router_for_testing(_local_router(stub))

        # 1) Internal OCR dict uses 'structure'
        internal_doc = extract_document_from_bytes(_make_png_bytes(), "en")
        self.assertIn("structure", internal_doc)
        self.assertEqual(internal_doc["structure"], doc_structure)

        # 2) External /api/format-text and /api/extraction-jobs use 'structuredContent'
        fmt = self.client.post(
            "/api/format-text",
            data={"file": (io.BytesIO(_make_png_bytes()), "menu.png"), "language": "en"},
            content_type="multipart/form-data",
        )
        self.assertEqual(fmt.status_code, 200)
        fmt_json = fmt.get_json()
        self.assertEqual(fmt_json["status"], "success")
        self.assertEqual(fmt_json["sourceType"], "image")
        self.assertEqual(fmt_json["structuredContent"], doc_structure)
        self.assertNotIn("structured_content", fmt_json)

        job_create = self.client.post(
            "/api/extraction-jobs",
            data={"file": (io.BytesIO(_make_png_bytes()), "menu.png"), "language": "en"},
            content_type="multipart/form-data",
        )
        self.assertEqual(job_create.status_code, 202)
        job_done = self._poll_until_done(job_create.get_json()["jobId"])
        self.assertEqual(job_done["state"], "complete")
        self.assertEqual(job_done["stage"], "Ready to check")
        self.assertEqual(job_done["result"]["structuredContent"], doc_structure)
        self.assertEqual(job_done["result"]["ocrMetadata"]["provider"], "local")

        # 3) Simplification /api/simplify-text uses 'structured_content' and preserves tables
        with patch("modules.local_model.process_text", side_effect=lambda t, l="en": t):
            simp = self.client.post(
                "/api/simplify-text",
                json={
                    "text": "Item | Price\nDosa | ₹80",
                    "language": "en",
                    "structured_content": doc_structure,
                },
            )
        self.assertEqual(simp.status_code, 200)
        simp_json = simp.get_json()
        self.assertEqual(simp_json["status"], "success")
        self.assertEqual(simp_json["structured_content"], doc_structure)
        self.assertEqual(simp_json["simplifiedText"], "Item | Price\nDosa | ₹80")

    def test_failed_image_job_and_validation_errors(self):
        bad_lang = self.client.post(
            "/api/extraction-jobs",
            data={"file": (io.BytesIO(_make_png_bytes()), "a.png"), "language": "de"},
            content_type="multipart/form-data",
        )
        self.assertEqual(bad_lang.status_code, 400)

        stub_empty = _StubLocalProvider(
            OCRResult(text="", detections=[], structure=None, provider="local", engine="tesseract")
        )
        set_ocr_router_for_testing(_local_router(stub_empty))
        created = self.client.post(
            "/api/extraction-jobs",
            data={"file": (io.BytesIO(_make_png_bytes()), "blank.png"), "language": "en"},
            content_type="multipart/form-data",
        )
        self.assertEqual(created.status_code, 202)
        done = self._poll_until_done(created.get_json()["jobId"])
        self.assertEqual(done["state"], "failed")
        self.assertEqual(done["stage"], "Could not read this file")
        self.assertIn("No text", done["error"])

    def test_pdf_native_and_scanned_branches_baseline_contract(self):
        # Native two-page PDF uses '\n\n' page separator and does not invoke OCR.
        def fail_if_called(*args, **kwargs):
            raise AssertionError("OCR should not run for native text PDF")

        set_ocr_router_for_testing(_local_router(_StubLocalProvider(on_call=fail_if_called)))
        pdf_bytes = _make_native_pdf_bytes(["First page text.", "Second page text."])
        resp = self.client.post(
            "/api/process-input",
            data={"file": (io.BytesIO(pdf_bytes), "native.pdf"), "language": "en"},
            content_type="multipart/form-data",
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertEqual(body["status"], "success")
        self.assertEqual(body["sourceType"], "pdf")
        self.assertEqual(body["extractedText"], "First page text.\n\nSecond page text.")
        self.assertEqual(body["ocrMetadata"]["provider"], "native")
        self.assertEqual(body["ocrMetadata"]["nativePages"], 2)
        # Baseline PDF branch currently omits structuredContent (Step 08 target).
        self.assertNotIn("structuredContent", body)

        # Scanned PDF invokes local provider via extract_document_from_pil.
        stub_scan = _StubLocalProvider(
            OCRResult(
                text="Scanned page text.",
                detections=[],
                structure={"type": "document", "blocks": [{"type": "paragraph", "text": "Scanned page text."}]},
                provider="local",
                engine="tesseract",
            )
        )
        set_ocr_router_for_testing(_local_router(stub_scan))
        job = self.client.post(
            "/api/extraction-jobs",
            data={"file": (io.BytesIO(_make_scanned_pdf_bytes()), "scan.pdf"), "language": "en"},
            content_type="multipart/form-data",
        )
        self.assertEqual(job.status_code, 202)
        done = self._poll_until_done(job.get_json()["jobId"])
        self.assertEqual(done["state"], "complete")
        self.assertEqual(done["result"]["originalText"], "Scanned page text.")
        self.assertEqual(done["result"]["ocrMetadata"]["localPages"], 1)

    def test_job_cancellation_sets_cancelled_state(self):
        started = threading.Event()
        release = threading.Event()

        def slow_ocr(*args, **kwargs):
            started.set()
            release.wait(timeout=3.0)
            raise OCRCancelledError("Reading cancelled.")

        set_ocr_router_for_testing(_local_router(_StubLocalProvider(on_call=slow_ocr)))
        created = self.client.post(
            "/api/extraction-jobs",
            data={"file": (io.BytesIO(_make_png_bytes()), "slow.png"), "language": "en"},
            content_type="multipart/form-data",
        )
        self.assertEqual(created.status_code, 202)
        job_id = created.get_json()["jobId"]
        self.assertTrue(started.wait(timeout=3.0))

        del_resp = self.client.delete(f"/api/extraction-jobs/{job_id}")
        self.assertEqual(del_resp.status_code, 200)
        release.set()

        final = self._poll_until_done(job_id)
        self.assertEqual(final["state"], "cancelled")
        self.assertEqual(final["stage"], "Cancelled")


if __name__ == "__main__":
    unittest.main()
