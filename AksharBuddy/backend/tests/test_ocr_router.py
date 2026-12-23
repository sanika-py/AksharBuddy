"""Unit tests for Phase 6 HybridOCRRouter consent, quota, failover, and cancellation."""

from __future__ import annotations

import io
from pathlib import Path
import tempfile
import time
import unittest

from modules.performance import progress
from ocr_providers import (
    HybridOCRRouter,
    OCRAuthError,
    OCRCancelledError,
    OCRInvalidInputError,
    OCRNoTextError,
    OCRProvider,
    OCRProviderUnavailableError,
    OCRQuotaExceededError,
    OCRQuotaLedger,
    OCRRequestPolicy,
    OCRResult,
    OCRTimeoutError,
    load_ocr_config,
)


class _StubProvider(OCRProvider):
    def __init__(self, name: str, handler):
        self.name = name
        self.handler = handler
        self.calls = []

    def extract_document(self, image_input, language: str = "en", **options) -> OCRResult:
        self.calls.append((image_input, language, options))
        return self.handler(image_input, language, options)


class HybridOCRRouterTests(unittest.TestCase):
    def _cloud_cfg(self, *, enable_engine3: bool = False, api_key: str = "TEST-KEY", max_pages: int = 20):
        return load_ocr_config(
            environ={
                "OCR_PROVIDER": "ocrspace",
                "OCRSPACE_API_KEY": api_key,
                "OCRSPACE_ENABLE_ENGINE3": "true" if enable_engine3 else "false",
                "OCRSPACE_MAX_CLOUD_PAGES_PER_JOB": str(max_pages),
            },
            strict_cloud_key=False,
        )

    def test_no_consent_and_local_mode_never_call_cloud_or_consume_quota(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = OCRQuotaLedger(Path(tmp) / "q.sqlite3", daily_budget=5)
            local = _StubProvider(
                "local",
                lambda *_a: OCRResult(text="Local text", provider="local", engine="tesseract"),
            )
            cloud = _StubProvider(
                "ocrspace",
                lambda *_a: (_ for _ in ()).throw(AssertionError("Cloud must not be called")),
            )

            # 1) Cloud enabled on server, but request has default cloud_consent=False
            router = HybridOCRRouter(
                self._cloud_cfg(), local_provider=local, cloud_provider=cloud, quota_ledger=ledger
            )
            res = router.extract_document(b"img", language="en")
            self.assertEqual(res.provider, "local")
            self.assertFalse(res.fallback_used)
            self.assertEqual(len(cloud.calls), 0)
            self.assertEqual(ledger.get_usage()["dailyUsed"], 0)

            # 2) Global OCR_PROVIDER=local overrides request cloud_consent=True
            local_cfg = load_ocr_config(environ={"OCR_PROVIDER": "local"})
            local_router = HybridOCRRouter(
                local_cfg, local_provider=local, cloud_provider=cloud, quota_ledger=ledger
            )
            res2 = local_router.extract_document(
                b"img", language="mr", policy=OCRRequestPolicy(cloud_consent=True)
            )
            self.assertEqual(res2.provider, "local")
            self.assertFalse(res2.fallback_used)
            self.assertEqual(len(cloud.calls), 0)
            self.assertEqual(ledger.get_usage()["dailyUsed"], 0)

    def test_missing_api_key_falls_back_locally_with_warning(self):
        local = _StubProvider(
            "local",
            lambda *_a: OCRResult(text="Offline local", provider="local", engine="tesseract"),
        )
        router = HybridOCRRouter(self._cloud_cfg(api_key=""), local_provider=local)
        res = router.extract_document(
            b"img", language="en", policy=OCRRequestPolicy(cloud_consent=True)
        )
        self.assertEqual(res.provider, "local")
        self.assertTrue(res.fallback_used)
        self.assertTrue(res.warnings)

    def test_consent_reserves_quota_and_respects_engine3_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = OCRQuotaLedger(Path(tmp) / "q.sqlite3", daily_budget=10)
            local = _StubProvider(
                "local",
                lambda *_a: (_ for _ in ()).throw(AssertionError("Local not needed")),
            )
            cloud = _StubProvider(
                "ocrspace",
                lambda _img, _lang, opts: OCRResult(
                    text="Cloud output", provider="ocrspace", engine=f"engine{opts['engine']}"
                ),
            )

            # Engine 3 disabled -> mode='advanced' stays on Engine 2 with warning
            router = HybridOCRRouter(
                self._cloud_cfg(enable_engine3=False),
                local_provider=local,
                cloud_provider=cloud,
                quota_ledger=ledger,
            )
            res = router.extract_document(
                b"img",
                language="hi",
                policy=OCRRequestPolicy(cloud_consent=True, mode="advanced"),
            )
            self.assertEqual(res.engine, "engine2")
            self.assertFalse(res.fallback_used)
            self.assertTrue(any("disabled" in w.lower() for w in res.warnings))
            self.assertEqual(ledger.get_usage()["dailyUsed"], 1)

            # Engine 3 enabled -> mode='advanced' uses Engine 3
            router_e3 = HybridOCRRouter(
                self._cloud_cfg(enable_engine3=True),
                local_provider=local,
                cloud_provider=cloud,
                quota_ledger=ledger,
            )
            res_e3 = router_e3.extract_document(
                b"img",
                language="mr",
                policy=OCRRequestPolicy(cloud_consent=True, mode="advanced"),
            )
            self.assertEqual(res_e3.engine, "engine3")
            self.assertEqual(ledger.get_usage()["engine3MonthlyUsed"], 1)

    def test_cloud_failures_429_cooldown_budget_cap_and_stream_rewind_failover(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = OCRQuotaLedger(Path(tmp) / "q.sqlite3", daily_budget=10)
            local_seen = []

            def local_handler(img_input, _lang, _opts):
                data = img_input.read() if hasattr(img_input, "read") else img_input
                local_seen.append(data)
                return OCRResult(text="Recovered locally", provider="local", engine="tesseract")

            local = _StubProvider("local", local_handler)

            # Simulate cloud consuming BytesIO stream then timing out -> must NOT refund quota
            def timeout_cloud(img_input, _lang, _opts):
                if hasattr(img_input, "read"):
                    img_input.read()
                raise OCRTimeoutError("Timed out")

            router_to = HybridOCRRouter(
                self._cloud_cfg(),
                local_provider=local,
                cloud_provider=_StubProvider("ocrspace", timeout_cloud),
                quota_ledger=ledger,
            )
            res = router_to.extract_document(
                io.BytesIO(b"synthetic-image-bytes"),
                language="en",
                policy=OCRRequestPolicy(cloud_consent=True),
            )
            self.assertEqual(res.provider, "local")
            self.assertTrue(res.fallback_used)
            self.assertEqual(local_seen[-1], b"synthetic-image-bytes")
            # Reservation was NOT refunded on uncertain timeout
            self.assertEqual(ledger.get_usage()["dailyUsed"], 1)

            # Simulate HTTP 429 -> activates cooldown so next request skips cloud entirely
            cloud_429 = _StubProvider(
                "ocrspace",
                lambda *_a: (_ for _ in ()).throw(OCRQuotaExceededError("429")),
            )
            router_429 = HybridOCRRouter(
                self._cloud_cfg(),
                local_provider=local,
                cloud_provider=cloud_429,
                quota_ledger=ledger,
            )
            res_429 = router_429.extract_document(
                b"img", language="en", policy=OCRRequestPolicy(cloud_consent=True)
            )
            self.assertTrue(res_429.fallback_used)
            self.assertEqual(len(cloud_429.calls), 1)
            self.assertTrue(ledger.get_usage()["inCooldown"])

            # Second call during cooldown must NOT call cloud_429 again or consume quota
            daily_before = ledger.get_usage()["dailyUsed"]
            res_cd = router_429.extract_document(
                b"img", language="en", policy=OCRRequestPolicy(cloud_consent=True)
            )
            self.assertTrue(res_cd.fallback_used)
            self.assertEqual(len(cloud_429.calls), 1)
            self.assertEqual(ledger.get_usage()["dailyUsed"], daily_before)

            # Auth error (401/403) does not hammer Engine 3; falls back directly to local
            cloud_auth = _StubProvider(
                "ocrspace",
                lambda *_a: (_ for _ in ()).throw(OCRAuthError("403")),
            )
            router_auth = HybridOCRRouter(
                self._cloud_cfg(enable_engine3=True),
                local_provider=local,
                cloud_provider=cloud_auth,
                quota_ledger=None,
            )
            res_auth = router_auth.extract_document(
                b"img", language="en", policy=OCRRequestPolicy(cloud_consent=True)
            )
            self.assertTrue(res_auth.fallback_used)
            self.assertEqual(len(cloud_auth.calls), 1)

            # Per-job cloud page cap routes remaining pages directly to local
            cloud_never = _StubProvider(
                "ocrspace",
                lambda *_a: (_ for _ in ()).throw(AssertionError("page cap exceeded")),
            )
            router_cap = HybridOCRRouter(
                self._cloud_cfg(max_pages=2),
                local_provider=local,
                cloud_provider=cloud_never,
            )
            res_cap = router_cap.extract_document(
                b"img",
                language="en",
                policy=OCRRequestPolicy(cloud_consent=True, cloud_pages_used_in_job=2),
            )
            self.assertTrue(res_cap.fallback_used)
            self.assertEqual(len(cloud_never.calls), 0)

    def test_both_fail_invalid_input_and_blank_confirmation(self):
        # 1) Both cloud and local fail -> raises error, no false success
        router_both_fail = HybridOCRRouter(
            self._cloud_cfg(),
            local_provider=_StubProvider(
                "local",
                lambda *_a: (_ for _ in ()).throw(OCRProviderUnavailableError("no tesseract")),
            ),
            cloud_provider=_StubProvider(
                "ocrspace",
                lambda *_a: (_ for _ in ()).throw(OCRProviderUnavailableError("offline")),
            ),
        )
        with self.assertRaises(OCRProviderUnavailableError):
            router_both_fail.extract_document(
                b"img", language="en", policy=OCRRequestPolicy(cloud_consent=True)
            )

        # 2) Invalid/corrupt upload fails fast without calling local fallback
        local_never = _StubProvider(
            "local",
            lambda *_a: (_ for _ in ()).throw(AssertionError("invalid input should not fallback")),
        )
        router_invalid = HybridOCRRouter(
            self._cloud_cfg(),
            local_provider=local_never,
            cloud_provider=_StubProvider(
                "ocrspace",
                lambda *_a: (_ for _ in ()).throw(OCRInvalidInputError("corrupt")),
            ),
        )
        with self.assertRaises(OCRInvalidInputError):
            router_invalid.extract_document(
                b"bad", language="en", policy=OCRRequestPolicy(cloud_consent=True)
            )

        # 3) Blank page: cloud OCRNoTextError + local empty -> raises OCRNoTextError
        router_blank = HybridOCRRouter(
            self._cloud_cfg(),
            local_provider=_StubProvider(
                "local",
                lambda *_a: OCRResult(text="", provider="local", engine="tesseract"),
            ),
            cloud_provider=_StubProvider(
                "ocrspace",
                lambda *_a: (_ for _ in ()).throw(OCRNoTextError("blank")),
            ),
        )
        with self.assertRaises(OCRNoTextError):
            router_blank.extract_document(
                b"blank", language="en", policy=OCRRequestPolicy(cloud_consent=True)
            )

    def test_cancellation_and_deadline_never_trigger_fallback_or_return_stale_result(self):
        local_never = _StubProvider(
            "local",
            lambda *_a: (_ for _ in ()).throw(AssertionError("cancelled job must not fallback")),
        )

        # Cancel while remote request is in-flight -> remote result discarded!
        cancelled = False

        def progress_cb(stage, **_details):
            if cancelled:
                raise RuntimeError("Reading cancelled.")

        def inflight_cloud(*_a):
            nonlocal cancelled
            cancelled = True
            return OCRResult(text="Stale result", provider="ocrspace", engine="engine2")

        router = HybridOCRRouter(
            self._cloud_cfg(),
            local_provider=local_never,
            cloud_provider=_StubProvider("ocrspace", inflight_cloud),
        )
        token = progress.set(progress_cb)
        try:
            with self.assertRaises(OCRCancelledError):
                router.extract_document(
                    b"img", language="en", policy=OCRRequestPolicy(cloud_consent=True)
                )
        finally:
            progress.reset(token)

        # Expired deadline raises OCRTimeoutError before cloud/local work
        with self.assertRaises(OCRTimeoutError):
            router.extract_document(
                b"img",
                language="en",
                policy=OCRRequestPolicy(
                    cloud_consent=True, deadline_monotonic=time.monotonic() - 1.0
                ),
            )


if __name__ == "__main__":
    unittest.main()
