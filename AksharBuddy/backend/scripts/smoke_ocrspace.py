"""Standalone opt-in OCR.space Phase 1 proof-of-concept smoke script.

This script is deliberately decoupled from the Flask application and Flutter UI.
It NEVER performs a live network request unless the operator explicitly passes
``--live``. Use synthetic or permitted non-personal test images only.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import io
import json
import math
import os
from pathlib import Path
import sys
import time
from typing import Any, Callable, Mapping

from dotenv import load_dotenv
from PIL import Image, UnidentifiedImageError
import requests


OCRSPACE_ENDPOINT = "https://api.ocr.space/parse/image"
MAX_UPLOAD_BYTES = 900_000
SUPPORTED_ENGINES = ("2", "3")
DEFAULT_CONNECT_TIMEOUT = 5.0
DEFAULT_READ_TIMEOUT = 30.0
ALLOWED_CONTENT_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}
ALLOWED_PIL_FORMATS = {
    "PNG": "image/png",
    "JPEG": "image/jpeg",
}
DEFAULT_ENV_PATH = Path(__file__).resolve().parents[1] / ".env"


class SmokeError(Exception):
    """Base error for the Phase 1 OCR.space smoke tool."""


class SmokeConfigError(SmokeError, ValueError):
    """Raised when configuration or environment settings are invalid."""


class SmokeInputError(SmokeError, ValueError):
    """Raised when the input image fails local preflight validation."""


class SmokeHttpError(SmokeError, RuntimeError):
    """Raised on network, timeout, redirect, or non-200 HTTP responses."""


class SmokeParseError(SmokeError, RuntimeError):
    """Raised when the OCR.space JSON payload is malformed or unsuccessful."""


@dataclass(frozen=True)
class SmokeConfig:
    api_key: str
    engine: str = "2"
    language: str = "auto"
    overlay_required: bool = True
    connect_timeout: float = DEFAULT_CONNECT_TIMEOUT
    read_timeout: float = DEFAULT_READ_TIMEOUT
    max_upload_bytes: int = MAX_UPLOAD_BYTES


def _is_exit_code_one(value: Any) -> bool:
    if isinstance(value, bool) or value is None:
        return False
    return str(value).strip() == "1"


def _is_truthy_error_flag(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() == "true"
    return False


def _sanitize_error_detail(raw: Any, max_len: int = 160) -> str:
    if isinstance(raw, list):
        parts = [str(item).strip() for item in raw if str(item).strip()]
        text = "; ".join(parts)
    elif raw is None:
        text = ""
    else:
        text = str(raw).strip()
    text = " ".join(text.split())
    if len(text) > max_len:
        return text[: max_len - 3] + "..."
    return text


def _validate_positive_timeout(name: str, value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SmokeConfigError(f"{name} must be a positive number.")
    numeric = float(value)
    if not math.isfinite(numeric) or numeric <= 0:
        raise SmokeConfigError(f"{name} must be a finite positive number.")
    return numeric


def load_config(
    env_path: Path | None = None,
    *,
    engine: str = "2",
    language: str = "auto",
    overlay_required: bool = True,
    connect_timeout: float = DEFAULT_CONNECT_TIMEOUT,
    read_timeout: float = DEFAULT_READ_TIMEOUT,
    max_upload_bytes: int = MAX_UPLOAD_BYTES,
    require_api_key: bool = True,
    environ: Mapping[str, str] | None = None,
) -> SmokeConfig:
    """Load and validate Phase 1 smoke configuration without logging secrets."""
    engine_str = str(engine).strip()
    if engine_str not in SUPPORTED_ENGINES:
        raise SmokeConfigError(
            f"Unsupported OCR engine '{engine_str}'. Choose one of: {', '.join(SUPPORTED_ENGINES)}."
        )

    lang_str = str(language or "").strip()
    if not lang_str:
        raise SmokeConfigError("Language must be a non-empty string (e.g. 'auto').")

    conn_timeout = _validate_positive_timeout("connect_timeout", connect_timeout)
    rd_timeout = _validate_positive_timeout("read_timeout", read_timeout)

    if isinstance(max_upload_bytes, bool) or not isinstance(max_upload_bytes, int) or max_upload_bytes <= 0:
        raise SmokeConfigError("max_upload_bytes must be a positive integer.")
    if max_upload_bytes > MAX_UPLOAD_BYTES:
        raise SmokeConfigError(
            f"max_upload_bytes ({max_upload_bytes}) exceeds conservative free-tier cap ({MAX_UPLOAD_BYTES})."
        )

    if environ is None:
        target_env = env_path if env_path is not None else DEFAULT_ENV_PATH
        if target_env.is_file():
            load_dotenv(dotenv_path=target_env, override=False)
        env_source: Mapping[str, str] = os.environ
    else:
        env_source = environ

    api_key = (env_source.get("OCRSPACE_API_KEY") or "").strip()
    if require_api_key and not api_key:
        raise SmokeConfigError(
            "OCRSPACE_API_KEY is not set. Add it to your private AksharBuddy/backend/.env file "
            "or local environment before running with --live."
        )

    return SmokeConfig(
        api_key=api_key,
        engine=engine_str,
        language=lang_str,
        overlay_required=bool(overlay_required),
        connect_timeout=conn_timeout,
        read_timeout=rd_timeout,
        max_upload_bytes=max_upload_bytes,
    )


def validate_image_file(
    path: Path,
    max_upload_bytes: int = MAX_UPLOAD_BYTES,
) -> dict[str, Any]:
    """Validate synthetic image path, size, format, and decoded integrity."""
    if not path.exists():
        raise SmokeInputError(f"Image file not found: {path.name}")
    if not path.is_file():
        raise SmokeInputError(f"Input path is not a regular file: {path.name}")

    suffix = path.suffix.lower()
    if suffix == ".webp":
        raise SmokeInputError(
            "WEBP is excluded from OCR.space's documented file types. Convert to PNG or JPEG first."
        )
    if suffix not in ALLOWED_CONTENT_TYPES:
        raise SmokeInputError(
            f"Unsupported file extension '{suffix or '<none>'}'. Allowed for Phase 1 smoke test: .png, .jpg, .jpeg."
        )

    raw = path.read_bytes()
    size_bytes = len(raw)
    if size_bytes == 0:
        raise SmokeInputError(f"Image file is empty: {path.name}")
    if size_bytes > max_upload_bytes:
        raise SmokeInputError(
            f"Image '{path.name}' is {size_bytes} bytes, exceeding the conservative {max_upload_bytes}-byte limit."
        )

    try:
        with Image.open(io.BytesIO(raw)) as img:
            actual_format = (img.format or "").upper()
            width, height = img.size
            img.verify()
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise SmokeInputError(f"Image '{path.name}' is not a valid readable image.") from exc

    if actual_format not in ALLOWED_PIL_FORMATS:
        raise SmokeInputError(
            f"Image '{path.name}' decoded as '{actual_format or 'unknown'}', expected PNG or JPEG."
        )
    if width <= 0 or height <= 0:
        raise SmokeInputError(f"Image '{path.name}' has invalid dimensions ({width}x{height}).")

    return {
        "name": path.name,
        "size_bytes": size_bytes,
        "content_type": ALLOWED_PIL_FORMATS[actual_format],
        "format": actual_format,
        "width": int(width),
        "height": int(height),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "bytes": raw,
    }


def parse_ocrspace_response(
    payload: Any,
    *,
    expected_pages: int = 1,
) -> dict[str, Any]:
    """Validate and extract fields from an OCR.space JSON response."""
    if not isinstance(payload, dict):
        raise SmokeParseError("Provider returned non-object JSON payload.")

    if _is_truthy_error_flag(payload.get("IsErroredOnProcessing")):
        detail = _sanitize_error_detail(
            payload.get("ErrorMessage") or payload.get("ErrorDetails")
        )
        suffix = f": {detail}" if detail else ""
        raise SmokeParseError(f"Provider reported processing error{suffix}")

    ocr_exit_code = payload.get("OCRExitCode")
    if not _is_exit_code_one(ocr_exit_code):
        raise SmokeParseError(
            f"Provider did not complete successfully (OCRExitCode={ocr_exit_code!r})."
        )

    pages = payload.get("ParsedResults")
    if not isinstance(pages, list) or len(pages) != expected_pages:
        actual = len(pages) if isinstance(pages, list) else type(pages).__name__
        raise SmokeParseError(
            f"Unexpected ParsedResults count (expected {expected_pages}, got {actual})."
        )

    first_page = pages[0]
    if not isinstance(first_page, dict):
        raise SmokeParseError("ParsedResults[0] is not a JSON object.")

    file_exit_code = first_page.get("FileParseExitCode")
    if not _is_exit_code_one(file_exit_code):
        detail = _sanitize_error_detail(
            first_page.get("ErrorMessage") or first_page.get("ErrorDetails")
        )
        suffix = f": {detail}" if detail else ""
        raise SmokeParseError(
            f"Page parse did not complete (FileParseExitCode={file_exit_code!r}){suffix}"
        )

    parsed_text = first_page.get("ParsedText")
    if not isinstance(parsed_text, str) or not parsed_text.strip():
        raise SmokeParseError("Provider returned empty ParsedText.")

    overlay = first_page.get("TextOverlay")
    has_overlay = False
    overlay_line_count = 0
    overlay_word_count = 0
    if isinstance(overlay, dict):
        lines = overlay.get("Lines")
        if isinstance(lines, list):
            overlay_line_count = len(lines)
            for line in lines:
                if isinstance(line, dict) and isinstance(line.get("Words"), list):
                    overlay_word_count += len(line["Words"])
            has_overlay = overlay_line_count > 0 or bool(overlay.get("HasOverlay"))

    processing_time_ms = payload.get("ProcessingTimeInMilliseconds")
    if processing_time_ms is not None:
        processing_time_ms = str(processing_time_ms).strip()

    return {
        "ocr_exit_code": str(ocr_exit_code).strip(),
        "file_parse_exit_code": str(file_exit_code).strip(),
        "processing_time_ms": processing_time_ms,
        "parsed_text": parsed_text,
        "character_count": len(parsed_text.strip()),
        "word_count": len(parsed_text.split()),
        "has_overlay": has_overlay,
        "overlay_line_count": overlay_line_count,
        "overlay_word_count": overlay_word_count,
    }


def run_smoke_request(
    image_path: Path,
    config: SmokeConfig,
    *,
    http_post: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Validate input, call OCR.space once, and return sanitized diagnostics."""
    if not config.api_key:
        raise SmokeConfigError("OCRSPACE_API_KEY is required for live requests.")

    image_info = validate_image_file(image_path, config.max_upload_bytes)
    post_fn = http_post or requests.post

    form_data = {
        "OCREngine": config.engine,
        "language": config.language,
        "isOverlayRequired": "true" if config.overlay_required else "false",
        "isCreateSearchablePdf": "false",
        "scale": "false",
        "detectOrientation": "false",
    }

    started = time.perf_counter()
    try:
        response = post_fn(
            OCRSPACE_ENDPOINT,
            headers={"apikey": config.api_key},
            files={
                "file": (
                    image_info["name"],
                    image_info["bytes"],
                    image_info["content_type"],
                )
            },
            data=form_data,
            timeout=(config.connect_timeout, config.read_timeout),
            allow_redirects=False,
        )
    except requests.Timeout as exc:
        raise SmokeHttpError(
            f"OCR.space request timed out (connect={config.connect_timeout}s, read={config.read_timeout}s)."
        ) from exc
    except requests.RequestException as exc:
        raise SmokeHttpError(
            f"OCR.space network request failed ({type(exc).__name__})."
        ) from exc
    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 1)

    status_code = getattr(response, "status_code", None)
    if status_code in (301, 302, 303, 307, 308):
        raise SmokeHttpError(f"Unexpected HTTP redirect ({status_code}) from OCR.space.")
    if status_code in (401, 403):
        raise SmokeHttpError(f"OCR.space authentication failed (HTTP {status_code}). Check OCRSPACE_API_KEY.")
    if status_code == 429:
        raise SmokeHttpError("OCR.space rate limit or quota exceeded (HTTP 429).")
    if status_code != 200:
        raise SmokeHttpError(f"OCR.space returned HTTP {status_code}.")

    try:
        payload = response.json()
    except ValueError as exc:
        raise SmokeParseError("OCR.space returned invalid JSON.") from exc

    parsed = parse_ocrspace_response(payload, expected_pages=1)
    return {
        "file": image_info["name"],
        "sha256": image_info["sha256"],
        "format": image_info["format"],
        "dimensions": [image_info["width"], image_info["height"]],
        "size_bytes": image_info["size_bytes"],
        "engine": config.engine,
        "language": config.language,
        "overlay_requested": config.overlay_required,
        "http_status": status_code,
        "latency_ms": elapsed_ms,
        **parsed,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Phase 1 standalone OCR.space proof-of-concept smoke tool. "
            "Runs local validation only unless --live is passed explicitly."
        )
    )
    parser.add_argument(
        "images",
        nargs="+",
        type=Path,
        help="One or more synthetic PNG/JPEG image paths under 900,000 bytes.",
    )
    parser.add_argument(
        "--engine",
        choices=SUPPORTED_ENGINES,
        default="2",
        help="OCR.space engine version to test (default: 2).",
    )
    parser.add_argument(
        "--language",
        default="auto",
        help="OCR.space language parameter (default: auto).",
    )
    parser.add_argument(
        "--no-overlay",
        action="store_true",
        help="Set isOverlayRequired=false (useful when comparing Engine 3 Markdown vs overlay).",
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=DEFAULT_ENV_PATH,
        help="Path to private .env file containing OCRSPACE_API_KEY (default: AksharBuddy/backend/.env).",
    )
    parser.add_argument(
        "--connect-timeout",
        type=float,
        default=DEFAULT_CONNECT_TIMEOUT,
        help=f"HTTP connect timeout in seconds (default: {DEFAULT_CONNECT_TIMEOUT}).",
    )
    parser.add_argument(
        "--read-timeout",
        type=float,
        default=DEFAULT_READ_TIMEOUT,
        help=f"HTTP read timeout in seconds (default: {DEFAULT_READ_TIMEOUT}).",
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="Explicitly opt in to sending live HTTPS requests to OCR.space.",
    )
    parser.add_argument(
        "--print-text",
        action="store_true",
        help="Print extracted ParsedText to stdout (use ONLY for synthetic non-personal fixtures).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional local JSON file to write structured POC results (do not commit private outputs).",
    )
    return parser


def main(
    argv: list[str] | None = None,
    *,
    http_post: Callable[..., Any] | None = None,
    environ: Mapping[str, str] | None = None,
) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        config = load_config(
            env_path=args.env_file,
            engine=args.engine,
            language=args.language,
            overlay_required=not args.no_overlay,
            connect_timeout=args.connect_timeout,
            read_timeout=args.read_timeout,
            require_api_key=args.live,
            environ=environ,
        )
    except SmokeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    records: list[dict[str, Any]] = []
    failed = False

    if not args.live:
        for image_path in args.images:
            try:
                info = validate_image_file(image_path, config.max_upload_bytes)
                record = {
                    "mode": "dry-run",
                    "status": "valid",
                    "file": info["name"],
                    "format": info["format"],
                    "dimensions": [info["width"], info["height"]],
                    "size_bytes": info["size_bytes"],
                    "sha256": info["sha256"],
                    "engine": config.engine,
                    "language": config.language,
                    "overlay_requested": config.overlay_required,
                    "api_key_configured": bool(config.api_key),
                }
                records.append(record)
                print(
                    f"[DRY-RUN OK] {info['name']} ({info['format']} "
                    f"{info['width']}x{info['height']}, {info['size_bytes']} bytes, "
                    f"engine={config.engine}, api_key_configured={bool(config.api_key)})"
                )
            except SmokeError as exc:
                failed = True
                records.append({"mode": "dry-run", "status": "error", "file": image_path.name, "error": str(exc)})
                print(f"[DRY-RUN ERROR] {image_path.name}: {exc}", file=sys.stderr)
        if not failed:
            print("No live network request was sent. Re-run with --live to call OCR.space.")
    else:
        for image_path in args.images:
            try:
                result = run_smoke_request(image_path, config, http_post=http_post)
                summary = {k: v for k, v in result.items() if k != "parsed_text"}
                records.append(result if args.print_text else summary)
                print(
                    f"[LIVE OK] {result['file']} | engine={result['engine']} | "
                    f"size={result['size_bytes']}B | latency={result['latency_ms']}ms | "
                    f"words={result['word_count']} | overlay={result['has_overlay']} "
                    f"(lines={result['overlay_line_count']}, words={result['overlay_word_count']})"
                )
                if args.print_text:
                    print("--- SYNTHETIC FIXTURE PARSED TEXT ---")
                    print(result["parsed_text"])
                    print("-------------------------------------")
            except SmokeError as exc:
                failed = True
                records.append({"mode": "live", "status": "error", "file": image_path.name, "error": str(exc)})
                print(f"[LIVE ERROR] {image_path.name}: {exc}", file=sys.stderr)

    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(records, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
