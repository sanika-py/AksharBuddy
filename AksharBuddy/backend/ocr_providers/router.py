"""Hybrid OCR router enforcing explicit cloud consent, quota caps, and local failover.

Routing policy:
1. Default is ALWAYS local offline OCR (cloud_consent defaults to False).
2. Cloud OCR is attempted ONLY when global provider is 'ocrspace', API key is
   configured, explicit per-request cloud_consent=True is supplied, per-job
   cloud page budget and persistent quota allow, and job deadline has not expired.
3. Engine 3 is never auto-invoked on Engine 2 failures or fabricated confidence;
   it runs only when OCRSPACE_ENABLE_ENGINE3=true AND mode='advanced' is explicitly
   requested.
4. Eligible cloud failures (network/timeout/429/401/403/5xx/malformed/size-cap/
   empty-cloud-text) fall back cleanly to local OCR with a safe warning.
5. Invalid uploads (corrupt/unsupported) and user cancellations propagate
   immediately without wasting cloud quota or masking cancellation.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
import time
from typing import Any

from modules.performance import report

from .base import (
    OCRCancelledError,
    OCRError,
    OCRInvalidInputError,
    OCRNoTextError,
    OCRProvider,
    OCRQuotaExceededError,
    OCRResult,
    OCRTimeoutError,
)
from .config import OCRConfig
from .local_provider import LocalOCRProvider
from .ocrspace_provider import OCRSpaceProvider
from .quota import DEFAULT_COOLDOWN_SECONDS, OCRQuotaLedger


_LOGGER = logging.getLogger(__name__)
VALID_MODES = ("standard", "advanced")


@dataclass(frozen=True)
class OCRRequestPolicy:
    """Explicit per-request OCR routing policy passed safely into worker threads."""

    cloud_consent: bool = False
    mode: str = "standard"
    filename: str | None = None
    deadline_monotonic: float | None = None
    cloud_pages_used_in_job: int = 0
    cooldown_seconds: float = DEFAULT_COOLDOWN_SECONDS


def _report_or_cancel(stage: str, **details: Any) -> None:
    """Invoke progress callback and translate cancellation RuntimeError cleanly."""
    try:
        report(stage, **details)
    except OCRCancelledError:
        raise
    except RuntimeError as exc:
        if "cancelled" in str(exc).lower():
            raise OCRCancelledError(str(exc)) from exc
        raise


class HybridOCRRouter:
    """Coordinates cloud OCR submission, persistent quota guards, and local failover."""

    def __init__(
        self,
        config: OCRConfig,
        *,
        local_provider: OCRProvider | None = None,
        cloud_provider: OCRProvider | None = None,
        quota_ledger: OCRQuotaLedger | None = None,
    ) -> None:
        self.config = config
        self.local_provider = local_provider or LocalOCRProvider(
            pipeline=config.ocr_pipeline
        )
        if config.ocr_pipeline == "layout_v1":
            self.cloud_provider = None
        else:
            self.cloud_provider = (
                cloud_provider
                if cloud_provider is not None
                else (OCRSpaceProvider(config) if config.is_cloud_configured else None)
            )
        self.quota_ledger = quota_ledger

    def _select_cloud_engine(
        self, policy: OCRRequestPolicy
    ) -> tuple[str, list[str]]:
        warnings: list[str] = []
        mode = (policy.mode or "standard").strip().lower()
        if mode not in VALID_MODES:
            mode = "standard"

        if mode == "advanced":
            if self.config.ocrspace_enable_engine3:
                return "3", warnings
            warnings.append(
                "Advanced cloud OCR mode is disabled on this server; using standard cloud OCR."
            )
            return "2", warnings

        if self.config.ocrspace_engine == "3" and self.config.ocrspace_enable_engine3:
            return "3", warnings
        return "2", warnings

    def _run_local(
        self,
        image_input: Any,
        language: str,
        *,
        deadline_monotonic: float | None = None,
        fallback_used: bool = False,
        warnings: list[str] | None = None,
    ) -> OCRResult:
        _report_or_cancel("Reading locally on laptop")
        options = {"deadline_monotonic": deadline_monotonic} if self.config.ocr_pipeline == "layout_v1" else {}
        result = self.local_provider.extract_document(image_input, language=language, **options)
        _report_or_cancel("Local OCR complete")
        merged_warnings = list(warnings or []) + list(result.warnings)
        return OCRResult(
            text=result.text,
            detections=result.detections,
            structure=result.structure,
            provider=result.provider,
            engine=result.engine,
            warnings=merged_warnings,
            fallback_used=fallback_used,
            raw_text=result.raw_text,
        )

    def extract_document(
        self,
        image_input: Any,
        language: str = "en",
        *,
        policy: OCRRequestPolicy | None = None,
    ) -> OCRResult:
        """Route an image/page safely according to server config, consent, and quota."""
        req = policy or OCRRequestPolicy()
        _report_or_cancel("Preparing image for OCR")

        # ── Fast path: stay 100% local unless legacy pipeline + server + user enable cloud ──
        if (
            self.config.ocr_pipeline == "layout_v1"
            or not req.cloud_consent
            or self.config.provider != "ocrspace"
        ):
            return self._run_local(image_input, language, deadline_monotonic=req.deadline_monotonic)

        fallback_warnings: list[str] = []

        if not self.config.is_cloud_configured or self.cloud_provider is None:
            fallback_warnings.append(
                "Cloud OCR is not configured on this laptop; used local offline OCR instead."
            )
            return self._run_local(
                image_input,
                language,
                fallback_used=True,
                warnings=fallback_warnings,
            )

        if req.cloud_pages_used_in_job >= self.config.ocrspace_max_cloud_pages_per_job:
            fallback_warnings.append(
                "Cloud page limit for this document was reached; remaining pages used local offline OCR."
            )
            return self._run_local(
                image_input,
                language,
                fallback_used=True,
                warnings=fallback_warnings,
            )

        if req.deadline_monotonic is not None and (
            req.deadline_monotonic - time.monotonic() <= 0.1
        ):
            raise OCRTimeoutError(
                "Document processing time limit was reached."
            )

        chosen_engine, engine_warnings = self._select_cloud_engine(req)
        fallback_warnings.extend(engine_warnings)

        # ── Atomic pre-submission quota reservation ───────────────────────────
        _report_or_cancel("Checking cloud OCR budget")
        if self.quota_ledger is not None:
            try:
                self.quota_ledger.reserve(chosen_engine)
            except OCRQuotaExceededError as exc:
                _LOGGER.info(
                    "provider=ocrspace engine=%s event=quota_denied reason=%s",
                    chosen_engine,
                    str(exc),
                )
                fallback_warnings.append(
                    "Cloud OCR budget or cooldown limit was reached; used local offline OCR instead."
                )
                return self._run_local(
                    image_input,
                    language,
                    fallback_used=True,
                    warnings=fallback_warnings,
                )

        # ── Submit to cloud OCR provider ──────────────────────────────────────
        stream_pos = (
            image_input.tell()
            if hasattr(image_input, "tell") and hasattr(image_input, "seek")
            else None
        )
        _report_or_cancel("Running cloud OCR")
        try:
            cloud_result = self.cloud_provider.extract_document(
                image_input,
                language=language,
                filename=req.filename,
                engine=chosen_engine,
                deadline_monotonic=req.deadline_monotonic,
            )
            # Disregard completed remote response if user cancelled while in-flight
            _report_or_cancel("Cloud OCR complete")
            if engine_warnings:
                cloud_result.warnings = list(engine_warnings) + list(cloud_result.warnings)
            return cloud_result
        except OCRCancelledError:
            raise
        except OCRInvalidInputError:
            # Corrupt/unsupported uploads must fail fast rather than fall back.
            raise
        except OCRQuotaExceededError:
            if self.quota_ledger is not None:
                self.quota_ledger.record_rate_limit_cooldown(req.cooldown_seconds)
            fallback_warnings.append(
                "Cloud OCR rate limit was reached; used local offline OCR instead."
            )
            cloud_err: OCRError | None = None
        except OCRNoTextError as exc:
            # Confirm with local OCR before concluding page is blank/unreadable.
            cloud_err = exc
        except OCRError as exc:
            if not exc.fallback_eligible:
                raise
            fallback_warnings.append(
                "Cloud OCR was unavailable; used local offline OCR instead."
            )
            cloud_err = exc

        # ── Bounded failover to local OCR ─────────────────────────────────────
        if stream_pos is not None:
            image_input.seek(stream_pos)
        _report_or_cancel("Falling back to local OCR")
        if req.deadline_monotonic is not None and (
            req.deadline_monotonic - time.monotonic() <= 0.1
        ):
            raise OCRTimeoutError(
                "Document processing time limit was reached before local fallback could complete."
            )

        try:
            local_result = self._run_local(
                image_input,
                language,
                fallback_used=True,
                warnings=fallback_warnings,
            )
        except OCRCancelledError:
            raise
        except OCRError as local_exc:
            # Both cloud and local failed -> report clear error, never false success.
            raise local_exc from cloud_err

        if not local_result.text.strip() and isinstance(cloud_err, OCRNoTextError):
            raise OCRNoTextError("No text could be detected in this image.")

        return local_result
