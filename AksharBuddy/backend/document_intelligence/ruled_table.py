"""Ruled table detection and cell reconstruction for AksharBuddy layout_v1.

Detects local connected grid regions (rejecting page decorations/underlines),
builds cell rectangles before line removal, assigns words by overlap with
center/baseline tie-breakers, preserves empty cells and multiline reading
order, supports bounded cell retries, and preserves surrounding text outside
the grid.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Callable, Mapping, Sequence

import cv2
import numpy as np

from .image_quality import enhance_uncertain_crop, map_crop_detection_to_page
from .menu_parser import cluster_rows, normalize_digits_copy


_CURRENCY_OR_PERCENT_RE = re.compile(r"(?:₹|\b(?:rs\.?|inr)(?=\s|\d|$)|%|\d+[.,]\d+)", re.IGNORECASE)


@dataclass(frozen=True)
class CellRect:
    row: int
    col: int
    left: int
    top: int
    right: int
    bottom: int
    col_span: int = 1


def _group_positions(occupied: np.ndarray) -> list[int]:
    groups: list[int] = []
    start = None
    for idx, present in enumerate(occupied):
        if present and start is None:
            start = idx
        if (not present or idx == len(occupied) - 1) and start is not None:
            end = idx if present and idx == len(occupied) - 1 else idx - 1
            groups.append((start + end) // 2)
            start = None
    return groups


def detect_local_grids(gray: np.ndarray) -> list[dict[str, Any]]:
    """Detect local connected ruled table grids while rejecting underlines/decorations."""
    if gray.size == 0 or float(np.std(gray)) <= 5.0:
        return []

    h, w = gray.shape[:2]
    binary = cv2.threshold(gray, 200, 255, cv2.THRESH_BINARY_INV)[1]
    h_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (max(20, w // 25), 1))
    v_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(20, h // 20)))
    horizontal = cv2.morphologyEx(cv2.threshold(gray, 210, 255, cv2.THRESH_BINARY_INV)[1], cv2.MORPH_OPEN, h_kernel)
    vertical = cv2.morphologyEx(binary, cv2.MORPH_OPEN, v_kernel)

    combined = cv2.bitwise_or(horizontal, vertical)
    # Slightly bridge 1-2px corner gaps for damaged borders.
    bridged = cv2.dilate(combined, np.ones((3, 3), dtype=np.uint8), iterations=1)
    num_labels, _labels, stats, _centroids = cv2.connectedComponentsWithStats(bridged)

    grids: list[dict[str, Any]] = []
    for label in range(1, num_labels):
        gx = int(stats[label, cv2.CC_STAT_LEFT])
        gy = int(stats[label, cv2.CC_STAT_TOP])
        gw = int(stats[label, cv2.CC_STAT_WIDTH])
        gh = int(stats[label, cv2.CC_STAT_HEIGHT])
        if gw < 60 or gh < 40:
            continue

        sub_h = horizontal[gy : gy + gh, gx : gx + gw]
        sub_v = vertical[gy : gy + gh, gx : gx + gw]

        # Ignore nested or disconnected borders in this component's box.
        component = _labels[gy:gy+gh, gx:gx+gw] == label
        sub_h = np.where(component, sub_h, 0)
        sub_v = np.where(component, sub_v, 0)

        # Local line projections relative to the connected region (not whole page).
        y_occ = sub_h.sum(axis=1) > (gw * 255 * 0.45)
        x_occ = sub_v.sum(axis=0) > (gh * 255 * 0.35)
        y_local = _group_positions(y_occ)
        x_local = _group_positions(x_occ)

        if len(x_local) < 3 or len(y_local) < 3:
            continue

        # Repeated aligned stems can mimic a column. Require the divider
        # to reach at least two independent horizontal rules.
        x_local = [x for x in x_local if sum(
            sub_v[max(0,y-3):y+4, max(0,x-2):x+3].any() for y in y_local
        ) >= 2]
        if len(x_local) < 3:
            continue

        # A photograph or a dark background can connect broad bands of
        # ink. Thin table rules occupy only a minority of each axis.
        if (x_local[-1] - x_local[0] < 50 or y_local[-1] - y_local[0] < 32
                or x_occ.mean() > 0.25 or y_occ.mean() > 0.25):
            continue

        # Verify actual intersections inside the region (rejects standalone underlines).
        hits = 0
        for xl in x_local:
            for yl in y_local:
                ys, ye = max(0, yl - 2), min(gh, yl + 3)
                xs, xe = max(0, xl - 2), min(gw, xl + 3)
                if sub_v[ys:ye, xs:xe].any() and sub_h[ys:ye, xs:xe].any():
                    hits += 1
        if hits < max(4, int(len(x_local) * len(y_local) * 0.45)):
            continue

        x_lines = [gx + xl for xl in x_local]
        y_lines = [gy + yl for yl in y_local]
        grids.append(
            {
                "bbox": (x_lines[0], y_lines[0], x_lines[-1], y_lines[-1]),
                "xLines": x_lines,
                "yLines": y_lines,
                "horizontalMask": horizontal,
                "verticalMask": vertical,
            }
        )

    return sorted(grids, key=lambda g: (g["bbox"][1], g["bbox"][0]))


def _has_internal_vertical_rule(
    vertical_mask: np.ndarray | None,
    x_pos: int,
    y_top: int,
    y_bot: int,
) -> bool:
    if vertical_mask is None:
        return True
    h, w = vertical_mask.shape[:2]
    ys, ye = max(0, y_top + 2), min(h, y_bot - 2)
    xs, xe = max(0, x_pos - 2), min(w, x_pos + 3)
    if ye <= ys or xe <= xs:
        return True
    band = vertical_mask[ys:ye, xs:xe]
    row_hits = np.count_nonzero(band.any(axis=1))
    return (row_hits / max(1, ye - ys)) >= 0.35


def build_cell_grid(grid: Mapping[str, Any]) -> list[list[CellRect]]:
    """Build row-major cell rectangles, detecting merged spans from missing inner rules."""
    x_lines = list(grid["xLines"])
    y_lines = list(grid["yLines"])
    v_mask = grid.get("verticalMask")
    num_cols = len(x_lines) - 1
    rows: list[list[CellRect]] = []

    for r_idx in range(len(y_lines) - 1):
        y_top, y_bot = y_lines[r_idx], y_lines[r_idx + 1]
        row_cells: list[CellRect] = []
        c_idx = 0
        while c_idx < num_cols:
            span = 1
            while (
                c_idx + span < num_cols
                and not _has_internal_vertical_rule(v_mask, x_lines[c_idx + span], y_top, y_bot)
            ):
                span += 1
            row_cells.append(
                CellRect(
                    row=r_idx,
                    col=c_idx,
                    left=x_lines[c_idx],
                    top=y_top,
                    right=x_lines[c_idx + span],
                    bottom=y_bot,
                    col_span=span,
                )
            )
            c_idx += span
        rows.append(row_cells)
    return rows


def _overlap_area(word: Mapping[str, Any], cell: CellRect) -> float:
    wx1, wy1 = int(word["left"]), int(word["top"])
    wx2 = wx1 + max(1, int(word["width"]))
    wy2 = wy1 + max(1, int(word["height"]))
    ix1, iy1 = max(wx1, cell.left), max(wy1, cell.top)
    ix2, iy2 = min(wx2, cell.right), min(wy2, cell.bottom)
    return float(max(0, ix2 - ix1) * max(0, iy2 - iy1))


def _format_cell_words(words: Sequence[Mapping[str, Any]]) -> str:
    """Order multiline cell words in visual reading order (top-to-bottom, left-to-right)."""
    if not words:
        return ""
    rows = cluster_rows(words)
    return " ".join(r["text"] for r in rows if r["text"]).strip()


def _looks_like_data_row(cells: Sequence[str]) -> bool:
    """Return True if a row contains explicit currency/percentage/decimal data rather than headers."""
    non_empty = [c for c in cells if c.strip()]
    if not non_empty:
        return False
    return any(
        bool(_CURRENCY_OR_PERCENT_RE.search(normalize_digits_copy(c)))
        for c in non_empty
    )


def choose_cell_psm(crop_gray: np.ndarray) -> int:
    """Choose Tesseract PSM 7 (single line), 8 (single word), or 6 (multiline block)."""
    h, w = crop_gray.shape[:2]
    if h >= 55 and w / max(1, h) < 4.0:
        return 6
    if w / max(1, h) <= 2.4:
        return 8
    return 7


def retry_uncertain_cells(
    gray: np.ndarray,
    grid: Mapping[str, Any],
    detections: Sequence[Mapping[str, Any]],
    language: str,
    *,
    source=None,
    recognize_crop_fn: Callable[[np.ndarray, str, int, float], list[dict[str, Any]]],
    max_crops: int = 8,
    timeout_sec: float = 30.0,
) -> tuple[list[dict[str, Any]], int]:
    """Retry only text-like empty or low-confidence cells from padded original crops."""
    cell_rows = build_cell_grid(grid)
    merged = [dict(d) for d in detections]
    attempted = 0
    next_order = max((int(d.get("order", 0)) for d in merged), default=-1) + 1

    for row_cells in cell_rows:
        for cell in row_cells:
            if attempted >= max_crops:
                return merged, attempted
            # Inner crop inset by 3px to avoid border rules.
            ix1 = min(cell.right, cell.left + 3)
            iy1 = min(cell.bottom, cell.top + 3)
            ix2 = max(ix1, cell.right - 3)
            iy2 = max(iy1, cell.bottom - 3)
            if ix2 - ix1 < 8 or iy2 - iy1 < 8:
                continue
            inner = gray[iy1:iy2, ix1:ix2]
            if inner.size == 0 or float(np.std(inner)) <= 5.0:
                continue

            assigned = [w for w in merged if _overlap_area(w, cell) > 0]
            has_low_conf = any(
                0.0 <= float(w.get("confidence", -1.0)) < 55.0 for w in assigned
            )
            if assigned and not has_low_conf:
                continue

            # Check ink ratio inside the cell so truly empty cells are never retried.
            _, ink = cv2.threshold(inner, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
            ink_ratio = float(np.count_nonzero(ink)) / float(max(1, inner.size))
            if not (0.008 <= ink_ratio <= 0.65):
                continue

            pixels, ratio = source.crop(inner, ix1, iy1) if source else (inner, 1.)
            enhanced, scale = enhance_uncertain_crop(pixels)
            scale *= ratio
            psm = choose_cell_psm(inner)
            attempted += 1
            retry_dets = recognize_crop_fn(enhanced, language, psm, timeout_sec)
            mapped = [
                map_crop_detection_to_page(
                    det, crop_left=ix1, crop_top=iy1, scale=scale
                )
                for det in retry_dets
                if str(det.get("text") or "").strip()
            ]
            if not mapped:
                continue
            if assigned:
                old_score = min(float(w.get("confidence", -1)) for w in assigned)
                new_score = min(m["confidence"] for m in mapped)
                old_digits = "".join(c for w in assigned for c in w["text"] if c.isdecimal())
                new_digits = "".join(c for w in mapped for c in w["text"] if c.isdecimal())
                if (new_score <= old_score + 5 or old_digits != new_digits
                        or len(mapped) < len(assigned) or len(assigned) > 1):
                    continue
                merged.remove(assigned[0])
            for m in mapped:
                m["order"] = next_order
                next_order += 1
                merged.append(m)

    return merged, attempted


def reconstruct_ruled_table_v1(
    detections: Sequence[Mapping[str, Any]],
    grid: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Reconstruct a ruled table plus surrounding above/below blocks in reading order."""
    x_lines = list(grid["xLines"])
    y_lines = list(grid["yLines"])
    if len(x_lines) < 2 or len(y_lines) < 2:
        return None

    gx1, gy1, gx2, gy2 = x_lines[0], y_lines[0], x_lines[-1], y_lines[-1]
    num_cols = len(x_lines) - 1
    cell_rows = build_cell_grid(grid)

    above_words: list[Mapping[str, Any]] = []
    below_words: list[Mapping[str, Any]] = []
    cell_words: dict[tuple[int, int], list[Mapping[str, Any]]] = {}

    for word in detections:
        cx = int(word["left"]) + int(word["width"]) / 2.0
        cy = int(word["top"]) + int(word["height"]) / 2.0

        if cy < gy1 - 2:
            above_words.append(word)
            continue
        if cy > gy2 + 2:
            below_words.append(word)
            continue
        if cx < gx1 - 4 or cx > gx2 + 4:
            if cy < (gy1 + gy2) / 2.0:
                above_words.append(word)
            else:
                below_words.append(word)
            continue

        # Assign to cell with maximum overlap, breaking ties by center containment.
        best_cell: CellRect | None = None
        best_score = -1.0
        for row_cells in cell_rows:
            for cell in row_cells:
                ov = _overlap_area(word, cell)
                in_center = cell.left <= cx <= cell.right and cell.top <= cy <= cell.bottom
                score = ov + (1000.0 if in_center else 0.0)
                if score > best_score and (ov > 0 or in_center):
                    best_score = score
                    best_cell = cell
        if best_cell is not None:
            cell_words.setdefault((best_cell.row, best_cell.col), []).append(word)

    blocks: list[dict[str, Any]] = []
    if above_words:
        above_text = "\n".join(r["text"] for r in cluster_rows(above_words) if r["text"]).strip()
        if above_text:
            blocks.append({"type": "paragraph", "text": above_text})

    rectangular_rows: list[list[str]] = []

    def flush_rows():
        if not rectangular_rows:
            return
        # Never fabricate headers or silently drop row 0 if grid is headerless data.
        if _looks_like_data_row(rectangular_rows[0]):
            flat_lines = [" | ".join(row) for row in rectangular_rows]
            blocks.append({"type": "paragraph", "text": "\n".join(flat_lines)})
        else:
            headers = rectangular_rows[0]
            body = rectangular_rows[1:]
            blocks.append(
                {
                    "type": "table",
                    "headers": headers,
                    "rows": body,
                    "columnCount": num_cols,
                    "hasEmptyCells": any(not cell for r in rectangular_rows for cell in r),
                    "headerText": " ".join(headers).lower(),
                }
            )

        rectangular_rows.clear()

    for r_idx, row_cells in enumerate(cell_rows):
        if len(row_cells) == 1 and row_cells[0].col_span == num_cols:
            title = _format_cell_words(cell_words.get((r_idx, 0), []))
            if title:
                flush_rows()
                blocks.append({"type": "paragraph", "text": title})
                continue
        values = [""] * num_cols
        for cell in row_cells:
            values[cell.col] = _format_cell_words(cell_words.get((cell.row, cell.col), []))
        rectangular_rows.append(values)
    flush_rows()

    if below_words:
        below_text = "\n".join(r["text"] for r in cluster_rows(below_words) if r["text"]).strip()
        if below_text:
            blocks.append({"type": "paragraph", "text": below_text})

    return {"type": "document", "blocks": blocks} if blocks else None
