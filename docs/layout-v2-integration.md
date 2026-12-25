# AksharBuddy Phase 2 — Integration & Rollback Guide

## Runtime Entry Points
1. **ML Kit Image OCR (`lib/services/ocr/mlkit_adapter.dart`):**
   - When `LayoutConfig.useGeneralizedV2` is `true` (default), `MlkitAdapter.toFormatResult` invokes `LayoutEngine.reconstructFromOcrPage(page)`.
   - Reconstructed accessible text becomes `FormatResult.originalText` / `processedText` (driving both `OcrReviewScreen` and TTS reading order).
   - `StructuredContentAdapter.toStructuredContent(layoutDoc)` populates `FormatResult.structuredContent`.
   - Full `LayoutDocument` (`schemaVersion: 2`) is stored under `FormatResult.ocrGeometry['layoutDocument']` (never transmitted to `/api/simplify-text`).
2. **Edit Reconciliation (`lib/screens/reading_screen.dart`):**
   - After `OcrReviewScreen`, `EditReconciler.reconcile(...)` reconciles user corrections back into `LayoutDocument` regions so single-word, name, and number edits preserve unaffected headings, tables, and columns in both **Keep my words** (100% local) and **Simplify with AI** (IndicBART V2 backend).
3. **Reader Rendering (`lib/widgets/structured_content_view.dart`):**
   - Extended `_buildBlock` to render `centered_group`, `key_value`, `list`, and `footer_group` using existing `AppTheme` and `AccessibilitySettings` — zero new screens, zero new buttons, zero UI redesign.

## Feature Flags & Reversible Rollback
- **Default Phase 2 Build (ML Kit + Generalized Layout V2):**
  ```powershell
  flutter build apk --release --dart-define=OCR_ENGINE=mlkit --dart-define=LAYOUT_ENGINE=generalized_v2
  ```
- **Revert to Phase 1 Baseline Layout (ML Kit + XY-cut legacy):**
  ```powershell
  flutter build apk --release --dart-define=OCR_ENGINE=mlkit --dart-define=LAYOUT_ENGINE=legacy
  ```
- **Revert to Backend Tesseract OCR:**
  ```powershell
  flutter build apk --release --dart-define=OCR_ENGINE=legacy
  ```
- **Git Branch Rollback:** `git switch feature/mlkit-ocr-integration` or `git switch main`. Pre-Phase2 backup is archived at `AksharBuddy_Backups/Pre_LayoutV2_20261225_152600`.
