"""Typed OCR provider contract, error hierarchy, and result model."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


class OCRError(Exception):
    """Base typed exception for all OCR provider operations."""

    retryable: bool = False
    fallback_eligible: bool = False


class OCRCancelledError(OCRError):
    """Raised when an extraction job is cancelled by the user/caller.

    Never mark cancellation as fallback-eligible or retryable.
    """

    retryable = False
    fallback_eligible = False


class OCRInvalidInputError(OCRError, ValueError):
    """Raised when an uploaded image/page is corrupt, unsupported, or oversized."""

    retryable = False
    fallback_eligible = False


class OCRNoTextError(OCRError):
    """Raised when an image is readable but contains no detectable text."""

    retryable = False
    fallback_eligible = True


class OCRConfigError(OCRError, ValueError):
    """Raised when OCR provider configuration is invalid or incomplete."""

    retryable = False
    fallback_eligible = True


class OCRAuthError(OCRError):
    """Raised when a remote OCR provider rejects credentials (HTTP 401/403)."""

    retryable = False
    fallback_eligible = True


class OCRQuotaExceededError(OCRError):
    """Raised when app-level budget or remote provider rate limit (HTTP 429) is hit."""

    retryable = False
    fallback_eligible = True


class OCRTimeoutError(OCRError, TimeoutError):
    """Raised when a remote OCR request or job deadline times out."""

    retryable = True
    fallback_eligible = True


class OCRProviderUnavailableError(OCRError):
    """Raised when a local or remote OCR provider is unavailable (network/5xx/missing binary)."""

    retryable = True
    fallback_eligible = True


class OCRMalformedResponseError(OCRError):
    """Raised when a provider returns invalid JSON, unexpected schema, or partial failure."""

    retryable = False
    fallback_eligible = True


@dataclass
class OCRResult:
    """Canonical typed OCR result preserving existing AksharBuddy schema.

    Metadata fields are additive and optional; never fabricate confidence scores
    or bounding-box coordinates when a provider does not supply them.
    """

    text: str
    detections: list[dict[str, Any]] = field(default_factory=list)
    structure: dict[str, Any] | None = None
    provider: str = "local"
    engine: str = "tesseract"
    warnings: list[str] = field(default_factory=list)
    fallback_used: bool = False
    raw_text: str | None = None

    def to_document_dict(self) -> dict[str, Any]:
        """Return a dict backwards-compatible with modules.ocr.extract_document()."""
        doc = {
            "text": self.text,
            "detections": self.detections,
            "structure": self.structure,
            "provider": self.provider,
            "engine": self.engine,
            "warnings": list(self.warnings),
            "fallbackUsed": self.fallback_used,
        }
        if self.raw_text is not None:
            doc["rawText"] = self.raw_text
        return doc


class OCRProvider(ABC):
    """Abstract interface implemented by local and cloud OCR providers."""

    name: str = "base"

    @abstractmethod
    def extract_document(
        self,
        image_input: Any,
        language: str = "en",
        **options: Any,
    ) -> OCRResult:
        """Extract canonical text, detections, and optional document structure."""
