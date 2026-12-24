"""Region-level layout planner for AksharBuddy layout_v1 offline OCR.

Partitions a page into ordered regions (ruled tables, borderless tables,
menus, multi-column prose, sections, and paragraphs), enforces strict
one-owner-per-word accounting, and emits only existing supported block types.
"""

from __future__ import annotations

import statistics
from typing import Any, Mapping, Sequence

from .menu_parser import centered_sections, cluster_rows, parse_menu_layout_v1, find_price_spans
from .ruled_table import reconstruct_ruled_table_v1
from .word_record import WordRecord, from_detections


_TABLE_HEADER_KEYWORDS = frozenset({
    "item", "items", "name", "quantity", "qty", "price", "amount",
    "cost", "notes", "date", "total", "rate", "feature", "plan",
    "basic", "pro", "standard", "description", "unit", "status",
    "वस्तू", "किंमत", "दर", "नग", "तपशील", "मात्रा", "मूल्य",
})


def _is_latin_heading(text: str) -> bool:
    letters = [ch for ch in text if ch.isalpha()]
    return len(letters) >= 3 and sum(ch.isupper() for ch in letters) / len(letters) >= 0.72


def _word_ids(words: Sequence[Mapping[str, Any]]) -> list[str]:
    return [str(w["_wordId"]) for w in words if "_wordId" in w]


def _extract_borderless_table_span(
    rows: Sequence[Mapping[str, Any]],
    start_idx: int,
    typical_height: float,
) -> tuple[dict[str, Any], int] | None:
    """Try to parse a borderless table starting at ``rows[start_idx]``.

    Returns ``(table_block, end_idx_exclusive)`` or ``None``.
    """
    header_row = rows[start_idx]
    header_words = header_row["words"]
    if len(header_words) < 2:
        return None

    # Require either >= 2 table header keywords OR strong multi-column alignment
    # with clear horizontal gaps between header tokens.
    keyword_hits = sum(
        1
        for w in header_words
        if any(kw in str(w["text"]).lower() for kw in _TABLE_HEADER_KEYWORDS)
    )
    # Unfamiliar header vocabulary is common on schedules. Require
    # multiple full rows sharing three or more left-aligned anchors.
    geometric = keyword_hits < 2

    # Group tightly adjacent header words into column headers.
    header_cols: list[list[Mapping[str, Any]]] = []
    min_col_gap = max(22.0, typical_height * 1.4)
    for w in header_words:
        if not header_cols:
            header_cols.append([w])
            continue
        prev = header_cols[-1][-1]
        gap = int(w["left"]) - (int(prev["left"]) + int(prev["width"]))
        if gap >= min_col_gap:
            header_cols.append([w])
        else:
            header_cols[-1].append(w)

    if len(header_cols) < 2:
        return None

    if geometric:
        if len(header_cols) < 3:
            return None
        starts = [col[0]["left"] for col in header_cols]
        matching = 0
        for row in rows[start_idx+1:start_idx+4]:
            if sum(p["explicit"] for p in find_price_spans(row["words"])) >= 2:
                return None
            if all(any(abs(w["left"]-x) <= typical_height for w in row["words"])
                   for x in starts) and any(c.isdigit() for c in row["text"]):
                matching += 1
        if matching < 2:
            return None

    anchors = [
        (min(int(w["left"]) for w in col) + max(int(w["left"]) + int(w["width"]) for w in col)) / 2.0
        for col in header_cols
    ]
    boundaries = [
        float("-inf"),
        *[(anchors[i] + anchors[i + 1]) / 2.0 for i in range(len(anchors) - 1)],
        float("inf"),
    ]

    def assign_row(row: Mapping[str, Any]) -> list[list[Mapping[str, Any]]]:
        cells: list[list[Mapping[str, Any]]] = [[] for _ in anchors]
        for w in row["words"]:
            cx = int(w["left"]) + int(w["width"]) / 2.0
            col_idx = next(
                i for i in range(len(anchors)) if boundaries[i] <= cx < boundaries[i + 1]
            )
            cells[col_idx].append(w)
        return cells

    max_row_gap = max(65.0, typical_height * 3.2)
    body_cells: list[list[list[Mapping[str, Any]]]] = []
    end_idx = start_idx + 1
    prev_row = header_row

    for idx in range(start_idx + 1, len(rows)):
        row = rows[idx]
        if row["top"] - prev_row["bottom"] > max_row_gap:
            break
        # Stop if we hit a new table header!
        next_kw_hits = sum(
            1
            for w in row["words"]
            if any(kw in str(w["text"]).lower() for kw in _TABLE_HEADER_KEYWORDS)
        )
        if body_cells and next_kw_hits >= 2 and len(row["words"]) >= 2:
            break

        cells = assign_row(row)
        occupied_cols = [i for i, c in enumerate(cells) if c]
        if len(occupied_cols) >= 2:
            # Verify the row actually aligns across multiple column anchors rather
            # than being a dense prose sentence crossing column boundaries.
            words = row["words"]
            gaps = [
                int(words[k + 1]["left"]) - (int(words[k]["left"]) + int(words[k]["width"]))
                for k in range(len(words) - 1)
            ]
            has_column_gap = any(g >= max(18.0, typical_height * 1.1) for g in gaps)
            if not has_column_gap:
                break
            body_cells.append(cells)
            end_idx = idx + 1
            prev_row = row
        else:
            break

    if len(body_cells) < 2:
        return None

    repeated_cols = sum(
        1
        for c in range(len(anchors))
        if sum(1 for r in body_cells if r[c]) >= 2
    )
    if repeated_cols < 2:
        return None

    headers = [
        " ".join(str(w["text"]) for w in col).strip() for col in header_cols
    ]
    rows_text = [
        [" ".join(str(w["text"]) for w in cell).strip() for cell in row]
        for row in body_cells
    ]
    block = {
        "type": "table",
        "headers": headers,
        "rows": rows_text,
        "columnCount": len(headers),
        "hasEmptyCells": any(not cell for r in rows_text for cell in r),
        "headerText": " ".join(headers).lower(),
    }
    return block, end_idx


def _try_columns_region(
    words: Sequence[Mapping[str, Any]],
    image_width: int,
) -> dict[str, Any] | None:
    if len(words) < 6 or image_width < 2:
        return None
    rows = cluster_rows(words)
    height = statistics.median(w["height"] for w in words)
    # A gutter must recur on independent lines. Measure local typography,
    # not a fixed fraction of page width. Search for all disjoint gutters.
    minimum = max(6, height * 0.95)
    gaps = []
    for i, row in enumerate(rows):
        for left, right in zip(row["words"], row["words"][1:]):
            start = left["left"] + left["width"]
            end = right["left"]
            if end - start >= minimum:
                gaps.append((start, end, i))

    def partition(group, depth=0):
        if len(group) < 6 or depth >= 5:
            return [group]
        lo = min(w["left"] for w in group)
        hi = max(w["left"] + w["width"] for w in group)
        candidates = []
        for x in {(a + b) / 2 for a, b, _ in gaps if lo < a < b < hi}:
            if min(x - lo, hi - x) < 2 * height:
                continue
            support = {i for a, b, i in gaps if a < x < b}
            if len(support) < max(3, len(rows) * 0.45):
                continue
            if any(w["left"] < x < w["left"] + w["width"] for w in group):
                continue
            candidates.append((len(support), -abs(x - (lo + hi) / 2), x))
        if not candidates:
            return [group]
        split = max(candidates)[2]
        left = [w for w in group if w["left"] < split]
        right = [w for w in group if w["left"] >= split]
        return partition(left, depth + 1) + partition(right, depth + 1)

    groups = partition(words)
    if len(groups) == 1:
        # Independently spaced columns need not share any baselines.
        # Look for a full-height empty strip between two prose regions.
        ordered = sorted(words, key=lambda w: w["left"])
        edge = 0
        for i, word in enumerate(ordered):
            if word["left"] - edge >= max(height*2, image_width*.045) and i:
                sides = [ordered[:i], ordered[i:]]
                banks = [cluster_rows(side) for side in sides]
                if all(len(bank) >= 4 and statistics.median(len(line["words"])
                       for line in bank) >= 3 for bank in banks):
                    overlap = min(bank[-1]["bottom"] for bank in banks) - max(
                        bank[0]["top"] for bank in banks)
                    if overlap >= 3*height:
                        groups = sides
                        break
            edge = max(edge, word["left"] + word["width"])
        if len(groups) == 1:
            return None
    return {"type": "columns", "columns": [
        [row["text"] for row in cluster_rows(group)] for group in groups
    ]}


def _classify_non_table_segment(
    segment_rows: Sequence[Mapping[str, Any]],
    image_width: int,
) -> list[dict[str, Any]]:
    """Classify a contiguous vertical group of non-table rows into supported blocks."""
    if not segment_rows:
        return []
    words = [w for r in segment_rows for w in r["words"]]

    # 1. Try menu parser first for menu-like regions.
    menu_doc = parse_menu_layout_v1(words, image_width)
    if menu_doc is not None:
        return list(menu_doc["blocks"])

    sections = centered_sections(segment_rows, image_width)
    if sections:
        return sections

    # 2. Check if full-width headings split a multi-column region cleanly.
    if len(segment_rows) >= 4:
        first_row = segment_rows[0]
        if ((_is_latin_heading(first_row["text"]) and not _is_latin_heading(segment_rows[1]["text"])) or
                first_row["height"] > 1.25 * statistics.median(r["height"] for r in segment_rows[1:])):
            rest_words = [w for r in segment_rows[1:] for w in r["words"]]
            cols_block = _try_columns_region(rest_words, image_width)
            if cols_block is not None:
                return [
                    {"type": "paragraph", "text": first_row["text"]},
                    cols_block,
                ]

    # 3. Direct multi-column prose region.
    cols_block = _try_columns_region(words, image_width)
    if cols_block is not None:
        return [cols_block]

    # 4. Heading-led sections or plain paragraphs.
    if (
        len(segment_rows) >= 2
        and _is_latin_heading(segment_rows[0]["text"])
        and len(segment_rows[0]["words"]) <= 6
    ):
        return [
            {
                "type": "section",
                "title": segment_rows[0]["text"],
                "lines": [r["text"] for r in segment_rows[1:] if r["text"]],
            }
        ]

    text = "\n".join(r["text"] for r in segment_rows if r["text"]).strip()
    return [{"type": "paragraph", "text": text}] if text else []


def analyze_regions_v1(
    image_shape: Sequence[int],
    detections: Sequence[Mapping[str, Any]],
    grid: Mapping[str, Any] | None,
    rendered_text: str,
) -> dict[str, Any]:
    """Region-level layout_v1 planner preserving reading order and word ownership."""
    image_width = int(image_shape[1]) if len(image_shape) >= 2 else 1000
    records: list[WordRecord] = from_detections(detections)
    if not records:
        return {
            "type": "document",
            "blocks": [{"type": "paragraph", "text": rendered_text}],
        }

    # Attach internal stable IDs on a shallow copy so every word has one owner.
    tagged = [
        {**rec.to_detection_dict(), "_wordId": rec.word_id}
        for rec in records
    ]

    if grid and grid.get("columnCuts"):
        top, cuts = grid["bodyTop"], grid["columnCuts"]
        def in_body(word):
            cx = word["left"] + word["width"] / 2
            start = grid.get("sidebarTop", top) if cx < cuts[1] else top
            return word["top"] + word["height"] / 2 >= start

        before = [w for w in tagged if not in_body(w)]
        def band_lines(words):
            # Tesseract already separated rows within each column. Geometric
            # clustering can interleave touching Devanagari ascenders.
            groups = {}
            for word in words:
                groups.setdefault(word["lineKey"], []).append(word)
            return [" ".join(w["text"] for w in sorted(row, key=lambda a: a["left"]))
                    for row in groups.values()]

        blocks = [{"type": "paragraph", "text": "\n".join(band_lines(before))}] if before else []
        columns = []
        for left, right in zip(cuts, cuts[1:]):
            words = [w for w in tagged if in_body(w)
                     and left <= w["left"] + w["width"] / 2 < right]
            lines = band_lines(words)
            if lines:
                columns.append(lines)
        if columns:
            blocks.append({"type": "columns", "columns": columns})
        return {"type": "document", "blocks": blocks}

    # If a ruled grid is provided, delegate to the ruled table reconstructor
    # (which already preserves above/below blocks in reading order).
    if grid and len(grid.get("regions", [])) > 1:
        # Assign each word once. Keep intervening prose in its own region.
        remaining = tagged
        parts = []
        for region in grid["regions"]:
            x1, y1, x2, y2 = region["bbox"]
            inside, outside = [], []
            for word in remaining:
                x = word["left"] + word["width"] / 2
                y = word["top"] + word["height"] / 2
                (inside if x1 <= x <= x2 and y1 <= y <= y2 else outside).append(word)
            doc = reconstruct_ruled_table_v1(inside, region) if inside else None
            if doc:
                parts.append((y1, x1, doc["blocks"]))
                remaining = outside
        if parts:
            for row in cluster_rows(remaining):
                parts.append((min(w["top"] for w in row["words"]), 0,
                              [{"type": "paragraph", "text": row["text"]}]))
            return {"type": "document", "blocks": [
                block for _, _, blocks in sorted(parts, key=lambda p: p[:2]) for block in blocks
            ]}
    if grid:
        ruled_doc = reconstruct_ruled_table_v1(tagged, grid)
        if ruled_doc is not None:
            return ruled_doc

    rows = cluster_rows(tagged)
    heights = [r["height"] for r in rows]
    typical_h = float(statistics.median(heights)) if heights else 20.0

    # Pass 1: Locate all non-overlapping borderless table row spans in vertical order.
    table_spans: list[tuple[int, int, dict[str, Any]]] = []
    idx = 0
    while idx < len(rows):
        found = _extract_borderless_table_span(rows, idx, typical_h)
        if found is not None:
            block, end_idx = found
            table_spans.append((idx, end_idx, block))
            idx = end_idx
        else:
            idx += 1

    # Pass 2: Walk regions top-to-bottom, claiming each word exactly once.
    blocks: list[dict[str, Any]] = []
    owned_ids: set[str] = set()
    cursor = 0

    for t_start, t_end, table_block in table_spans:
        if cursor < t_start:
            pre_rows = rows[cursor:t_start]
            blocks.extend(_classify_non_table_segment(pre_rows, image_width))
            for r in pre_rows:
                owned_ids.update(_word_ids(r["words"]))
        blocks.append(table_block)
        for r in rows[t_start:t_end]:
            owned_ids.update(_word_ids(r["words"]))
        cursor = t_end

    if cursor < len(rows):
        tail_rows = rows[cursor:]
        blocks.extend(_classify_non_table_segment(tail_rows, image_width))
        for r in tail_rows:
            owned_ids.update(_word_ids(r["words"]))

    # Safety net: preserve any unowned source words in reading order.
    unowned = [w for w in tagged if w["_wordId"] not in owned_ids]
    if unowned:
        leftover_text = "\n".join(r["text"] for r in cluster_rows(unowned) if r["text"]).strip()
        if leftover_text:
            blocks.append({"type": "paragraph", "text": leftover_text})

    if (
        len(blocks) == 1
        and blocks[0].get("type") == "paragraph"
        and rendered_text
        and not table_spans
    ):
        blocks = [{"type": "paragraph", "text": rendered_text}]

    return {
        "type": "document",
        "blocks": blocks or [{"type": "paragraph", "text": rendered_text}],
    }
