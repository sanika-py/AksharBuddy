"""Local OCR provider adapter wrapping existing modules.ocr without modifying it."""

from __future__ import annotations

from typing import Any

from PIL import UnidentifiedImageError
import pytesseract

from modules import ocr as legacy_ocr

from .base import (
    OCRCancelledError,
    OCRInvalidInputError,
    OCRProvider,
    OCRProviderUnavailableError,
    OCRResult,
    OCRTimeoutError,
)


class LocalOCRProvider(OCRProvider):
    """Offline OCR provider delegating directly to modules.ocr.extract_document."""

    name = "local"

    def extract_document(
        self,
        image_input: Any,
        language: str = "en",
        **options: Any,
    ) -> OCRResult:
        try:
            raw = legacy_ocr.extract_document(image_input, language=language)
        except OCRCancelledError:
            raise
        except RuntimeError as exc:
            message = str(exc)
            if "cancelled" in message.lower():
                raise OCRCancelledError(message) from exc
            if "timeout" in message.lower():
                raise OCRTimeoutError("Local OCR timed out while reading this page.") from exc
            raise OCRProviderUnavailableError(
                "Local OCR could not process this image."
            ) from exc
        except pytesseract.TesseractNotFoundError as exc:
            raise OCRProviderUnavailableError(
                "Local Tesseract OCR is not installed or not available on PATH."
            ) from exc
        except (UnidentifiedImageError, OSError, ValueError) as exc:
            raise OCRInvalidInputError("Could not read this image file.") from exc

        return OCRResult(
            text=raw.get("text") or "",
            detections=list(raw.get("detections") or []),
            structure=raw.get("structure"),
            provider=self.name,
            engine="tesseract",
            warnings=[],
            fallback_used=False,
        )
