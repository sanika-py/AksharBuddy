"""Integration checks for production wiring and independent OCR/model evidence."""

import io
import shutil
import time
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw
from app import app
from document_intelligence import pipeline
from document_intelligence.region_planner import analyze_regions_v1
from input_processing.ocr_service import set_ocr_router_for_testing
from input_processing.structure_analyzer import render_structure
from ocr_providers.config import load_ocr_config
from ocr_providers.router import HybridOCRRouter
from services.text_simplifier import SimplificationResult


class ReaderIntegration(unittest.TestCase):
    def test_narrow_gutters(self):
        words = [
            dict(
                left=10 + 250 * c,
                top=10 + 30 * r,
                width=226,
                height=19,
                text=f"C{c}R{r}",
                confidence=99,
                lineKey=(c, 1, r),
            )
            for c in range(4)
            for r in range(5)
        ]
        doc = analyze_regions_v1((600, 1000), words, None, "")
        self.assertEqual(
            doc["blocks"][0]["columns"], [[f"C{c}R{r}" for r in range(5)] for c in range(4)]
        )

    def test_columns_are_independent_and_metadata_counts_real_outcomes(self):
        columns = [["Please obtain", "prior approval."], ["Do not enter."], ["https://example.org"]]
        doc = {"type": "document", "blocks": [{"type": "columns", "columns": columns}]}
        calls = []

        def generate(text, language):
            calls.append(text)
            changed = text.startswith("Please")
            return SimplificationResult(
                text,
                "Please get approval." if changed else text,
                language,
                "accepted" if changed else "fallback",
                changed,
                0.98,
                True,
                segments_total=1,
                segments_accepted=int(changed),
                segments_fallback=int(not changed),
                fallback_reasons=[] if changed else ["unchanged"],
            )

        with patch("modules.local_model.process_text_detailed", side_effect=generate):
            resp = app.test_client().post(
                "/api/simplify-text",
                json={"text": render_structure(doc), "language": "en", "structured_content": doc},
            )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(calls, ["Please obtain prior approval.", "Do not enter."])
        self.assertEqual(resp.json["validation_status"], "partial")
        self.assertEqual(resp.json["fallback_reasons"], ["unchanged"])
        self.assertEqual(resp.json["segments_total"], 2)
        self.assertEqual(
            resp.json["structured_content"]["blocks"][0]["columns"],
            [["Please get approval."], columns[1], columns[2]],
        )

    @unittest.skipUnless(shutil.which("tesseract"), "real Tesseract required")
    def test_png_to_job_to_real_ocr(self):
        from PIL import ImageFont

        try:
            font = ImageFont.truetype("DejaVuSans.ttf", 38)
        except OSError:
            self.skipTest("DejaVu Sans required for live fixture")
        page = Image.new("RGB", (1000, 460), "white")
        draw = ImageDraw.Draw(page)
        pairs = [("Tacos", "$2.50"), ("Pizza", "$3.00"), ("Cola", "$1.50")]
        draw.text((100, 25), "SNACKS", font=font, fill="black")
        for i, (name, price) in enumerate(pairs):
            draw.text((100, 110 + i * 85), name, font=font, fill="black")
            draw.text((700, 110 + i * 85), price, font=font, fill="black")
        stream = io.BytesIO()
        page.save(stream, format="PNG")
        stream.seek(0)
        cfg = load_ocr_config(environ={"AKSHARBUDDY_OCR_PIPELINE": "layout_v1"})
        set_ocr_router_for_testing(HybridOCRRouter(cfg))
        self.addCleanup(set_ocr_router_for_testing, None)
        client = app.test_client()
        # Spies call the actual implementations. No synthetic OCR detections.
        with (
            patch.object(pipeline, "prepare_page", wraps=pipeline.prepare_page) as prep,
            patch.object(
                pipeline,
                "recognize_with_selective_retries",
                wraps=pipeline.recognize_with_selective_retries,
            ) as recognize,
            patch.object(
                pipeline, "run_selective_crop_retries", wraps=pipeline.run_selective_crop_retries
            ) as retry,
            patch("modules.ocr.extract_document", side_effect=AssertionError("legacy called")),
        ):
            response = client.post(
                "/api/extraction-jobs", data={"file": (stream, "menu.png"), "language": "en"}
            )
            self.assertEqual(response.status_code, 202)
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                data = client.get("/api/extraction-jobs/" + response.json["jobId"]).json
                if data["state"] in ("complete", "failed"):
                    break
                time.sleep(0.03)
            self.assertEqual(data["state"], "complete", data.get("error"))
            prep.assert_called_once()
            recognize.assert_called_once()
            retry.assert_called_once()
        result = data["result"]
        items = result["structuredContent"]["blocks"][0]["items"]
        self.assertEqual([(i["name"], i["price"]) for i in items], pairs)
        self.assertEqual(result["originalText"], render_structure(result["structuredContent"]))
