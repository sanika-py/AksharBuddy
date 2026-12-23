"""Deterministic unit tests for scripts.smoke_ocrspace (zero live HTTP calls)."""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
import requests

from scripts.smoke_ocrspace import (
    MAX_UPLOAD_BYTES,
    OCRSPACE_ENDPOINT,
    SmokeConfig,
    SmokeConfigError,
    SmokeHttpError,
    SmokeInputError,
    SmokeParseError,
    load_config,
    main,
    parse_ocrspace_response,
    run_smoke_request,
    validate_image_file,
)


class _FakeResponse:
    def __init__(self, status_code: int = 200, payload=None, json_error: bool = False):
        self.status_code = status_code
        self._payload = payload
        self._json_error = json_error

    def json(self):
        if self._json_error:
            raise ValueError("Invalid JSON")
        return self._payload


def _write_synthetic_image(path: Path, fmt: str = "PNG", size=(120, 60)) -> Path:
    img = Image.new("RGB", size, color="white")
    img.save(path, format=fmt)
    return path


def _synthetic_ocrspace_payload(
    text: str = "Nina has 12 books.\r\n",
    *,
    ocr_exit_code=1,
    file_exit_code=1,
    errored=False,
    include_overlay: bool = True,
) -> dict:
    page = {
        "FileParseExitCode": file_exit_code,
        "ParsedText": text,
        "ErrorMessage": "",
        "ErrorDetails": "",
    }
    if include_overlay:
        page["TextOverlay"] = {
            "HasOverlay": True,
            "Lines": [
                {
                    "Words": [
                        {"WordText": "Nina", "Left": 10, "Top": 10, "Width": 30, "Height": 14},
                        {"WordText": "has", "Left": 45, "Top": 10, "Width": 24, "Height": 14},
                    ]
                }
            ],
        }
    return {
        "ParsedResults": [page],
        "OCRExitCode": ocr_exit_code,
        "IsErroredOnProcessing": errored,
        "ProcessingTimeInMilliseconds": "412",
    }


class SmokeConfigTests(unittest.TestCase):
    def test_missing_api_key_rejected_when_required(self):
        with self.assertRaises(SmokeConfigError):
            load_config(require_api_key=True, environ={})

    def test_missing_api_key_allowed_for_dry_run(self):
        cfg = load_config(require_api_key=False, environ={})
        self.assertEqual(cfg.api_key, "")
        self.assertEqual(cfg.engine, "2")
        self.assertEqual(cfg.language, "auto")
        self.assertTrue(cfg.overlay_required)

    def test_loads_api_key_from_dotenv_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text("OCRSPACE_API_KEY=synthetic-test-key-123\n", encoding="utf-8")
            with patch.dict("os.environ", {}, clear=True):
                cfg = load_config(env_path=env_file, require_api_key=True)
            self.assertEqual(cfg.api_key, "synthetic-test-key-123")

    def test_invalid_engine_timeout_or_cap_rejected(self):
        for bad_engine in ("1", "4", "", "engine2"):
            with self.subTest(engine=bad_engine), self.assertRaises(SmokeConfigError):
                load_config(engine=bad_engine, require_api_key=False, environ={})
        for bad_timeout in (0, -5, float("nan"), float("inf"), True):
            with self.subTest(timeout=bad_timeout), self.assertRaises(SmokeConfigError):
                load_config(read_timeout=bad_timeout, require_api_key=False, environ={})
        with self.assertRaises(SmokeConfigError):
            load_config(max_upload_bytes=MAX_UPLOAD_BYTES + 1, require_api_key=False, environ={})


class SmokeInputValidationTests(unittest.TestCase):
    def test_valid_png_and_jpeg_pass(self):
        with tempfile.TemporaryDirectory() as tmp:
            png = _write_synthetic_image(Path(tmp) / "sample.png", "PNG")
            jpg = _write_synthetic_image(Path(tmp) / "sample.jpg", "JPEG")

            png_info = validate_image_file(png)
            self.assertEqual(png_info["format"], "PNG")
            self.assertEqual(png_info["content_type"], "image/png")
            self.assertEqual((png_info["width"], png_info["height"]), (120, 60))

            jpg_info = validate_image_file(jpg)
            self.assertEqual(jpg_info["format"], "JPEG")
            self.assertEqual(jpg_info["content_type"], "image/jpeg")

    def test_invalid_inputs_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            with self.assertRaises(SmokeInputError):
                validate_image_file(base / "does-not-exist.png")

            empty = base / "empty.png"
            empty.write_bytes(b"")
            with self.assertRaises(SmokeInputError):
                validate_image_file(empty)

            webp = base / "sample.webp"
            webp.write_bytes(b"RIFF1234WEBP")
            with self.assertRaises(SmokeInputError) as webp_err:
                validate_image_file(webp)
            self.assertIn("WEBP", str(webp_err.exception))

            corrupt = base / "corrupt.png"
            corrupt.write_bytes(b"not a real png image")
            with self.assertRaises(SmokeInputError):
                validate_image_file(corrupt)

            oversize = _write_synthetic_image(base / "small.png", "PNG")
            with self.assertRaises(SmokeInputError):
                validate_image_file(oversize, max_upload_bytes=10)


class SmokeParseTests(unittest.TestCase):
    def test_parses_multilingual_valid_responses_with_int_and_str_exit_codes(self):
        samples = [
            ("en", "Nina has 12 books.", 1, 1),
            ("hi", "सूरज पूर्व में उगता है।", "1", "1"),
            ("mr", "सूर्य पूर्वेला उगवतो.", 1, "1"),
        ]
        for lang, text, ocr_code, file_code in samples:
            with self.subTest(language=lang):
                parsed = parse_ocrspace_response(
                    _synthetic_ocrspace_payload(
                        text, ocr_exit_code=ocr_code, file_exit_code=file_code
                    )
                )
                self.assertEqual(parsed["parsed_text"], text)
                self.assertTrue(parsed["has_overlay"])
                self.assertEqual(parsed["overlay_line_count"], 1)
                self.assertEqual(parsed["overlay_word_count"], 2)

    def test_parses_engine3_response_without_overlay(self):
        payload = _synthetic_ocrspace_payload(
            "| Item | Price |\n| --- | --- |\n| Pen | 10 |",
            include_overlay=False,
        )
        parsed = parse_ocrspace_response(payload)
        self.assertFalse(parsed["has_overlay"])
        self.assertEqual(parsed["overlay_line_count"], 0)
        self.assertIn("Pen", parsed["parsed_text"])

    def test_rejects_error_partial_empty_or_malformed_payloads(self):
        cases = [
            "not-a-dict",
            {"IsErroredOnProcessing": True, "ErrorMessage": ["Invalid API key"]},
            {"IsErroredOnProcessing": "true", "ErrorDetails": "Timed out"},
            _synthetic_ocrspace_payload(ocr_exit_code=2),
            _synthetic_ocrspace_payload(ocr_exit_code=True),
            _synthetic_ocrspace_payload(file_exit_code=0),
            _synthetic_ocrspace_payload(file_exit_code=True),
            _synthetic_ocrspace_payload(text="   \r\n  "),
            {"OCRExitCode": 1, "IsErroredOnProcessing": False, "ParsedResults": []},
            {
                "OCRExitCode": 1,
                "IsErroredOnProcessing": False,
                "ParsedResults": [
                    {"FileParseExitCode": 1, "ParsedText": "Page 1"},
                    {"FileParseExitCode": 1, "ParsedText": "Page 2"},
                ],
            },
        ]
        for payload in cases:
            with self.subTest(payload=payload), self.assertRaises(SmokeParseError):
                parse_ocrspace_response(payload)


class SmokeHttpAndCliTests(unittest.TestCase):
    def test_run_smoke_request_sends_expected_contract(self):
        captured = {}

        def fake_post(url, **kwargs):
            captured["url"] = url
            captured["kwargs"] = kwargs
            return _FakeResponse(200, _synthetic_ocrspace_payload("Hello AksharBuddy"))

        with tempfile.TemporaryDirectory() as tmp:
            img = _write_synthetic_image(Path(tmp) / "en-sample.png", "PNG")
            cfg = SmokeConfig(
                api_key="super-secret-synthetic-key",
                engine="2",
                language="auto",
                overlay_required=True,
                connect_timeout=5.0,
                read_timeout=30.0,
            )
            result = run_smoke_request(img, cfg, http_post=fake_post)

        self.assertEqual(captured["url"], OCRSPACE_ENDPOINT)
        self.assertEqual(captured["kwargs"]["headers"], {"apikey": "super-secret-synthetic-key"})
        self.assertFalse(captured["kwargs"]["allow_redirects"])
        self.assertEqual(captured["kwargs"]["timeout"], (5.0, 30.0))
        self.assertEqual(
            captured["kwargs"]["data"],
            {
                "OCREngine": "2",
                "language": "auto",
                "isOverlayRequired": "true",
                "isCreateSearchablePdf": "false",
                "scale": "false",
                "detectOrientation": "false",
            },
        )
        self.assertEqual(result["http_status"], 200)
        self.assertEqual(result["parsed_text"], "Hello AksharBuddy")

    def test_http_errors_and_timeouts_are_sanitized_without_leaking_key(self):
        secret = "DO-NOT-LEAK-KEY-999"
        cfg = SmokeConfig(api_key=secret, engine="2")
        with tempfile.TemporaryDirectory() as tmp:
            img = _write_synthetic_image(Path(tmp) / "en-sample.png", "PNG")

            for status in (302, 401, 403, 429, 500, 503):
                with self.subTest(status=status):
                    with self.assertRaises(SmokeHttpError) as ctx:
                        run_smoke_request(
                            img, cfg, http_post=lambda *_a, **_k: _FakeResponse(status)
                        )
                    self.assertNotIn(secret, str(ctx.exception))

            with self.assertRaises(SmokeHttpError) as timeout_ctx:
                def raise_timeout(*_a, **_k):
                    raise requests.Timeout(f"timeout with {secret}")
                run_smoke_request(img, cfg, http_post=raise_timeout)
            self.assertNotIn(secret, str(timeout_ctx.exception))

            with self.assertRaises(SmokeParseError):
                run_smoke_request(
                    img, cfg, http_post=lambda *_a, **_k: _FakeResponse(200, json_error=True)
                )

    def test_cli_dry_run_never_calls_http_and_succeeds_without_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            img = _write_synthetic_image(Path(tmp) / "dry.png", "PNG")
            out = io.StringIO()
            err = io.StringIO()

            def forbid_http(*_a, **_k):
                raise AssertionError("Dry run must never perform HTTP requests")

            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = main([str(img)], http_post=forbid_http, environ={})

        self.assertEqual(code, 0)
        self.assertIn("[DRY-RUN OK]", out.getvalue())
        self.assertIn("No live network request was sent", out.getvalue())
        self.assertEqual(err.getvalue(), "")

    def test_cli_live_requires_api_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            img = _write_synthetic_image(Path(tmp) / "live.png", "PNG")
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code = main(
                    ["--live", str(img)],
                    http_post=lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("no http")),
                    environ={},
                )
        self.assertEqual(code, 2)
        self.assertIn("OCRSPACE_API_KEY", err.getvalue())

    def test_cli_live_writes_sanitized_output_without_leaking_key(self):
        secret = "PRIVATE-TEST-KEY-XYZ"
        with tempfile.TemporaryDirectory() as tmp:
            img = _write_synthetic_image(Path(tmp) / "en-synthetic.png", "PNG")
            out_json = Path(tmp) / "poc-results.json"
            out = io.StringIO()
            err = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = main(
                    ["--live", "--engine", "3", "--no-overlay", "--output", str(out_json), str(img)],
                    http_post=lambda *_a, **_k: _FakeResponse(
                        200, _synthetic_ocrspace_payload("Synthetic Marathi text", include_overlay=False)
                    ),
                    environ={"OCRSPACE_API_KEY": secret},
                )
            saved = json.loads(out_json.read_text(encoding="utf-8"))

        self.assertEqual(code, 0)
        self.assertEqual(err.getvalue(), "")
        self.assertNotIn(secret, out.getvalue())
        self.assertNotIn(secret, json.dumps(saved))
        self.assertEqual(saved[0]["engine"], "3")
        self.assertFalse(saved[0]["overlay_requested"])
        # Raw parsed text is omitted unless --print-text is explicitly supplied.
        self.assertNotIn("parsed_text", saved[0])


if __name__ == "__main__":
    unittest.main()
