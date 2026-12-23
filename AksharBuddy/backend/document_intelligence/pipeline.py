"""Reversible offline layout_v1 pipeline entry point.

Runs local offline recognition, optional bounded selective crop retries,
normalizes detections through ``WordRecord``, and reconstructs layout using
``pipeline="layout_v1"`` while keeping the legacy path untouched for rollback.
"""

from __future__ import annotations

from typing import Any, Callable
import re
import time

import cv2
import numpy as np


from modules import ocr as legacy_ocr

from .image_quality import PreparedPage, prepare_page
from .ruled_table import detect_local_grids, retry_uncertain_cells
from .selective_retry import _check_cancel_and_budget, verify_tesseract_language_pack
from .selective_retry import DEFAULT_MAX_CROPS, RetryOutcome, run_selective_crop_retries
from .word_record import from_detections


def _erase_rules(gray, grid):
    if "columnCuts" in grid:
        return gray
    # Morphological candidates include letter stems. Mask only the
    # validated rule coordinates, never every long stroke on the page.
    horizontal = np.zeros_like(gray)
    vertical = np.zeros_like(gray)
    for region in grid["regions"]:
        x1, y1, x2, y2 = region["bbox"]
        for x in region["xLines"]:
            cv2.line(vertical, (x, y1), (x, y2), 255, 5)
        for y in region["yLines"]:
            cv2.line(horizontal, (x1, y), (x2, y), 255, 5)
    return legacy_ocr._remove_table_lines(
        gray,
        {
            "horizontalMask": horizontal & grid["horizontalMask"],
            "verticalMask": vertical & grid["verticalMask"],
        },
    )


def _article_bands(gray):
    """Detect dense parallel text bands below a possible spanning masthead."""
    h, w = gray.shape
    if min(h, w) < 250:
        return None
    ink = gray < 180
    # Require several persistent gutters and dense text on both sides.
    for start in (0, h // 6, h // 3, h // 2):
        body = ink[start : int(h * 0.94)]
        spaces = body.mean(axis=0) < 0.025
        runs = np.flatnonzero(np.diff(np.r_[0, spaces, 0])).reshape(-1, 2)
        cuts = [
            int((a + b) // 2)
            for a, b in runs
            if 0.10 * w < a and b < 0.90 * w and 0.014 * w <= b - a < 0.12 * w
        ]
        edges = [0, *cuts, w]
        if not 2 <= len(cuts) <= 5 or min(np.diff(edges)) < 0.11 * w:
            continue
        if not all(
            0.09 < body[:, a:b].mean() < 0.50 and (body[:, a:b].mean(axis=1) > 0.04).mean() > 0.52
            for a, b in zip(edges, edges[1:])
        ):
            continue
        # Find a horizontal break below any content spanning a gutter.
        crossing = np.flatnonzero(ink[:start, cuts].any(axis=1))
        top = int(crossing[-1]) + 1 if crossing.size else 0
        if top:
            band = ink[top : top + max(4, h // 24)].mean(axis=1)
            top += int(band.argmin())
        return {"bodyTop": top, "columnCuts": edges}
    return None


def _read_bands(image, plan, run_first, language, scale):
    top = plan["bodyTop"] * scale
    edges = [x * scale for x in plan["columnCuts"]]
    regions = [(left, top, right, image.shape[0]) for left, right in zip(edges, edges[1:])]
    if top:
        regions.insert(0, (0, 0, image.shape[1], top))
    words = []
    for i, (left, y, right, bottom) in enumerate(regions):
        for word in run_first(image[y:bottom, left:right], language, 6):
            word.update(
                left=word["left"] + left,
                top=word["top"] + y,
                lineKey=(i, word["lineKey"]),
                order=len(words),
            )
            words.append(word)
    return words


def _menu_pass(page, detections, language, run_first, scale):
    """Compare a photo-suppressed copy only for illustrated price lists."""

    def prices(words):
        return sum(bool(re.fullmatch(r"[$₹]\d+[.,]\d{2}", w["text"])) for w in words)

    original = prices(detections)
    if original < 3 or language != "en":
        return None
    color = np.ptp(page.working_rgb, axis=2) > 55
    if color.mean() < 0.04:
        return None
    muted = page.gray.copy()
    mask = cv2.dilate(color.astype("uint8"), np.ones((5, 5), np.uint8))
    muted[(mask > 0) | (muted < 40)] = 235
    view = cv2.resize(muted, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    alternative = run_first(view, language, 6)
    if prices(alternative) < original or (
        prices(alternative) == original
        and sum(w["confidence"] < 35 for w in alternative)
        >= sum(w["confidence"] < 35 for w in detections)
    ):
        return None
    # Retain large, confident title words outside the item rows.
    top = min(w["top"] for w in alternative if prices([w]))
    titles = [
        w
        for w in detections
        if w["top"] + w["height"] < top and w["confidence"] >= 85 and w["text"].isalpha()
    ]
    rows = [
        w
        for w in alternative
        if w["top"] >= top - w["height"] / 2
        and (any(c.isalnum() for c in w["text"]) or w["text"] in ("$", "₹"))
    ]
    return titles + rows


def recognize_with_selective_retries(
    page: PreparedPage,
    language: str = "en",
    *,
    first_pass_fn: Callable[..., list[dict[str, Any]]] | None = None,
    crop_recognize_fn: Callable[..., list[dict[str, Any]]] | None = None,
    max_crops: int = DEFAULT_MAX_CROPS,
    deadline_monotonic: float | None = None,
) -> RetryOutcome:
    """Run reusable first pass plus bounded selective crop retries on uncertain regions."""
    if page.is_blank:
        return RetryOutcome(
            detections=[],
            crops_attempted=0,
            crops_improved=0,
            skipped_reason="blank_page",
        )

    def run_first(img, lang, psm):
        if first_pass_fn:
            return first_pass_fn(img, lang, psm)
        return legacy_ocr._tesseract_detections(
            img, lang, psm=psm, timeout=_check_cancel_and_budget(deadline_monotonic)
        )

    run_crop = crop_recognize_fn or (
        lambda crop, lang, psm, timeout: legacy_ocr._tesseract_detections(
            crop, lang, psm=psm, timeout=min(timeout, _check_cancel_and_budget(deadline_monotonic))
        )
    )

    plan = (page.grid or {}).get("columnCuts")
    first_psm = 6 if page.grid else 3
    image = page.ocr_gray
    scale = 1
    if (not page.grid or plan) and max(image.shape) < 900 and first_pass_fn is None:
        # Work at a readable scale for thumbnail scans, then restore the
        # coordinate system used by grid detection and the crop recognizer.
        scale = min(3, 1800 // max(image.shape))
        image = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        first_psm = 6
    first_detections = (
        _read_bands(image, page.grid, run_first, language, scale)
        if plan
        else run_first(image, language, first_psm)
    )
    if not page.grid and first_pass_fn is None and max_crops > 0:
        menu = _menu_pass(page, first_detections, language, run_first, scale)
        if menu:
            first_detections = menu
            # Do not reintroduce decorative pixels from the unmasked page.
            max_crops = 0
    if scale != 1:
        for word in first_detections:
            for key in ("left", "top", "width", "height"):
                word[key] = max(int(key in ("width", "height")), round(word[key] / scale))

    # Tables get first claim on the shared page retry budget.
    for grid in (page.grid or {}).get("regions", []):
        first_detections, used = retry_uncertain_cells(
            page.gray,
            grid,
            first_detections,
            language,
            recognize_crop_fn=run_crop,
            max_crops=max_crops,
        )
        max_crops -= used

    return run_selective_crop_retries(
        page.ocr_gray,
        first_detections,
        language,
        recognize_crop_fn=run_crop,
        max_crops=max_crops,
        deadline_monotonic=deadline_monotonic,
    )


def extract_document_layout_v1(
    image_input: Any,
    language: str = "en",
    *,
    deadline_monotonic: float | None = None,
    max_crops: int = DEFAULT_MAX_CROPS,
) -> dict[str, Any]:
    """Run local offline OCR and layout_v1 structure reconstruction."""
    from input_processing.structure_analyzer import analyze_structure, render_structure

    if deadline_monotonic is None:
        deadline_monotonic = time.monotonic() + 45
    verify_tesseract_language_pack(language)

    def grids(gray):
        regions = detect_local_grids(gray)
        if not regions:
            return _article_bands(gray)
        return {**regions[0], "regions": regions}

    page = prepare_page(image_input, detect_grid_fn=grids, remove_lines_fn=_erase_rules)
    result = recognize_with_selective_retries(
        page, language, max_crops=max_crops, deadline_monotonic=deadline_monotonic
    )
    records = from_detections(result.detections)
    detections = [record.to_detection_dict() for record in records]
    rendered_text = legacy_ocr._render_detections(detections)
    structure = analyze_structure(
        page.gray.shape, detections, page.grid, rendered_text, pipeline="layout_v1"
    )
    return {
        "text": render_structure(structure) or rendered_text,
        "detections": detections,
        "structure": structure,
    }
