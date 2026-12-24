"""Step 03 tests for the reversible AKSHARBUDDY_OCR_PIPELINE=legacy|layout_v1 switch."""

from __future__ import annotations

import io
import socket
import unittest
from unittest.mock import MagicMock, patch

from PIL import Image

from document_intelligence.word_record import from_detections
from modules import ocr as legacy_ocr
from ocr_providers.base import OCRConfigError, OCRProvider, OCRResult
from ocr_providers.config import load_ocr_config
from ocr_providers.local_provider import LocalOCRProvider
from ocr_providers.router import HybridOCRRouter, OCRRequestPolicy


def _make_png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (120, 60), color=(255, 255, 255)).save(buf, format="PNG")
    return buf.getvalue()


class _FailCloudProvider(OCRProvider):
    name = "ocrspace"

    def extract_document(self, image_input, language: str = "en", **options) -> OCRResult:
        raise AssertionError("Cloud provider must never be called under layout_v1")


class PipelineSwitchConfigTests(unittest.TestCase):
    def test_default_pipeline_is_layout_and_local(self):
        cfg = load_ocr_config({}, strict_cloud_key=True)
        self.assertEqual(cfg.provider, "local")
        self.assertEqual(cfg.ocr_pipeline, "layout_v1")
        self.assertEqual(cfg.to_public_dict()["pipeline"], "layout_v1")

    def test_invalid_pipeline_flag_rejected(self):
        for bad in ("v2", "hybrid", "cloud", "layout_v2"):
            with self.subTest(bad=bad), self.assertRaises(OCRConfigError):
                load_ocr_config(
                    {"OCR_PROVIDER": "local", "AKSHARBUDDY_OCR_PIPELINE": bad},
                    strict_cloud_key=False,
                )
        with self.assertRaises(OCRConfigError):
            LocalOCRProvider(pipeline="invalid")

    def test_layout_v1_rejects_conflicting_cloud_provider_at_startup(self):
        for strict in (True, False):
            with self.subTest(strict=strict), self.assertRaises(OCRConfigError):
                load_ocr_config(
                    {
                        "OCR_PROVIDER": "ocrspace",
                        "OCRSPACE_API_KEY": "fake-key",
                        "AKSHARBUDDY_OCR_PIPELINE": "layout_v1",
                    },
                    strict_cloud_key=strict,
                )

    def test_layout_v1_ignores_request_cloud_consent_and_never_uses_cloud(self):
        cfg = load_ocr_config(
            {
                "OCR_PROVIDER": "local",
                "OCRSPACE_API_KEY": "unused-key",
                "AKSHARBUDDY_OCR_PIPELINE": "layout_v1",
            },
            strict_cloud_key=True,
        )
        self.assertFalse(cfg.is_cloud_enabled)

        sample = {
            "text": "Hello world",
            "detections": [
                {
                    "text": "Hello world",
                    "left": 10,
                    "top": 20,
                    "width": 50,
                    "height": 18,
                    "confidence": 98.0,
                    "lineKey": (1, 1, 1),
                    "order": 0,
                }
            ],
            "structure": {"type": "document", "blocks": [{"type": "paragraph", "text": "Hello world"}]},
        }
        router = HybridOCRRouter(cfg, cloud_provider=_FailCloudProvider())
        self.assertIsNone(router.cloud_provider)

        with patch("modules.ocr.extract_document", return_value=sample), patch(
            "document_intelligence.pipeline.verify_tesseract_language_pack"
        ), patch("document_intelligence.pipeline.recognize_with_selective_retries",
                 return_value=MagicMock(detections=sample["detections"])), patch.object(
            socket, "create_connection", side_effect=AssertionError("Network denied")
        ):
            result = router.extract_document(
                io.BytesIO(_make_png_bytes()),
                language="en",
                policy=OCRRequestPolicy(cloud_consent=True, mode="advanced"),
            )

        self.assertEqual(result.provider, "local")
        self.assertEqual(result.text, "Hello world")
        self.assertFalse(result.fallback_used)


class WordRecordAndParityTests(unittest.TestCase):
    def test_word_record_round_trip_preserves_coordinates_and_stable_ids(self):
        raw = [
            {
                "text": "Dosa",
                "left": 30,
                "top": 50,
                "width": 70,
                "height": 20,
                "confidence": 99.0,
                "lineKey": (1, 1, 2),
                "order": 1,
            },
            {
                "text": "   ",
                "left": 0,
                "top": 0,
                "width": 10,
                "height": 10,
                "confidence": 0.0,
            },
            {
                "text": "₹80",
                "left": 800,
                "top": 50,
                "width": 70,
                "height": 20,
                "confidence": 99.0,
                "lineKey": (1, 1, 2),
                "order": 2,
            },
        ]
        records = from_detections(raw)
        self.assertEqual([r.word_id for r in records], ["w0", "w1"])
        self.assertEqual(records[0].right, 100)
        self.assertEqual(records[0].bottom, 70)
        self.assertEqual(records[0].to_detection_dict(), raw[0])
        self.assertEqual(records[1].to_detection_dict(), raw[2])

    def test_legacy_and_layout_v1_baseline_parity_with_network_denied(self):
        sample = {
            "text": "Sample paragraph.",
            "detections": [
                {
                    "text": "Sample",
                    "left": 10,
                    "top": 10,
                    "width": 60,
                    "height": 18,
                    "confidence": 97.5,
                    "lineKey": (1, 1, 1),
                    "order": 0,
                },
                {
                    "text": "paragraph.",
                    "left": 80,
                    "top": 10,
                    "width": 90,
                    "height": 18,
                    "confidence": 96.0,
                    "lineKey": (1, 1, 1),
                    "order": 1,
                },
            ],
            "structure": {
                "type": "document",
                "blocks": [{"type": "paragraph", "text": "Sample paragraph."}],
            },
        }
        legacy_provider = LocalOCRProvider(pipeline="legacy")
        v1_provider = LocalOCRProvider(pipeline="layout_v1")

        with patch("modules.ocr.extract_document", return_value=sample), patch(
            "document_intelligence.pipeline.verify_tesseract_language_pack"
        ), patch("document_intelligence.pipeline.recognize_with_selective_retries",
                 return_value=MagicMock(detections=sample["detections"])), patch.object(
            socket, "create_connection", side_effect=AssertionError("Network denied")
        ):
            r_legacy = legacy_provider.extract_document(io.BytesIO(_make_png_bytes()), "en")
            r_v1 = v1_provider.extract_document(io.BytesIO(_make_png_bytes()), "en")

        self.assertEqual(r_v1.text, r_legacy.text)
        self.assertEqual(r_v1.detections, r_legacy.detections)
        self.assertEqual(r_v1.structure, r_legacy.structure)
        self.assertEqual(r_v1.provider, "local")

    def test_unavailable_optional_easyocr_weights_skipped_without_download(self):
        prev_reader = legacy_ocr.reader
        prev_avail = legacy_ocr.EASYOCR_AVAILABLE
        try:
            legacy_ocr.reader = None
            legacy_ocr.EASYOCR_AVAILABLE = True
            fake_easyocr = MagicMock()
            fake_easyocr.Reader.side_effect = RuntimeError("weights missing locally")
            with patch.dict("sys.modules", {"torch": MagicMock(), "easyocr": fake_easyocr}):
                engine = legacy_ocr._get_reader()
            self.assertIsNone(engine)
            self.assertFalse(legacy_ocr.EASYOCR_AVAILABLE)
            fake_easyocr.Reader.assert_called_once_with(
                ["en", "hi"], gpu=False, download_enabled=False
            )
        finally:
            legacy_ocr.reader = prev_reader
            legacy_ocr.EASYOCR_AVAILABLE = prev_avail


if __name__ == "__main__":
    unittest.main()
