"""End-to-end Flask integration tests for Phase 7 hybrid OCR jobs and PDFs."""

from __future__ import annotations

import io
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from docx import Document
from PIL import Image, ImageDraw
import pymupdf

from app import app
from input_processing.ocr_service import set_ocr_router_for_testing
from ocr_providers import (
    HybridOCRRouter,
    OCRProvider,
    OCRProviderUnavailableError,
    OCRQuotaLedger,
    OCRResult,
    load_ocr_config,
)


class _StubProvider(OCRProvider):
    def __init__(self, name: str, handler):
        self.name = name
        self.handler = handler
        self.calls = []

    def extract_document(self, image_input, language: str = "en", **options) -> OCRResult:
        self.calls.append((language, options))
        return self.handler(image_input, language, options)


def _make_nonblank_png(width: int = 240, height: int = 120) -> bytes:
    img = Image.new("RGB", (width, height), color="white")
    draw = ImageDraw.Draw(img)
    draw.rectangle([20, 20, width - 20, height - 20], outline="black", width=4)
    draw.line([30, 60, width - 30, 60], fill="black", width=4)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_scanned_pdf(num_pages: int, *, include_native_first: bool = False, include_blank_last: bool = False) -> bytes:
    doc = pymupdf.open()
    png_bytes = _make_nonblank_png(300, 150)
    for i in range(num_pages):
        page = doc.new_page(width=400, height=300)
        if include_native_first and i == 0:
            page.insert_text((40, 60), "Native page one text")
        elif include_blank_last and i == num_pages - 1:
            # Leave completely blank white page
            pass
        else:
            page.insert_image(fitz_rect(30, 30, 330, 180), stream=png_bytes)
    data = doc.tobytes()
    doc.close()
    return data


def fitz_rect(x0, y0, x1, y1):
    return pymupdf.Rect(x0, y0, x1, y1)


def _make_docx(text: str) -> bytes:
    doc = Document()
    doc.add_paragraph(text)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


class OCRJobIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()
        self.tmp = tempfile.TemporaryDirectory()
        self.ledger = OCRQuotaLedger(
            Path(self.tmp.name) / "quota.sqlite3",
            daily_budget=50,
            engine2_monthly_budget=50,
            engine3_monthly_budget=10,
        )

    def tearDown(self):
        set_ocr_router_for_testing(None)
        self.tmp.cleanup()

    def _install_router(
        self,
        *,
        local_handler,
        cloud_handler,
        max_cloud_pages: int = 20,
        enable_engine3: bool = False,
        provider: str = "ocrspace",
    ):
        cfg = load_ocr_config(
            environ={
                "OCR_PROVIDER": provider,
                "OCRSPACE_API_KEY": "INTEGRATION-SECRET-KEY",
                "OCRSPACE_ENABLE_ENGINE3": "true" if enable_engine3 else "false",
                "OCRSPACE_MAX_CLOUD_PAGES_PER_JOB": str(max_cloud_pages),
            },
            strict_cloud_key=False,
        )
        local = _StubProvider("local", local_handler)
        cloud = _StubProvider("ocrspace", cloud_handler)
        router = HybridOCRRouter(
            cfg, local_provider=local, cloud_provider=cloud, quota_ledger=self.ledger
        )
        set_ocr_router_for_testing(router)
        return local, cloud

    def _poll_until_done(self, job_id: str, timeout_s: float = 5.0) -> dict:
        deadline = time.monotonic() + timeout_s
        last = None
        while time.monotonic() < deadline:
            resp = self.client.get(f"/api/extraction-jobs/{job_id}")
            self.assertEqual(resp.status_code, 200)
            last = resp.json
            if last["state"] != "working":
                return last
            time.sleep(0.02)
        self.fail(f"Job {job_id} did not finish within {timeout_s}s: {last}")

    def test_health_preserves_handshake_and_adds_safe_ocr_capabilities(self):
        with patch.dict(
            "os.environ",
            {"OCR_PROVIDER": "ocrspace", "OCRSPACE_API_KEY": "TOP-SECRET-KEY"},
            clear=False,
        ):
            resp = self.client.get("/health")
        self.assertEqual(resp.status_code, 200)
        body = resp.json
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["service"], "aksharbuddy")
        self.assertEqual(body["version"], "lan-repair-1")
        self.assertTrue(body["offline"])
        self.assertTrue(body["ocr"]["localAvailable"])
        self.assertTrue(body["ocr"]["cloudConfigured"])
        self.assertNotIn("TOP-SECRET-KEY", json.dumps(body))

    def test_image_job_no_consent_and_strict_boolean_validation(self):
        local, cloud = self._install_router(
            local_handler=lambda *_a: OCRResult(
                text="Local Nina 12 books.",
                structure={"type": "document", "blocks": [{"type": "paragraph", "text": "Local Nina 12 books."}]},
                provider="local",
                engine="tesseract",
            ),
            cloud_handler=lambda *_a: (_ for _ in ()).throw(AssertionError("Cloud must not run without consent")),
        )

        # Invalid cloudConsent / mode rejected with 400
        bad = self.client.post(
            "/api/extraction-jobs",
            data={"file": (io.BytesIO(_make_nonblank_png()), "p.png"), "cloudConsent": "maybe"},
        )
        self.assertEqual(bad.status_code, 400)

        bad_mode = self.client.post(
            "/api/extraction-jobs",
            data={"file": (io.BytesIO(_make_nonblank_png()), "p.png"), "mode": "turbo"},
        )
        self.assertEqual(bad_mode.status_code, 400)

        # Explicit string "false" must NOT be truthy
        with patch("modules.local_model._load", side_effect=AssertionError("AI must not load")):
            resp = self.client.post(
                "/api/extraction-jobs",
                data={
                    "file": (io.BytesIO(_make_nonblank_png()), "p.png"),
                    "language": "en",
                    "cloudConsent": "false",
                },
            )
            self.assertEqual(resp.status_code, 202)
            job_id = resp.json["jobId"]
            job = self._poll_until_done(job_id)

        self.assertEqual(job["state"], "complete", job)
        self.assertEqual(len(cloud.calls), 0)
        self.assertEqual(len(local.calls), 1)
        self.assertEqual(job["result"]["originalText"], "Local Nina 12 books.")
        self.assertEqual(job["result"]["ocrMetadata"]["provider"], "local")
        self.assertEqual(job["result"]["ocrMetadata"]["cloudPages"], 0)
        self.assertEqual(job["result"]["ocrMetadata"]["localPages"], 1)

        # DELETE after completion evicts job cleanly
        del_resp = self.client.delete(f"/api/extraction-jobs/{job_id}")
        self.assertEqual(del_resp.status_code, 200)
        self.assertEqual(self.client.get(f"/api/extraction-jobs/{job_id}").status_code, 404)

    def test_image_job_with_consent_uses_cloud_and_never_leaks_raw_cloud_objects(self):
        _local, cloud = self._install_router(
            local_handler=lambda *_a: (_ for _ in ()).throw(AssertionError("Local not needed")),
            cloud_handler=lambda *_a: OCRResult(
                text="सूर्य पूर्वेला उगवतो.",
                structure={"type": "document", "blocks": [{"type": "paragraph", "text": "सूर्य पूर्वेला उगवतो."}]},
                provider="ocrspace",
                engine="engine2",
                warnings=[],
                raw_text="RAW PROVIDER EVIDENCE",
            ),
        )
        resp = self.client.post(
            "/api/extraction-jobs",
            data={
                "file": (io.BytesIO(_make_nonblank_png()), "marathi.png"),
                "language": "mr",
                "cloudConsent": "true",
            },
        )
        self.assertEqual(resp.status_code, 202)
        job = self._poll_until_done(resp.json["jobId"])

        self.assertEqual(job["state"], "complete", job)
        self.assertEqual(len(cloud.calls), 1)
        result = job["result"]
        self.assertEqual(result["originalText"], "सूर्य पूर्वेला उगवतो.")
        self.assertEqual(result["ocrMetadata"]["provider"], "ocrspace")
        self.assertEqual(result["ocrMetadata"]["engine"], "engine2")
        self.assertEqual(result["ocrMetadata"]["cloudPages"], 1)
        self.assertFalse(result["ocrMetadata"]["fallbackUsed"])
        serialized = json.dumps(job, ensure_ascii=False)
        self.assertNotIn("INTEGRATION-SECRET-KEY", serialized)
        self.assertNotIn("ParsedResults", serialized)

    def test_mixed_native_scanned_blank_pdf_and_cloud_page_cap(self):
        # 1) Mixed PDF: page 1 native, page 2 scanned (cloud), page 3 blank (0 OCR calls)
        local, cloud = self._install_router(
            local_handler=lambda *_a: OCRResult(text="Local page text", provider="local", engine="tesseract"),
            cloud_handler=lambda *_a: OCRResult(text="Cloud page two text", provider="ocrspace", engine="engine2"),
            max_cloud_pages=1,
        )
        mixed_pdf = _make_scanned_pdf(3, include_native_first=True, include_blank_last=True)
        resp = self.client.post(
            "/api/extraction-jobs",
            data={"file": (io.BytesIO(mixed_pdf), "mixed.pdf"), "cloudConsent": "true"},
        )
        self.assertEqual(resp.status_code, 202)
        job = self._poll_until_done(resp.json["jobId"])
        self.assertEqual(job["state"], "complete", job)
        text = job["result"]["originalText"]
        self.assertLess(text.index("Native page one text"), text.index("Cloud page two text"))
        meta = job["result"]["ocrMetadata"]
        self.assertEqual(meta["nativePages"], 1)
        self.assertEqual(meta["cloudPages"], 1)
        self.assertEqual(meta["localPages"], 0)
        self.assertEqual(meta["blankPages"], [3])
        self.assertEqual(len(cloud.calls), 1)
        self.assertEqual(len(local.calls), 0)

        # 2) 2-page scanned PDF with max_cloud_pages=1 -> page 1 cloud, page 2 local (hybrid)
        scanned_2p = _make_scanned_pdf(2)
        resp2 = self.client.post(
            "/api/extraction-jobs",
            data={"file": (io.BytesIO(scanned_2p), "two_scanned.pdf"), "cloudConsent": "true"},
        )
        job2 = self._poll_until_done(resp2.json["jobId"])
        self.assertEqual(job2["state"], "complete", job2)
        meta2 = job2["result"]["ocrMetadata"]
        self.assertEqual(meta2["provider"], "hybrid")
        self.assertEqual(meta2["cloudPages"], 1)
        self.assertEqual(meta2["localPages"], 1)
        self.assertTrue(meta2["fallbackUsed"])
        self.assertIn("Cloud page two text", job2["result"]["originalText"])
        self.assertIn("Local page text", job2["result"]["originalText"])

    def test_native_pdf_docx_typed_text_make_zero_cloud_calls(self):
        _local, cloud = self._install_router(
            local_handler=lambda *_a: (_ for _ in ()).throw(AssertionError("No OCR expected")),
            cloud_handler=lambda *_a: (_ for _ in ()).throw(AssertionError("Zero cloud calls expected")),
        )

        # Digital PDF
        doc = pymupdf.open()
        for i in range(2):
            p = doc.new_page()
            p.insert_text((40, 50), f"Digital page {i + 1}")
        pdf_bytes = doc.tobytes()
        doc.close()

        r_pdf = self.client.post(
            "/api/extraction-jobs",
            data={"file": (io.BytesIO(pdf_bytes), "digital.pdf"), "cloudConsent": "true"},
        )
        job_pdf = self._poll_until_done(r_pdf.json["jobId"])
        self.assertEqual(job_pdf["state"], "complete", job_pdf)
        self.assertEqual(job_pdf["result"]["ocrMetadata"]["cloudPages"], 0)
        self.assertEqual(job_pdf["result"]["ocrMetadata"]["nativePages"], 2)

        # DOCX
        r_docx = self.client.post(
            "/api/extraction-jobs",
            data={"file": (io.BytesIO(_make_docx("Hello Word document")), "notes.docx"), "cloudConsent": "true"},
        )
        job_docx = self._poll_until_done(r_docx.json["jobId"])
        self.assertEqual(job_docx["state"], "complete", job_docx)
        self.assertEqual(job_docx["result"]["originalText"], "Hello Word document")

        # Typed text via /api/format-text
        r_text = self.client.post("/api/format-text", json={"text": "Typed sentence here."})
        self.assertEqual(r_text.status_code, 200)
        self.assertEqual(len(cloud.calls), 0)

    def test_pdf_100_page_cap_failed_page_and_oversize_image_rejected(self):
        self._install_router(
            local_handler=lambda *_a: (_ for _ in ()).throw(OCRProviderUnavailableError("local failed")),
            cloud_handler=lambda *_a: (_ for _ in ()).throw(OCRProviderUnavailableError("cloud failed")),
        )

        # 1) 101-page PDF rejected
        doc = pymupdf.open()
        for _ in range(101):
            doc.new_page().insert_text((20, 20), "x")
        big_pdf = doc.tobytes()
        doc.close()

        r_101 = self.client.post(
            "/api/extraction-jobs",
            data={"file": (io.BytesIO(big_pdf), "too_many.pdf")},
        )
        job_101 = self._poll_until_done(r_101.json["jobId"])
        self.assertEqual(job_101["state"], "failed")
        self.assertIn("1 to 100 pages", job_101["error"])

        # 2) Failed page on 2-page PDF never saves partial document
        two_page = _make_scanned_pdf(2, include_native_first=True)
        r_fail = self.client.post(
            "/api/extraction-jobs",
            data={"file": (io.BytesIO(two_page), "partial_fail.pdf"), "cloudConsent": "true"},
        )
        job_fail = self._poll_until_done(r_fail.json["jobId"])
        self.assertEqual(job_fail["state"], "failed")
        self.assertIn("Page 2 could not be read", job_fail["error"])

        # 3) Oversize image (> 10 MB) rejected without calling cloud
        oversize = b"\x89PNG" + (b"\x00" * (10 * 1024 * 1024 + 100))
        r_big = self.client.post(
            "/api/extraction-jobs",
            data={"file": (io.BytesIO(oversize), "huge.png"), "cloudConsent": "true"},
        )
        job_big = self._poll_until_done(r_big.json["jobId"])
        self.assertEqual(job_big["state"], "failed")
        self.assertIn("Max is 10 MB", job_big["error"])

    def test_cancelled_job_stops_cleanly_and_legacy_route_stays_local_only(self):
        entered = threading.Event()
        release = threading.Event()

        def slow_cloud(*_a):
            entered.set()
            release.wait(timeout=3.0)
            return OCRResult(text="Should be discarded", provider="ocrspace", engine="engine2")

        self._install_router(
            local_handler=lambda *_a: (_ for _ in ()).throw(AssertionError("must not fallback on cancel")),
            cloud_handler=slow_cloud,
        )

        resp = self.client.post(
            "/api/extraction-jobs",
            data={"file": (io.BytesIO(_make_nonblank_png()), "cancel.png"), "cloudConsent": "true"},
        )
        job_id = resp.json["jobId"]
        self.assertTrue(entered.wait(timeout=2.0))
        self.assertEqual(self.client.delete(f"/api/extraction-jobs/{job_id}").status_code, 200)
        release.set()

        job = self._poll_until_done(job_id)
        self.assertEqual(job["state"], "cancelled")
        self.assertNotIn("result", job)

        # Legacy /process/ocr calls modules.ocr.extract_text directly, never cloud
        with patch("routes.ocr_routes.extract_text", return_value="Legacy local text") as legacy_fn:
            r_legacy = self.client.post(
                "/process/ocr",
                data={"image": (io.BytesIO(_make_nonblank_png()), "old.png"), "language": "en"},
            )
        self.assertEqual(r_legacy.status_code, 200)
        self.assertEqual(r_legacy.json["extracted_text"], "Legacy local text")
        legacy_fn.assert_called_once()


if __name__ == "__main__":
    unittest.main()
