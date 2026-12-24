"""Step 12 offline OCR & layout benchmark runner (legacy vs layout_v1).

Runs deterministic synthetic fixtures only (use verify_live_reader.py for images)
under ``legacy`` and ``layout_v1`` with outbound network denied, computing CER,
Cell F1 (including empty cells), Menu Pair F1, protected-number errors,
complete-document exact match, warm p50/p95 latency, and language/layout
breakdowns without logging private text.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import io
import json
from pathlib import Path
import socket
import statistics
import sys
import time
import unicodedata
from typing import Any, Mapping, Sequence
from unittest.mock import patch

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import pymupdf as fitz  # noqa: E402
from werkzeug.datastructures import FileStorage  # noqa: E402

from input_processing.ocr_service import set_ocr_router_for_testing  # noqa: E402
from input_processing.pdf_processor import process_pdf  # noqa: E402
from input_processing.structure_analyzer import analyze_structure, render_structure  # noqa: E402
from ocr_providers.base import OCRProvider, OCRResult  # noqa: E402
from ocr_providers.config import load_ocr_config  # noqa: E402
from ocr_providers.router import HybridOCRRouter  # noqa: E402


def normalize_for_cer(text: str) -> str:
    """Unicode NFC + collapsed whitespace normalization preserving currency, digits, punctuation."""
    nfc = unicodedata.normalize("NFC", text or "")
    return " ".join(nfc.split())


def edit_distance(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        curr = [i]
        for j, cb in enumerate(b, start=1):
            cost = 0 if ca == cb else 1
            curr.append(min(curr[-1] + 1, prev[j] + 1, prev[j - 1] + cost))
        prev = curr
    return prev[-1]


def compute_cer(reference: str, hypothesis: str) -> float:
    ref = normalize_for_cer(reference)
    hyp = normalize_for_cer(hypothesis)
    if not ref:
        return 0.0 if not hyp else 1.0
    return edit_distance(ref, hyp) / len(ref)


def extract_table_cells(structure: Mapping[str, Any] | None) -> list[tuple[int, int, int, int, str]]:
    """Extract (page, table_idx, row_idx, col_idx, value) including empty cells."""
    if not isinstance(structure, Mapping):
        return []
    cells: list[tuple[int, int, int, int, str]] = []
    t_idx = 0
    for block in structure.get("blocks", []):
        if not isinstance(block, Mapping) or block.get("type") != "table":
            continue
        headers = [normalize_for_cer(str(h)) for h in block.get("headers", [])]
        for c_idx, val in enumerate(headers):
            cells.append((1, t_idx, 0, c_idx, val))
        for r_idx, row in enumerate(block.get("rows", []), start=1):
            for c_idx, val in enumerate(row):
                cells.append((1, t_idx, r_idx, c_idx, normalize_for_cer(str(val))))
        t_idx += 1
    return cells


def extract_menu_pairs(structure: Mapping[str, Any] | None) -> list[tuple[str, str, str, str]]:
    """Extract (section, item, size, price) tuples from menu_section blocks."""
    if not isinstance(structure, Mapping):
        return []
    pairs: list[tuple[str, str, str, str]] = []
    for block in structure.get("blocks", []):
        if not isinstance(block, Mapping) or block.get("type") != "menu_section":
            continue
        title = normalize_for_cer(str(block.get("title", "")))
        for item in block.get("items", []):
            name = normalize_for_cer(str(item.get("name", "")))
            price = normalize_for_cer(str(item.get("price", "")))
            pairs.append((title, name, "", price))
    return pairs


def multiset_prf1(
    expected: Sequence[tuple],
    actual: Sequence[tuple],
) -> tuple[float, float, float, int, int]:
    """Return (precision, recall, f1, wrong_count, missing_count)."""
    exp_c = Counter(expected)
    act_c = Counter(actual)
    tp = sum((exp_c & act_c).values())
    fp = sum((act_c - exp_c).values())
    fn = sum((exp_c - act_c).values())
    prec = tp / (tp + fp) if (tp + fp) > 0 else (1.0 if fn == 0 else 0.0)
    rec = tp / (tp + fn) if (tp + fn) > 0 else 1.0
    f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
    return round(prec, 4), round(rec, 4), round(f1, 4), fp, fn


def validate_manifest_path(fixture_root: Path, item_path: str) -> Path:
    """Reject manifest paths that escape the selected fixture root."""
    root = fixture_root.resolve()
    candidate = (root / item_path).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"Manifest path escapes fixture root: {item_path!r}") from exc
    return candidate


def _w(text: str, left: int, top: int, row: int, *, width: int = 70, height: int = 20):
    return {
        "text": text,
        "left": left,
        "top": top,
        "width": width,
        "height": height,
        "confidence": 99.0,
        "lineKey": (1, 1, row),
    }


def _make_native_table_pdf() -> bytes:
    doc = fitz.open()
    p1 = doc.new_page(width=500, height=300)
    p1.insert_text((30, 40), "Item", fontsize=12)
    p1.insert_text((220, 40), "Qty", fontsize=12)
    p1.insert_text((360, 40), "Price", fontsize=12)
    p1.insert_text((30, 75), "Dosa", fontsize=12)
    p1.insert_text((220, 75), "2", fontsize=12)
    p1.insert_text((360, 75), "160", fontsize=12)
    p1.insert_text((30, 110), "Idli", fontsize=12)
    p1.insert_text((220, 110), "1", fontsize=12)
    p1.insert_text((360, 110), "50", fontsize=12)
    p2 = doc.new_page(width=500, height=300)
    p2.insert_text((30, 60), "Thank you for visiting.", fontsize=12)
    data = doc.tobytes()
    doc.close()
    return data


def build_synthetic_fixtures() -> list[dict[str, Any]]:
    """Deterministic synthetic fixtures covering EN/HI/MR menus, tables, mixed pages, and PDFs."""
    return [
        {
            "id": "menu_en_dosa_milestone",
            "kind": "boxes",
            "language": "en",
            "layout": "menu",
            "image_shape": (500, 1000),
            "grid": None,
            "detections": [
                _w("SNACKS", 30, 0, 1),
                _w("Dosa", 30, 50, 2),
                _w("₹80", 800, 50, 2),
                _w("Idli", 30, 100, 3),
                _w("₹50", 800, 100, 3),
                _w("Poha", 30, 150, 4),
                _w("₹40", 800, 150, 4),
            ],
            "rendered_text": "SNACKS\nDosa  ₹80\nIdli  ₹50\nPoha  ₹40",
            "expected_text": "SNACKS\nDosa — ₹80\nIdli — ₹50\nPoha — ₹40",
            "expected_pairs": [
                ("SNACKS", "Dosa", "", "₹80"),
                ("SNACKS", "Idli", "", "₹50"),
                ("SNACKS", "Poha", "", "₹40"),
            ],
            "protected_numbers": ["₹80", "₹50", "₹40"],
        },
        {
            "id": "menu_en_quantity_250ml",
            "kind": "boxes",
            "language": "en",
            "layout": "menu",
            "image_shape": (300, 1000),
            "grid": None,
            "detections": [
                _w("DRINKS", 30, 0, 1),
                _w("Mango", 30, 50, 2),
                _w("Juice", 110, 50, 2),
                _w("250", 190, 50, 2),
                _w("ml", 270, 50, 2),
                _w("₹60", 800, 50, 2),
                _w("Lassi", 30, 100, 3),
                _w("250", 110, 100, 3),
                _w("ml", 190, 100, 3),
                _w("₹70", 800, 100, 3),
            ],
            "rendered_text": "DRINKS\nMango Juice 250 ml  ₹60\nLassi 250 ml  ₹70",
            "expected_text": "DRINKS\nMango Juice 250 ml — ₹60\nLassi 250 ml — ₹70",
            "expected_pairs": [
                ("DRINKS", "Mango Juice 250 ml", "", "₹60"),
                ("DRINKS", "Lassi 250 ml", "", "₹70"),
            ],
            "protected_numbers": ["250 ml", "₹60", "₹70"],
        },
        {
            "id": "menu_mr_devanagari",
            "kind": "boxes",
            "language": "mr",
            "layout": "menu",
            "image_shape": (400, 1000),
            "grid": None,
            "detections": [
                _w("नाश्ता", 30, 0, 1, width=90, height=26),
                _w("पोहे", 30, 50, 2),
                _w("₹४०", 800, 50, 2),
                _w("डोसा", 30, 100, 3),
                _w("₹१५०", 800, 100, 3),
                _w("थाली", 30, 150, 4),
                _w("१५०", 720, 150, 4),
                _w("रुपये", 800, 150, 4),
            ],
            "rendered_text": "नाश्ता\nपोहे  ₹४०\nडोसा  ₹१५०\nथाली  १५० रुपये",
            "expected_text": "नाश्ता\nपोहे — ₹४०\nडोसा — ₹१५०\nथाली — १५० रुपये",
            "expected_pairs": [
                ("नाश्ता", "पोहे", "", "₹४०"),
                ("नाश्ता", "डोसा", "", "₹१५०"),
                ("नाश्ता", "थाली", "", "१५० रुपये"),
            ],
            "protected_numbers": ["₹४०", "₹१५०", "१५० रुपये"],
        },
        {
            "id": "ruled_table_hi_en_blank_cell",
            "kind": "boxes",
            "language": "hi",
            "layout": "ruled_table",
            "image_shape": (420, 620),
            "grid": {"xLines": [50, 210, 390, 570], "yLines": [60, 120, 200, 280]},
            "detections": [
                _w("Item", 70, 80, 1, width=50, height=18),
                _w("Notes", 230, 80, 1, width=50, height=18),
                _w("Amount", 410, 80, 1, width=70, height=18),
                _w("Fee", 70, 145, 2, width=40, height=18),
                _w("₹1,250.50", 410, 145, 2, width=90, height=18),
                _w("Discount", 70, 225, 3, width=75, height=18),
                _w("Early", 230, 225, 3, width=50, height=18),
                _w("१५%", 410, 225, 3, width=45, height=18),
            ],
            "rendered_text": "Item Notes Amount\nFee ₹1,250.50\nDiscount Early १५%",
            "expected_text": "Item | Notes | Amount\nFee |  | ₹1,250.50\nDiscount | Early | १५%",
            "expected_cells": [
                (1, 0, 0, 0, "Item"),
                (1, 0, 0, 1, "Notes"),
                (1, 0, 0, 2, "Amount"),
                (1, 0, 1, 0, "Fee"),
                (1, 0, 1, 1, ""),
                (1, 0, 1, 2, "₹1,250.50"),
                (1, 0, 2, 0, "Discount"),
                (1, 0, 2, 1, "Early"),
                (1, 0, 2, 2, "१५%"),
            ],
            "protected_numbers": ["₹1,250.50", "१५%"],
        },
        {
            "id": "mixed_en_heading_table_footer",
            "kind": "boxes",
            "language": "en",
            "layout": "mixed_page",
            "image_shape": (350, 600),
            "grid": None,
            "detections": [
                _w("INVOICE", 30, 10, 1, width=85, height=18),
                _w("Item", 30, 70, 2, width=50, height=18),
                _w("Qty", 250, 70, 2, width=40, height=18),
                _w("Price", 450, 70, 2, width=55, height=18),
                _w("Dosa", 30, 115, 3, width=50, height=18),
                _w("2", 250, 115, 3, width=20, height=18),
                _w("₹160", 450, 115, 3, width=50, height=18),
                _w("Idli", 30, 160, 4, width=45, height=18),
                _w("1", 250, 160, 4, width=20, height=18),
                _w("₹50", 450, 160, 4, width=45, height=18),
                _w("Thank", 30, 260, 5, width=60, height=18),
                _w("you.", 100, 260, 5, width=40, height=18),
            ],
            "rendered_text": "INVOICE\nItem  Qty  Price\nDosa  2  ₹160\nIdli  1  ₹50\nThank you.",
            "expected_text": "INVOICE\nItem | Qty | Price\nDosa | 2 | ₹160\nIdli | 1 | ₹50\nThank you.",
            "expected_cells": [
                (1, 0, 0, 0, "Item"),
                (1, 0, 0, 1, "Qty"),
                (1, 0, 0, 2, "Price"),
                (1, 0, 1, 0, "Dosa"),
                (1, 0, 1, 1, "2"),
                (1, 0, 1, 2, "₹160"),
                (1, 0, 2, 0, "Idli"),
                (1, 0, 2, 1, "1"),
                (1, 0, 2, 2, "₹50"),
            ],
            "protected_numbers": ["₹160", "₹50"],
        },
        {
            "id": "pdf_en_native_table_and_prose",
            "kind": "pdf_bytes",
            "language": "en",
            "layout": "pdf",
            "pdf_bytes": _make_native_table_pdf(),
            "expected_text": "Item | Qty | Price\nDosa | 2 | 160\nIdli | 1 | 50\nThank you for visiting.",
            "expected_cells": [
                (1, 0, 0, 0, "Item"),
                (1, 0, 0, 1, "Qty"),
                (1, 0, 0, 2, "Price"),
                (1, 0, 1, 0, "Dosa"),
                (1, 0, 1, 1, "2"),
                (1, 0, 1, 2, "160"),
                (1, 0, 2, 0, "Idli"),
                (1, 0, 2, 1, "1"),
                (1, 0, 2, 2, "50"),
            ],
            "protected_numbers": ["160", "50"],
        },
    ]


class _NoOpProvider(OCRProvider):
    name = "local"

    def extract_document(self, image_input, language: str = "en", **options) -> OCRResult:
        raise AssertionError("Native PDF benchmark must not invoke raster OCR")


def _percentile(values: Sequence[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, int(round((pct / 100.0) * (len(ordered) - 1))))
    return round(ordered[idx], 4)


def run_benchmark(
    fixtures: Sequence[Mapping[str, Any]],
    *,
    modes: Sequence[str] = ("legacy", "layout_v1"),
) -> dict[str, Any]:
    """Run offline benchmark across modes with outbound sockets strictly denied."""
    summary: dict[str, Any] = {
        "evidence_scope": "synthetic_deterministic_fixtures",
        "network_denied": True,
        "sample_count": len(fixtures),
        "modes": {},
    }

    with patch.object(
        socket, "create_connection", side_effect=AssertionError("Outbound network denied")
    ):
        for mode in modes:
            cfg = load_ocr_config(
                {"OCR_PROVIDER": "local", "AKSHARBUDDY_OCR_PIPELINE": mode},
                strict_cloud_key=False,
            )
            set_ocr_router_for_testing(
                HybridOCRRouter(cfg, local_provider=_NoOpProvider(), cloud_provider=None)
            )
            try:
                latencies_ms: list[float] = []
                cer_scores: list[float] = []
                all_exp_cells: list[tuple] = []
                all_act_cells: list[tuple] = []
                all_exp_pairs: list[tuple] = []
                all_act_pairs: list[tuple] = []
                wrong_numbers = 0
                exact_matches = 0
                by_group: dict[str, dict[str, list]] = defaultdict(
                    lambda: {"cer": [], "exact": [], "wrong_nums": []}
                )

                for fx in fixtures:
                    # Warm-up 1 pass before timing
                    if fx["kind"] == "boxes":
                        analyze_structure(
                            fx["image_shape"],
                            fx["detections"],
                            fx["grid"],
                            fx["rendered_text"],
                            pipeline=mode,
                        )

                    t0 = time.perf_counter()
                    if fx["kind"] == "boxes":
                        struct = analyze_structure(
                            fx["image_shape"],
                            fx["detections"],
                            fx["grid"],
                            fx["rendered_text"],
                            pipeline=mode,
                        )
                        actual_text = render_structure(struct)
                    elif fx["kind"] == "pdf_bytes":
                        res = process_pdf(
                            FileStorage(io.BytesIO(fx["pdf_bytes"]), filename="bench.pdf"),
                            language=fx["language"],
                            pipeline=mode,
                        )
                        struct = res.get("structuredContent")
                        actual_text = render_structure(struct) if struct else res.get("extractedText", "")
                    else:
                        raise ValueError(f"Unsupported fixture kind: {fx['kind']}")
                    dt_ms = (time.perf_counter() - t0) * 1000.0
                    latencies_ms.append(dt_ms)

                    cer = compute_cer(fx["expected_text"], actual_text)
                    cer_scores.append(cer)
                    is_exact = normalize_for_cer(fx["expected_text"]) == normalize_for_cer(actual_text)
                    if is_exact:
                        exact_matches += 1

                    fx_wrong_nums = sum(
                        1 for token in fx.get("protected_numbers", []) if token not in actual_text
                    )
                    wrong_numbers += fx_wrong_nums

                    if "expected_cells" in fx:
                        all_exp_cells.extend(fx["expected_cells"])
                        all_act_cells.extend(extract_table_cells(struct))
                    if "expected_pairs" in fx:
                        all_exp_pairs.extend(fx["expected_pairs"])
                        all_act_pairs.extend(extract_menu_pairs(struct))

                    grp = f"{fx['language']}/{fx['layout']}"
                    by_group[grp]["cer"].append(cer)
                    by_group[grp]["exact"].append(1 if is_exact else 0)
                    by_group[grp]["wrong_nums"].append(fx_wrong_nums)

                cell_p, cell_r, cell_f1, cell_fp, cell_fn = multiset_prf1(
                    all_exp_cells, all_act_cells
                )
                pair_p, pair_r, pair_f1, pair_fp, pair_fn = multiset_prf1(
                    all_exp_pairs, all_act_pairs
                )

                summary["modes"][mode] = {
                    "n": len(fixtures),
                    "mean_cer": round(statistics.mean(cer_scores), 4) if cer_scores else 0.0,
                    "exact_match_rate": round(exact_matches / max(1, len(fixtures)), 4),
                    "cell_precision": cell_p,
                    "cell_recall": cell_r,
                    "cell_f1": cell_f1,
                    "cell_wrong": cell_fp,
                    "cell_missing": cell_fn,
                    "pair_precision": pair_p,
                    "pair_recall": pair_r,
                    "pair_f1": pair_f1,
                    "pair_wrong": pair_fp,
                    "pair_missing": pair_fn,
                    "wrong_numbers": wrong_numbers,
                    "p50_ms": _percentile(latencies_ms, 50),
                    "p95_ms": _percentile(latencies_ms, 95),
                    "breakdown": {
                        grp: {
                            "n": len(vals["cer"]),
                            "mean_cer": round(statistics.mean(vals["cer"]), 4),
                            "exact_matches": sum(vals["exact"]),
                            "wrong_numbers": sum(vals["wrong_nums"]),
                        }
                        for grp, vals in sorted(by_group.items())
                    },
                }
            finally:
                set_ocr_router_for_testing(None)

    return summary


def format_markdown_comparison(report: Mapping[str, Any]) -> str:
    lines = [
        "| Mode | n | Mean CER | Exact Match | Cell F1 | Pair F1 | Wrong Numbers | p50 ms | p95 ms |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for mode, stats in report["modes"].items():
        lines.append(
            f"| {mode} | {stats['n']} | {stats['mean_cer']:.4f} | "
            f"{stats['exact_match_rate']:.2%} | {stats['cell_f1']:.4f} | "
            f"{stats['pair_f1']:.4f} | {stats['wrong_numbers']} | "
            f"{stats['p50_ms']:.2f} | {stats['p95_ms']:.2f} |"
        )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Offline OCR & layout benchmark runner.")
    parser.add_argument("--markdown", action="store_true", help="Print Markdown table")
    args = parser.parse_args()
    report = run_benchmark(build_synthetic_fixtures())
    if args.markdown:
        print(format_markdown_comparison(report))
    else:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
