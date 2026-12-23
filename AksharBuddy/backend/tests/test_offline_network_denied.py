"""Step 13 network-denied offline local OCR test suite.

Denies all non-local outbound socket connections while allowing local loopback
and Flask test-client calls, verifying cold start, bounded retries, missing
optional EasyOCR weights, and conflicting cloud request options under layout_v1.
"""

from __future__ import annotations

import io
import ipaddress
import socket
import time
import unittest
from unittest.mock import MagicMock, patch

from PIL import Image

from app import app
from document_intelligence.image_quality import prepare_page
from document_intelligence.pipeline import recognize_with_selective_retries
from input_processing.ocr_service import set_ocr_router_for_testing
from modules import ocr as legacy_ocr
from ocr_providers.config import load_ocr_config
from ocr_providers.local_provider import LocalOCRProvider
from ocr_providers.router import HybridOCRRouter


def _is_local_host(host: str) -> bool:
    if host in ("localhost", "127.0.0.1", "::1"):
        return True
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_loopback or ip.is_private
    except ValueError:
        return False


def _deny_nonlocal_connect(address, *args, **kwargs):
    host = address[0] if isinstance(address, (tuple, list)) and address else str(address)
    if not _is_local_host(str(host)):
        raise AssertionError(f"Non-local outbound connection denied: {address!r}")
    raise OSError("Local loopback test stub")


def _png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (120, 60), color=(255, 255, 255)).save(buf, format="PNG")
    return buf.getvalue()


class NetworkDeniedOfflineOCRTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def tearDown(self):
        set_ocr_router_for_testing(None)

    def test_cold_start_conflicting_request_and_missing_optional_weights_with_wan_denied(self):
        cfg = load_ocr_config(
            {
                "OCR_PROVIDER": "local",
                "AKSHARBUDDY_OCR_PIPELINE": "layout_v1",
                "OCRSPACE_API_KEY": "do-not-leak-or-use",
            },
            strict_cloud_key=True,
        )
        router = HybridOCRRouter(cfg, local_provider=LocalOCRProvider(pipeline="layout_v1"))
        set_ocr_router_for_testing(router)

        sample_raw = {
            "text": "SNACKS\nDosa  ₹80\nIdli  ₹50",
            "detections": [
                {"text": "SNACKS", "left": 30, "top": 0, "width": 70, "height": 20, "confidence": 99.0, "lineKey": (1, 1, 1), "order": 0},
                {"text": "Dosa", "left": 30, "top": 50, "width": 70, "height": 20, "confidence": 99.0, "lineKey": (1, 1, 2), "order": 1},
                {"text": "₹80", "left": 800, "top": 50, "width": 70, "height": 20, "confidence": 99.0, "lineKey": (1, 1, 2), "order": 2},
                {"text": "Idli", "left": 30, "top": 100, "width": 70, "height": 20, "confidence": 99.0, "lineKey": (1, 1, 3), "order": 3},
                {"text": "₹50", "left": 800, "top": 100, "width": 70, "height": 20, "confidence": 99.0, "lineKey": (1, 1, 3), "order": 4},
            ],
            "imageShape": (300, 1000),
            "grid": None,
        }

        prev_reader, prev_avail = legacy_ocr.reader, legacy_ocr.EASYOCR_AVAILABLE
        try:
            legacy_ocr.reader = None
            legacy_ocr.EASYOCR_AVAILABLE = True
            fake_easyocr = MagicMock()
            fake_easyocr.Reader.side_effect = RuntimeError("optional weights absent")

            with patch.object(socket, "create_connection", side_effect=_deny_nonlocal_connect), \
                 patch.dict("sys.modules", {"torch": MagicMock(), "easyocr": fake_easyocr}), \
                 patch("document_intelligence.pipeline.verify_tesseract_language_pack"), \
                 patch("document_intelligence.pipeline.recognize_with_selective_retries",
                       return_value=MagicMock(detections=sample_raw["detections"])):
                # Optional weights absent -> cleanly skipped with download_enabled=False
                self.assertIsNone(legacy_ocr._get_reader())
                fake_easyocr.Reader.assert_called_once_with(
                    ["en", "hi"], gpu=False, download_enabled=False
                )

                # Conflicting request (cloudConsent=true, mode=advanced) stays 100% local
                created = self.client.post(
                    "/api/extraction-jobs",
                    data={
                        "file": (io.BytesIO(_png_bytes()), "offline_menu.png"),
                        "language": "en",
                        "cloudConsent": "true",
                        "mode": "advanced",
                    },
                    content_type="multipart/form-data",
                )
                self.assertEqual(created.status_code, 202)
                job_id = created.get_json()["jobId"]

                deadline = time.monotonic() + 5.0
                final = None
                while time.monotonic() < deadline:
                    poll = self.client.get(f"/api/extraction-jobs/{job_id}")
                    body = poll.get_json()
                    if body["state"] == "complete":
                        final = body
                        break
                    time.sleep(0.02)

            self.assertIsNotNone(final)
            assert final is not None
            res = final["result"]
            self.assertEqual(res["ocrMetadata"]["provider"], "local")
            self.assertNotIn("do-not-leak-or-use", str(res))
            blocks = res["structuredContent"]["blocks"]
            self.assertEqual(len(blocks), 1)
            self.assertEqual(blocks[0]["type"], "menu_section")
            self.assertEqual(
                [(i["name"], i["price"]) for i in blocks[0]["items"]],
                [("Dosa", "₹80"), ("Idli", "₹50")],
            )
        finally:
            legacy_ocr.reader = prev_reader
            legacy_ocr.EASYOCR_AVAILABLE = prev_avail

    def test_bounded_retry_runs_with_wan_denied(self):
        img = Image.new("RGB", (400, 160), color=(255, 255, 255))
        page = prepare_page(img)
        with patch.object(socket, "create_connection", side_effect=_deny_nonlocal_connect):
            outcome = recognize_with_selective_retries(
                page,
                "en",
                first_pass_fn=lambda *a: [],
                crop_recognize_fn=lambda *a: [],
            )
        self.assertEqual(outcome.crops_attempted, 0)
        self.assertEqual(outcome.skipped_reason, "blank_page")


if __name__ == "__main__":
    unittest.main()
