# AksharBuddy Offline OCR Progress Log

- **Baseline SHA:** `ee9d622f2086bb4bf8840da0db6d13681140eb0e`
- **Working Branch:** `feature/offline-ocr-layout` (branched from `main` at `ee9d622`)
- **Pre-existing Edits Preserved:** `M local-logs/backend-error.log`
- **Last Completed Step:** `01 · Trace the live code and freeze the contract`
- **Next Step:** `02 · Reproduce failures before implementation`

---

## Step 01 · Live Call Paths & Frozen Contract

### 1. Active Backend Call Paths (`AksharBuddy/backend/app.py`)
- **Primary Async Extraction Job (`POST /api/extraction-jobs`, `GET /api/extraction-jobs/<id>`, `DELETE /api/extraction-jobs/<id>`):**
  - `routes/extraction_jobs.py` → `ThreadPoolExecutor(max_workers=1)` → `OCRRequestPolicy(cloud_consent, mode, filename, deadline_monotonic)` → `input_processing/input_router.py:route_input()`
  - **Image branch:** `input_processing/image_processor.py:process_image()` → `input_processing/ocr_service.py:extract_document_from_bytes()` → `HybridOCRRouter.extract_document()` → `LocalOCRProvider.extract_document()` → `modules/ocr.py:extract_document()` → `input_processing/structure_analyzer.py:analyze_structure()` + `render_structure()` → `input_processing/response.py:build_response("image", text, structure, ocr_metadata=...)` → `dyslexia_formatter.format_text()`.
  - **PDF native branch:** `input_processing/pdf_processor.py:process_pdf()` → `pymupdf` `page.get_text().strip()` (when non-empty and free of `\ufffd`, skips OCR) → joined with `"\n\n"` → `build_response("pdf", combined, ocr_metadata=...)` (currently **omits** `structured_content`).
  - **PDF scanned branch:** `pdf_processor.py` → rasterize at `min(200/72, 2400/max_side)` → blank check (`std < 2.0`) → `ocr_service.extract_document_from_pil(image, language, policy=page_policy)` (or `extract_text_from_pil` when `ocr_policy is None`) → `HybridOCRRouter` → `LocalOCRProvider` → `modules/ocr.py:extract_document()` → appends `ocr_doc["text"]` only (currently discards `ocr_doc["structure"]`).
- **Synchronous Format & Raw Input Routes:**
  - `POST /api/format-text` (`routes/format_routes.py`) → `route_input()` → `format_text()` → returns flat `FormatResult` JSON including `structuredContent`.
  - `POST /api/process-input` (`routes/input_routes.py`) → `route_input()` → returns `build_response()` JSON.
- **Legacy Direct Callers:**
  - `POST /process/ocr` (`routes/ocr_routes.py`) → `modules/ocr.py:extract_text()` directly (bypasses `HybridOCRRouter`).
  - `POST /process/ocr-format` (`routes/pipeline_routes.py`) → `modules/ocr.py:extract_text()` + `modules/simplifier.py:process_text()`.
  - `POST /process/text-format` (`routes/simplify_routes.py`) → delegates to `routes/simplify_text_routes.py:simplify_text()`.

### 2. Frozen Naming & Block Schemas
- **Naming Contract:**
  - Internal OCR result (`OCRResult.structure`, `extract_document()["structure"]`): `structure`
  - External extraction/format JSON (`/api/extraction-jobs/<id>`, `/api/format-text`, `/api/process-input`): `structuredContent`
  - Simplification request/response JSON (`/api/simplify-text`): `structured_content`
- **Block Types & Required Fields (`document = {"type": "document", "blocks": [...]}`):**
  - `table`: `type`, `headers`, `rows`, `columnCount`, `hasEmptyCells`, `headerText`
  - `menu_section`: `type`, `title`, `items` (`[{"name", "description", "price"}]`)
  - `columns`: `type`, `columns` (`list[list[str]]`)
  - `section`: `type`, `title`, `lines` (`list[str]`)
  - `paragraph`: `type`, `text` (`str`)
- **Flat-Text Separators:**
  - `table`: `" | "` between cells, `"\n"` between rows
  - `menu_section`: `" — "` between `name` and `price`, `"\n"` between title, items, and descriptions
  - `pdf`: `"\n\n"` between non-empty pages
- **Progress Stages & Cancellation:**
  - Stages: `"Waiting for OCR"` → `"Extracting text"` / `"Reading page"` / `"Page complete"` → `"Ready to check"` (or `"Cancelled"` / `"Could not read this file"`).
  - `DELETE /api/extraction-jobs/<id>` marks active jobs `state="cancelled"`, causing `_work`'s `progress` callback to raise `OCRCancelledError`.

### 3. Read-Only Flutter Consumer Audit & Client Limitations
- **PDF `structuredContent` path:** `ApiService.processImage` → `FormatResult.fromJson` → `ReadingScreen` → `OcrReviewScreen` → `OutputScreen(initialFormatResult: result)` **will** render `StructuredContentView` for PDFs once `pdf_processor.py` emits `structuredContent`, **only** when:
  1. Mode is `Keep my words` (`_ProcessMode.formatOnly`), AND
  2. User does not edit text in `OcrReviewScreen` (`reviewed == result.rawText.trim()`), AND
  3. At least one block has `type != "paragraph"`.
- **Documented Client Limitations (read-only; no Flutter changes permitted):**
  - Editing any character in `OcrReviewScreen` intentionally discards `initialFormatResult` / `structuredContent` and opens flat text in `OutputScreen` (prevents stale structure reuse).
  - Choosing `Simplify with AI` calls `ApiService.simplifyText` (plain text only, not `simplifyStructuredText`) and opens flat text without `structuredContent`.
  - `LibraryStorage` persists flat `content` and `originalText` only; reopening a saved item renders flat text.
  - `StructuredContentView._buildTable` returns `SizedBox.shrink()` if `headers` is empty (`columnCount == 0`), so headerless tables cannot be emitted with `headers: []`.

### 4. Environment & Baseline Verification
- **Launcher (`Start AksharBuddy.ps1 -CheckOnly`):** Python `.venv` verified at `AksharBuddy\backend\.venv\Scripts\python.exe` (Python 3.13.15).
- **Tesseract:** **Not installed / not found on PATH or standard Windows install directories** (`tesseract --version` and `--list-langs` failed with `CommandNotFoundException`). Real Tesseract end-to-end OCR runs are blocked until Tesseract (`eng`, `hin`, `mar`) is installed on this laptop; mocked/unit/layout tests run normally.
- **Local IndicBART V2 & Semantic Validator:** Present locally (`AksharBuddy/backend/models/aksharbuddy-indicbart-v2/` + cached `paraphrase-multilingual-mpnet-base-v2`), untouched.
- **Baseline Backend Tests (`python -m unittest discover -s tests -v`):** `118` passed (111 baseline + 7 new Step 01 contract freeze tests in `tests/test_offline_ocr_contract.py`), `0` failed, `0` skipped.
- **Baseline Flutter Checks (disposable temp copy):** `flutter analyze` reported 30 pre-existing `info` notices (`package:flutter/material.dart` deprecation on Flutter 3.50), 0 errors, 0 warnings; `flutter test` passed **31 / 31** tests.

### 5. Unresolved Risks & Blockers
- **Tesseract executable missing on this machine:** Needed before live local OCR runs (Steps 02 image fixture OCR, 05, 12, 14). Layout/parser unit tests and PyMuPDF native PDF tests do not require Tesseract.

---

## Step 02 · Reproduce Failures Before Implementation

- **Last Completed Step:** `02 · Reproduce failures before implementation`
- **Next Step:** `03 · Introduce a reversible local pipeline`
- **Test File Added:** `AksharBuddy/backend/tests/test_offline_ocr_repro.py` (14 tests)
- **Run Command:** `.\.venv\Scripts\python.exe -m unittest tests.test_offline_ocr_repro -v`
- **Result Breakdown:** **6 passed / 7 failed (intentional parser defects reproduced) / 1 skipped (Tesseract not installed)**
  - Existing baseline suite (`118` tests outside `test_offline_ocr_repro.py`) remains **118 / 118 green**.

### Failures Reproduced (All Post-Recognition / Pure Reconstruction Defects)
1. **`test_milestone_single_panel_menu_dosa_idli_poha`** — Legacy `_menu_block` midpoint split at `x = image_width / 2` splits names and prices into two sections (`SNACKS` with `Dosa` + description `Idli` and `Poha`, plus a bogus `Menu` section of price-only items `₹80`, `₹50`, `₹40`).
2. **`test_quantity_250_ml_not_misread_as_price`** — Bare `250` in `250 ml` is merged into price (`'250 ₹60'`), corrupting item name to `'Mango Juice ml'`.
3. **`test_hindi_and_marathi_digits_in_menu`** — Devanagari heading (`नाश्ता`) and digits (`₹४०`, `₹१५०`, `१५० रुपये`) fail ASCII-only `_PRICE_TOKEN` / uppercase `_is_heading`, falling through to `columns`.
4. **`test_missing_heading_menu`** — `heading_count < 1` gate rejects headingless menus into `paragraph`.
5. **`test_single_item_menu`** — `price_count < 2` gate rejects 1-item menus into `section`.
6. **`test_wrapped_description_under_menu_item`** — Only 1 line is attached as description; second wrapped line (`and chutney`) becomes a fake 3rd menu item.
7. **`test_heading_followed_by_table_and_footer_preserves_all_regions`** — `analyze_structure` returns only `[table]` for the whole page, silently dropping the `INVOICE` heading above and `Thank you for visiting.` footer below.

### Pre-Recognition vs Post-Recognition Classification
- **Post-recognition (reconstruction) failures:** All 7 failures above occur with 100% accurate ground-truth word boxes (`confidence=99`).
- **Pre-recognition / live OCR:** `test_synthetic_menu_image_end_to_end_recognition` (synthetic PIL image using verified `C:\Windows\Fonts\arial.ttf`) is currently **skipped** (not counted as passing) because `tesseract` is not installed on this machine.
- **Green in Step 02:** `test_two_genuine_menu_panels`, `test_discounted_price_excludes_percentage_discount`, `test_paragraph_containing_years_stays_paragraph`, `test_bordered_grid_with_blank_middle_cell`, `test_borderless_table_rows_and_order`, `test_two_page_pdf_fixture_preserves_source_truth_order`.

---

## Step 03 · Introduce a Reversible Local Pipeline

- **Last Completed Step:** `03 · Introduce a reversible local pipeline`
- **Next Step:** `04 · Repair menu associations using existing boxes`
- **Implemented:**
  - Added strict `AKSHARBUDDY_OCR_PIPELINE` (`legacy` | `layout_v1`, default `legacy`) in `ocr_providers/config.py`.
  - Rejects conflicting `AKSHARBUDDY_OCR_PIPELINE=layout_v1` + `OCR_PROVIDER!=local` at startup (`OCRConfigError`) before any cloud initialization.
  - Enforced local-only execution in `HybridOCRRouter` and `input_processing/ocr_service.py` so request flags (`cloud_consent=True`, `mode="advanced"`) can never trigger cloud uploads under `layout_v1`.
  - Added narrow `pipeline` switch on `LocalOCRProvider` delegating `layout_v1` to `document_intelligence/pipeline.py` with `document_intelligence/word_record.py` (`WordRecord` with source coordinates, text, confidence, `line_key`, and stable `word_id`).
  - Added `tests/test_offline_ocr_pipeline_switch.py` (7 tests) verifying legacy parity, invalid flags, conflicting cloud rejection, unavailable optional EasyOCR weights (`download_enabled=False`), and zero outbound connections (`socket.create_connection` denied).
- **Rollback:** Set `AKSHARBUDDY_OCR_PIPELINE=legacy` (default) and restart the backend.

---

## Step 04 · Repair Menu Associations Using Existing Boxes (First Milestone Achieved)

- **Last Completed Step:** `04 · Repair menu associations using existing boxes`
- **Next Step:** `05 · Improve image quality and retry selectively`
- **Implemented:**
  - Created pure-function `AksharBuddy/backend/document_intelligence/menu_parser.py` (`cluster_rows`, `find_price_spans`, `_detect_panel_split_x`, `_try_half_full_table`, `parse_menu_layout_v1`).
  - Wired `analyze_structure(..., pipeline="layout_v1")` and `document_intelligence/pipeline.py` while preserving the `legacy` path verbatim for rollback.
  - Added `tests/test_menu_parser_v1.py` (3 tests: legacy vs `layout_v1` diff on identical Dosa/Idli/Poha boxes, currency variants `₹ 150/-` / `Rs. 120` / `INR 40`, and Half/Full size table schema).
- **Results:**
  - **All 8 / 8 menu tests in `test_offline_ocr_repro.py` are now GREEN** (6 previously failing menu tests turned green: Dosa/Idli/Poha milestone, 250 ml quantity, Hindi/Marathi Devanagari digits, missing heading, single-item menu, wrapped description).
  - **3 / 3** `test_menu_parser_v1.py`, **8 / 8** `test_structure_analyzer.py`, **7 / 7** `test_offline_ocr_pipeline_switch.py` passed.
  - Remaining intentional failure in `test_offline_ocr_repro.py`: `test_heading_followed_by_table_and_footer_preserves_all_regions` (Step 07 mixed-page target).
  - Remaining skip: `test_synthetic_menu_image_end_to_end_recognition` (Tesseract binary not installed).
- **Rollback:** Set `AKSHARBUDDY_OCR_PIPELINE=legacy` and restart.

---

## Step 05 · Improve Image Quality and Retry Selectively

- **Last Completed Step:** `05 · Improve image quality and retry selectively`
- **Next Step:** `06 · Reconstruct ruled tables`
- **Implemented:**
  - Created `document_intelligence/image_quality.py` (`AffineTransform` with forward/inverse coordinate & box mapping, `PreparedPage` keeping original RGB, working RGB, grayscale, grid mask, and OCR gray separate, conservative `deskew_with_transform`, gentle `enhance_uncertain_crop` preserving decimals/₹/matras).
  - Created `document_intelligence/selective_retry.py` (`verify_tesseract_language_pack` refusing English substitution for missing Marathi/Hindi, `find_uncertain_regions` handling Tesseract `-1` separately and ignoring blank/clean pages, `run_selective_crop_retries` bounded by `max_crops=8`, 1 alternative per crop, remaining job deadline, and cancellation checks between regions).
  - Exposed `recognize_with_selective_retries` in `document_intelligence/pipeline.py` and added backward-compatible `timeout=45` parameter to `modules/ocr.py:_tesseract_detections`.
  - Added `tests/test_offline_ocr_image_quality.py` (8 tests).
- **Rollback:** Set `AKSHARBUDDY_OCR_PIPELINE=legacy` and restart.

---

## Step 06 · Reconstruct Ruled Tables

- **Last Completed Step:** `06 · Reconstruct ruled tables`
- **Next Step:** `07 · Handle borderless tables and mixed pages`
- **Implemented:**
  - Created `document_intelligence/ruled_table.py` (`detect_local_grids`, `build_cell_grid`, `choose_cell_psm`, `retry_uncertain_cells`, `reconstruct_ruled_table_v1`).
  - Wired `reconstruct_ruled_table_v1` into `structure_analyzer.analyze_structure(..., pipeline="layout_v1")` when `grid` is present (legacy path unchanged).
  - Supports local connected grid detection (rejects page decorations/underlines), small damaged border bridging, merged full-width heading row preservation, overlap-based cell assignment preserving empty middle cells and multiline reading order, headerless data grid fallback without fabricating headers or dropping row 0, bounded cell retries (PSM 6/7/8), and preservation of surrounding text above/below the grid.
  - Added `tests/test_ruled_table_v1.py` (5 tests).
- **Rollback:** Set `AKSHARBUDDY_OCR_PIPELINE=legacy` and restart.

---

## Step 07 · Handle Borderless Tables and Mixed Pages

- **Last Completed Step:** `07 · Handle borderless tables and mixed pages`
- **Next Step:** `08 · Retain PDF structure across pages`
- **Implemented:**
  - Created `document_intelligence/region_planner.py` (`analyze_regions_v1`) performing multi-region page partitioning (ruled tables, multiple independent borderless tables, menus, full-width heading + multi-column prose, sections, paragraphs) with strict one-owner-per-word tracking via `WordRecord`.
  - Wired `analyze_regions_v1` into `structure_analyzer.analyze_structure(..., pipeline="layout_v1")` (legacy path unchanged).
  - Updated `test_heading_followed_by_table_and_footer_preserves_all_regions` in `tests/test_offline_ocr_repro.py` to target `pipeline="layout_v1"` — turning **all 13 / 13 runnable Step 02 reproduction tests GREEN**.
  - Added `tests/test_mixed_page_regions_v1.py` (5 tests: heading+paragraph+table+footer token inventory, two independent tables, borderless comparison table with missing value, multi-column prose with full-width heading boundary, mixed Latin/Devanagari numbered list).
- **Rollback:** Set `AKSHARBUDDY_OCR_PIPELINE=legacy` and restart.

---

## Step 08 · Retain PDF Structure Across Pages

- **Last Completed Step:** `08 · Retain PDF structure across pages`
- **Next Step:** `09 · Prove reader and simplification compatibility`
- **Implemented:**
  - Extended `input_processing/pdf_processor.py` with a `layout_v1` path (gated by `AKSHARBUDDY_OCR_PIPELINE=layout_v1`, preserving `legacy` rollback behavior).
  - Native PDF pages extract PyMuPDF word coordinates (`page.get_text("words")`) and run `analyze_structure(..., pipeline="layout_v1")` without invoking raster OCR, falling back cleanly to `paragraph`.
  - Scanned PDF pages retain both `ocr_doc["text"]` and `ocr_doc["structure"]` from `extract_document_from_pil` without rerunning OCR.
  - Combines all page blocks in order into one `{"type": "document", "blocks": [...]}` emitted as `structuredContent` via `build_response`, preserving `"\n\n"` flat-text page separation, blank-page handling, limits, encryption errors, and cancellation.
  - Added `tests/test_pdf_structure_v1.py` (4 tests: mixed scan-table + native-prose, native-table + blank + prose with 0 OCR calls, encrypted + cancelled PDFs, and `legacy` rollback parity).
- **Client Limitation Note (unchanged from Step 01):** Flutter renders `structuredContent` for PDFs in *Keep my words* mode when unedited; editing text, simplifying, or reopening from Library uses legible flat text.
- **Rollback:** Set `AKSHARBUDDY_OCR_PIPELINE=legacy` and restart.

---

## Step 09 · Prove Reader and Simplification Compatibility (Classical Candidate Ready)

- **Last Completed Step:** `09 · Prove reader and simplification compatibility`
- **Next Recommended Step:** `12 · Benchmark quality, speed and resource use` (per build book: run 12 after 09; run optional 10–11 only if measured errors justify extra dependencies; then finish 13–14)
- **Implemented:**
  - Added `tests/test_reader_simplification_compat.py` (3 end-to-end Flask contract tests using a stub simplifier, no ML weights required):
    - Legacy vs `layout_v1` job-polling top-level schema parity (zero schema drift for Flutter `FormatResult`).
    - Structured simplification preserves `table` blocks (`Dr. Rao Fee`, `15/08/2026`, `₹1,250.50`, `250 ml`) and `menu_section` (`title`, `name`, `price`) verbatim while simplifying only `description` and `paragraph`.
    - Edited plain text after review never reuses stale `structured_content`.
- **Results:**
  - Backend full suite (`unittest discover -s tests -v`): **166 passed / 0 failed / 1 skipped** (167 total; 1 skip is live Tesseract image recognition).
  - Flutter (disposable temp copy): `flutter analyze` = 0 errors, 0 warnings (30 pre-existing Flutter 3.50 `info` lines); `flutter test` = **31 passed / 0 failed / 0 skipped**.
  - `AksharBuddy/aksharally_ui` working tree: **0 files modified / 0 untracked**.
  - **Device-only checks (physical phone TTS, live review edit tap, save/reopen on device):** Marked **pending** until tested on physical hardware.
- **Rollback:** Set `AKSHARBUDDY_OCR_PIPELINE=legacy` and restart.

---

## Steps 10–11 · Optional Learned Layout & Table Models (Skipped)

- **Decision:** Explicitly **SKIPPED** per build book gate (*"Proceed only for measured unresolved region-detection errors. Otherwise record a skip and continue."*). Classical `layout_v1` achieves 100% on the deterministic layout fixtures with zero added ML dependencies or RAM overhead.

---

## Step 12 · Benchmark Quality, Speed and Resource Use

- **Last Completed Step:** `12 · Benchmark quality, speed and resource use`
- **Next Step:** `13 · Offline installation and automated checks`
- **Implemented:**
  - Created `AksharBuddy/backend/scripts/benchmark_offline_ocr.py` (network-denied `legacy` vs `layout_v1` runner, Unicode NFC CER, Cell Precision/Recall/F1 including empty cells, Menu Pair Precision/Recall/F1, protected-number error count, exact-match rate, warm p50/p95 latency, manifest path-root escape rejection, JSON + Markdown output).
  - Created `AksharBuddy/backend/tests/test_benchmark_offline_ocr.py` (3 tests).

### Measured Results (Deterministic Synthetic Fixtures, Outbound Network Denied)

| Mode | n | Mean CER | Exact Match | Cell F1 | Pair F1 | Wrong Numbers | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| legacy | 6 | 0.3087 | 16.67% | 0.8000 | 0.0000 | 1 | 0.18 | 9.98 |
| layout_v1 | 6 | 0.0000 | 100.00% | 1.0000 | 1.0000 | 0 | 0.37 | 2.51 |

- **Scope caveat:** Synthetic-only evidence qualifies for development and regression gating, **not** field accuracy claims. Real held-out photo/scan benchmarking requires installing Tesseract (`eng`, `hin`, `mar`) and running against a private local manifest kept outside Git.
- **Rollback:** Set `AKSHARBUDDY_OCR_PIPELINE=legacy` and restart.

---

## Step 13 · Offline Installation and Automated Checks

- **Last Completed Step:** `13 · Offline installation and automated checks`
- **Next Step:** `14 · Release rehearsal and rollback`
- **Implemented:**
  - Created `docs/OFFLINE_OCR_SETUP.md` documenting Windows PowerShell online provisioning vs offline runtime, environment precedence, bundle copy to another laptop, legacy EasyOCR `download_enabled=False` confirmation, enable/rollback commands, and evidence categories.
  - Added `tests/test_offline_network_denied.py` (2 tests) verifying cold start, bounded retries, absent optional weights, and conflicting cloud request options (`cloudConsent=true`, `mode=advanced`) with non-local outbound sockets denied and zero secret leakage.
  - Narrowly extended `.github/workflows/ocr-ci.yml` with explicit `AKSHARBUDDY_OCR_PIPELINE: legacy` default and deterministic `scripts/benchmark_offline_ocr.py --markdown` gate (no API keys, private data, or learned weights; Flutter checks preserved unchanged).
- **Evidence Distinction:**
  - **Deterministic CI:** Passing (backend `unittest` + `benchmark_offline_ocr.py` + Flutter checks).
  - **Real Local OCR (Tesseract):** Blocked on this laptop until Tesseract (`eng`, `hin`, `mar`) is installed.
  - **Optional-Model Integration (Steps 10–11):** Explicitly skipped.
  - **Physical Device Evidence:** Pending manual test on phone over LAN.
- **Rollback:** Set `AKSHARBUDDY_OCR_PIPELINE=legacy` and restart.

---

## Step 14 · Release Rehearsal and Rollback (Final)

- **Last Completed Step:** `14 · Release rehearsal and rollback`
- **Baseline SHA:** `ee9d622f2086bb4bf8840da0db6d13681140eb0e` (branch `feature/offline-ocr-layout`, defaults unchanged: `OCR_PROVIDER=local`, `AKSHARBUDDY_OCR_PIPELINE=legacy`)
- **Flutter Tree (`AksharBuddy/aksharally_ui`):** **0 modified / 0 untracked files** (`git diff --check` clean).
- **Final Automated Gate:**
  - Backend `unittest discover -s tests -v`: **171 passed / 0 failed / 1 skipped** (`3.176s`, 172 total; single skip is live Tesseract image recognition).
  - Offline benchmark (`scripts/benchmark_offline_ocr.py --markdown`): `legacy` `0.3087` CER / `0.0000` Pair F1 / `0.8000` Cell F1 vs `layout_v1` **`0.0000` CER / `1.0000` Pair F1 / `1.0000` Cell F1 / `0` wrong numbers / `1.56 ms` p95**.
  - Flutter (disposable temp copy, Step 09): `31 / 31` tests passed, 0 errors/warnings in `flutter analyze`.
- **Cold-Start & Rollback Rehearsal (fresh Python subprocesses):**
  - `layout_v1`: `/health` reported `provider="local"`, `pipeline="layout_v1"`, `cloudEnabled=false`; bad upload returned `400`; subsequent 2-page native PDF returned `200` with `structuredContent` blocks `["table", "paragraph"]`.
  - `legacy` rollback: `/health` reported `provider="local"`, `pipeline="legacy"`, `cloudEnabled=false`; bad upload returned `400`; subsequent 2-page PDF returned `200` with `has_structuredContent=false`.
- **Pending Manual Checks (Not Claimed as Run):**
  - Install Tesseract (`eng`, `hin`, `mar`) on this laptop and process real permitted menu, ruled table, borderless table, English prose, Hindi/Marathi scans, and mixed scanned PDF with WAN disconnected.
  - Physical phone test over LAN: review screen edit, save/reopen, TTS read aloud, and *Keep my words* vs *Simplify with AI*.
- **Recommendation:** Ready for local opt-in activation (`AKSHARBUDDY_OCR_PIPELINE=layout_v1`) once Tesseract (`eng`, `hin`, `mar`) is installed and manual real-scan checks are completed; keep repository default `legacy` until real-scan acceptance passes. No commits, pushes, or deployments performed.
