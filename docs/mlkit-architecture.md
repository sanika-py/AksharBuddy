# AksharBuddy ML Kit OCR Architecture (Phase 1)

## Modular Layout (`AksharBuddy/aksharally_ui/lib/`)

```text
lib/
├── models/
│   ├── format_result.dart            # Extended with optional nullable ocrGeometry
│   └── ocr_document.dart             # Immutable OcrPage + OcrDocument (adapted from ML_KIT_AKSHARBUDDY)
├── services/
│   ├── mlkit_ocr_service.dart        # Dual-script (Devanagari + Latin) ML Kit runner, upscale, retries
│   ├── formatting/
│   │   └── local_formatter.dart      # Pure-Dart port of backend dyslexia_formatter.py (mild/moderate/severe)
│   └── ocr/
│       ├── ocr_router.dart           # Magic-byte image detection + OCR_ENGINE=mlkit|legacy router
│       ├── local_ocr_pipeline.dart   # End-to-end on-device orchestrator (zero HTTP calls)
│       ├── mlkit_adapter.dart        # OcrPage -> FormatResult + template-independent geometry
│       ├── recognition_fusion.dart   # 1-to-1 greedy spatial Latin+Devanagari fusion
│       ├── ocr_rules.dart            # Pure-Dart Devanagari matra/danda, date/time, strict number consensus
│       ├── reading_order.dart        # Pure-Dart XY-cut & deskewBoxes baseline ordering
│       └── region_retry.dart         # Background-isolate cubic upscale + contrast/Otsu crop retries
└── screens/
    └── reading_screen.dart           # Routes Android images -> LocalOcrPipeline; PDF/DOCX -> ApiService
```

## Execution Flow

1. **Routing (`OcrRouter`):** Inspects file magic bytes (PNG, JPEG, WebP, BMP, GIF vs `%PDF` / `PK` DOCX) so extensionless camera temp files are routed accurately. Android images with `OCR_ENGINE=mlkit` go to `LocalOcrPipeline`; PDF/DOCX/TXT/non-Android/`OCR_ENGINE=legacy` go to `ApiService.processImage`.
2. **On-Device Recognition (`MlkitOcrService`):**
   - Runs bundled Devanagari and Latin ML Kit recognizers on Android.
   - Enlarges small-print pages (median line height < 20 px) in a background isolate (`RegionRetry.upscale`, capped at 16 MP) and keeps the enlarged read only if its score improves.
   - Preserves original ML Kit block hierarchy (`rawBlocks`) before reading-order grouping.
   - Fuses Latin and Devanagari lines via 1-to-1 greedy spatial matching (`RecognitionFusion.fuse`), preventing duplicate reuse of a single Latin box while preserving genuine repeated words/numbers at distinct coordinates.
   - Flags low-confidence, broken matras, mixed scripts, and invalid dates/times (`ocr_rules.dart`), then runs targeted isolate crop retries (contrast-stretched + Otsu binarized, max 16 lines) with strict numeric protection (`strictNumbers: true`).
   - Deskews tilted bounding boxes (`deskewBoxes`) and computes baseline XY-cut / row reading order (`orderLines`).
3. **Geometry & Local Formatting (`MlkitAdapter` + `LocalFormatter`):**
   - Emits `OcrMetadata(provider: 'local', engine: 'google_mlkit', cloudPages: 0, localPages: 1, fallbackUsed: false)`.
   - Stores template-independent `ocrGeometry` (page dimensions, `rawBlocks`, reconstructed `blocks` → `lines` → `words`, stable IDs, original + normalized `[0, 1]` bounding boxes, corners, angles, confidences, engines) separately from `structuredContent` and never transmits it to `/api/simplify-text`.
   - Formats display text locally using exact `mild`/`moderate`/`severe` dyslexia profiles matching `dyslexia_formatter.py`.
4. **Review & Optional Simplification (`ReadingScreen` → `OcrReviewScreen` → `OutputScreen`):**
   - Format-only mode (including manual edits) runs 100% locally with zero HTTP requests.
   - Simplify with AI sends only reviewed text (+ safe `structuredContent` if unedited) to the existing IndicBART V2 Flask backend.
