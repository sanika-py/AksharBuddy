"""Step 08 tests for PDF multi-page structure retention under layout_v1."""

from __future__ import annotations

import io
import unittest

import pymupdf as fitz
from werkzeug.datastructures import FileStorage

from input_processing.ocr_service import set_ocr_router_for_testing
from input_processing.pdf_processor import process_pdf
from input_processing.structure_analyzer import render_structure
from modules.performance import progress
from ocr_providers.base import OCRCancelledError, OCRProvider, OCRResult
from ocr_providers.config import load_ocr_config
from ocr_providers.router import HybridOCRRouter


class _StubLocalProvider(OCRProvider):
    name = "local"

    def __init__(self, result: OCRResult | None = None, on_call=None):
        self._result = result
        self._on_call = on_call
        self.calls = 0

    def extract_document(self, image_input, language: str = "en", **options) -> OCRResult:
        self.calls += 1
        if self._on_call is not None:
            return self._on_call(image_input, language, **options)
        assert self._result is not None
        return self._result


def _v1_router(provider: OCRProvider) -> HybridOCRRouter:
    cfg = load_ocr_config(
        {"OCR_PROVIDER": "local", "AKSHARBUDDY_OCR_PIPELINE": "layout_v1"},
        strict_cloud_key=False,
    )
    return HybridOCRRouter(cfg, local_provider=provider, cloud_provider=None)


def _legacy_router(provider: OCRProvider) -> HybridOCRRouter:
    cfg = load_ocr_config(
        {"OCR_PROVIDER": "local", "AKSHARBUDDY_OCR_PIPELINE": "legacy"},
        strict_cloud_key=False,
    )
    return HybridOCRRouter(cfg, local_provider=provider, cloud_provider=None)


def _make_mixed_scan_then_native_pdf() -> bytes:
    """Page 1: non-blank scanned page (no native text); Page 2: native prose."""
    doc = fitz.open()
    p1 = doc.new_page(width=400, height=300)
    p1.draw_rect(fitz.Rect(30, 30, 360, 120), color=(0, 0, 0), fill=(0, 0, 0))
    p2 = doc.new_page(width=400, height=300)
    p2.insert_text((36, 72), "All fees must be paid by Friday.", fontsize=14)
    data = doc.tobytes()
    doc.close()
    return data


def _make_native_table_and_prose_pdf() -> bytes:
    """Page 1: native aligned table; Page 2: blank; Page 3: native prose."""
    doc = fitz.open()
    p1 = doc.new_page(width=500, height=300)
    p1.insert_text((30, 40), "Item", fontsize=12)
    p1.insert_text((220, 40), "Qty", fontsize=12)
    p1.insert_text((360, 40), "Price", fontsize=12)
    p1.insert_text((30, 75), "Dosa", fontsize=12)
    p1.insert_text((220, 75), "2", fontsize=12)
    p1.insert_text((360, 75), "160", fontsize=12)
    p1.insert_text((30, 110), "Idli", fontsize=12)
    p1.insert_text((220, 110), "1", fontsize=12)
    p1.insert_text((360, 110), "50", fontsize=12)

    # Page 2: blank
    doc.new_page(width=500, height=300)

    # Page 3: native prose
    p3 = doc.new_page(width=500, height=300)
    p3.insert_text((30, 60), "Thank you for visiting our canteen.", fontsize=12)
    data = doc.tobytes()
    doc.close()
    return data


def _make_encrypted_pdf() -> bytes:
    doc = fitz.open()
    page = doc.new_page(width=300, height=200)
    page.insert_text((30, 60), "Secret", fontsize=12)
    data = doc.tobytes(
        encryption=fitz.PDF_ENCRYPT_AES_256,
        user_pw="pass123",
        owner_pw="owner123",
    )
    doc.close()
    return data


class PdfStructureRetentionV1Tests(unittest.TestCase):
    def tearDown(self):
        set_ocr_router_for_testing(None)

    def test_mixed_scan_table_then_native_prose_retains_both_once_in_order(self):
        table_block = {
            "type": "table",
            "headers": ["Item", "Price"],
            "rows": [["Dosa", "₹80"], ["Idli", "₹50"]],
            "columnCount": 2,
            "hasEmptyCells": False,
            "headerText": "item price",
        }
        stub = _StubLocalProvider(
            OCRResult(
                text="Item | Price\nDosa | ₹80\nIdli | ₹50",
                detections=[],
                structure={"type": "document", "blocks": [table_block]},
                provider="local",
                engine="tesseract",
            )
        )
        set_ocr_router_for_testing(_v1_router(stub))

        upload = FileStorage(io.BytesIO(_make_mixed_scan_then_native_pdf()), filename="mixed.pdf")
        res = process_pdf(upload, language="en")

        self.assertEqual(res["status"], "success")
        # OCR ran ONCE for page 1 only (never rerun for structure, never run for native page 2).
        self.assertEqual(stub.calls, 1)
        self.assertEqual(res["ocrMetadata"]["localPages"], 1)
        self.assertEqual(res["ocrMetadata"]["nativePages"], 1)

        sc = res["structuredContent"]
        self.assertEqual(sc["type"], "document")
        self.assertEqual([b["type"] for b in sc["blocks"]], ["table", "paragraph"])
        self.assertEqual(sc["blocks"][0], table_block)
        self.assertEqual(sc["blocks"][1]["text"], "All fees must be paid by Friday.")

        # Raw extractedText and render_structure(structuredContent) agree except '\n\n' vs '\n' page join.
        rendered = render_structure(sc)
        self.assertEqual(
            " ".join(res["extractedText"].split()),
            " ".join(rendered.split()),
        )

    def test_native_table_blank_page_and_prose_skips_ocr_completely(self):
        def fail_ocr(*args, **kwargs):
            raise AssertionError("OCR must not run on native or blank PDF pages")

        set_ocr_router_for_testing(_v1_router(_StubLocalProvider(on_call=fail_ocr)))
        upload = FileStorage(io.BytesIO(_make_native_table_and_prose_pdf()), filename="native_mixed.pdf")
        res = process_pdf(upload, language="en")

        self.assertEqual(res["status"], "success")
        self.assertEqual(res["ocrMetadata"]["nativePages"], 2)
        self.assertEqual(res["ocrMetadata"]["blankPages"], [2])
        sc = res["structuredContent"]
        self.assertEqual([b["type"] for b in sc["blocks"]], ["table", "paragraph"])
        self.assertEqual(sc["blocks"][0]["headers"], ["Item", "Qty", "Price"])
        self.assertEqual(sc["blocks"][0]["rows"], [["Dosa", "2", "160"], ["Idli", "1", "50"]])
        self.assertIn("Thank you for visiting our canteen.", sc["blocks"][1]["text"])

    def test_encrypted_and_cancelled_pdfs_handled_cleanly(self):
        set_ocr_router_for_testing(_v1_router(_StubLocalProvider()))
        enc = FileStorage(io.BytesIO(_make_encrypted_pdf()), filename="locked.pdf")
        res = process_pdf(enc, language="en")
        self.assertEqual(res["status"], "error")
        self.assertIn("Unlock", res["error"])

        def cancel_cb(stage, **details):
            raise OCRCancelledError("Reading cancelled.")

        tok = progress.set(cancel_cb)
        try:
            with self.assertRaises(OCRCancelledError):
                process_pdf(
                    FileStorage(io.BytesIO(_make_mixed_scan_then_native_pdf()), filename="cancel.pdf"),
                    language="en",
                )
        finally:
            progress.reset(tok)

    def test_legacy_pipeline_rollback_omits_pdf_structured_content(self):
        set_ocr_router_for_testing(_legacy_router(_StubLocalProvider()))
        upload = FileStorage(io.BytesIO(_make_native_table_and_prose_pdf()), filename="legacy.pdf")
        res = process_pdf(upload, language="en")
        self.assertEqual(res["status"], "success")
        self.assertNotIn("structuredContent", res)


if __name__ == "__main__":
    unittest.main()
