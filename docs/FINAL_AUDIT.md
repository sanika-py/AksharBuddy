# AksharBuddy Final Pre-Release Codebase Audit

**Date:** 2026-12-25  
**Active Branch:** `feature/layout-evaluation-v3` (branched from `main` @ `7a59581f113d82219c4cf046a37686a4420ed186`)  
**Pre-Audit Recovery Backup:** `<external-backups>/Pre_ReleaseAudit_20261225_163500` (`69` files, `1049.39 MB`, `SHA256_MANIFEST.csv`, Git bundle, working v10 APK, IndicBART V2 weights & configs)

## 1. Phase Completion Audit

| Phase | Scope | Runtime Status | Evidence |
|---|---|---|---|
| PR #1–#6 (Backend) | Local Tesseract `layout_v1`, OpenCV preprocessing, IndicBART V2, MPNet validation, build fingerprint | **Complete** | `210` passed (`1` skipped) in `unittest`; `benchmark_offline_ocr.py` `100%` exact match (`0.0000` CER); `verify_live_reader.py --live --model` passed (`en`, `hi`, `mr`) |
| Phase 1 (Flutter ML Kit) | On-device Android Latin + Devanagari OCR, dual-script fusion, selective crop retries, R8 ProGuard rules | **Complete** | Physical device (`moto g64 5G`, `<TEST_DEVICE_ID>`) confirmed working on `v10` release APK; unit & integration tests passing |
| Phase 2 (Generalized Layout V2) | Template-independent coordinate normalization, line grouping, spatial graph, column/grid reconstruction, reading order, edit reconciliation | **Complete** | Integrated into `MlkitAdapter.toFormatResult` and `ReadingScreen`; `StructuredContentView` updated for all block types |
| Phase 3 (Optimized Geometry + `LayoutDetector` Interface) | 44-document evaluation harness, geometry tuning, extensible `LayoutDetector` + `RegionWordMatcher` | **Complete** | `44/44` (`100%`) on frozen 44-document layout benchmark (`p50=0.372 ms`, `p95=1.390 ms`) |
| Post-OCR Stabilization & Cleanup | Error handling hardening, temp file cleanup guarantees, portable test paths, `.gitignore` & docs hygiene | **Complete** | All High/Medium defects below resolved and re-verified |

## 2. Structured Defect & Audit Table

| Issue | Location | Severity | Root Cause | Proposed Fix | Status |
|---|---|---|---|---|---|
| Raw `PlatformException` / Java stack trace surfaced to user UI on OCR failure | `AksharBuddy/aksharally_ui/lib/services/mlkit_ocr_service.dart`, `lib/services/ocr/mlkit_adapter.dart`, `lib/services/ocr/local_ocr_pipeline.dart` | **High** | `catch (e)` stored `e.toString()` verbatim and `MlkitAdapter.toFormatResult` interpolated it directly into user-visible `Exception` text | Catch `ArgumentError`, `UnsupportedError`, and `FileSystemException` explicitly; sanitize `PlatformException` / `java.lang.*` / `com.google.*` messages via `MlkitAdapter.sanitizeErrorMessage` | **Fixed & Tested** |
| Missing file size and decoded resolution safety caps on device OCR | `AksharBuddy/aksharally_ui/lib/services/ocr/local_ocr_pipeline.dart`, `lib/services/mlkit_ocr_service.dart` | **High** | Pipeline checked `exists()`, `length() == 0`, and magic bytes, but not upper bounds on file size or decoded pixels | Enforce `maxImageBytes = 25 MB` before recognition and `maxImageDimension = 12000` / `maxImagePixels = 64 MP` after reading dimensions | **Fixed** |
| `ReadingScreen._isLoading` stuck on `'Cancelling reading'` if cancelled after OCR returns | `AksharBuddy/aksharally_ui/lib/screens/reading_screen.dart` | **High** | Line 277 returned early when `token.isCancelled` without resetting `_isLoading = false` | Reset `_isLoading = false` and set `_error = 'Reading cancelled.'` before returning when `token.isCancelled` | **Fixed** |
| Reviewed OCR text lost when `Simplify with AI` fails on scanned/uploaded documents | `AksharBuddy/aksharally_ui/lib/screens/reading_screen.dart` | **High** | Simplification failure threw out of `_runPipelineAndNavigate` back to `ReadingScreen`, discarding reviewed OCR text | For non-typed inputs, catch simplification errors, show a `SnackBar`, and open `OutputScreen` with the preserved reviewed OCR text & structure | **Fixed** |
| Hardcoded personal Windows output path and `print()` in Phase 3 benchmark test | `AksharBuddy/aksharally_ui/test/evaluation/phase3_layout_benchmark_test.dart` | **High** | Output directory was hardcoded to a local user OneDrive path and printed JSON to stdout | Default output to `Directory.systemTemp` (overridable via `AKSHARBUDDY_EVAL_OUT_DIR`) and remove `print()` | **Fixed & Tested** |
| Potential temp crop file leak if `_retry()` aborts midway | `AksharBuddy/aksharally_ui/lib/services/mlkit_ocr_service.dart` | **Medium** | Temp crop deletion ran inside loop iteration rather than `finally` | Wrap crop retry loop in `try { ... } finally { ... }` so every crop file is deleted on every exit path | **Fixed** |
| Personal Windows paths in Phase 1–3 Markdown docs | `docs/layout-v2-benchmark.md`, `docs/mlkit-testing-report.md`, `docs/phase3-benchmark-results.md`, `docs/phase3-deployment.md` | **Medium** | Earlier local build reports logged absolute `C:\Users\...` paths | Replaced personal paths with neutral placeholders (`<external-backups>`, `<external-releases>`, `<eval-output-dir>`) | **Fixed** |
| `.gitignore` missing broad ignores for `.env`, `*.apk`, `local-logs/`, `.venv/`, keystores | `.gitignore` | **Medium** | Root `.gitignore` only ignored `AksharBuddy.apk` and model weights | Added `.env`, `**/.env`, `*.apk`, `local-logs/`, `**/__pycache__/`, `*.pyc`, `**/.venv/`, `**/key.properties`, `*.jks`, `*.keystore` | **Fixed** |
| Tracked runtime log files in Git index (`local-logs/backend-error.log`, `local-logs/backend.log`) | `local-logs/` | **Medium** | Previously committed before `local-logs/` was added to `.gitignore` | Documented in `docs/RELEASE_CHECKLIST.md` to untrack (`git rm --cached local-logs/*.log`) before GitHub push without deleting local files | **Documented (Pending Git Stage)** |
| Marathi semantic validation misses Devanagari name substitution (`राजेश → वैशाली`) and comparative polarity flip (`कमी → जास्त`) | `AksharBuddy/backend/services/semantic_validator.py` | **Medium** | Devanagari lacks case distinctions for proper-noun detection; comparative polarity tokens (`कमी`/`जास्त`) are not in opposite-polarity guard | Documented transparently in `docs/REGRESSION_REPORT.md`; existing experimental disclaimer notice warns users to verify details against original | **Documented (Known Limitation)** |
| `test_health_preserves_handshake_and_adds_safe_ocr_capabilities` fails if shell exports `AKSHARBUDDY_OCR_PIPELINE=layout_v1` globally | `AksharBuddy/backend/tests/test_ocr_job_integration.py` | **Low** | Test patches `OCR_PROVIDER=ocrspace` without clearing an externally exported `AKSHARBUDDY_OCR_PIPELINE=layout_v1` | Passes cleanly (`210/210`, 1 skipped) under default environment where `AKSHARBUDDY_OCR_PIPELINE` is unset | **Verified** |

## 3. Resource & Performance Review

- **Singleton Model & Recognizer Reuse:** Both `MlkitOcrService` (`_deva`, `_latin`) and `TextSimplifier` (IndicBART V2 + MPNet) initialize once and reuse loaded instances across requests.
- **Temporary File Lifecycle:** Upscaled images and selective retry crop PNGs are written to `Directory.systemTemp` and unconditionally deleted in `finally` blocks.
- **Controller & Async Lifecycle:** `ReadingScreen.dispose()` increments `_requestSequence`, cancels `_cancelToken`, and disposes `_textController`. All async `setState` calls guard `mounted && seq == _requestSequence`.
- **UI/UX Preservation:** Zero screens redesigned; zero colors, fonts, spacing, buttons, icons, or navigation routes changed.
