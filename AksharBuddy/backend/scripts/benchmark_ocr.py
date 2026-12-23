"""Reproducible OCR benchmark harness and deterministic evaluation scorer (Phase 2).

Supports:
- Local AksharBuddy OCR/native extraction baseline (default, offline).
- Optional opt-in live OCR.space evaluation (--provider ocrspace --live-consent)
  strictly restricted to manifest entries marked ``synthetic: true`` and bounded
  by an explicit ``--max-requests`` quota cap.
- Deterministic NFC-normalized CER, Indic akshara-cluster CER, WER, blank-page
  accounting, critical token preservation, reading-order pair accuracy, and
  table cell / empty-cell alignment scoring.
- Never tunes on held-out samples; ``--split dev|heldout|all`` isolates splits.
- Saves predictions, Build Book CSV rows, and JSON summary reports locally only.
"""

from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
import hashlib
import io
import json
import math
from pathlib import Path
import re
import statistics
import sys
import time
from typing import Any, Callable, Mapping
import unicodedata

# Allow running as `python scripts/benchmark_ocr.py` from AksharBuddy/backend
_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from werkzeug.datastructures import FileStorage

from scripts.smoke_ocrspace import (
    DEFAULT_CONNECT_TIMEOUT,
    DEFAULT_ENV_PATH,
    DEFAULT_READ_TIMEOUT,
    SmokeError,
    load_config as load_ocrspace_config,
    run_smoke_request,
)


CSV_COLUMNS = [
    "sample_id",
    "language",
    "category",
    "provider",
    "engine",
    "reference_path",
    "prediction_path",
    "cer",
    "wer",
    "latency_ms",
    "status",
    "layout_score",
    "notes",
]

VALID_SPLITS = ("dev", "heldout")
NATIVE_ONLY_CATEGORIES = frozenset({"digital_pdf", "docx"})
DEFAULT_MAX_LIVE_REQUESTS = 15


class BenchmarkError(Exception):
    """Base error for benchmark manifest, runner, or consent failures."""


class ManifestError(BenchmarkError, ValueError):
    """Raised when a benchmark manifest is missing required fields or invalid."""


class ConsentOrQuotaError(BenchmarkError, PermissionError):
    """Raised when live cloud execution lacks explicit consent or synthetic flag."""


@dataclass(frozen=True)
class BenchmarkSample:
    sample_id: str
    language: str
    category: str
    split: str
    synthetic: bool
    source_path: Path
    reference_path: Path | None
    is_blank: bool = False
    preparation_variant: str = "raw"
    critical_tokens: tuple[str, ...] = ()
    expected_blocks: tuple[str, ...] = ()
    expected_table: dict[str, Any] | None = None
    notes: str = ""


# ── Unicode Normalization & Edit Distance ────────────────────────────────────

def normalize_text(text: str, *, whitespace_policy: str = "collapse") -> str:
    """Apply NFC Unicode normalization and a documented whitespace policy.

    Policies:
    - ``collapse`` (default): normalize CRLF/CR to LF, strip edges, collapse all
      whitespace runs into a single ASCII space.
    - ``preserve_newlines``: normalize CRLF/CR to LF, collapse horizontal spaces
      per line, drop blank lines, and strip edges.
    """
    if not isinstance(text, str):
        raise TypeError("Text must be a string.")
    nfc = unicodedata.normalize("NFC", text).replace("\r\n", "\n").replace("\r", "\n")
    if whitespace_policy == "collapse":
        return " ".join(nfc.split())
    if whitespace_policy == "preserve_newlines":
        lines = [" ".join(line.split()) for line in nfc.splitlines()]
        return "\n".join(line for line in lines if line)
    raise ValueError(f"Unsupported whitespace_policy: {whitespace_policy!r}")


def strip_markdown_markup(text: str) -> str:
    """Deterministically strip Markdown heading prefixes and table pipes/rules.

    Used only as an explicit secondary view for Engine 3 Markdown outputs; raw
    scores are always recorded alongside it.
    """
    cleaned_lines = []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if re.match(r"^\|?[\s:\-|]+\|?$", stripped) and "-" in stripped and "|" in stripped:
            continue
        stripped = re.sub(r"^#{1,6}\s+", "", stripped)
        if "|" in stripped:
            stripped = stripped.replace("|", " ")
        cleaned_lines.append(stripped)
    return "\n".join(cleaned_lines)


def edit_distance_ops(reference_seq: list[Any] | str, prediction_seq: list[Any] | str) -> dict[str, int]:
    """Compute exact Levenshtein distance and substitution/deletion/insertion counts.

    Tie-breaking priority on equal cost: match/substitution, then deletion, then
    insertion — fully deterministic across runs and platforms.
    """
    ref_len = len(reference_seq)
    pred_len = len(prediction_seq)

    # Store (cost, substitutions, deletions, insertions) per DP cell
    prev = [(j, 0, 0, j) for j in range(pred_len + 1)]
    for i in range(1, ref_len + 1):
        ref_item = reference_seq[i - 1]
        curr = [(i, 0, i, 0)]
        for j in range(1, pred_len + 1):
            pred_item = prediction_seq[j - 1]
            sub_cost = 0 if ref_item == pred_item else 1
            diag = prev[j - 1]
            cand_diag = (diag[0] + sub_cost, diag[1] + sub_cost, diag[2], diag[3])
            up = prev[j]
            cand_del = (up[0] + 1, up[1], up[2] + 1, up[3])
            left = curr[j - 1]
            cand_ins = (left[0] + 1, left[1], left[2], left[3] + 1)

            best = cand_diag
            if cand_del[0] < best[0]:
                best = cand_del
            if cand_ins[0] < best[0]:
                best = cand_ins
            curr.append(best)
        prev = curr

    edits, subs, dels, ins = prev[pred_len]
    return {
        "edits": edits,
        "substitutions": subs,
        "deletions": dels,
        "insertions": ins,
        "ref_length": ref_len,
        "pred_length": pred_len,
    }


def segment_indic_clusters(text: str) -> list[str]:
    """Segment NFC text into grapheme/akshara-aware clusters for Indic scripts.

    Groups combining marks (Unicode categories Mn, Mc) and Devanagari virama
    (U+094D) + following consonant into a single orthographic cluster so Indic
    matra/conjunct errors can be inspected alongside raw codepoint CER.
    """
    nfc = unicodedata.normalize("NFC", text)
    clusters: list[str] = []
    i = 0
    n = len(nfc)
    while i < n:
        ch = nfc[i]
        cluster = ch
        i += 1
        while i < n:
            nxt = nfc[i]
            cat = unicodedata.category(nxt)
            if cat in ("Mn", "Mc") or nxt in ("\u200c", "\u200d"):
                cluster += nxt
                i += 1
                # Virama (halant) joins with the following consonant into an akshara
                if nxt == "\u094d" and i < n and unicodedata.category(nfc[i]).startswith("L"):
                    cluster += nfc[i]
                    i += 1
            else:
                break
        clusters.append(cluster)
    return clusters


# ── Core Deterministic Metrics ───────────────────────────────────────────────

def compute_cer(
    reference: str,
    prediction: str,
    *,
    whitespace_policy: str = "collapse",
) -> dict[str, Any]:
    """Compute character error rate (NFC normalized). Handles blank references separately."""
    ref_norm = normalize_text(reference, whitespace_policy=whitespace_policy)
    pred_norm = normalize_text(prediction, whitespace_policy=whitespace_policy)

    if not ref_norm:
        return {
            "cer": None,
            "edits": len(pred_norm),
            "substitutions": 0,
            "deletions": 0,
            "insertions": len(pred_norm),
            "ref_length": 0,
            "pred_length": len(pred_norm),
            "is_blank_reference": True,
            "blank_correct": len(pred_norm) == 0,
            "hallucinated_on_blank": len(pred_norm) > 0,
        }

    ops = edit_distance_ops(ref_norm, pred_norm)
    return {
        "cer": round(ops["edits"] / ops["ref_length"], 6),
        **ops,
        "is_blank_reference": False,
        "blank_correct": None,
        "hallucinated_on_blank": False,
    }


def compute_indic_cluster_cer(
    reference: str,
    prediction: str,
    *,
    whitespace_policy: str = "collapse",
) -> dict[str, Any]:
    """Compute grapheme/akshara-cluster error rate for Indic and Latin scripts."""
    ref_norm = normalize_text(reference, whitespace_policy=whitespace_policy)
    pred_norm = normalize_text(prediction, whitespace_policy=whitespace_policy)
    if not ref_norm:
        pred_clusters = segment_indic_clusters(pred_norm)
        return {
            "cluster_cer": None,
            "edits": len(pred_clusters),
            "ref_length": 0,
            "pred_length": len(pred_clusters),
            "is_blank_reference": True,
        }
    ref_clusters = segment_indic_clusters(ref_norm)
    pred_clusters = segment_indic_clusters(pred_norm)
    ops = edit_distance_ops(ref_clusters, pred_clusters)
    return {
        "cluster_cer": round(ops["edits"] / ops["ref_length"], 6),
        **ops,
        "is_blank_reference": False,
    }


def compute_wer(reference: str, prediction: str) -> dict[str, Any]:
    """Compute word error rate using deterministic NFC whitespace tokenization."""
    ref_words = normalize_text(reference, whitespace_policy="collapse").split()
    pred_words = normalize_text(prediction, whitespace_policy="collapse").split()

    if not ref_words:
        return {
            "wer": None,
            "edits": len(pred_words),
            "substitutions": 0,
            "deletions": 0,
            "insertions": len(pred_words),
            "ref_length": 0,
            "pred_length": len(pred_words),
            "is_blank_reference": True,
            "blank_correct": len(pred_words) == 0,
            "hallucinated_on_blank": len(pred_words) > 0,
        }

    ops = edit_distance_ops(ref_words, pred_words)
    return {
        "wer": round(ops["edits"] / ops["ref_length"], 6),
        **ops,
        "is_blank_reference": False,
        "blank_correct": None,
        "hallucinated_on_blank": False,
    }


def compute_reading_order_score(
    expected_blocks: list[str] | tuple[str, ...],
    prediction: str,
) -> float | None:
    """Fraction of annotated block-order pairs preserved; missing blocks are penalized."""
    blocks = [normalize_text(b) for b in expected_blocks if normalize_text(b)]
    if not blocks:
        return None
    pred_norm = normalize_text(prediction)

    positions: list[int | None] = []
    for block in blocks:
        idx = pred_norm.find(block)
        positions.append(idx if idx >= 0 else None)

    if len(blocks) == 1:
        return 1.0 if positions[0] is not None else 0.0

    total_pairs = 0
    correct_pairs = 0
    for i in range(len(positions)):
        for j in range(i + 1, len(positions)):
            total_pairs += 1
            if (
                positions[i] is not None
                and positions[j] is not None
                and positions[i] < positions[j]
            ):
                correct_pairs += 1
    return round(correct_pairs / total_pairs, 6)


def parse_markdown_table(text: str) -> dict[str, Any] | None:
    """Deterministically extract the first GFM Markdown table from text, if present."""
    lines = [line.strip() for line in text.replace("\r\n", "\n").splitlines()]
    for idx in range(len(lines) - 1):
        header_line = lines[idx]
        sep_line = lines[idx + 1]
        if "|" not in header_line or "|" not in sep_line:
            continue
        if not re.match(r"^\|?[\s:\-|]+\|?$", sep_line) or "-" not in sep_line:
            continue

        def split_row(raw_line: str) -> list[str]:
            trimmed = raw_line.strip()
            if trimmed.startswith("|"):
                trimmed = trimmed[1:]
            if trimmed.endswith("|"):
                trimmed = trimmed[:-1]
            return [normalize_text(cell) for cell in trimmed.split("|")]

        headers = split_row(header_line)
        sep_cells = split_row(sep_line)
        if len(headers) < 2 or len(sep_cells) != len(headers):
            continue
        rows = []
        cursor = idx + 2
        while cursor < len(lines) and "|" in lines[cursor] and lines[cursor]:
            row = split_row(lines[cursor])
            if len(row) < len(headers):
                row.extend([""] * (len(headers) - len(row)))
            rows.append(row[: len(headers)])
            cursor += 1
        return {"type": "table", "headers": headers, "rows": rows}
    return None


def extract_table_from_structure(structure: dict[str, Any] | None) -> dict[str, Any] | None:
    """Return the first table block from AksharBuddy structuredContent, if present."""
    if not isinstance(structure, dict):
        return None
    for block in structure.get("blocks", []):
        if isinstance(block, dict) and block.get("type") == "table":
            return block
    return None


def compute_table_score(
    expected_table: dict[str, Any] | None,
    predicted_table: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Evaluate table cell accuracy, row/column alignment, and empty-cell preservation."""
    if not expected_table:
        return None
    exp_grid = [
        [normalize_text(str(c)) for c in expected_table.get("headers", [])],
        *[
            [normalize_text(str(c)) for c in row]
            for row in expected_table.get("rows", [])
        ],
    ]
    exp_rows = len(exp_grid)
    exp_cols = max((len(r) for r in exp_grid), default=0)
    if exp_rows == 0 or exp_cols == 0:
        return None

    if not predicted_table:
        total_cells = exp_rows * exp_cols
        exp_empty = sum(
            1
            for r in range(exp_rows)
            for c in range(exp_cols)
            if (c >= len(exp_grid[r]) or exp_grid[r][c] == "")
        )
        return {
            "cell_accuracy": 0.0,
            "row_aligned": False,
            "col_aligned": False,
            "empty_cell_preservation": 0.0 if exp_empty > 0 else None,
            "expected_cells": total_cells,
            "matched_cells": 0,
        }

    pred_grid = [
        [normalize_text(str(c)) for c in predicted_table.get("headers", [])],
        *[
            [normalize_text(str(c)) for c in row]
            for row in predicted_table.get("rows", [])
        ],
    ]
    pred_rows = len(pred_grid)
    pred_cols = max((len(r) for r in pred_grid), default=0)

    max_rows = max(exp_rows, pred_rows)
    max_cols = max(exp_cols, pred_cols)
    matched = 0
    total_cells = max_rows * max_cols
    empty_total = 0
    empty_preserved = 0

    for r in range(max_rows):
        for c in range(max_cols):
            e_val = exp_grid[r][c] if (r < exp_rows and c < len(exp_grid[r])) else None
            p_val = pred_grid[r][c] if (r < pred_rows and c < len(pred_grid[r])) else None
            if e_val is not None and e_val == "":
                empty_total += 1
                if p_val == "":
                    empty_preserved += 1
            if e_val is not None and p_val is not None and e_val == p_val:
                matched += 1

    return {
        "cell_accuracy": round(matched / total_cells, 6),
        "row_aligned": exp_rows == pred_rows,
        "col_aligned": exp_cols == pred_cols,
        "empty_cell_preservation": (
            round(empty_preserved / empty_total, 6) if empty_total > 0 else None
        ),
        "expected_cells": exp_rows * exp_cols,
        "matched_cells": matched,
    }


def compute_critical_token_preservation(
    critical_tokens: list[str] | tuple[str, ...],
    prediction: str,
) -> dict[str, Any] | None:
    """Verify exact NFC-normalized preservation of critical names, numbers, dates, units."""
    tokens = [normalize_text(t) for t in critical_tokens if normalize_text(t)]
    if not tokens:
        return None
    pred_norm = normalize_text(prediction)
    preserved = [t for t in tokens if t in pred_norm]
    missing = [t for t in tokens if t not in pred_norm]
    return {
        "total": len(tokens),
        "preserved_count": len(preserved),
        "missing_tokens": missing,
        "preservation_rate": round(len(preserved) / len(tokens), 6),
    }


def percentile(values: list[float], pct: float) -> float | None:
    """Deterministic nearest-rank percentile (e.g. pct=95 for p95)."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil((pct / 100.0) * len(ordered)))
    return round(ordered[min(rank, len(ordered)) - 1], 2)


# ── Manifest Loading ─────────────────────────────────────────────────────────

def load_manifest(
    manifest_path: Path,
    *,
    split: str = "all",
    languages: set[str] | None = None,
) -> list[BenchmarkSample]:
    """Load and validate a JSON benchmark manifest."""
    if not manifest_path.is_file():
        raise ManifestError(f"Manifest file not found: {manifest_path}")

    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ManifestError(f"Could not parse manifest JSON: {exc}") from exc

    entries = raw.get("samples") if isinstance(raw, dict) else raw
    if not isinstance(entries, list) or not entries:
        raise ManifestError("Manifest must contain a non-empty list of samples.")

    base_dir = manifest_path.parent
    seen_ids: set[str] = set()
    samples: list[BenchmarkSample] = []

    for idx, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise ManifestError(f"Manifest entry {idx} must be a JSON object.")

        sample_id = str(entry.get("sample_id") or "").strip()
        if not sample_id:
            raise ManifestError(f"Manifest entry {idx} is missing 'sample_id'.")
        if sample_id in seen_ids:
            raise ManifestError(f"Duplicate sample_id in manifest: '{sample_id}'.")
        seen_ids.add(sample_id)

        language = str(entry.get("language") or "").strip().lower()
        if language not in ("en", "hi", "mr", "mixed"):
            raise ManifestError(
                f"Sample '{sample_id}' has unsupported language '{language}'. "
                "Use en, hi, mr, or mixed."
            )

        category = str(entry.get("category") or "").strip()
        if not category:
            raise ManifestError(f"Sample '{sample_id}' is missing 'category'.")

        entry_split = str(entry.get("split") or "dev").strip().lower()
        if entry_split not in VALID_SPLITS:
            raise ManifestError(
                f"Sample '{sample_id}' has invalid split '{entry_split}'. Use 'dev' or 'heldout'."
            )

        if split != "all" and entry_split != split:
            continue
        if languages and language not in languages:
            continue

        synthetic = entry.get("synthetic")
        if not isinstance(synthetic, bool):
            raise ManifestError(
                f"Sample '{sample_id}' must declare boolean 'synthetic' (true/false)."
            )

        source_raw = entry.get("source_path")
        if not isinstance(source_raw, str) or not source_raw.strip():
            raise ManifestError(f"Sample '{sample_id}' is missing 'source_path'.")
        source_path = (base_dir / source_raw).resolve()

        is_blank = bool(entry.get("is_blank", False))
        ref_raw = entry.get("reference_path")
        ref_path: Path | None = None
        if isinstance(ref_raw, str) and ref_raw.strip():
            ref_path = (base_dir / ref_raw).resolve()
        elif not is_blank:
            raise ManifestError(
                f"Non-blank sample '{sample_id}' must provide 'reference_path'."
            )

        critical = tuple(str(t) for t in (entry.get("critical_tokens") or []))
        expected_blocks = tuple(str(b) for b in (entry.get("expected_blocks") or []))
        expected_table = entry.get("expected_table")
        if expected_table is not None and not isinstance(expected_table, dict):
            raise ManifestError(f"Sample '{sample_id}' expected_table must be an object.")

        samples.append(
            BenchmarkSample(
                sample_id=sample_id,
                language=language,
                category=category,
                split=entry_split,
                synthetic=synthetic,
                source_path=source_path,
                reference_path=ref_path,
                is_blank=is_blank,
                preparation_variant=str(entry.get("preparation_variant") or "raw"),
                critical_tokens=critical,
                expected_blocks=expected_blocks,
                expected_table=expected_table,
                notes=str(entry.get("notes") or ""),
            )
        )

    return samples


def _sha256_file(path: Path) -> str | None:
    if not path.is_file():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read_reference(sample: BenchmarkSample) -> str:
    if sample.is_blank and sample.reference_path is None:
        return ""
    if sample.reference_path is None or not sample.reference_path.is_file():
        raise ManifestError(
            f"Reference file not found for '{sample.sample_id}': {sample.reference_path}"
        )
    return sample.reference_path.read_text(encoding="utf-8")


# ── Provider Execution Adapters ──────────────────────────────────────────────

def run_local_sample(sample: BenchmarkSample) -> dict[str, Any]:
    """Run existing AksharBuddy local extraction baseline without modifying app code."""
    if not sample.source_path.is_file():
        return {
            "status": "error",
            "text": "",
            "structure": None,
            "latency_ms": 0.0,
            "engine": "local",
            "cloud_requests": 0,
            "error": f"Source file missing: {sample.source_path.name}",
        }

    ocr_lang = "hi" if sample.language == "mixed" else sample.language
    suffix = sample.source_path.suffix.lower()
    started = time.perf_counter()

    try:
        if suffix == ".pdf":
            from input_processing.pdf_processor import process_pdf

            raw = sample.source_path.read_bytes()
            fs = FileStorage(io.BytesIO(raw), filename=sample.source_path.name)
            res = process_pdf(fs, language=ocr_lang)
            elapsed = round((time.perf_counter() - started) * 1000.0, 2)
            if res.get("status") != "success":
                return {
                    "status": "no_text" if sample.is_blank else "error",
                    "text": "",
                    "structure": None,
                    "latency_ms": elapsed,
                    "engine": "pymupdf+local",
                    "cloud_requests": 0,
                    "error": res.get("error") or "PDF extraction failed",
                }
            return {
                "status": "ok",
                "text": res.get("extractedText", ""),
                "structure": res.get("structuredContent"),
                "latency_ms": elapsed,
                "engine": "pymupdf+local",
                "cloud_requests": 0,
                "error": "",
            }

        if suffix == ".docx":
            from input_processing.docx_processor import process_docx

            raw = sample.source_path.read_bytes()
            fs = FileStorage(io.BytesIO(raw), filename=sample.source_path.name)
            res = process_docx(fs)
            elapsed = round((time.perf_counter() - started) * 1000.0, 2)
            if res.get("status") != "success":
                return {
                    "status": "error",
                    "text": "",
                    "structure": None,
                    "latency_ms": elapsed,
                    "engine": "python-docx",
                    "cloud_requests": 0,
                    "error": res.get("error") or "DOCX extraction failed",
                }
            return {
                "status": "ok",
                "text": res.get("extractedText", ""),
                "structure": res.get("structuredContent"),
                "latency_ms": elapsed,
                "engine": "python-docx",
                "cloud_requests": 0,
                "error": "",
            }

        from modules.ocr import extract_document

        doc = extract_document(sample.source_path, language=ocr_lang)
        elapsed = round((time.perf_counter() - started) * 1000.0, 2)
        text = doc.get("text") or ""
        if not text.strip():
            return {
                "status": "no_text",
                "text": "",
                "structure": doc.get("structure"),
                "latency_ms": elapsed,
                "engine": "tesseract",
                "cloud_requests": 0,
                "error": "No text detected",
            }
        return {
            "status": "ok",
            "text": text,
            "structure": doc.get("structure"),
            "latency_ms": elapsed,
            "engine": "tesseract",
            "cloud_requests": 0,
            "error": "",
        }
    except Exception as exc:
        elapsed = round((time.perf_counter() - started) * 1000.0, 2)
        return {
            "status": "error",
            "text": "",
            "structure": None,
            "latency_ms": elapsed,
            "engine": "local",
            "cloud_requests": 0,
            "error": f"{type(exc).__name__}: {exc}",
        }


def run_ocrspace_sample(
    sample: BenchmarkSample,
    config: Any,
    *,
    http_post: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Run one synthetic sample through OCR.space (never calls cloud for native docs)."""
    if sample.category in NATIVE_ONLY_CATEGORIES or sample.source_path.suffix.lower() == ".docx":
        # Native digital PDF/DOCX must never invoke cloud OCR.
        return run_local_sample(sample)

    if not sample.synthetic:
        raise ConsentOrQuotaError(
            f"Refusing cloud OCR on non-synthetic sample '{sample.sample_id}'."
        )

    started = time.perf_counter()
    try:
        res = run_smoke_request(sample.source_path, config, http_post=http_post)
        return {
            "status": "ok",
            "text": res["parsed_text"],
            "structure": None,
            "latency_ms": round(float(res["latency_ms"]), 2),
            "engine": f"engine{config.engine}",
            "cloud_requests": 1,
            "error": "",
            "overlay_line_count": res.get("overlay_line_count", 0),
            "overlay_word_count": res.get("overlay_word_count", 0),
        }
    except SmokeError as exc:
        elapsed = round((time.perf_counter() - started) * 1000.0, 2)
        is_empty = "empty ParsedText" in str(exc)
        return {
            "status": "no_text" if is_empty else "error",
            "text": "",
            "structure": None,
            "latency_ms": elapsed,
            "engine": f"engine{config.engine}",
            "cloud_requests": 1,
            "error": str(exc),
        }


# ── Benchmark Orchestration & Aggregation ────────────────────────────────────

def _compute_group_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(rows)
    non_blank_rows = [r for r in rows if not r["is_blank"]]
    blank_rows = [r for r in rows if r["is_blank"]]

    succeeded_non_blank = [r for r in non_blank_rows if r["status"] == "ok"]
    failed_non_blank = [r for r in non_blank_rows if r["status"] != "ok"]
    blank_correct = [r for r in blank_rows if r.get("blank_correct") is True]

    # Success rate NEVER excludes failures: non-blank ok + blank correctly empty / total
    overall_success = len(succeeded_non_blank) + len(blank_correct)
    success_rate = round(overall_success / total, 6) if total > 0 else None

    total_char_edits = sum(r["cer_detail"]["edits"] for r in succeeded_non_blank)
    total_ref_chars = sum(r["cer_detail"]["ref_length"] for r in succeeded_non_blank)
    aggregate_cer = (
        round(total_char_edits / total_ref_chars, 6) if total_ref_chars > 0 else None
    )

    total_word_edits = sum(r["wer_detail"]["edits"] for r in succeeded_non_blank)
    total_ref_words = sum(r["wer_detail"]["ref_length"] for r in succeeded_non_blank)
    aggregate_wer = (
        round(total_word_edits / total_ref_words, 6) if total_ref_words > 0 else None
    )

    total_cluster_edits = sum(r["cluster_cer_detail"]["edits"] for r in succeeded_non_blank)
    total_ref_clusters = sum(r["cluster_cer_detail"]["ref_length"] for r in succeeded_non_blank)
    aggregate_cluster_cer = (
        round(total_cluster_edits / total_ref_clusters, 6) if total_ref_clusters > 0 else None
    )

    mean_cer = (
        round(
            statistics.mean(r["cer_detail"]["cer"] for r in succeeded_non_blank), 6
        )
        if succeeded_non_blank
        else None
    )
    mean_wer = (
        round(
            statistics.mean(r["wer_detail"]["wer"] for r in succeeded_non_blank), 6
        )
        if succeeded_non_blank
        else None
    )

    latencies = [r["latency_ms"] for r in rows if r["status"] in ("ok", "no_text")]
    layout_scores = [
        r["layout_score"]
        for r in succeeded_non_blank
        if r["layout_score"] is not None
    ]
    table_scores = [
        r["table_score"]
        for r in succeeded_non_blank
        if r["table_score"] is not None
    ]
    token_scores = [
        r["critical_tokens"]
        for r in succeeded_non_blank
        if r["critical_tokens"] is not None
    ]

    return {
        "total_pages": total,
        "non_blank_pages": len(non_blank_rows),
        "succeeded_non_blank_pages": len(succeeded_non_blank),
        "failed_non_blank_pages": len(failed_non_blank),
        "failed_sample_ids": [r["sample_id"] for r in failed_non_blank],
        "blank_pages": len(blank_rows),
        "blank_correct_pages": len(blank_correct),
        "success_rate": success_rate,
        "aggregate_cer": aggregate_cer,
        "mean_cer": mean_cer,
        "aggregate_cluster_cer": aggregate_cluster_cer,
        "aggregate_wer": aggregate_wer,
        "mean_wer": mean_wer,
        "median_latency_ms": round(statistics.median(latencies), 2) if latencies else None,
        "p95_latency_ms": percentile(latencies, 95.0),
        "mean_layout_score": (
            round(statistics.mean(layout_scores), 6) if layout_scores else None
        ),
        "mean_table_cell_accuracy": (
            round(statistics.mean(t["cell_accuracy"] for t in table_scores), 6)
            if table_scores
            else None
        ),
        "critical_token_preservation_rate": (
            round(
                sum(t["preserved_count"] for t in token_scores)
                / sum(t["total"] for t in token_scores),
                6,
            )
            if token_scores and sum(t["total"] for t in token_scores) > 0
            else None
        ),
        "cloud_requests": sum(r["cloud_requests"] for r in rows),
    }


def evaluate_prediction(
    sample: BenchmarkSample,
    reference_text: str,
    prediction_text: str,
    *,
    status: str,
    structure: dict[str, Any] | None = None,
    strip_markdown: bool = False,
) -> dict[str, Any]:
    """Deterministically score a single sample prediction against ground truth."""
    eval_text = (
        strip_markdown_markup(prediction_text)
        if (strip_markdown and status == "ok")
        else prediction_text
    )

    if sample.is_blank:
        cer_detail = compute_cer("", eval_text if status == "ok" else "")
        wer_detail = compute_wer("", eval_text if status == "ok" else "")
        cluster_detail = compute_indic_cluster_cer("", eval_text if status == "ok" else "")
        blank_correct = status == "no_text" or (status == "ok" and not normalize_text(eval_text))
        return {
            "cer_detail": cer_detail,
            "wer_detail": wer_detail,
            "cluster_cer_detail": cluster_detail,
            "blank_correct": blank_correct,
            "reading_order_score": None,
            "table_score": None,
            "layout_score": None,
            "critical_tokens": None,
        }

    if status != "ok":
        return {
            "cer_detail": None,
            "wer_detail": None,
            "cluster_cer_detail": None,
            "blank_correct": None,
            "reading_order_score": None,
            "table_score": None,
            "layout_score": None,
            "critical_tokens": None,
        }

    cer_detail = compute_cer(reference_text, eval_text)
    wer_detail = compute_wer(reference_text, eval_text)
    cluster_detail = compute_indic_cluster_cer(reference_text, eval_text)

    ro_score = (
        compute_reading_order_score(sample.expected_blocks, eval_text)
        if sample.expected_blocks
        else None
    )
    predicted_table = (
        extract_table_from_structure(structure)
        or parse_markdown_table(prediction_text)
    )
    table_score = compute_table_score(sample.expected_table, predicted_table)

    layout_components = []
    if ro_score is not None:
        layout_components.append(ro_score)
    if table_score is not None:
        layout_components.append(table_score["cell_accuracy"])
    layout_score = (
        round(statistics.mean(layout_components), 6) if layout_components else None
    )

    token_detail = (
        compute_critical_token_preservation(sample.critical_tokens, eval_text)
        if sample.critical_tokens
        else None
    )

    return {
        "cer_detail": cer_detail,
        "wer_detail": wer_detail,
        "cluster_cer_detail": cluster_detail,
        "blank_correct": None,
        "reading_order_score": ro_score,
        "table_score": table_score,
        "layout_score": layout_score,
        "critical_tokens": token_detail,
    }


def run_benchmark(
    samples: list[BenchmarkSample],
    *,
    provider: str = "local",
    engine: str = "tesseract",
    output_dir: Path,
    live_consent: bool = False,
    max_requests: int = DEFAULT_MAX_LIVE_REQUESTS,
    strip_markdown: bool = False,
    runner: Callable[[BenchmarkSample], dict[str, Any]] | None = None,
    ocrspace_config: Any = None,
    http_post: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Execute benchmark samples, write local predictions + CSV + JSON summary."""
    if provider not in ("local", "ocrspace"):
        raise BenchmarkError(f"Unsupported provider '{provider}'. Use 'local' or 'ocrspace'.")

    if provider == "ocrspace":
        if not live_consent:
            raise ConsentOrQuotaError(
                "Cloud benchmarking requires explicit --live-consent. "
                "Use --provider local for offline baseline evaluation."
            )
        if max_requests < 0:
            raise BenchmarkError("max_requests must be >= 0.")
        non_synthetic = [
            s.sample_id
            for s in samples
            if not s.synthetic and s.category not in NATIVE_ONLY_CATEGORIES
        ]
        if non_synthetic:
            raise ConsentOrQuotaError(
                "Cloud benchmarking is restricted to synthetic documents only. "
                f"Non-synthetic sample(s): {', '.join(non_synthetic)}"
            )

    run_tag = f"{provider}_{engine}"
    pred_dir = output_dir / "predictions" / run_tag
    pred_dir.mkdir(parents=True, exist_ok=True)

    cloud_used = 0
    detailed_rows: list[dict[str, Any]] = []
    csv_rows: list[dict[str, Any]] = []

    for sample in samples:
        reference_text = _read_reference(sample)
        image_hash = _sha256_file(sample.source_path)

        is_native_doc = (
            sample.category in NATIVE_ONLY_CATEGORIES
            or sample.source_path.suffix.lower() == ".docx"
        )

        if provider == "ocrspace" and not is_native_doc and cloud_used >= max_requests:
            outcome = {
                "status": "skipped_quota",
                "text": "",
                "structure": None,
                "latency_ms": 0.0,
                "engine": engine,
                "cloud_requests": 0,
                "error": f"Skipped: --max-requests budget ({max_requests}) reached",
            }
        elif runner is not None:
            outcome = runner(sample)
        elif provider == "local":
            outcome = run_local_sample(sample)
        else:
            outcome = run_ocrspace_sample(sample, ocrspace_config, http_post=http_post)

        cloud_used += int(outcome.get("cloud_requests", 0))
        status = outcome["status"]
        prediction_text = outcome.get("text") or ""

        pred_file = pred_dir / f"{sample.sample_id}.txt"
        pred_file.write_text(prediction_text, encoding="utf-8")

        scored = evaluate_prediction(
            sample,
            reference_text,
            prediction_text,
            status=status,
            structure=outcome.get("structure"),
            strip_markdown=strip_markdown,
        )

        note_parts = [p for p in (sample.notes, outcome.get("error")) if p]
        row_detail = {
            "sample_id": sample.sample_id,
            "language": sample.language,
            "category": sample.category,
            "split": sample.split,
            "synthetic": sample.synthetic,
            "is_blank": sample.is_blank,
            "preparation_variant": sample.preparation_variant,
            "source_sha256": image_hash,
            "provider": provider,
            "engine": outcome.get("engine") or engine,
            "reference_path": str(sample.reference_path) if sample.reference_path else "",
            "prediction_path": str(pred_file),
            "latency_ms": round(float(outcome.get("latency_ms", 0.0)), 2),
            "status": status,
            "cloud_requests": int(outcome.get("cloud_requests", 0)),
            "notes": "; ".join(note_parts),
            **scored,
        }
        detailed_rows.append(row_detail)

        cer_val = (
            ""
            if (scored["cer_detail"] is None or scored["cer_detail"]["cer"] is None)
            else f"{scored['cer_detail']['cer']:.6f}"
        )
        wer_val = (
            ""
            if (scored["wer_detail"] is None or scored["wer_detail"]["wer"] is None)
            else f"{scored['wer_detail']['wer']:.6f}"
        )
        layout_val = (
            "" if scored["layout_score"] is None else f"{scored['layout_score']:.6f}"
        )
        csv_rows.append(
            {
                "sample_id": sample.sample_id,
                "language": sample.language,
                "category": sample.category,
                "provider": provider,
                "engine": row_detail["engine"],
                "reference_path": row_detail["reference_path"],
                "prediction_path": str(pred_file),
                "cer": cer_val,
                "wer": wer_val,
                "latency_ms": f"{row_detail['latency_ms']:.2f}",
                "status": status,
                "layout_score": layout_val,
                "notes": row_detail["notes"],
            }
        )

    csv_path = output_dir / f"scores_{run_tag}.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        writer.writerows(csv_rows)

    by_language: dict[str, Any] = {}
    for lang in sorted({r["language"] for r in detailed_rows}):
        by_language[lang] = _compute_group_summary(
            [r for r in detailed_rows if r["language"] == lang]
        )

    by_category: dict[str, Any] = {}
    for cat in sorted({r["category"] for r in detailed_rows}):
        by_category[cat] = _compute_group_summary(
            [r for r in detailed_rows if r["category"] == cat]
        )

    native_doc_cloud_calls = sum(
        r["cloud_requests"]
        for r in detailed_rows
        if r["category"] in NATIVE_ONLY_CATEGORIES
    )

    summary = {
        "provider": provider,
        "engine": engine,
        "whitespace_policy": "NFC + collapse whitespace",
        "strip_markdown": strip_markdown,
        "csv_path": str(csv_path),
        "overall": _compute_group_summary(detailed_rows),
        "by_language": by_language,
        "by_category": by_category,
        "native_doc_cloud_calls": native_doc_cloud_calls,
        "samples": detailed_rows,
    }

    summary_path = output_dir / f"summary_{run_tag}.json"
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return summary


# ── CLI ──────────────────────────────────────────────────────────────────────

def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "AksharBuddy Phase 2 reproducible OCR benchmark harness. "
            "Runs local offline baseline by default; live cloud runs require "
            "--provider ocrspace --live-consent and synthetic-only manifests."
        )
    )
    parser.add_argument(
        "--manifest",
        required=True,
        type=Path,
        help="Path to JSON benchmark manifest.",
    )
    parser.add_argument(
        "--output-dir",
        required=True,
        type=Path,
        help="Local directory for predictions, CSV scores, and JSON summary (do not commit).",
    )
    parser.add_argument(
        "--provider",
        choices=("local", "ocrspace"),
        default="local",
        help="OCR provider to evaluate (default: local).",
    )
    parser.add_argument(
        "--engine",
        default="tesseract",
        help="Engine label: 'tesseract' for local, or '2'/'3' for ocrspace.",
    )
    parser.add_argument(
        "--split",
        choices=("dev", "heldout", "all"),
        default="dev",
        help="Dataset split to evaluate (default: dev; keep heldout locked until final evaluation).",
    )
    parser.add_argument(
        "--language",
        action="append",
        choices=("en", "hi", "mr", "mixed"),
        help="Filter to one or more languages (repeatable).",
    )
    parser.add_argument(
        "--live-consent",
        action="store_true",
        help="Explicit opt-in required to send synthetic samples to OCR.space.",
    )
    parser.add_argument(
        "--max-requests",
        type=int,
        default=DEFAULT_MAX_LIVE_REQUESTS,
        help=f"Maximum live cloud requests allowed for this run (default: {DEFAULT_MAX_LIVE_REQUESTS}).",
    )
    parser.add_argument(
        "--no-overlay",
        action="store_true",
        help="For ocrspace provider: set isOverlayRequired=false.",
    )
    parser.add_argument(
        "--strip-markdown",
        action="store_true",
        help="Strip Markdown heading/table syntax before CER/WER scoring (useful for Engine 3).",
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=DEFAULT_ENV_PATH,
        help="Path to private .env file for live ocrspace runs.",
    )
    parser.add_argument(
        "--connect-timeout",
        type=float,
        default=DEFAULT_CONNECT_TIMEOUT,
    )
    parser.add_argument(
        "--read-timeout",
        type=float,
        default=DEFAULT_READ_TIMEOUT,
    )
    return parser


def main(
    argv: list[str] | None = None,
    *,
    runner: Callable[[BenchmarkSample], dict[str, Any]] | None = None,
    http_post: Callable[..., Any] | None = None,
    environ: Mapping[str, str] | None = None,
) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        samples = load_manifest(
            args.manifest,
            split=args.split,
            languages=set(args.language) if args.language else None,
        )
        if not samples:
            print("No samples matched the requested split/language filter.", file=sys.stderr)
            return 2

        ocrspace_cfg = None
        engine = args.engine
        if args.provider == "ocrspace":
            if engine == "tesseract":
                engine = "2"
            if not args.live_consent:
                raise ConsentOrQuotaError(
                    "Refusing cloud run without --live-consent."
                )
            ocrspace_cfg = load_ocrspace_config(
                env_path=args.env_file,
                engine=engine,
                overlay_required=not args.no_overlay,
                connect_timeout=args.connect_timeout,
                read_timeout=args.read_timeout,
                require_api_key=True,
                environ=environ,
            )

        summary = run_benchmark(
            samples,
            provider=args.provider,
            engine=engine,
            output_dir=args.output_dir,
            live_consent=args.live_consent,
            max_requests=args.max_requests,
            strip_markdown=args.strip_markdown,
            runner=runner,
            ocrspace_config=ocrspace_cfg,
            http_post=http_post,
        )
    except (BenchmarkError, SmokeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    overall = summary["overall"]
    print(
        f"[BENCHMARK DONE] provider={summary['provider']} engine={summary['engine']} | "
        f"pages={overall['total_pages']} success_rate={overall['success_rate']} | "
        f"agg_cer={overall['aggregate_cer']} agg_wer={overall['aggregate_wer']} | "
        f"median_ms={overall['median_latency_ms']} p95_ms={overall['p95_latency_ms']} | "
        f"cloud_requests={overall['cloud_requests']}"
    )
    print(f"CSV report: {summary['csv_path']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
