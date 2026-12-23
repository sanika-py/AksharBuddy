"""Shared OCR entry points routing through HybridOCRRouter (default local-only)."""

from __future__ import annotations

import io
import threading
from typing import Any

from ocr_providers.base import OCRResult
from ocr_providers.config import load_ocr_config
from ocr_providers.local_provider import LocalOCRProvider
from ocr_providers.ocrspace_provider import OCRSpaceProvider
from ocr_providers.quota import DEFAULT_QUOTA_DB_PATH, OCRQuotaLedger
from ocr_providers.router import HybridOCRRouter, OCRRequestPolicy


_router_lock = threading.Lock()
_default_router: HybridOCRRouter | None = None


def get_ocr_router() -> HybridOCRRouter:
    """Lazily initialize the process-wide HybridOCRRouter from server config."""
    global _default_router
    if _default_router is not None:
        return _default_router
    with _router_lock:
        if _default_router is None:
            config = load_ocr_config(strict_cloud_key=False)
            ledger = OCRQuotaLedger(
                DEFAULT_QUOTA_DB_PATH,
                daily_budget=config.ocrspace_daily_request_budget,
                engine2_monthly_budget=config.ocrspace_engine2_monthly_budget,
                engine3_monthly_budget=config.ocrspace_engine3_monthly_budget,
            )
            cloud = (
                OCRSpaceProvider(config)
                if (config.ocr_pipeline == "legacy" and config.is_cloud_configured)
                else None
            )
            _default_router = HybridOCRRouter(
                config,
                local_provider=LocalOCRProvider(pipeline=config.ocr_pipeline),
                cloud_provider=cloud,
                quota_ledger=ledger,
            )
    return _default_router


def set_ocr_router_for_testing(router: HybridOCRRouter | None) -> None:
    """Override or reset the default router (for deterministic integration tests)."""
    global _default_router
    with _router_lock:
        _default_router = router


def _run_document(
    image_input: Any,
    language: str = "en",
    policy: OCRRequestPolicy | None = None,
) -> OCRResult:
    router = get_ocr_router()
    return router.extract_document(image_input, language=language, policy=policy)


def extract_document_from_bytes(
    image_bytes: bytes,
    language: str = "en",
    *,
    policy: OCRRequestPolicy | None = None,
) -> dict[str, Any]:
    return _run_document(io.BytesIO(image_bytes), language, policy=policy).to_document_dict()


def extract_document_from_pil(
    pil_image: Any,
    language: str = "en",
    *,
    policy: OCRRequestPolicy | None = None,
) -> dict[str, Any]:
    return _run_document(pil_image, language, policy=policy).to_document_dict()


def extract_text_from_bytes(
    image_bytes: bytes,
    language: str = "en",
    *,
    policy: OCRRequestPolicy | None = None,
) -> str:
    return extract_document_from_bytes(image_bytes, language, policy=policy)["text"]


def extract_text_from_pil(
    pil_image: Any,
    language: str = "en",
    *,
    policy: OCRRequestPolicy | None = None,
) -> str:
    return extract_document_from_pil(pil_image, language, policy=policy)["text"]
