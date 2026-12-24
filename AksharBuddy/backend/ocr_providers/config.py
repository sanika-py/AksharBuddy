"""Server-side OCR provider configuration with safe local-only defaults."""

from __future__ import annotations

from dataclasses import dataclass, field
import math
import os
from pathlib import Path
from typing import Any, Mapping

from dotenv import load_dotenv

from .base import OCRConfigError


VALID_PROVIDERS = ("local", "ocrspace")
VALID_OCR_PIPELINES = ("legacy", "layout_v1")
VALID_OCRSPACE_ENGINES = ("2", "3")
MAX_FREE_TIER_SAFE_BYTES = 900_000
MAX_PDF_PAGES = 100
DEFAULT_ENV_PATH = Path(__file__).resolve().parents[1] / ".env"

_TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
_FALSE_VALUES = frozenset({"0", "false", "no", "off"})


def parse_strict_bool(raw: Any, *, field_name: str, default: bool) -> bool:
    """Strictly parse boolean strings so 'false' is never truthy."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return default
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        lowered = raw.strip().lower()
        if lowered in _TRUE_VALUES:
            return True
        if lowered in _FALSE_VALUES:
            return False
    raise OCRConfigError(
        f"{field_name} must be a boolean ('true' or 'false'), got {raw!r}."
    )


def _parse_int(
    raw: Any,
    *,
    field_name: str,
    default: int,
    minimum: int,
    maximum: int | None = None,
) -> int:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return default
    if isinstance(raw, bool):
        raise OCRConfigError(f"{field_name} must be an integer.")
    try:
        value = int(str(raw).strip())
    except ValueError as exc:
        raise OCRConfigError(f"{field_name} must be an integer, got {raw!r}.") from exc
    if value < minimum:
        raise OCRConfigError(f"{field_name} must be >= {minimum}, got {value}.")
    if maximum is not None and value > maximum:
        raise OCRConfigError(f"{field_name} must be <= {maximum}, got {value}.")
    return value


def _parse_float(
    raw: Any,
    *,
    field_name: str,
    default: float,
    minimum: float,
    maximum: float | None = None,
) -> float:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return default
    if isinstance(raw, bool):
        raise OCRConfigError(f"{field_name} must be a number.")
    try:
        value = float(str(raw).strip())
    except ValueError as exc:
        raise OCRConfigError(f"{field_name} must be a number, got {raw!r}.") from exc
    if not math.isfinite(value):
        raise OCRConfigError(f"{field_name} must be finite.")
    if value < minimum:
        raise OCRConfigError(f"{field_name} must be >= {minimum}, got {value}.")
    if maximum is not None and value > maximum:
        raise OCRConfigError(f"{field_name} must be <= {maximum}, got {value}.")
    return value


@dataclass(frozen=True)
class OCRConfig:
    """Validated server-side OCR configuration.

    The API key is marked ``repr=False`` so it is never leaked in logs or tracebacks.
    """

    provider: str = "local"
    ocr_pipeline: str = "legacy"
    ocrspace_api_key: str = field(default="", repr=False)
    ocrspace_engine: str = "2"
    ocrspace_enable_engine3: bool = False
    ocrspace_max_upload_bytes: int = 900_000
    ocrspace_daily_request_budget: int = 400
    ocrspace_engine2_monthly_budget: int = 20_000
    ocrspace_engine3_monthly_budget: int = 800
    ocrspace_max_cloud_pages_per_job: int = 20
    ocrspace_connect_timeout_seconds: float = 5.0
    ocrspace_read_timeout_seconds: float = 30.0
    ocrspace_job_deadline_seconds: float = 180.0

    @property
    def is_cloud_configured(self) -> bool:
        """True when a non-empty server-side OCR.space API key is configured."""
        return bool(self.ocrspace_api_key)

    @property
    def is_cloud_enabled(self) -> bool:
        """True only when legacy pipeline AND cloud provider are enabled and configured."""
        return (
            self.ocr_pipeline == "legacy"
            and self.provider == "ocrspace"
            and self.is_cloud_configured
        )

    @property
    def cloud_configuration_error(self) -> str | None:
        """Return a sanitized error message if cloud mode is requested without a key."""
        if self.provider == "ocrspace" and not self.is_cloud_configured:
            return (
                "OCR_PROVIDER is set to 'ocrspace' but OCRSPACE_API_KEY is missing. "
                "Set OCRSPACE_API_KEY in backend/.env or switch OCR_PROVIDER=local."
            )
        return None

    def to_public_dict(self) -> dict[str, Any]:
        """Return safe diagnostics suitable for health/status output (never includes secrets)."""
        return {
            "provider": self.provider,
            "pipeline": self.ocr_pipeline,
            "localAvailable": True,
            "cloudConfigured": self.is_cloud_configured,
            "cloudEnabled": self.is_cloud_enabled,
            "engine": self.ocrspace_engine if self.provider == "ocrspace" else "tesseract",
            "engine3Enabled": self.ocrspace_enable_engine3,
            "maxUploadBytes": self.ocrspace_max_upload_bytes,
            "maxCloudPagesPerJob": self.ocrspace_max_cloud_pages_per_job,
        }


def load_ocr_config(
    environ: Mapping[str, str] | None = None,
    *,
    env_path: Path | None = None,
    strict_cloud_key: bool = True,
) -> OCRConfig:
    """Load and validate OCR configuration from environment variables.

    - Defaults to ``OCR_PROVIDER=local``.
    - Missing ``OCRSPACE_API_KEY`` with ``OCR_PROVIDER=local`` is always valid.
    - Missing ``OCRSPACE_API_KEY`` with ``OCR_PROVIDER=ocrspace`` raises
      ``OCRConfigError`` when ``strict_cloud_key=True`` so operators receive a
      clear configuration error; pass ``strict_cloud_key=False`` for soft
      runtime inspection with local fallback.
    """
    if environ is None:
        target_env = env_path if env_path is not None else DEFAULT_ENV_PATH
        if target_env.is_file():
            load_dotenv(dotenv_path=target_env, override=False)
        env_source: Mapping[str, str] = os.environ
    else:
        env_source = environ

    provider = (env_source.get("OCR_PROVIDER") or "local").strip().lower()
    if provider not in VALID_PROVIDERS:
        raise OCRConfigError(
            f"Unsupported OCR_PROVIDER {provider!r}. Choose one of: {', '.join(VALID_PROVIDERS)}."
        )

    default_pipeline = "layout_v1" if provider == "local" else "legacy"
    ocr_pipeline = (env_source.get("AKSHARBUDDY_OCR_PIPELINE") or default_pipeline).strip().lower()
    if ocr_pipeline not in VALID_OCR_PIPELINES:
        raise OCRConfigError(
            f"Unsupported AKSHARBUDDY_OCR_PIPELINE {ocr_pipeline!r}. "
            f"Choose one of: {', '.join(VALID_OCR_PIPELINES)}."
        )

    if ocr_pipeline == "layout_v1" and provider != "local":
        raise OCRConfigError(
            "AKSHARBUDDY_OCR_PIPELINE=layout_v1 requires OCR_PROVIDER=local. "
            "Cloud OCR providers cannot be enabled with layout_v1."
        )

    api_key = (env_source.get("OCRSPACE_API_KEY") or "").strip()

    engine = (env_source.get("OCRSPACE_ENGINE") or "2").strip()
    if engine not in VALID_OCRSPACE_ENGINES:
        raise OCRConfigError(
            f"Unsupported OCRSPACE_ENGINE {engine!r}. Choose one of: {', '.join(VALID_OCRSPACE_ENGINES)}."
        )

    enable_engine3 = parse_strict_bool(
        env_source.get("OCRSPACE_ENABLE_ENGINE3"),
        field_name="OCRSPACE_ENABLE_ENGINE3",
        default=False,
    )
    if engine == "3" and not enable_engine3:
        raise OCRConfigError(
            "OCRSPACE_ENGINE=3 requires OCRSPACE_ENABLE_ENGINE3=true."
        )

    max_upload_bytes = _parse_int(
        env_source.get("OCRSPACE_MAX_UPLOAD_BYTES"),
        field_name="OCRSPACE_MAX_UPLOAD_BYTES",
        default=900_000,
        minimum=10_000,
        maximum=MAX_FREE_TIER_SAFE_BYTES,
    )
    daily_budget = _parse_int(
        env_source.get("OCRSPACE_DAILY_REQUEST_BUDGET"),
        field_name="OCRSPACE_DAILY_REQUEST_BUDGET",
        default=400,
        minimum=0,
    )
    e2_monthly_budget = _parse_int(
        env_source.get("OCRSPACE_ENGINE2_MONTHLY_BUDGET"),
        field_name="OCRSPACE_ENGINE2_MONTHLY_BUDGET",
        default=20_000,
        minimum=0,
    )
    e3_monthly_budget = _parse_int(
        env_source.get("OCRSPACE_ENGINE3_MONTHLY_BUDGET"),
        field_name="OCRSPACE_ENGINE3_MONTHLY_BUDGET",
        default=800,
        minimum=0,
    )
    max_cloud_pages = _parse_int(
        env_source.get("OCRSPACE_MAX_CLOUD_PAGES_PER_JOB"),
        field_name="OCRSPACE_MAX_CLOUD_PAGES_PER_JOB",
        default=20,
        minimum=0,
        maximum=MAX_PDF_PAGES,
    )

    connect_timeout = _parse_float(
        env_source.get("OCRSPACE_CONNECT_TIMEOUT_SECONDS"),
        field_name="OCRSPACE_CONNECT_TIMEOUT_SECONDS",
        default=5.0,
        minimum=0.5,
        maximum=60.0,
    )
    read_timeout = _parse_float(
        env_source.get("OCRSPACE_READ_TIMEOUT_SECONDS"),
        field_name="OCRSPACE_READ_TIMEOUT_SECONDS",
        default=30.0,
        minimum=1.0,
        maximum=180.0,
    )
    job_deadline = _parse_float(
        env_source.get("OCRSPACE_JOB_DEADLINE_SECONDS"),
        field_name="OCRSPACE_JOB_DEADLINE_SECONDS",
        default=180.0,
        minimum=5.0,
        maximum=900.0,
    )
    if job_deadline < read_timeout:
        raise OCRConfigError(
            f"OCRSPACE_JOB_DEADLINE_SECONDS ({job_deadline}) must be >= "
            f"OCRSPACE_READ_TIMEOUT_SECONDS ({read_timeout})."
        )

    config = OCRConfig(
        provider=provider,
        ocr_pipeline=ocr_pipeline,
        ocrspace_api_key=api_key,
        ocrspace_engine=engine,
        ocrspace_enable_engine3=enable_engine3,
        ocrspace_max_upload_bytes=max_upload_bytes,
        ocrspace_daily_request_budget=daily_budget,
        ocrspace_engine2_monthly_budget=e2_monthly_budget,
        ocrspace_engine3_monthly_budget=e3_monthly_budget,
        ocrspace_max_cloud_pages_per_job=max_cloud_pages,
        ocrspace_connect_timeout_seconds=connect_timeout,
        ocrspace_read_timeout_seconds=read_timeout,
        ocrspace_job_deadline_seconds=job_deadline,
    )

    if strict_cloud_key and config.cloud_configuration_error is not None:
        raise OCRConfigError(config.cloud_configuration_error)

    return config
