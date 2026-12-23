"""Step 09 end-to-end reader & simplification compatibility tests (no ML weights needed).

Traces synthetic OCR results through job polling, unedited Keep My Words,
edited plain-text review, and structured simplification with a stub model,
verifying protected table/menu price/name/date/unit fields survive untouched
and comparing legacy vs layout_v1 response schemas on identical fixtures.
"""

from __future__ import annotations

import io
import time
import unittest
from unittest.mock import patch

from PIL import Image

from app import app
from input_processing.ocr_service import set_ocr_router_for_testing
from input_processing.structure_analyzer import analyze_structure, render_structure
from ocr_providers.base import OCRProvider, OCRResult
from ocr_providers.config import load_ocr_config
from ocr_providers.router import HybridOCRRouter


def _png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (100, 50), color=(255, 255, 255)).save(buf, format="PNG")
    return buf.getvalue()


def _w(text: str, left: int, top: int, row: int, *, width: int = 70, height: int = 20):
    return {
        "text": text,
        "left": left,
        "top": top,
        "width": width,
        "height": height,
        "confidence": 99.0,
        "lineKey": (1, 1, row),
    }


class _FixedLocalProvider(OCRProvider):
    name = "local"

    def __init__(self, pipeline: str, detections: list[dict], rendered: str):
        self._pipeline = pipeline
        self._detections = detections
        self._rendered = rendered

    def extract_document(self, image_input, language: str = "en", **options) -> OCRResult:
        structure = analyze_structure(
            (500, 1000),
            self._detections,
            None,
            self._rendered,
            pipeline=self._pipeline,
        )
        canonical = render_structure(structure) or self._rendered
        return OCRResult(
            text=canonical,
            detections=self._detections,
            structure=structure,
            provider="local",
            engine="tesseract",
        )


def _router_for(pipeline: str, provider: OCRProvider) -> HybridOCRRouter:
    cfg = load_ocr_config(
        {"OCR_PROVIDER": "local", "AKSHARBUDDY_OCR_PIPELINE": pipeline},
        strict_cloud_key=False,
    )
    return HybridOCRRouter(cfg, local_provider=provider, cloud_provider=None)


class ReaderAndSimplificationCompatTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def tearDown(self):
        set_ocr_router_for_testing(None)

    def _poll_complete(self, job_id: str) -> dict:
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            r = self.client.get(f"/api/extraction-jobs/{job_id}")
            self.assertEqual(r.status_code, 200)
            body = r.get_json()
            if body["state"] == "complete":
                return body["result"]
            if body["state"] in ("failed", "cancelled"):
                self.fail(f"Unexpected job state: {body}")
            time.sleep(0.02)
        self.fail("Job did not finish within timeout")

    def test_job_polling_schema_parity_between_legacy_and_layout_v1(self):
        detections = [
            _w("SNACKS", 30, 0, 1),
            _w("Dosa", 30, 50, 2),
            _w("₹80", 800, 50, 2),
            _w("Idli", 30, 100, 3),
            _w("₹50", 800, 100, 3),
            _w("Poha", 30, 150, 4),
            _w("₹40", 800, 150, 4),
        ]
        rendered = "SNACKS\nDosa  ₹80\nIdli  ₹50\nPoha  ₹40"

        results = {}
        for mode in ("legacy", "layout_v1"):
            set_ocr_router_for_testing(
                _router_for(mode, _FixedLocalProvider(mode, detections, rendered))
            )
            created = self.client.post(
                "/api/extraction-jobs",
                data={"file": (io.BytesIO(_png_bytes()), "menu.png"), "language": "en"},
                content_type="multipart/form-data",
            )
            self.assertEqual(created.status_code, 202)
            results[mode] = self._poll_complete(created.get_json()["jobId"])

        # Exact top-level response keys match (zero schema drift for Flutter FormatResult).
        self.assertEqual(set(results["legacy"].keys()), set(results["layout_v1"].keys()))
        # layout_v1 improves the menu structure to 1 clean section with exact 3 pairs.
        v1_blocks = results["layout_v1"]["structuredContent"]["blocks"]
        self.assertEqual(len(v1_blocks), 1)
        self.assertEqual(v1_blocks[0]["type"], "menu_section")
        self.assertEqual(
            [(i["name"], i["price"]) for i in v1_blocks[0]["items"]],
            [("Dosa", "₹80"), ("Idli", "₹50"), ("Poha", "₹40")],
        )

    def test_structured_simplification_preserves_tables_prices_names_dates_and_units(self):
        mixed_structure = {
            "type": "document",
            "blocks": [
                {
                    "type": "table",
                    "headers": ["Item", "Due Date", "Amount"],
                    "rows": [["Dr. Rao Fee", "15/08/2026", "₹1,250.50"], ["Milk 250 ml", "16/08/2026", "₹40"]],
                    "columnCount": 3,
                    "hasEmptyCells": False,
                    "headerText": "item due date amount",
                },
                {
                    "type": "menu_section",
                    "title": "SNACKS",
                    "items": [
                        {
                            "name": "Masala Dosa",
                            "description": "Prepared with traditional spices and served warm.",
                            "price": "₹90",
                        }
                    ],
                },
                {
                    "type": "paragraph",
                    "text": "The experiment yielded different results.",
                },
            ],
        }

        def stub_simplify(text: str, language: str = "en") -> str:
            if "traditional spices" in text:
                return "Made with spices and served warm."
            if "yielded" in text:
                return "The experiment gave different results."
            return text

        from services.text_simplifier import SimplificationResult

        def detailed(text, language):
            output = stub_simplify(text, language)
            return SimplificationResult(text, output, language, "accepted", True, .96, True,
                                        segments_total=1, segments_accepted=1)

        with patch("modules.local_model.process_text_detailed", side_effect=detailed):
            resp = self.client.post(
                "/api/simplify-text",
                json={
                    "text": render_structure(mixed_structure),
                    "language": "en",
                    "structured_content": mixed_structure,
                },
            )
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertEqual(body["status"], "success")
        out_blocks = body["structured_content"]["blocks"]

        # Table is 100% untouched (names, dates, currency, units preserved).
        self.assertEqual(out_blocks[0], mixed_structure["blocks"][0])
        # Menu title, item name, and price are untouched; only description simplified.
        self.assertEqual(out_blocks[1]["title"], "SNACKS")
        self.assertEqual(out_blocks[1]["items"][0]["name"], "Masala Dosa")
        self.assertEqual(out_blocks[1]["items"][0]["price"], "₹90")
        self.assertEqual(out_blocks[1]["items"][0]["description"], "Made with spices and served warm.")
        # Paragraph simplified.
        self.assertEqual(out_blocks[2]["text"], "The experiment gave different results.")

    def test_edited_plain_text_after_review_never_reuses_stale_structure(self):
        edited_text = "User corrected Dosa price to ₹85."
        with patch("routes.simplify_text_routes.local_simplify", return_value=edited_text):
            resp = self.client.post(
                "/api/simplify-text",
                json={"text": edited_text, "language": "en"},
            )
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertEqual(body["simplifiedText"], edited_text)
        self.assertNotIn("structured_content", body)


if __name__ == "__main__":
    unittest.main()
