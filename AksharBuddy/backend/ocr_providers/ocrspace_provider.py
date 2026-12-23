"""Server-side HTTPS client for OCR.space Engine 2 and optional Engine 3.

Uses a single fixed HTTPS endpoint, sends the API key in request headers only,
disables redirects, bounds connect/read timeouts and job deadlines, performs no
automatic retries, and raises sanitized typed errors without logging secrets,
images, or extracted text.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
import time
from typing import Any, Callable

import requests

from .base import (
    OCRAuthError,
    OCRConfigError,
    OCRMalformedResponseError,
    OCRNoTextError,
    OCRProvider,
    OCRProviderUnavailableError,
    OCRQuotaExceededError,
    OCRResult,
    OCRTimeoutError,
)
from .config import OCRConfig, VALID_OCRSPACE_ENGINES
from .image_preparation import PreparedImage, prepare_image_for_ocrspace


OCRSPACE_ENDPOINT = "https://api.ocr.space/parse/image"
_LOGGER = logging.getLogger(__name__)


def _is_exit_code_one(value: Any) -> bool:
    if isinstance(value, bool) or value is None:
        return False
    return str(value).strip() == "1"


def _is_errored_flag(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() == "true"
    return False


@dataclass(frozen=True)
class OCRSpaceRawResponse:
    """Validated provider payload paired with exact submitted image metadata."""

    parsed_text: str
    text_overlay: dict[str, Any] | None
    engine: str
    prepared_image: PreparedImage
    processing_time_ms: str | None = None
    latency_ms: float = 0.0
    warnings: tuple[str, ...] = ()


class OCRSpaceProvider(OCRProvider):
    """Requests-based OCR.space client implementing OCRProvider."""

    name = "ocrspace"

    def __init__(
        self,
        config: OCRConfig,
        *,
        http_post: Callable[..., Any] | None = None,
    ) -> None:
        self.config = config
        self._http_post = http_post or requests.post

    def _resolve_engine(self, engine: str | None) -> str:
        chosen = str(engine if engine is not None else self.config.ocrspace_engine).strip()
        if chosen not in VALID_OCRSPACE_ENGINES:
            raise OCRConfigError(
                f"Unsupported OCR.space engine '{chosen}'. Choose '2' or '3'."
            )
        if chosen == "3" and not self.config.ocrspace_enable_engine3:
            raise OCRConfigError(
                "OCR.space Engine 3 is disabled by server configuration."
            )
        return chosen

    def _compute_timeouts(
        self, deadline_monotonic: float | None
    ) -> tuple[float, float]:
        connect_t = self.config.ocrspace_connect_timeout_seconds
        read_t = self.config.ocrspace_read_timeout_seconds
        if deadline_monotonic is None:
            return (connect_t, read_t)
        remaining = deadline_monotonic - time.monotonic()
        if remaining <= 0.1:
            raise OCRTimeoutError(
                "Document processing time limit was reached before calling cloud OCR."
            )
        return (min(connect_t, remaining), min(read_t, remaining))

    def _validate_payload(
        self,
        payload: Any,
        *,
        expected_pages: int = 1,
    ) -> tuple[str, dict[str, Any] | None, str | None]:
        if not isinstance(payload, dict):
            raise OCRMalformedResponseError(
                "Cloud OCR returned an unreadable response."
            )

        if _is_errored_flag(payload.get("IsErroredOnProcessing")):
            raise OCRMalformedResponseError(
                "Cloud OCR could not finish reading this image."
            )

        if not _is_exit_code_one(payload.get("OCRExitCode")):
            raise OCRMalformedResponseError(
                "Cloud OCR did not complete this image."
            )

        pages = payload.get("ParsedResults")
        if not isinstance(pages, list) or len(pages) != expected_pages:
            raise OCRMalformedResponseError(
                "Cloud OCR returned an unexpected page count."
            )

        first = pages[0]
        if not isinstance(first, dict):
            raise OCRMalformedResponseError(
                "Cloud OCR returned an unexpected page structure."
            )

        if not _is_exit_code_one(first.get("FileParseExitCode")):
            raise OCRMalformedResponseError(
                "Cloud OCR could not complete text recognition for this page."
            )

        parsed_text = first.get("ParsedText")
        if not isinstance(parsed_text, str):
            raise OCRMalformedResponseError(
                "Cloud OCR response was missing extracted text."
            )
        if not parsed_text.strip():
            raise OCRNoTextError("No text could be detected in this image.")

        raw_overlay = first.get("TextOverlay")
        overlay = raw_overlay if isinstance(raw_overlay, dict) else None
        proc_ms = payload.get("ProcessingTimeInMilliseconds")
        proc_ms_str = str(proc_ms).strip() if proc_ms is not None else None
        return parsed_text, overlay, proc_ms_str

    def recognize_raw(
        self,
        image_input: Any,
        *,
        filename: str | None = None,
        engine: str | None = None,
        overlay_required: bool | None = None,
        deskew: bool = False,
        deadline_monotonic: float | None = None,
    ) -> OCRSpaceRawResponse:
        """Prepare image, call OCR.space once, and return validated raw response."""
        if not self.config.is_cloud_configured:
            raise OCRConfigError("Cloud OCR is not configured on the server.")

        chosen_engine = self._resolve_engine(engine)
        want_overlay = (
            (chosen_engine == "2")
            if overlay_required is None
            else bool(overlay_required)
        )

        prepared = (
            image_input
            if isinstance(image_input, PreparedImage)
            else prepare_image_for_ocrspace(
                image_input,
                filename=filename,
                max_upload_bytes=self.config.ocrspace_max_upload_bytes,
                deskew=deskew,
            )
        )

        timeouts = self._compute_timeouts(deadline_monotonic)

        form_data = {
            "OCREngine": chosen_engine,
            "language": "auto",
            "isOverlayRequired": "true" if want_overlay else "false",
            "isCreateSearchablePdf": "false",
            "scale": "false",
            "detectOrientation": "false",
        }

        started = time.perf_counter()
        try:
            response = self._http_post(
                OCRSPACE_ENDPOINT,
                headers={"apikey": self.config.ocrspace_api_key},
                files={
                    "file": (
                        prepared.filename,
                        prepared.data,
                        prepared.content_type,
                    )
                },
                data=form_data,
                timeout=timeouts,
                allow_redirects=False,
            )
        except requests.Timeout as exc:
            raise OCRTimeoutError(
                "Cloud OCR timed out while reading this page."
            ) from exc
        except requests.RequestException as exc:
            raise OCRProviderUnavailableError(
                "Cloud OCR service could not be reached."
            ) from exc

        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
        status_code = getattr(response, "status_code", None)
        _LOGGER.info(
            "provider=ocrspace engine=%s status=%s bytes=%d latency_ms=%.1f",
            chosen_engine,
            status_code,
            prepared.size_bytes,
            latency_ms,
        )

        if status_code in (301, 302, 303, 307, 308):
            raise OCRProviderUnavailableError(
                "Cloud OCR returned an unexpected redirect."
            )
        if status_code in (401, 403):
            raise OCRAuthError(
                "Cloud OCR authentication failed. Check server configuration."
            )
        if status_code == 429:
            raise OCRQuotaExceededError(
                "Cloud OCR rate limit or quota was reached."
            )
        if isinstance(status_code, int) and status_code >= 500:
            raise OCRProviderUnavailableError(
                "Cloud OCR service is temporarily unavailable."
            )
        if status_code != 200:
            raise OCRProviderUnavailableError(
                "Cloud OCR could not complete the request."
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise OCRMalformedResponseError(
                "Cloud OCR returned an unreadable response."
            ) from exc

        parsed_text, overlay, proc_ms = self._validate_payload(
            payload, expected_pages=1
        )

        return OCRSpaceRawResponse(
            parsed_text=parsed_text,
            text_overlay=overlay,
            engine=chosen_engine,
            prepared_image=prepared,
            processing_time_ms=proc_ms,
            latency_ms=latency_ms,
            warnings=prepared.warnings,
        )

    def extract_document(
        self,
        image_input: Any,
        language: str = "en",
        **options: Any,
    ) -> OCRResult:
        """Recognize an image via OCR.space and adapt to AksharBuddy's document schema."""
        from .response_adapter import adapt_ocrspace_response

        raw = self.recognize_raw(
            image_input,
            filename=options.get("filename"),
            engine=options.get("engine"),
            overlay_required=options.get("overlay_required"),
            deskew=bool(options.get("deskew", False)),
            deadline_monotonic=options.get("deadline_monotonic"),
        )
        return adapt_ocrspace_response(raw)
