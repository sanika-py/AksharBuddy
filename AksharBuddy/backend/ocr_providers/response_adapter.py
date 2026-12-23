"""Normalize OCR.space Engine 2/3 responses into AksharBuddy's document schema.

Preserves immutable raw ``ParsedText`` evidence, validates word-box coordinates
against the exact submitted image dimensions, reuses AksharBuddy's existing
``analyze_structure`` + table-grid detection for verified Engine 2 overlays,
parses Engine 3 Markdown tables/headings deterministically, and falls back to
safe plain text with a warning whenever structural layout risks losing words.
"""

from __future__ import annotations

from collections import Counter
import io
import math
import re
from typing import Any
import unicodedata

import cv2
import numpy as np
from PIL import Image

from input_processing.structure_analyzer import analyze_structure, render_structure
from modules.ocr import _detect_table_grid

from .base import OCRResult
from .image_preparation import PreparedImage
from .ocrspace_provider import OCRSpaceRawResponse


MAX_MARKDOWN_LINES = 2000
MAX_TABLE_COLUMNS = 30
MAX_TABLE_ROWS = 500
_TABLE_SEPARATOR_RE = re.compile(r"^\|?[\s:\-|]+\|?$")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")


def normalize_parsed_text(raw_text: str) -> str:
    """Normalize line endings while preserving words, punctuation, and Unicode."""
    normalized = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in normalized.split("\n")]
    return "\n".join(lines).strip()


def _to_finite_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None
    return numeric if math.isfinite(numeric) else None


def normalize_overlay_detections(
    text_overlay: dict[str, Any] | None,
    *,
    image_width: int,
    image_height: int,
) -> tuple[list[dict[str, Any]], bool]:
    """Convert OCR.space TextOverlay into AksharBuddy's word detection schema.

    Returns ``(detections, had_invalid_geometry)``.
    Never fabricates confidence scores (always ``None``) or coordinates.
    """
    if not isinstance(text_overlay, dict):
        return [], False
    lines = text_overlay.get("Lines")
    if not isinstance(lines, list) or not lines:
        return [], False

    x_tol = max(4.0, image_width * 0.02)
    y_tol = max(4.0, image_height * 0.02)
    detections: list[dict[str, Any]] = []
    had_invalid = False
    order = 0

    for line_idx, line in enumerate(lines):
        if not isinstance(line, dict):
            had_invalid = True
            continue
        words = line.get("Words")
        if not isinstance(words, list):
            had_invalid = True
            continue
        for word_idx, word in enumerate(words):
            if not isinstance(word, dict):
                had_invalid = True
                continue
            text = str(word.get("WordText") or "").strip()
            if not text:
                continue
            left = _to_finite_float(word.get("Left"))
            top = _to_finite_float(word.get("Top"))
            width = _to_finite_float(word.get("Width"))
            height = _to_finite_float(word.get("Height"))
            if (
                left is None
                or top is None
                or width is None
                or height is None
                or left < -x_tol
                or top < -y_tol
                or width <= 0
                or height <= 0
                or (left + width) > (image_width + x_tol)
                or (top + height) > (image_height + y_tol)
            ):
                had_invalid = True
                continue

            clamped_left = max(0, int(round(left)))
            clamped_top = max(0, int(round(top)))
            clamped_width = max(1, min(image_width - clamped_left, int(round(width))))
            clamped_height = max(1, min(image_height - clamped_top, int(round(height))))

            detections.append(
                {
                    "text": text,
                    "left": clamped_left,
                    "top": clamped_top,
                    "width": clamped_width,
                    "height": clamped_height,
                    "lineKey": [0, line_idx],
                    "order": order,
                    "confidence": None,
                }
            )
            order += 1

    return detections, had_invalid


def _detect_grid_on_submitted_image(prepared: PreparedImage) -> dict[str, Any] | None:
    """Run existing table-grid detection on the identical submitted RGB image."""
    try:
        with Image.open(io.BytesIO(prepared.data)) as img:
            rgb = np.asarray(img.convert("RGB"))
        if rgb.shape[:2] != (prepared.submitted_height, prepared.submitted_width):
            return None
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        grid = _detect_table_grid(gray)
        if not grid:
            return None
        return {"xLines": grid["xLines"], "yLines": grid["yLines"]}
    except Exception:
        return None


def _content_tokens(text: str) -> Counter[str]:
    """Tokenize NFC-normalized alphanumeric/Indic words for word-loss safety checks."""
    nfc = unicodedata.normalize("NFC", text).casefold()
    # Keep letters, combining marks, and digits; split on whitespace and separators.
    cleaned = "".join(
        ch if unicodedata.category(ch)[0] in ("L", "M", "N") else " "
        for ch in nfc
    )
    return Counter(tok for tok in cleaned.split() if tok)


def _preserves_raw_words(raw_text: str, canonical_text: str) -> bool:
    """Return True only if canonical text retains every word/number from raw OCR."""
    raw_counts = _content_tokens(raw_text)
    if not raw_counts:
        return True
    canon_counts = _content_tokens(canonical_text)
    for token, count in raw_counts.items():
        if canon_counts.get(token, 0) < count:
            return False
    return True


def _split_markdown_table_row(line: str) -> list[str]:
    trimmed = line.strip()
    if trimmed.startswith("|"):
        trimmed = trimmed[1:]
    if trimmed.endswith("|"):
        trimmed = trimmed[:-1]
    return [cell.strip() for cell in trimmed.split("|")]


def _is_markdown_table_separator(line: str, expected_cols: int) -> bool:
    trimmed = line.strip()
    if "|" not in trimmed or "-" not in trimmed or not _TABLE_SEPARATOR_RE.match(trimmed):
        return False
    cells = _split_markdown_table_row(trimmed)
    if len(cells) != expected_cols:
        return False
    return all(bool(re.match(r"^:?-{1,}:?$", cell)) for cell in cells)


def parse_engine3_markdown(raw_text: str) -> tuple[dict[str, Any] | None, list[str]]:
    """Deterministically parse Engine 3 Markdown headings and GFM tables.

    Returns ``(structure_dict_or_none, warnings)``.
    Never treats markup as executable HTML and preserves empty table cells.
    """
    warnings: list[str] = []
    lines = normalize_parsed_text(raw_text).split("\n")
    if len(lines) > MAX_MARKDOWN_LINES:
        warnings.append("Document exceeded Markdown layout limit; showing plain text.")
        return None, warnings

    has_markdown_signal = False
    blocks: list[dict[str, Any]] = []
    paragraph_lines: list[str] = []
    current_section: dict[str, Any] | None = None

    def flush_paragraph() -> None:
        nonlocal paragraph_lines
        if paragraph_lines:
            blocks.append({"type": "paragraph", "text": "\n".join(paragraph_lines)})
            paragraph_lines = []

    def flush_section() -> None:
        nonlocal current_section
        if current_section is not None:
            if current_section["lines"]:
                blocks.append(current_section)
            else:
                blocks.append({"type": "paragraph", "text": current_section["title"]})
            current_section = None

    idx = 0
    n = len(lines)
    while idx < n:
        line = lines[idx]
        stripped = line.strip()

        if not stripped:
            flush_paragraph()
            idx += 1
            continue

        # 1. Check for GFM Markdown table (header + separator row)
        if "|" in stripped and idx + 1 < n:
            headers = _split_markdown_table_row(stripped)
            if (
                2 <= len(headers) <= MAX_TABLE_COLUMNS
                and _is_markdown_table_separator(lines[idx + 1], len(headers))
            ):
                has_markdown_signal = True
                flush_paragraph()
                flush_section()
                rows: list[list[str]] = []
                cursor = idx + 2
                malformed_table = False
                while cursor < n and lines[cursor].strip() and "|" in lines[cursor]:
                    if len(rows) >= MAX_TABLE_ROWS:
                        malformed_table = True
                        break
                    cells = _split_markdown_table_row(lines[cursor])
                    if len(cells) > len(headers):
                        malformed_table = True
                        break
                    if len(cells) < len(headers):
                        cells.extend([""] * (len(headers) - len(cells)))
                    rows.append(cells)
                    cursor += 1
                if malformed_table:
                    warnings.append(
                        "Complex table layout could not be preserved safely; showing plain text."
                    )
                    return None, warnings
                blocks.append(
                    {
                        "type": "table",
                        "headers": headers,
                        "rows": rows,
                        "columnCount": len(headers),
                        "hasEmptyCells": any(
                            cell == "" for row in [headers, *rows] for cell in row
                        ),
                        "headerText": " ".join(headers).lower(),
                    }
                )
                idx = cursor
                continue

        # 2. Check for ATX Markdown heading (# Title)
        heading_match = _HEADING_RE.match(stripped)
        if heading_match:
            has_markdown_signal = True
            flush_paragraph()
            flush_section()
            current_section = {
                "type": "section",
                "title": heading_match.group(2).strip(),
                "lines": [],
            }
            idx += 1
            continue

        # 3. Body text line
        if current_section is not None:
            current_section["lines"].append(stripped)
        else:
            paragraph_lines.append(stripped)
        idx += 1

    flush_paragraph()
    flush_section()

    if not has_markdown_signal or not blocks:
        return None, warnings

    return {"type": "document", "blocks": blocks}, warnings


def _plain_paragraph_structure(text: str) -> dict[str, Any]:
    return {
        "type": "document",
        "blocks": [{"type": "paragraph", "text": text}],
    }


def adapt_ocrspace_response(raw: OCRSpaceRawResponse) -> OCRResult:
    """Convert a validated OCRSpaceRawResponse into AksharBuddy's OCRResult."""
    normalized_raw = normalize_parsed_text(raw.parsed_text)
    warnings = list(raw.warnings)
    engine_label = f"engine{raw.engine}"

    # ── Engine 3: prefer deterministic Markdown parser over line-level overlay ──
    if raw.engine == "3":
        structure, md_warnings = parse_engine3_markdown(normalized_raw)
        warnings.extend(md_warnings)
        if structure is not None:
            canonical = render_structure(structure)
            if canonical and _preserves_raw_words(normalized_raw, canonical):
                return OCRResult(
                    text=canonical,
                    detections=[],
                    structure=structure,
                    provider="ocrspace",
                    engine=engine_label,
                    warnings=warnings,
                    fallback_used=False,
                    raw_text=raw.parsed_text,
                )
            warnings.append(
                "Layout structure was simplified to plain text to keep all extracted words."
            )
        return OCRResult(
            text=normalized_raw,
            detections=[],
            structure=_plain_paragraph_structure(normalized_raw),
            provider="ocrspace",
            engine=engine_label,
            warnings=warnings,
            fallback_used=False,
            raw_text=raw.parsed_text,
        )

    # ── Engine 2: validate word geometry, run grid detection + analyze_structure ──
    detections, had_invalid_geo = normalize_overlay_detections(
        raw.text_overlay,
        image_width=raw.prepared_image.submitted_width,
        image_height=raw.prepared_image.submitted_height,
    )

    if had_invalid_geo and not detections:
        warnings.append(
            "Word positions from cloud OCR were invalid; showing extracted text as plain text."
        )
        return OCRResult(
            text=normalized_raw,
            detections=[],
            structure=_plain_paragraph_structure(normalized_raw),
            provider="ocrspace",
            engine=engine_label,
            warnings=warnings,
            fallback_used=False,
            raw_text=raw.parsed_text,
        )

    if not detections:
        return OCRResult(
            text=normalized_raw,
            detections=[],
            structure=_plain_paragraph_structure(normalized_raw),
            provider="ocrspace",
            engine=engine_label,
            warnings=warnings,
            fallback_used=False,
            raw_text=raw.parsed_text,
        )

    if had_invalid_geo:
        warnings.append(
            "Some word positions were outside image bounds; verify layout carefully."
        )

    grid = _detect_grid_on_submitted_image(raw.prepared_image)
    structure = analyze_structure(
        raw.prepared_image.submitted_shape,
        detections,
        grid,
        normalized_raw,
    )
    canonical = render_structure(structure) or normalized_raw

    if not _preserves_raw_words(normalized_raw, canonical):
        warnings.append(
            "Layout structure was simplified to plain text to keep all extracted words."
        )
        return OCRResult(
            text=normalized_raw,
            detections=detections,
            structure=_plain_paragraph_structure(normalized_raw),
            provider="ocrspace",
            engine=engine_label,
            warnings=warnings,
            fallback_used=False,
            raw_text=raw.parsed_text,
        )

    return OCRResult(
        text=canonical,
        detections=detections,
        structure=structure,
        provider="ocrspace",
        engine=engine_label,
        warnings=warnings,
        fallback_used=False,
        raw_text=raw.parsed_text,
    )
