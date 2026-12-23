# Phase 1 — OCR.space Standalone Proof of Concept

This directory contains `smoke_ocrspace.py`, an isolated, opt-in CLI script for validating OCR.space Engine 2 and Engine 3 before making any changes to the Flask app or Flutter UI.

## Safety & Privacy Rules

- **Opt-in only:** The script performs **zero** network requests unless `--live` is passed explicitly.
- **No app coupling:** Running this script does not modify Flask routes, Flutter screens, Tesseract, EasyOCR, or IndicBART.
- **Keep secrets private:** Put `OCRSPACE_API_KEY` only in `AksharBuddy/backend/.env` (already ignored by `AksharBuddy/.gitignore`). Never paste keys into chat, logs, screenshots, or Git commits.
- **Synthetic fixtures only:** Do not upload personal documents or student data during Phase 1 validation.

## 1. Prerequisites

1. Register for a free OCR.space API key at <https://ocr.space/ocrapi/freekey> and confirm email activation and current plan caps.
2. Create a private `AksharBuddy/backend/.env` file locally:

```dotenv
OCRSPACE_API_KEY=your_private_free_key_here
```

3. Confirm backend dependencies in `AksharBuddy/backend`:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip check
```

## 2. Run Deterministic Mocked Tests (No API Key Required)

From `AksharBuddy/backend`:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

All tests in `tests/test_smoke_ocrspace.py` mock HTTP responses and never contact OCR.space.

## 3. Dry-Run Preflight Validation (No Network Calls)

Validate synthetic PNG/JPEG fixtures (must be valid PNG/JPEG and `<= 900,000` bytes; `.webp` is rejected because OCR.space excludes WEBP) before spending free-tier quota:

```powershell
.\.venv\Scripts\python.exe scripts\smoke_ocrspace.py ..\..\verification\fixtures\tiny.png
```

## 4. Explicit Opt-In Live Smoke Test

### Engine 2 (Primary Candidate — with word overlay)

Run against your nine synthetic Phase 1 pages (3 English, 3 Hindi, 3 Marathi — clean print, photographed page, multi-column/table):

```powershell
.\.venv\Scripts\python.exe scripts\smoke_ocrspace.py `
  --live --engine 2 --print-text `
  --output ..\..\local-logs\phase1-engine2.json `
  path\to\en-1.png path\to\hi-1.png path\to\mr-1.png
```

### Engine 3 (Experimental Advanced Mode — compare overlay vs Markdown)

Alter only `--engine 3` (and optionally `--no-overlay` to observe Markdown table output vs word overlay latency):

```powershell
.\.venv\Scripts\python.exe scripts\smoke_ocrspace.py `
  --live --engine 3 --print-text `
  --output ..\..\local-logs\phase1-engine3-overlay.json `
  path\to\en-1.png path\to\hi-1.png path\to\mr-1.png

.\.venv\Scripts\python.exe scripts\smoke_ocrspace.py `
  --live --engine 3 --no-overlay --print-text `
  --output ..\..\local-logs\phase1-engine3-no-overlay.json `
  path\to\en-1.png path\to\hi-1.png path\to\mr-1.png
```

> **Note:** Do not commit local JSON outputs or private images to Git. Inspect `git status` before every commit.

---

# Phase 2 — Reproducible OCR Benchmark Harness

`benchmark_ocr.py` evaluates local AksharBuddy extraction and optional live OCR.space engines across a labeled manifest while recording exact file SHA-256 hashes, NFC-normalized CER, Indic akshara-cluster CER, WER, latency (median / p95), reading order, table cell & empty-cell preservation, critical token preservation, blank-page accuracy, and failure counts.

## Manifest Schema

See `benchmark_manifest.example.json` for the complete schema. Key rules:

- **`split` (`"dev"` or `"heldout"`):** Tune thresholds on `--split dev` only; keep `heldout` locked until final evaluation.
- **`synthetic` (`true`/`false`):** Required boolean on every entry. Live cloud runs (`--provider ocrspace --live-consent`) reject any non-synthetic image.
- **Native regressions (`"category": "digital_pdf"` / `"docx"`):** Always routed through local PyMuPDF / `python-docx` and invoke **zero** cloud OCR calls.
- **Blank pages (`"is_blank": true`):** Scored separately for empty/no-text accuracy without dividing by zero.

## Running Benchmarks (Local Outputs Only)

### 1. Local Baseline (Offline — Default)

```powershell
.\.venv\Scripts\python.exe scripts\benchmark_ocr.py `
  --manifest path\to\manifest.json `
  --output-dir ..\..\local-logs\bench-local `
  --provider local `
  --split dev
```

*(Requires native Tesseract with `eng`, `hin`, `mar` language packs installed for image/scanned-PDF OCR; native digital PDFs and DOCX work without Tesseract.)*

### 2. Optional Live OCR.space Run (Explicit Consent + Quota Cap)

```powershell
.\.venv\Scripts\python.exe scripts\benchmark_ocr.py `
  --manifest path\to\synthetic-manifest.json `
  --output-dir ..\..\local-logs\bench-e2 `
  --provider ocrspace `
  --engine 2 `
  --split dev `
  --live-consent `
  --max-requests 20
```

For Engine 3 Markdown comparison, pass `--engine 3 --strip-markdown` (and optionally `--no-overlay`).

Outputs written locally to `--output-dir`:
- `scores_<provider>_<engine>.csv` (exact Build Book columns)
- `summary_<provider>_<engine>.json` (overall, per-language, per-category aggregates, failed IDs, hashes)
- `predictions/<provider>_<engine>/<sample_id>.txt`

