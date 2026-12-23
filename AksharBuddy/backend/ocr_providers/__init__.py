"""Configurable OCR provider abstraction layer (Phase 3+)."""

from .base import (
    OCRAuthError,
    OCRCancelledError,
    OCRConfigError,
    OCRError,
    OCRInvalidInputError,
    OCRMalformedResponseError,
    OCRNoTextError,
    OCRProvider,
    OCRProviderUnavailableError,
    OCRQuotaExceededError,
    OCRResult,
    OCRTimeoutError,
)
from .config import OCRConfig, load_ocr_config, parse_strict_bool
from .image_preparation import PreparedImage, prepare_image_for_ocrspace
from .local_provider import LocalOCRProvider
from .ocrspace_provider import OCRSPACE_ENDPOINT, OCRSpaceProvider, OCRSpaceRawResponse
from .quota import DEFAULT_COOLDOWN_SECONDS, DEFAULT_QUOTA_DB_PATH, OCRQuotaLedger, QuotaReservation
from .response_adapter import (
    adapt_ocrspace_response,
    normalize_overlay_detections,
    parse_engine3_markdown,
)
from .router import HybridOCRRouter, OCRRequestPolicy

__all__ = [
    "DEFAULT_COOLDOWN_SECONDS",
    "DEFAULT_QUOTA_DB_PATH",
    "HybridOCRRouter",
    "LocalOCRProvider",
    "OCRAuthError",
    "OCRCancelledError",
    "OCRConfig",
    "OCRConfigError",
    "OCRError",
    "OCRInvalidInputError",
    "OCRMalformedResponseError",
    "OCRNoTextError",
    "OCRProvider",
    "OCRProviderUnavailableError",
    "OCRQuotaExceededError",
    "OCRQuotaLedger",
    "OCRRequestPolicy",
    "OCRResult",
    "OCRSPACE_ENDPOINT",
    "OCRSpaceProvider",
    "OCRSpaceRawResponse",
    "OCRTimeoutError",
    "PreparedImage",
    "QuotaReservation",
    "adapt_ocrspace_response",
    "load_ocr_config",
    "normalize_overlay_detections",
    "parse_engine3_markdown",
    "parse_strict_bool",
    "prepare_image_for_ocrspace",
]
