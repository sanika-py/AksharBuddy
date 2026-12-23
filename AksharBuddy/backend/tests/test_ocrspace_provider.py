"""Deterministic mocked unit tests for Phase 4 OCR.space client (zero live HTTP)."""

from __future__ import annotations

import io
import logging
import time
import unittest

from PIL import Image
import requests

from ocr_providers import (
    OCRAuthError,
    OCRConfigError,
    OCRMalformedResponseError,
    OCRNoTextError,
    OCRProviderUnavailableError,
    OCRQuotaExceededError,
    OCRSPACE_ENDPOINT,
    OCRSpaceProvider,
    OCRTimeoutError,
    load_ocr_config,
)


class _FakeHttpResponse:
    def __init__(self, status_code: int = 200, payload=None, json_error: bool = False):
        self.status_code = status_code
        self._payload = payload
        self._json_error = json_error

    def json(self):
        if self._json_error:
            raise ValueError("Malformed JSON body")
        return self._payload


def _png_bytes(size=(200, 100)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color="white").save(buf, format="PNG")
    return buf.getvalue()


def _webp_bytes(size=(200, 100)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color="white").save(buf, format="WEBP")
    return buf.getvalue()


def _valid_payload(
    text: str = "Nina has 12 books.",
    *,
    ocr_exit_code=1,
    file_exit_code=1,
    errored=False,
) -> dict:
    return {
        "OCRExitCode": ocr_exit_code,
        "IsErroredOnProcessing": errored,
        "ProcessingTimeInMilliseconds": "350",
        "ParsedResults": [
            {
                "FileParseExitCode": file_exit_code,
                "ParsedText": text,
                "TextOverlay": {
                    "HasOverlay": True,
                    "Lines": [
                        {
                            "Words": [
                                {"WordText": "Nina", "Left": 10, "Top": 10, "Width": 35, "Height": 16}
                            ]
                        }
                    ],
                },
            }
        ],
    }


class OCRSpaceProviderTests(unittest.TestCase):
    def _config(self, *, enable_engine3: bool = False, api_key: str = "SECRET-UNIT-TEST-KEY"):
        return load_ocr_config(
            environ={
                "OCR_PROVIDER": "ocrspace",
                "OCRSPACE_API_KEY": api_key,
                "OCRSPACE_ENGINE": "2",
                "OCRSPACE_ENABLE_ENGINE3": "true" if enable_engine3 else "false",
                "OCRSPACE_CONNECT_TIMEOUT_SECONDS": "5",
                "OCRSPACE_READ_TIMEOUT_SECONDS": "30",
            }
        )

    def test_valid_engine2_accepts_int_and_str_exit_codes_and_converts_webp(self):
        calls = []

        def fake_post(url, **kwargs):
            calls.append((url, kwargs))
            code = "1" if len(calls) == 1 else 1
            return _FakeHttpResponse(
                200,
                _valid_payload("सूर्य पूर्वेला उगवतो.", ocr_exit_code=code, file_exit_code=code),
            )

        provider = OCRSpaceProvider(self._config(), http_post=fake_post)
        raw1 = provider.recognize_raw(_webp_bytes((180, 90)), filename="page.webp")
        res2 = provider.extract_document(_png_bytes((200, 100)), language="mr", filename="page.png")

        self.assertEqual(len(calls), 2)
        url, kwargs = calls[0]
        self.assertEqual(url, OCRSPACE_ENDPOINT)
        self.assertEqual(kwargs["headers"], {"apikey": "SECRET-UNIT-TEST-KEY"})
        self.assertFalse(kwargs["allow_redirects"])
        self.assertEqual(kwargs["timeout"], (5.0, 30.0))
        self.assertEqual(
            kwargs["data"],
            {
                "OCREngine": "2",
                "language": "auto",
                "isOverlayRequired": "true",
                "isCreateSearchablePdf": "false",
                "scale": "false",
                "detectOrientation": "false",
            },
        )
        uploaded_name, _uploaded_bytes, uploaded_mime = kwargs["files"]["file"]
        self.assertTrue(uploaded_name.endswith((".png", ".jpg")))
        self.assertIn(uploaded_mime, ("image/png", "image/jpeg"))
        self.assertEqual(raw1.prepared_image.submitted_shape, (90, 180, 3))
        self.assertEqual(raw1.parsed_text, "सूर्य पूर्वेला उगवतो.")
        self.assertEqual(res2.provider, "ocrspace")
        self.assertEqual(res2.engine, "engine2")
        self.assertEqual(res2.text, "सूर्य पूर्वेला उगवतो.")

    def test_engine3_blocked_when_disabled_and_defaults_overlay_off_when_enabled(self):
        disabled_provider = OCRSpaceProvider(
            self._config(enable_engine3=False),
            http_post=lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("should not call")),
        )
        with self.assertRaises(OCRConfigError):
            disabled_provider.recognize_raw(_png_bytes(), engine="3")

        captured = {}

        def fake_post(url, **kwargs):
            captured.update(kwargs["data"])
            return _FakeHttpResponse(200, _valid_payload("| A | B |\n|---|---|\n| 1 | 2 |"))

        enabled_provider = OCRSpaceProvider(
            self._config(enable_engine3=True), http_post=fake_post
        )
        raw = enabled_provider.recognize_raw(_png_bytes(), engine="3")
        self.assertEqual(raw.engine, "3")
        self.assertEqual(captured["OCREngine"], "3")
        self.assertEqual(captured["isOverlayRequired"], "false")

    def test_http_status_errors_map_to_sanitized_typed_exceptions_without_retries(self):
        secret = "DO-NOT-ECHO-KEY-555"
        cases = [
            (401, OCRAuthError),
            (403, OCRAuthError),
            (429, OCRQuotaExceededError),
            (500, OCRProviderUnavailableError),
            (503, OCRProviderUnavailableError),
            (302, OCRProviderUnavailableError),
        ]
        for status, exc_type in cases:
            with self.subTest(status=status):
                call_count = 0

                def fake_post(*_a, **_k):
                    nonlocal call_count
                    call_count += 1
                    return _FakeHttpResponse(status)

                provider = OCRSpaceProvider(self._config(api_key=secret), http_post=fake_post)
                with self.assertLogs("ocr_providers.ocrspace_provider", level=logging.INFO) as logs:
                    with self.assertRaises(exc_type) as ctx:
                        provider.recognize_raw(_png_bytes())

                self.assertEqual(call_count, 1)  # No automatic retry
                self.assertNotIn(secret, str(ctx.exception))
                self.assertFalse(any(secret in msg for msg in logs.output))

    def test_timeout_connection_error_and_job_deadline_enforcement(self):
        secret = "TIMEOUT-SECRET-KEY"

        # 1) requests.Timeout
        calls = 0

        def raise_timeout(*_a, **_k):
            nonlocal calls
            calls += 1
            raise requests.Timeout(f"timeout leaking {secret}")

        provider = OCRSpaceProvider(self._config(api_key=secret), http_post=raise_timeout)
        with self.assertRaises(OCRTimeoutError) as ctx:
            provider.recognize_raw(_png_bytes())
        self.assertEqual(calls, 1)
        self.assertNotIn(secret, str(ctx.exception))

        # 2) requests.ConnectionError
        provider_conn = OCRSpaceProvider(
            self._config(api_key=secret),
            http_post=lambda *_a, **_k: (_ for _ in ()).throw(requests.ConnectionError("offline")),
        )
        with self.assertRaises(OCRProviderUnavailableError):
            provider_conn.recognize_raw(_png_bytes())

        # 3) Expired job deadline fails BEFORE issuing HTTP request
        provider_deadline = OCRSpaceProvider(
            self._config(api_key=secret),
            http_post=lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("deadline expired")),
        )
        with self.assertRaises(OCRTimeoutError):
            provider_deadline.recognize_raw(
                _png_bytes(), deadline_monotonic=time.monotonic() - 1.0
            )

    def test_malformed_partial_missing_page_count_and_empty_text_responses(self):
        provider = lambda resp: OCRSpaceProvider(self._config(), http_post=lambda *_a, **_k: resp)

        malformed_responses = [
            _FakeHttpResponse(200, json_error=True),
            _FakeHttpResponse(200, payload="not-an-object"),
            _FakeHttpResponse(200, payload={}),
            _FakeHttpResponse(200, payload=_valid_payload(errored=True)),
            _FakeHttpResponse(200, payload=_valid_payload(errored="true")),
            _FakeHttpResponse(200, payload=_valid_payload(ocr_exit_code=2)),
            _FakeHttpResponse(200, payload=_valid_payload(ocr_exit_code="3")),
            _FakeHttpResponse(200, payload=_valid_payload(ocr_exit_code=True)),
            _FakeHttpResponse(200, payload=_valid_payload(file_exit_code=0)),
            _FakeHttpResponse(200, payload=_valid_payload(file_exit_code=True)),
            _FakeHttpResponse(200, payload={"OCRExitCode": 1, "IsErroredOnProcessing": False, "ParsedResults": []}),
            _FakeHttpResponse(
                200,
                payload={
                    "OCRExitCode": 1,
                    "IsErroredOnProcessing": False,
                    "ParsedResults": [
                        {"FileParseExitCode": 1, "ParsedText": "P1"},
                        {"FileParseExitCode": 1, "ParsedText": "P2"},
                    ],
                },
            ),
            _FakeHttpResponse(
                200,
                payload={
                    "OCRExitCode": 1,
                    "IsErroredOnProcessing": False,
                    "ParsedResults": [{"FileParseExitCode": 1}],
                },
            ),
        ]
        for idx, resp in enumerate(malformed_responses):
            with self.subTest(case=idx), self.assertRaises(OCRMalformedResponseError):
                provider(resp).recognize_raw(_png_bytes())

        # Empty/whitespace text raises distinct OCRNoTextError
        with self.assertRaises(OCRNoTextError):
            provider(_FakeHttpResponse(200, payload=_valid_payload(text="  \r\n  "))).recognize_raw(_png_bytes())


if __name__ == "__main__":
    unittest.main()
