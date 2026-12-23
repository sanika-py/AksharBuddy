"""Reversible offline layout_v1 pipeline entry point.

Runs local offline recognition, optional bounded selective crop retries,
normalizes detections through ``WordRecord``, and reconstructs layout using
``pipeline="layout_v1"`` while keeping the legacy path untouched for rollback.
"""

from __future__ import annotations

from typing import Any, Callable

from input_processing.structure_analyzer import analyze_structure, render_structure
from modules import ocr as legacy_ocr

from .image_quality import PreparedPage
from .selective_retry import DEFAULT_MAX_CROPS, RetryOutcome, run_selective_crop_retries
from .word_record import from_detections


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

    run_first = first_pass_fn or (
        lambda img, lang, psm: legacy_ocr._tesseract_detections(img, lang, psm=psm)
    )
    run_crop = crop_recognize_fn or (
        lambda crop, lang, psm, timeout: legacy_ocr._tesseract_detections(
            crop, lang, psm=psm, timeout=timeout
        )
    )

    first_psm = 6 if page.grid else 3
    first_detections = run_first(page.ocr_gray, language, first_psm)

    return run_selective_crop_retries(
        page.gray,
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
    raw = legacy_ocr.extract_document(image_input, language=language)
    records = from_detections(raw.get("detections") or [])
    detections = [record.to_detection_dict() for record in records]
    rendered_text = raw.get("text") or ""

    image_shape = raw.get("imageShape")
    if image_shape is None:
        max_w = max((r.right for r in records), default=1000)
        max_h = max((r.bottom for r in records), default=500)
        image_shape = (max(1, max_h + 20), max(1, max_w + 20))

    grid = raw.get("grid")
    structure = (
        analyze_structure(
            image_shape,
            detections,
            grid,
            rendered_text,
            pipeline="layout_v1",
        )
        if detections
        else raw.get("structure")
    )
    canonical_text = render_structure(structure) or rendered_text
    return {
        "text": canonical_text,
        "detections": detections,
        "structure": structure,
    }
