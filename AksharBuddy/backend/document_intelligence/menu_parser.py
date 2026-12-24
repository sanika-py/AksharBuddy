"""Pure-function menu parser for AksharBuddy layout_v1 offline OCR pipeline.

Replaces the legacy fixed-midpoint split with row-first baseline clustering,
right-aligned price anchor detection, multi-panel scoring, Unicode digit and
currency normalization (on a parsing copy only), and evidence-based wrapped
description attachment.
"""

from __future__ import annotations

import re
import statistics
import unicodedata
from typing import Any, Mapping, Sequence


_CURRENCY_PREFIX_ONLY = frozenset({"$", "₹", "rs", "rs.", "inr", "रुपये", "रु", "रु."})
_CURRENCY_SUFFIX_ONLY = frozenset({"रुपये", "रु", "रु.", "rs", "rs.", "inr", "/-"})
_UNIT_FOLLOWERS = frozenset({
    "ml", "l", "ltr", "litre", "litres", "liter", "liters",
    "g", "gm", "gms", "gram", "grams", "kg", "kgs", "mg",
    "pc", "pcs", "piece", "pieces", "nos", "no",
    "cm", "mm", "m", "km", "oz", "lb",
    "%", "percent", "off", "discount",
    "am", "pm", "hr", "hrs", "min", "mins", "sec",
})

_SIZE_HEADER_WORDS = frozenset({
    "half", "full", "regular", "large", "small", "medium",
    "quarter", "single", "double", "हाफ", "फुल",
})

_PREFIXED_PRICE_RE = re.compile(
    r"^(?:\$|₹|rs\.?|inr)\s*[0-9][0-9,]*(?:\.[0-9]+)?(?:/-)?$",
    re.IGNORECASE,
)
_SUFFIXED_PRICE_RE = re.compile(
    r"^[0-9][0-9,]*(?:\.[0-9]+)?(?:/-|₹)$",
    re.IGNORECASE,
)
_PURE_NUMBER_RE = re.compile(r"^[0-9][0-9,]*(?:\.[0-9]+)?(?:/-)?$")
_DATE_OR_PERCENT_RE = re.compile(r"(?:%|/|-(?!$)|:)")
_DEVANAGARI_RE = re.compile(r"[\u0900-\u097f]")


def normalize_digits_copy(text: str) -> str:
    """Normalize Unicode decimal digits on a parsing copy without mutating source."""
    nfkc = unicodedata.normalize("NFKC", text)
    return "".join(
        str(unicodedata.digit(ch)) if ch.isdecimal() else ch for ch in nfkc
    )


def _join_words(words: Sequence[Mapping[str, Any]]) -> str:
    return " ".join(
        str(w["text"]).strip()
        for w in sorted(words, key=lambda item: (item["left"], item["top"]))
        if str(w.get("text") or "").strip()
    ).strip()


def clean_item_name(words):
    """Remove trailing leaders only on a confirmed price row."""
    label = _join_words(words)
    label = re.sub(r"(?:[.·…_]{2,}|\s+[.·…_])\s*$", "", label)
    # Discard a stray token only with confidence or repetition evidence.
    tail = max(words, key=lambda w: w["left"]) if words else {}
    if tail.get("confidence", 100) < 40:
        label = re.sub(r"[.·…_]{3,}\s+\w{1,3}$", "", label)
        label = re.sub(r"\s+\.?\s*\b[a-z]*([a-z])\1{2,}[a-z]*$", "", label, flags=re.I)
    return label.strip() or _join_words(words)


def _median_height(detections: Sequence[Mapping[str, Any]]) -> float:
    heights = [max(1, int(w.get("height", 1))) for w in detections]
    return float(statistics.median(heights)) if heights else 20.0


def cluster_rows(detections: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Cluster words into visual baseline rows using median height and vertical overlap."""
    if not detections:
        return []
    median_h = _median_height(detections)
    rows: list[dict[str, Any]] = []

    for word in sorted(detections, key=lambda item: (item["top"], item["left"])):
        text = str(word.get("text") or "").strip()
        if not text:
            continue
        w_top = int(word["top"])
        w_h = max(1, int(word["height"]))
        w_bot = w_top + w_h
        w_cy = w_top + w_h / 2.0

        matched = None
        for row in rows:
            r_h = max(1, row["bottom"] - row["top"])
            overlap = max(0, min(w_bot, row["bottom"]) - max(w_top, row["top"]))
            overlap_ratio = overlap / min(w_h, r_h)
            cy_dist = abs(w_cy - row["centerY"])
            tol = max(5.0, min(w_h, r_h, median_h) * 0.55)
            if overlap_ratio >= 0.30 or cy_dist <= tol:
                matched = row
                break

        if matched is None:
            matched = {
                "centerY": w_cy,
                "top": w_top,
                "bottom": w_bot,
                "words": [],
            }
            rows.append(matched)

        matched["words"].append(word)
        matched["centerY"] = sum(
            int(item["top"]) + max(1, int(item["height"])) / 2.0
            for item in matched["words"]
        ) / len(matched["words"])
        matched["top"] = min(int(item["top"]) for item in matched["words"])
        matched["bottom"] = max(
            int(item["top"]) + max(1, int(item["height"]))
            for item in matched["words"]
        )

    for row in rows:
        row["words"].sort(key=lambda item: (item["left"], item["top"]))
        row["text"] = _join_words(row["words"])
        row["left"] = min(int(item["left"]) for item in row["words"])
        row["right"] = max(
            int(item["left"]) + max(0, int(item["width"]))
            for item in row["words"]
        )
        row["height"] = max(1, row["bottom"] - row["top"])

    return sorted(rows, key=lambda item: (item["centerY"], item["left"]))


def _is_year_like(norm_num: str) -> bool:
    cleaned = norm_num.replace(",", "").rstrip("/-")
    if not cleaned.isdigit() or len(cleaned) != 4:
        return False
    val = int(cleaned)
    return 1900 <= val <= 2099


def find_price_spans(words: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Find non-overlapping price spans within a single row.

    Each returned span has:
      - ``indices``: tuple of word indices in ``words``
      - ``text``: original glyphs joined with spaces
      - ``explicit``: True if backed by a currency marker (₹, Rs., INR, रुपये, /-)
      - ``left``, ``right``: horizontal bounds of the price span
    """
    ordered = list(words)
    n = len(ordered)
    spans: list[dict[str, Any]] = []
    i = 0

    while i < n:
        raw_tok = str(ordered[i]["text"]).strip()
        norm_tok = normalize_digits_copy(raw_tok)
        norm_lower = norm_tok.lower()
        next_lower = (
            normalize_digits_copy(str(ordered[i + 1]["text"]).strip()).lower()
            if i + 1 < n
            else ""
        )

        # Case 1: Single explicit price token (₹80, ₹१५०, Rs.150, INR150, 150/-)
        if _PREFIXED_PRICE_RE.match(norm_tok) or _SUFFIXED_PRICE_RE.match(norm_tok):
            if next_lower in ("/-",):
                span_words = ordered[i : i + 2]
                spans.append(_make_span((i, i + 1), span_words, explicit=True))
                i += 2
            else:
                spans.append(_make_span((i,), [ordered[i]], explicit=True))
                i += 1
            continue

        # Case 2: Currency prefix token + numeric token (₹ 150, Rs. 150, INR 150)
        if norm_lower in _CURRENCY_PREFIX_ONLY and i + 1 < n:
            next_norm = normalize_digits_copy(str(ordered[i + 1]["text"]).strip())
            if _PURE_NUMBER_RE.match(next_norm):
                if (
                    i + 2 < n
                    and normalize_digits_copy(str(ordered[i + 2]["text"]).strip()).lower()
                    in ("/-",)
                ):
                    spans.append(
                        _make_span((i, i + 1, i + 2), ordered[i : i + 3], explicit=True)
                    )
                    i += 3
                else:
                    spans.append(
                        _make_span((i, i + 1), ordered[i : i + 2], explicit=True)
                    )
                    i += 2
                continue

        # Case 3: Numeric token + currency suffix token (150 रुपये, १५० रुपये, 150 Rs.)
        if (
            _PURE_NUMBER_RE.match(norm_tok)
            and "%" not in norm_tok
            and i + 1 < n
            and next_lower in _CURRENCY_SUFFIX_ONLY
        ):
            spans.append(_make_span((i, i + 1), ordered[i : i + 2], explicit=True))
            i += 2
            continue

        # Case 4: Bare numeric token — exclude quantities, discounts, dates, years
        if _PURE_NUMBER_RE.match(norm_tok) and not _DATE_OR_PERCENT_RE.search(
            norm_tok.rstrip("/-")
        ):
            if next_lower in _UNIT_FOLLOWERS:
                i += 2
                continue
            if not _is_year_like(norm_tok):
                spans.append(_make_span((i,), [ordered[i]], explicit=False))
            i += 1
            continue

        i += 1

    return spans


def _make_span(
    indices: tuple[int, ...],
    span_words: Sequence[Mapping[str, Any]],
    *,
    explicit: bool,
) -> dict[str, Any]:
    return {
        "indices": indices,
        "text": " ".join(str(w["text"]).strip() for w in span_words),
        "explicit": explicit,
        "left": min(int(w["left"]) for w in span_words),
        "right": max(int(w["left"]) + max(0, int(w["width"])) for w in span_words),
    }


def _is_latin_uppercase_heading(text: str) -> bool:
    letters = [ch for ch in text if ch.isalpha()]
    return (
        len(letters) >= 3
        and sum(ch.isupper() for ch in letters) / len(letters) >= 0.72
    )


def _is_menu_heading(
    row: Mapping[str, Any],
    row_index: int,
    rows: Sequence[Mapping[str, Any]],
    median_h: float,
    price_spans: Sequence[Mapping[str, Any]],
) -> bool:
    if price_spans or not row["text"]:
        return False
    words = row["words"]
    if len(words) > 6 or len(row["text"]) > 60:
        return False
    if all(isinstance(w.get("lineKey"), tuple) and w["lineKey"][:1] == ("section",) for w in words):
        return True
    if _is_latin_uppercase_heading(row["text"]):
        return True
    # Non-cased scripts (Hindi / Marathi Devanagari): heading if larger font or
    # standalone short title immediately above priced menu rows.
    if _DEVANAGARI_RE.search(row["text"]) and len(words) <= 4:
        has_following_priced = any(
            bool(find_price_spans(r["words"]))
            for r in rows[row_index + 1 : row_index + 3]
        )
        if not has_following_priced:
            return False
        if row["height"] >= median_h * 1.12:
            return True
        if row_index == 0:
            return True
        prev_gap = row["top"] - rows[row_index - 1]["bottom"]
        if prev_gap >= max(16, median_h * 0.9):
            return True
    return False


def _detect_panel_split_x(
    rows: Sequence[Mapping[str, Any]],
    image_width: int,
) -> float | None:
    """Detect a genuine two-panel menu only when repeated rows have two name-price pairs."""
    split_candidates: list[float] = []
    for row in rows:
        spans = find_price_spans(row["words"])
        # Keep only plausible right-side prices (ignore quantities already excluded).
        if len(spans) < 2:
            continue
        # Look for a price span followed by non-price name words AND another price span.
        for idx in range(len(spans) - 1):
            left_price = spans[idx]
            right_price = spans[idx + 1]
            left_has_name = left_price["indices"][0] > 0
            between_indices = range(
                left_price["indices"][-1] + 1, right_price["indices"][0]
            )
            between_words = [row["words"][k] for k in between_indices]
            if not left_has_name or not between_words:
                continue
            gap_start = left_price["right"]
            gap_end = min(int(w["left"]) for w in between_words)
            if gap_end > gap_start + 12:
                split_candidates.append((gap_start + gap_end) / 2.0)
                break

    if len(split_candidates) < 2:
        return None
    split_x = float(statistics.median(split_candidates))
    if image_width > 0 and not (image_width * 0.25 <= split_x <= image_width * 0.75):
        return None
    return split_x


def _try_half_full_table(
    rows: Sequence[Mapping[str, Any]],
) -> dict[str, Any] | None:
    """Emit an existing table block when explicit Half/Full size columns are present."""
    header_idx = None
    size_words: list[Mapping[str, Any]] = []
    for idx, row in enumerate(rows):
        matched = [
            w for w in row["words"]
            if normalize_digits_copy(str(w["text"]).strip()).lower() in _SIZE_HEADER_WORDS
        ]
        if len(matched) >= 2:
            header_idx = idx
            size_words = matched
            break

    if header_idx is None:
        return None

    size_anchors = [int(w["left"]) + int(w["width"]) / 2.0 for w in size_words]
    size_headers = [str(w["text"]).strip() for w in size_words]
    item_rows: list[list[str]] = []

    for row in rows[header_idx + 1 :]:
        spans = find_price_spans(row["words"])
        if len(spans) < 2:
            if item_rows:
                break
            continue
        used_indices = {k for sp in spans for k in sp["indices"]}
        name_words = [w for k, w in enumerate(row["words"]) if k not in used_indices]
        if not name_words:
            continue
        cells = [""] * len(size_anchors)
        for sp in spans:
            sp_cx = (sp["left"] + sp["right"]) / 2.0
            col = min(
                range(len(size_anchors)),
                key=lambda c: abs(sp_cx - size_anchors[c]),
            )
            cells[col] = f"{cells[col]} {sp['text']}".strip() if cells[col] else sp["text"]
        item_rows.append([_join_words(name_words), *cells])

    if len(item_rows) < 2:
        return None

    headers = ["Item", *size_headers]
    return {
        "type": "table",
        "headers": headers,
        "rows": item_rows,
        "columnCount": len(headers),
        "hasEmptyCells": any(not cell for r in item_rows for cell in r),
        "headerText": " ".join(headers).lower(),
    }


def _select_row_price(
    row: Mapping[str, Any],
    spans: Sequence[Mapping[str, Any]],
    panel_width: float,
) -> Mapping[str, Any] | None:
    """Select the single rightmost valid price span for a menu row."""
    if not spans:
        return None
    # Prefer explicit currency-marked prices over bare numbers.
    explicit_spans = [s for s in spans if s["explicit"]]
    candidates = explicit_spans if explicit_spans else list(spans)
    best = candidates[-1]

    # Ensure there is a non-empty item name to the left of the price.
    name_words = [
        w for idx, w in enumerate(row["words"]) if idx not in best["indices"]
    ]
    if not name_words:
        return None

    # For bare numbers without currency markers, require right-aligned separation
    # from the item name so prose numbers are not mistaken for prices.
    if not best["explicit"]:
        name_right = max(int(w["left"]) + int(w["width"]) for w in name_words)
        gap = best["left"] - name_right
        if gap < max(35.0, panel_width * 0.10):
            return None

    return best


def _parse_single_panel(
    detections: Sequence[Mapping[str, Any]],
    panel_width: float,
) -> tuple[list[dict[str, Any]], int, int]:
    """Parse one panel into menu_section blocks.

    Returns ``(sections, priced_item_count, explicit_price_count)``.
    """
    rows = cluster_rows(detections)
    if not rows:
        return [], 0, 0

    median_h = _median_height(detections)
    row_prices: list[Mapping[str, Any] | None] = [
        _select_row_price(row, find_price_spans(row["words"]), panel_width)
        for row in rows
    ]

    # If a column overwhelmingly uses cents, a missing decimal changes
    # magnitude by 100x. Preserve the OCR token for review, never infer a price.
    decimal_prices = [p for p in row_prices if p and re.fullmatch(r"\$\d+\.\d{2}", p["text"])]
    if len(decimal_prices) >= 3:
        for index, price in enumerate(row_prices):
            if price and re.fullmatch(r"\$\d{3,}", price["text"]):
                row_prices[index] = None
    priced_count = sum(1 for p in row_prices if p is not None)
    explicit_count = sum(1 for p in row_prices if p is not None and p["explicit"])
    if priced_count == 0:
        return [], 0, 0

    sections: list[dict[str, Any]] = []
    current_section: dict[str, Any] | None = None
    last_item: dict[str, Any] | None = None
    last_item_row: Mapping[str, Any] | None = None
    last_desc_row: Mapping[str, Any] | None = None

    for idx, row in enumerate(rows):
        price = row_prices[idx]
        spans = find_price_spans(row["words"])

        if _is_menu_heading(row, idx, rows, median_h, spans):
            current_section = {
                "type": "menu_section",
                "title": row["text"],
                "items": [],
            }
            sections.append(current_section)
            last_item = None
            last_item_row = None
            last_desc_row = None
            continue

        if price is not None:
            if current_section is None:
                current_section = {
                    "type": "menu_section",
                    "title": "Menu",
                    "items": [],
                }
                sections.append(current_section)
            name_words = [
                w for k, w in enumerate(row["words"]) if k not in price["indices"]
            ]
            item = {
                "name": clean_item_name(name_words),
                "description": "",
                "price": price["text"],
            }
            current_section["items"].append(item)
            last_item = item
            last_item_row = row
            last_desc_row = row
            continue

        # Unpriced line: attach as description only with positive evidence
        # (vertical adjacency + indentation or wrapped continuation of description).
        if last_item is not None and last_item_row is not None and last_desc_row is not None:
            gap = row["top"] - last_desc_row["bottom"]
            indented = row["left"] >= last_item_row["left"] + 8
            same_desc_indent = (
                bool(last_item["description"])
                and abs(row["left"] - last_desc_row["left"]) <= 12
            )
            if gap <= max(36.0, median_h * 1.8) and (indented or same_desc_indent):
                last_item["description"] = (
                    f"{last_item['description']} {row['text']}".strip()
                    if last_item["description"]
                    else row["text"]
                )
                last_desc_row = row
                continue

        # Preserve unpaired lines cleanly inside current section rather than dropping.
        if current_section is not None and row["text"]:
            current_section["items"].append(
                {"name": row["text"], "description": "", "price": ""}
            )
            last_item = None
            last_item_row = None
            last_desc_row = None

    sections = [s for s in sections if s["items"]]
    return sections, priced_count, explicit_count


def parse_menu_layout_v1(
    detections: Sequence[Mapping[str, Any]],
    image_width: int,
) -> dict[str, Any] | None:
    """Parse menu detections into menu_section (or Half/Full table) blocks."""
    if not detections:
        return None

    rows = cluster_rows(detections)
    if not rows:
        return None

    # Check unambiguous Half/Full size-column menu first.
    size_table = _try_half_full_table(rows)
    if size_table is not None:
        return {"type": "document", "blocks": [size_table]}

    split_x = _detect_panel_split_x(rows, image_width)
    if split_x is not None:
        left_words = [
            w for w in detections if int(w["left"]) + int(w["width"]) / 2.0 < split_x
        ]
        right_words = [
            w for w in detections if int(w["left"]) + int(w["width"]) / 2.0 >= split_x
        ]
        left_sections, left_priced, left_explicit = _parse_single_panel(
            left_words, split_x
        )
        right_sections, right_priced, right_explicit = _parse_single_panel(
            right_words, max(1.0, image_width - split_x)
        )
        if left_priced >= 1 and right_priced >= 1 and (left_explicit + right_explicit) >= 2:
            return {"type": "document", "blocks": [*left_sections, *right_sections]}

    # Single-panel menu reconstruction.
    sections, priced_count, explicit_count = _parse_single_panel(
        detections, float(max(1, image_width))
    )
    if not sections:
        return None

    has_heading = any(s["title"] != "Menu" for s in sections)
    # Gate: require strong menu evidence so prose with numbers/years never triggers menu.
    if priced_count >= 2 and (explicit_count >= 1 or has_heading):
        return {"type": "document", "blocks": sections}
    if priced_count == 1 and explicit_count == 1 and has_heading:
        return {"type": "document", "blocks": sections}

    return None


def centered_sections(rows, width):
    """Price-free printed lists with repeated centered headings and short lines."""
    if len(rows) < 6 or width < 1:
        return None
    typical = _median_height([w for row in rows for w in row["words"]])
    if any(len(row["words"]) > 7 or find_price_spans(row["words"]) for row in rows):
        return None
    groups, prefix = [], []
    for row in rows:
        # Discard isolated low-confidence ornament fragments only outside
        # the central column. Preserve digits, measurements and initials.
        keep = [w for w in row["words"] if
                any(c.isalnum() for c in w["text"])
                or float(w.get("confidence", 100)) >= 35
                or .18*width <= w["left"] + .5*w["width"] <= .82*width]
        if not keep:
            continue
        mid = (keep[0]["left"] + keep[-1]["left"] + keep[-1]["width"]) / 2
        if abs(mid - width/2) > .10*width:
            return None
        line = _join_words(keep)
        if len(keep) <= 4 and (_is_latin_uppercase_heading(line) or
                               row["height"] > 1.25 * typical):
            groups.append({"type": "section", "title": line, "lines": [], "preserveLabels": True})
        elif groups:
            groups[-1]["lines"].append(line)
        else:
            prefix.append(line)
    if sum(len(g["lines"]) >= 2 for g in groups) < 2:
        return None
    return ([{"type": "paragraph", "text": "\n".join(prefix)}] if prefix else []) + groups
