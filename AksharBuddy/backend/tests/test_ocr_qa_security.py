"""Phase 9 QA matrix and security/log-hygiene verification tests (Q05-Q24)."""

from __future__ import annotations

import io
import json
import logging
from pathlib import Path
import tempfile
import time
import unittest

from PIL import Image, ImageDraw

from app import app
from input_processing.ocr_service import set_ocr_router_for_testing
from ocr_providers import (
    HybridOCRRouter,
    OCRProvider,
    OCRQuotaLedger,
    OCRResult,
    OCRSpaceProvider,
    load_ocr_config,
)


class _FakeHttpResp:
    def __init__(self, status_code: int = 200, payload=None):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class _StubLocal(OCRProvider):
    name = "local"

    def __init__(self, handler):
        self.handler = handler
        self.calls = 0

    def extract_document(self, image_input, language: str = "en", **options) -> OCRResult:
        self.calls += 1
        return self.handler(image_input, language, options)


def _webp_image_bytes(width: int = 200, height: int = 120) -> bytes:
    img = Image.new("RGB", (width, height), color="white")
    draw = ImageDraw.Draw(img)
    draw.rectangle([10, 10, width - 10, height - 10], outline="black", width=3)
    buf = io.BytesIO()
    img.save(buf, format="WEBP")
    return buf.getvalue()


def _exif_rotated_jpeg_bytes() -> bytes:
    img = Image.new("RGB", (240, 120), color="white")
    exif = img.getexif()
    exif[274] = 6  # Rotate 90 degrees CW
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif.tobytes())
    return buf.getvalue()


class Phase9QASecurityTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        set_ocr_router_for_testing(None)
        self.tmp.cleanup()

    def _poll(self, job_id: str) -> dict:
        for _ in range(250):
            resp = self.client.get(f"/api/extraction-jobs/{job_id}")
            self.assertEqual(resp.status_code, 200)
            if resp.json["state"] != "working":
                return resp.json
            time.sleep(0.02)
        self.fail(f"Job {job_id} did not finish")

    def test_q05_q08_webp_and_exif_rotated_end_to_end_job(self):
        uploaded_mimes = []

        def fake_post(url, **kwargs):
            name, _bytes, mime = kwargs["files"]["file"]
            uploaded_mimes.append((name, mime))
            return _FakeHttpResp(
                200,
                {
                    "OCRExitCode": 1,
                    "IsErroredOnProcessing": False,
                    "ParsedResults": [
                        {
                            "FileParseExitCode": 1,
                            "ParsedText": "Mira read 12 pages.",
                            "TextOverlay": {"HasOverlay": False, "Lines": []},
                        }
                    ],
                },
            )

        cfg = load_ocr_config(
            environ={"OCR_PROVIDER": "ocrspace", "OCRSPACE_API_KEY": "QA-TEST-KEY"}
        )
        ledger = OCRQuotaLedger(Path(self.tmp.name) / "q.sqlite3", daily_budget=10)
        router = HybridOCRRouter(
            cfg,
            local_provider=_StubLocal(lambda *_a: OCRResult(text="unused")),
            cloud_provider=OCRSpaceProvider(cfg, http_post=fake_post),
            quota_ledger=ledger,
        )
        set_ocr_router_for_testing(router)

        # Q08: WEBP upload converted to PNG/JPEG before cloud submission
        r_webp = self.client.post(
            "/api/extraction-jobs",
            data={"file": (io.BytesIO(_webp_image_bytes()), "photo.webp"), "cloudConsent": "true"},
        )
        job_webp = self._poll(r_webp.json["jobId"])
        self.assertEqual(job_webp["state"], "complete", job_webp)
        self.assertIn(uploaded_mimes[0][1], ("image/png", "image/jpeg"))
        self.assertTrue(uploaded_mimes[0][0].endswith((".png", ".jpg")))

        # Q05: EXIF-rotated JPEG completes cleanly
        r_exif = self.client.post(
            "/api/extraction-jobs",
            data={"file": (io.BytesIO(_exif_rotated_jpeg_bytes()), "tilt.jpg"), "cloudConsent": "true"},
        )
        job_exif = self._poll(r_exif.json["jobId"])
        self.assertEqual(job_exif["state"], "complete", job_exif)

    def test_q12_corrupt_and_blank_image_handling(self):
        cfg = load_ocr_config(
            environ={"OCR_PROVIDER": "ocrspace", "OCRSPACE_API_KEY": "QA-TEST-KEY"}
        )
        ledger = OCRQuotaLedger(Path(self.tmp.name) / "q.sqlite3", daily_budget=10)
        local_blank = _StubLocal(lambda *_a: OCRResult(text="", provider="local", engine="tesseract"))
        cloud = OCRSpaceProvider(
            cfg,
            http_post=lambda *_a, **_k: _FakeHttpResp(
                200,
                {
                    "OCRExitCode": 1,
                    "IsErroredOnProcessing": False,
                    "ParsedResults": [{"FileParseExitCode": 1, "ParsedText": "   "}],
                },
            ),
        )
        set_ocr_router_for_testing(
            HybridOCRRouter(cfg, local_provider=local_blank, cloud_provider=cloud, quota_ledger=ledger)
        )

        # Corrupt bytes -> fails fast with validation error, zero local fallback
        r_corrupt = self.client.post(
            "/api/extraction-jobs",
            data={"file": (io.BytesIO(b"corrupt-not-png"), "broken.png"), "cloudConsent": "true"},
        )
        job_corrupt = self._poll(r_corrupt.json["jobId"])
        self.assertEqual(job_corrupt["state"], "failed")
        self.assertEqual(local_blank.calls, 0)

        # Valid blank image -> returns clean no-text error (never false success)
        blank_buf = io.BytesIO()
        Image.new("RGB", (120, 80), color="white").save(blank_buf, format="PNG")
        r_blank = self.client.post(
            "/api/extraction-jobs",
            data={"file": (io.BytesIO(blank_buf.getvalue()), "blank.png"), "cloudConsent": "true"},
        )
        job_blank = self._poll(r_blank.json["jobId"])
        self.assertEqual(job_blank["state"], "failed")
        self.assertIn("No text", job_blank["error"])

    def test_q13_q23_auth_failure_fallback_and_zero_secret_or_text_in_logs(self):
        sentinel_key = "SENTINEL_SECRET_API_KEY_999"
        sentinel_text = "SENTINEL_PRIVATE_STUDENT_DOCUMENT_888"

        cfg = load_ocr_config(
            environ={"OCR_PROVIDER": "ocrspace", "OCRSPACE_API_KEY": sentinel_key}
        )
        ledger = OCRQuotaLedger(Path(self.tmp.name) / "q.sqlite3", daily_budget=10)
        http_calls = 0

        def fake_403(*_a, **_k):
            nonlocal http_calls
            http_calls += 1
            return _FakeHttpResp(403)

        local = _StubLocal(
            lambda *_a: OCRResult(text=sentinel_text, provider="local", engine="tesseract")
        )
        router = HybridOCRRouter(
            cfg,
            local_provider=local,
            cloud_provider=OCRSpaceProvider(cfg, http_post=fake_403),
            quota_ledger=ledger,
        )
        set_ocr_router_for_testing(router)

        log_records: list[str] = []

        class _CaptureHandler(logging.Handler):
            def emit(self, record):
                log_records.append(self.format(record))

        handler = _CaptureHandler()
        root_logger = logging.getLogger()
        old_level = root_logger.level
        root_logger.setLevel(logging.DEBUG)
        root_logger.addHandler(handler)
        try:
            resp = self.client.post(
                "/api/extraction-jobs",
                data={"file": (io.BytesIO(_webp_image_bytes()), "note.webp"), "cloudConsent": "true"},
            )
            job = self._poll(resp.json["jobId"])
        finally:
            root_logger.removeHandler(handler)
            root_logger.setLevel(old_level)

        self.assertEqual(job["state"], "complete", job)
        self.assertEqual(http_calls, 1)  # No retry on 403
        self.assertTrue(job["result"]["ocrMetadata"]["fallbackUsed"])
        self.assertNotIn(sentinel_key, json.dumps(job))

        joined_logs = "\n".join(log_records)
        self.assertNotIn(sentinel_key, joined_logs)
        self.assertNotIn(sentinel_text, joined_logs)

    def test_q24_e2_and_e3_quota_exhaustion_falls_back_locally_with_zero_http_calls(self):
        cfg = load_ocr_config(
            environ={
                "OCR_PROVIDER": "ocrspace",
                "OCRSPACE_API_KEY": "QA-TEST-KEY",
                "OCRSPACE_ENABLE_ENGINE3": "true",
                "OCRSPACE_DAILY_REQUEST_BUDGET": "10",
                "OCRSPACE_ENGINE2_MONTHLY_BUDGET": "0",
                "OCRSPACE_ENGINE3_MONTHLY_BUDGET": "0",
            }
        )
        ledger = OCRQuotaLedger(
            Path(self.tmp.name) / "empty_budget.sqlite3",
            daily_budget=10,
            engine2_monthly_budget=0,
            engine3_monthly_budget=0,
        )
        cloud = OCRSpaceProvider(
            cfg,
            http_post=lambda *_a, **_k: (_ for _ in ()).throw(
                AssertionError("Must not call remote API when E2/E3 budgets are exhausted")
            ),
        )
        local = _StubLocal(
            lambda *_a: OCRResult(text="Offline local fallback", provider="local", engine="tesseract")
        )
        set_ocr_router_for_testing(
            HybridOCRRouter(cfg, local_provider=local, cloud_provider=cloud, quota_ledger=ledger)
        )

        for mode in ("standard", "advanced"):
            with self.subTest(mode=mode):
                r = self.client.post(
                    "/api/extraction-jobs",
                    data={
                        "file": (io.BytesIO(_webp_image_bytes()), "page.webp"),
                        "cloudConsent": "true",
                        "mode": mode,
                    },
                )
                job = self._poll(r.json["jobId"])
                self.assertEqual(job["state"], "complete", job)
                self.assertEqual(job["result"]["ocrMetadata"]["provider"], "local")
                self.assertTrue(job["result"]["ocrMetadata"]["fallbackUsed"])
                self.assertEqual(job["result"]["ocrMetadata"]["cloudPages"], 0)

    def test_q23_repo_hygiene_env_example_and_flutter_have_no_secrets(self):
        backend_dir = Path(__file__).resolve().parents[1]
        env_example = (backend_dir / ".env.example").read_text(encoding="utf-8")
        self.assertIn("OCRSPACE_API_KEY=\n", env_example.replace("\r\n", "\n"))

        flutter_lib = backend_dir.parent / "aksharally_ui" / "lib"
        for dart_file in flutter_lib.rglob("*.dart"):
            text = dart_file.read_text(encoding="utf-8", errors="ignore")
            self.assertNotIn("OCRSPACE_API_KEY", text, f"Secret env name in {dart_file.name}")
            self.assertNotIn("api.ocr.space", text, f"Provider URL in {dart_file.name}")


if __name__ == "__main__":
    unittest.main()
