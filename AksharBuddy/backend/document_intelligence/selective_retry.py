"""Bounded selective crop retry engine for AksharBuddy layout_v1 offline OCR.

Retries only text-like regions with missing boxes or low Tesseract confidence
(handling -1 separately), bounded by max_crops (default 8), 1 alternative per
crop, remaining job deadline, and cancellation checks between regions.
"""

from __future__ import annotations

from dataclasses import dataclass
import time
from typing import Any, Callable, Mapping, Sequence

import cv2
import numpy as np
import pytesseract

from modules.performance import report
from ocr_providers.base import OCRCancelledError, OCRProviderUnavailableError, OCRTimeoutError

from .image_quality import enhance_uncertain_crop, map_crop_detection_to_page


DEFAULT_MAX_CROPS = 8
LOW_CONFIDENCE_THRESHOLD = 55.0
MIN_REGION_INK_RATIO = 0.008
MAX_REGION_INK_RATIO = 0.65

_REQUIRED_TESSERACT_PACK = {
    "en": "eng",
    "hi": "hin",
    "mr": "mar",
}


@dataclass(frozen=True)
class RetryRegion:
    left: int
    top: int
    width: int
    height: int
    reason: str  # "missing_text_region" | "low_confidence"


@dataclass(frozen=True)
class RetryOutcome:
    detections: list[dict[str, Any]]
    crops_attempted: int
    crops_improved: int
    skipped_reason: str | None = None


def verify_tesseract_language_pack(
    language: str,
    *,
    installed_langs: Sequence[str] | None = None,
) -> str:
    """Verify explicit language pack availability; never substitute English for Marathi/Hindi."""
    lang = (language or "en").strip().lower()
    required = _REQUIRED_TESSERACT_PACK.get(lang, "eng")
    if installed_langs is None:
        try:
            installed = set(pytesseract.get_languages(config=""))
        except Exception as exc:
            raise OCRProviderUnavailableError(
                "Local Tesseract OCR is not installed or language packs could not be checked."
            ) from exc
    else:
        installed = {str(item).strip().lower() for item in installed_langs}

    if required not in installed:
        raise OCRProviderUnavailableError(
            f"Required Tesseract language pack '{required}' for language '{lang}' is not installed."
        )

    if lang == "hi":
        return "hin+eng" if "eng" in installed else "hin"
    if lang == "mr":
        return "mar+eng" if "eng" in installed else "mar"
    return "eng"


def _check_cancel_and_budget(deadline_monotonic: float | None) -> float:
    """Check job cancellation and return remaining timeout seconds (clamped to (0.25, 45])."""
    try:
        report("Checking uncertain regions")
    except OCRCancelledError:
        raise
    except RuntimeError as exc:
        if "cancelled" in str(exc).lower():
            raise OCRCancelledError(str(exc)) from exc
        raise

    if deadline_monotonic is None:
        return 45.0
    remaining = deadline_monotonic - time.monotonic()
    if remaining <= 0.25:
        raise OCRTimeoutError("OCR job deadline reached before crop retry completed.")
    return float(min(45.0, remaining))


def _box_iou(a: Mapping[str, Any], b: Mapping[str, Any]) -> float:
    ax1, ay1 = int(a["left"]), int(a["top"])
    ax2, ay2 = ax1 + max(1, int(a["width"])), ay1 + max(1, int(a["height"]))
    bx1, by1 = int(b["left"]), int(b["top"])
    bx2, by2 = bx1 + max(1, int(b["width"])), by1 + max(1, int(b["height"]))
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)
    if inter <= 0:
        return 0.0
    union = (ax2 - ax1) * (ay2 - ay1) + (bx2 - bx1) * (by2 - by1) - inter
    return inter / max(1, union)


def _is_low_confidence_tesseract(det: Mapping[str, Any]) -> bool:
    """Handle Tesseract -1 (non-word/layout) separately from genuine low confidence."""
    conf = float(det.get("confidence", -1.0))
    if conf < 0:
        return False
    return conf < LOW_CONFIDENCE_THRESHOLD


def find_uncertain_regions(
    gray: np.ndarray,
    detections: Sequence[Mapping[str, Any]],
    *,
    max_crops: int = DEFAULT_MAX_CROPS,
) -> list[RetryRegion]:
    """Identify text-like regions that were missed or read with low confidence.

    Clean pages with high-confidence detections covering all text-like bands
    produce an empty list (0 retries).
    """
    if float(np.std(gray)) <= 5.0 or max_crops <= 0:
        return []

    h, w = gray.shape[:2]
    regions: list[RetryRegion] = []

    # 1. Low-confidence detected words (excluding Tesseract -1).
    for det in detections:
        if _is_low_confidence_tesseract(det):
            pad = 8
            left = max(0, int(det["left"]) - pad)
            top = max(0, int(det["top"]) - pad)
            right = min(w, int(det["left"]) + int(det["width"]) + pad)
            bottom = min(h, int(det["top"]) + int(det["height"]) + pad)
            if right - left >= 10 and bottom - top >= 10:
                regions.append(
                    RetryRegion(
                        left=left,
                        top=top,
                        width=right - left,
                        height=bottom - top,
                        reason="low_confidence",
                    )
                )

    # 2. Text-like ink bands with zero overlapping detections.
    _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (max(15, w // 40), 3))
    dilated = cv2.dilate(binary, kernel, iterations=1)
    num_labels, _labels, stats, _centroids = cv2.connectedComponentsWithStats(dilated)

    for label in range(1, num_labels):
        rx = int(stats[label, cv2.CC_STAT_LEFT])
        ry = int(stats[label, cv2.CC_STAT_TOP])
        rw = int(stats[label, cv2.CC_STAT_WIDTH])
        rh = int(stats[label, cv2.CC_STAT_HEIGHT])
        if rw < 18 or rh < 8 or rh > h * 0.45:
            continue
        # Ignore thin decorative rules.
        if rw > w * 0.6 and rh < 6:
            continue
        patch_ink = binary[ry : ry + rh, rx : rx + rw]
        ink_ratio = float(np.count_nonzero(patch_ink)) / float(max(1, rw * rh))
        if not (MIN_REGION_INK_RATIO <= ink_ratio <= MAX_REGION_INK_RATIO):
            continue

        cand_box = {"left": rx, "top": ry, "width": rw, "height": rh}
        covered = any(_box_iou(cand_box, det) > 0.05 for det in detections)
        if not covered:
            pad = 8
            left = max(0, rx - pad)
            top = max(0, ry - pad)
            right = min(w, rx + rw + pad)
            bottom = min(h, ry + rh + pad)
            regions.append(
                RetryRegion(
                    left=left,
                    top=top,
                    width=right - left,
                    height=bottom - top,
                    reason="missing_text_region",
                )
            )

    # Deduplicate overlapping candidate regions and cap at max_crops.
    deduped: list[RetryRegion] = []
    for region in regions:
        r_box = {
            "left": region.left,
            "top": region.top,
            "width": region.width,
            "height": region.height,
        }
        if any(
            _box_iou(
                r_box,
                {"left": d.left, "top": d.top, "width": d.width, "height": d.height},
            )
            > 0.40
            for d in deduped
        ):
            continue
        deduped.append(region)
        if len(deduped) >= max_crops:
            break

    return deduped


def run_selective_crop_retries(
    gray: np.ndarray,
    first_pass_detections: Sequence[Mapping[str, Any]],
    language: str,
    *,
    source=None,
    recognize_crop_fn: Callable[[np.ndarray, str, int, float], list[dict[str, Any]]],
    max_crops: int = DEFAULT_MAX_CROPS,
    deadline_monotonic: float | None = None,
) -> RetryOutcome:
    """Retry only uncertain regions with at most 1 enhanced alternative per crop."""
    merged = [dict(d) for d in first_pass_detections]
    if float(np.std(gray)) <= 5.0:
        return RetryOutcome(
            detections=merged,
            crops_attempted=0,
            crops_improved=0,
            skipped_reason="blank_page",
        )

    regions = find_uncertain_regions(gray, merged, max_crops=max_crops)
    if not regions:
        return RetryOutcome(
            detections=merged,
            crops_attempted=0,
            crops_improved=0,
            skipped_reason="clean_page",
        )

    attempted = 0
    improved = 0
    next_order = max((int(d.get("order", 0)) for d in merged), default=-1) + 1

    for region in regions:
        timeout_sec = _check_cancel_and_budget(deadline_monotonic)
        crop = gray[
            region.top : region.top + region.height,
            region.left : region.left + region.width,
        ]
        if crop.size == 0:
            continue
        pixels, ratio = source.crop(crop, region.left, region.top) if source else (crop, 1.)
        enhanced, scale = enhance_uncertain_crop(pixels)
        scale *= ratio
        psm = 7 if region.height <= 45 else 6
        attempted += 1
        retry_dets = recognize_crop_fn(enhanced, language, psm, timeout_sec)
        if not retry_dets:
            continue

        mapped = [
            map_crop_detection_to_page(
                det,
                crop_left=region.left,
                crop_top=region.top,
                scale=scale,
            )
            for det in retry_dets
            if str(det.get("text") or "").strip()
        ]
        if not mapped:
            continue

        # A padded crop may contain a neighbouring word. Never insert
        # that word a second time or replace digits based on confidence.
        mapped = [m for m in mapped if not any(
            _box_iou(m, old) > 0.35 and not _is_low_confidence_tesseract(old)
            for old in merged
        )]
        if not mapped:
            continue
        if region.reason == "missing_text_region":
            added_any = False
            for m in mapped:
                if not any(_box_iou(m, existing) > 0.35 for existing in merged):
                    m["order"] = next_order
                    next_order += 1
                    merged.append(m)
                    added_any = True
            if added_any:
                improved += 1
        elif region.reason == "low_confidence":
            # Replace only when the retry has strictly higher valid Tesseract confidence.
            overlapping_idx = [
                idx
                for idx, existing in enumerate(merged)
                if _is_low_confidence_tesseract(existing)
                and _box_iou(
                    existing,
                    {
                        "left": region.left,
                        "top": region.top,
                        "width": region.width,
                        "height": region.height,
                    },
                )
                > 0.25
            ]
            if not overlapping_idx:
                continue
            old_digits = "".join(c for i in overlapping_idx for c in merged[i]["text"] if c.isdecimal())
            if old_digits and old_digits != "".join(c for m in mapped for c in m["text"] if c.isdecimal()):
                continue
            orig_best = max(float(merged[i].get("confidence", -1.0)) for i in overlapping_idx)
            retry_valid = [float(m["confidence"]) for m in mapped if float(m["confidence"]) >= 0]
            if retry_valid and max(retry_valid) > orig_best + 5.0:
                for idx in sorted(overlapping_idx, reverse=True):
                    merged.pop(idx)
                for m in mapped:
                    m["order"] = next_order
                    next_order += 1
                    merged.append(m)
                improved += 1

    return RetryOutcome(
        detections=merged,
        crops_attempted=attempted,
        crops_improved=improved,
    )
