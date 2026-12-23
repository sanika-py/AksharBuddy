"""Unit tests for Phase 3 OCR provider contract, configuration, and local adapter."""

from __future__ import annotations

from pathlib import Path
import unittest
from unittest.mock import patch

from PIL import UnidentifiedImageError
import pytesseract

from ocr_providers import (
    LocalOCRProvider,
    OCRCancelledError,
    OCRConfigError,
    OCRInvalidInputError,
    OCRProviderUnavailableError,
    OCRResult,
    OCRTimeoutError,
    load_ocr_config,
    parse_strict_bool,
)


class OCRConfigTests(unittest.TestCase):
    def test_defaults_to_local_and_allows_missing_api_key(self):
        cfg = load_ocr_config(environ={})
        self.assertEqual(cfg.provider, "local")
        self.assertEqual(cfg.ocrspace_engine, "2")
        self.assertFalse(cfg.ocrspace_enable_engine3)
        self.assertEqual(cfg.ocrspace_max_upload_bytes, 900_000)
        self.assertEqual(cfg.ocrspace_daily_request_budget, 400)
        self.assertEqual(cfg.ocrspace_engine2_monthly_budget, 20_000)
        self.assertEqual(cfg.ocrspace_engine3_monthly_budget, 800)
        self.assertEqual(cfg.ocrspace_max_cloud_pages_per_job, 20)
        self.assertFalse(cfg.is_cloud_configured)
        self.assertFalse(cfg.is_cloud_enabled)
        self.assertIsNone(cfg.cloud_configuration_error)

    def test_env_example_loads_cleanly_in_local_mode_with_no_secrets(self):
        example_path = Path(__file__).resolve().parents[1] / ".env.example"
        self.assertTrue(example_path.is_file())
        with patch.dict("os.environ", {}, clear=True):
            cfg = load_ocr_config(env_path=example_path)
        self.assertEqual(cfg.provider, "local")
        self.assertEqual(cfg.ocrspace_api_key, "")
        self.assertFalse(cfg.is_cloud_configured)

    def test_cloud_provider_without_key_raises_strict_and_reports_soft_error(self):
        with self.assertRaises(OCRConfigError) as ctx:
            load_ocr_config(environ={"OCR_PROVIDER": "ocrspace"}, strict_cloud_key=True)
        self.assertIn("OCRSPACE_API_KEY", str(ctx.exception))

        soft = load_ocr_config(environ={"OCR_PROVIDER": "ocrspace"}, strict_cloud_key=False)
        self.assertFalse(soft.is_cloud_enabled)
        self.assertIsNotNone(soft.cloud_configuration_error)

    def test_cloud_provider_with_key_never_leaks_secret_in_repr_or_public_dict(self):
        secret = "SUPER-SECRET-API-KEY-777"
        cfg = load_ocr_config(
            environ={
                "OCR_PROVIDER": "ocrspace",
                "OCRSPACE_API_KEY": secret,
                "OCRSPACE_ENGINE": "2",
            }
        )
        self.assertTrue(cfg.is_cloud_configured)
        self.assertTrue(cfg.is_cloud_enabled)
        self.assertNotIn(secret, repr(cfg))
        self.assertNotIn(secret, str(cfg.to_public_dict()))
        self.assertTrue(cfg.to_public_dict()["cloudConfigured"])
        self.assertTrue(cfg.to_public_dict()["cloudEnabled"])

    def test_strict_boolean_parsing(self):
        for truthy in ("true", "TRUE", "1", "yes", "on", True):
            self.assertTrue(parse_strict_bool(truthy, field_name="F", default=False))
        for falsy in ("false", "FALSE", "0", "no", "off", False):
            self.assertFalse(parse_strict_bool(falsy, field_name="F", default=True))
        for invalid in ("maybe", "2", "truthy", 123):
            with self.subTest(value=invalid), self.assertRaises(OCRConfigError):
                parse_strict_bool(invalid, field_name="F", default=False)

    def test_invalid_configuration_values_raise_config_error(self):
        bad_envs = [
            {"OCR_PROVIDER": "google"},
            {"OCRSPACE_ENGINE": "1"},
            {"OCRSPACE_ENGINE": "3", "OCRSPACE_ENABLE_ENGINE3": "false"},
            {"OCRSPACE_ENABLE_ENGINE3": "maybe"},
            {"OCRSPACE_MAX_UPLOAD_BYTES": "1500000"},
            {"OCRSPACE_MAX_UPLOAD_BYTES": "100"},
            {"OCRSPACE_DAILY_REQUEST_BUDGET": "-1"},
            {"OCRSPACE_DAILY_REQUEST_BUDGET": "abc"},
            {"OCRSPACE_MAX_CLOUD_PAGES_PER_JOB": "150"},
            {"OCRSPACE_CONNECT_TIMEOUT_SECONDS": "0"},
            {"OCRSPACE_READ_TIMEOUT_SECONDS": "nan"},
            {"OCRSPACE_READ_TIMEOUT_SECONDS": "60", "OCRSPACE_JOB_DEADLINE_SECONDS": "30"},
        ]
        for env in bad_envs:
            with self.subTest(env=env), self.assertRaises(OCRConfigError):
                load_ocr_config(environ=env)

    def test_engine3_allowed_only_when_explicitly_enabled(self):
        cfg = load_ocr_config(
            environ={
                "OCR_PROVIDER": "local",
                "OCRSPACE_ENGINE": "3",
                "OCRSPACE_ENABLE_ENGINE3": "true",
            }
        )
        self.assertEqual(cfg.ocrspace_engine, "3")
        self.assertTrue(cfg.ocrspace_enable_engine3)
        self.assertFalse(cfg.is_cloud_enabled)


class LocalOCRProviderTests(unittest.TestCase):
    def test_local_provider_wraps_legacy_ocr_and_keeps_document_contract(self):
        fake_legacy = {
            "text": "Nina has 12 books.",
            "detections": [
                {"text": "Nina", "left": 10, "top": 10, "width": 40, "height": 18}
            ],
            "structure": {
                "type": "document",
                "blocks": [{"type": "paragraph", "text": "Nina has 12 books."}],
            },
        }
        provider = LocalOCRProvider()
        with patch("modules.ocr.extract_document", return_value=fake_legacy) as mock_extract, \
             patch("requests.post", side_effect=AssertionError("Local provider must never call network")):
            result = provider.extract_document(b"fake-bytes", language="mr")

        mock_extract.assert_called_once_with(b"fake-bytes", language="mr")
        self.assertIsInstance(result, OCRResult)
        self.assertEqual(result.text, "Nina has 12 books.")
        self.assertEqual(result.provider, "local")
        self.assertEqual(result.engine, "tesseract")
        self.assertFalse(result.fallback_used)

        doc = result.to_document_dict()
        self.assertEqual(doc["text"], fake_legacy["text"])
        self.assertEqual(doc["detections"], fake_legacy["detections"])
        self.assertEqual(doc["structure"], fake_legacy["structure"])
        self.assertEqual(doc["provider"], "local")
        self.assertFalse(doc["fallbackUsed"])

    def test_local_provider_maps_typed_errors_and_never_swallows_cancellation(self):
        provider = LocalOCRProvider()

        with patch("modules.ocr.extract_document", side_effect=RuntimeError("Reading cancelled.")):
            with self.assertRaises(OCRCancelledError) as cancel_ctx:
                provider.extract_document(b"img", language="en")
            self.assertFalse(cancel_ctx.exception.retryable)
            self.assertFalse(cancel_ctx.exception.fallback_eligible)

        with patch("modules.ocr.extract_document", side_effect=RuntimeError("Tesseract process timeout")):
            with self.assertRaises(OCRTimeoutError):
                provider.extract_document(b"img", language="en")

        with patch("modules.ocr.extract_document", side_effect=pytesseract.TesseractNotFoundError()):
            with self.assertRaises(OCRProviderUnavailableError):
                provider.extract_document(b"img", language="en")

        with patch("modules.ocr.extract_document", side_effect=UnidentifiedImageError("bad image")):
            with self.assertRaises(OCRInvalidInputError):
                provider.extract_document(b"img", language="en")


if __name__ == "__main__":
    unittest.main()
