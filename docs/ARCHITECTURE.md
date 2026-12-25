# AksharBuddy System Architecture

## 1. High-Level Overview

AksharBuddy is a hybrid **offline-first** multilingual reading companion for English (`en`), Hindi (`hi`), and Marathi (`mr`):

- **On-Device Android Image OCR (Offline):** Camera and gallery images are processed directly on the Android device using **Google ML Kit** (Latin + Devanagari dual-script fusion, confidence-guided selective crop retries, and **Generalized Layout V2** reconstruction) with zero network dependency.
- **Local Laptop Backend (LAN / Offline):** **Fine-tuned IndicBART V2** (`ai4bharat/IndicBART`, ~244M params) performs multilingual text simplification guarded by **multilingual MPNet** semantic validation (`0.97` similarity threshold) and deterministic numeric/negation/entity preservation checks. The backend also handles PDF/DOCX extraction and provides the local **OpenCV + Tesseract `layout_v1`** fallback pipeline.

## 2. End-to-End Runtime Flow

```mermaid
flowchart TD
    A[User Input: Camera / Gallery / PDF / DOCX / Typed Text] --> B{Input Type & Platform}
    B -->|Android Image| C[OcrRouter -> LocalOcrPipeline]
    B -->|PDF / DOCX / Non-Android| D[ApiService -> Flask /api/extraction-jobs]
    B -->|Typed Text| H[Direct Text Flow]

    C --> C1[File Validation: exists, non-empty, <=25MB, magic bytes]
    C1 --> C2[MlkitOcrService: Latin + Devanagari + Small-Text Upscale + Selective Retry]
    C2 --> C3[LayoutEngine: Generalized Layout V2 Reconstruction]
    C3 --> C4[LayoutValidator + StructuredContentAdapter + LocalFormatter]
    C4 --> E[OcrReviewScreen]

    D --> D1[Backend Extraction Job: PDF/DOCX or OpenCV + Tesseract layout_v1]
    D1 --> E

    E --> F[EditReconciler: Reconcile User Edits with Layout]
    F --> G{Mode: Keep my words vs Simplify with AI}
    H --> G

    G -->|Keep my words| J[OutputScreen: Dyslexia Reader + TTS + Word Highlight]
    G -->|Simplify with AI| I[ApiService -> Flask /api/simplify-text]
    I --> I1[TextSimplifier: IndicBART V2 Inference]
    I1 --> I2[SemanticValidator: MPNet + Numbers/Negation/Name/Readability Guards]
    I2 -->|Accepted| J
    I2 -->|Fallback / Validation Failed| J
    I -->|Backend Unavailable on Scanned Doc| J
```

## 3. Flutter Application Structure (`AksharBuddy/aksharally_ui/lib/`)

| Directory / File | Responsibility |
|---|---|
| `screens/reading_screen.dart` | Entry point for photo, document, and text inputs; routes Android images to `LocalOcrPipeline` and PDF/DOCX to `ApiService`; preserves scanned OCR text if simplification fails |
| `screens/ocr_review_screen.dart` | Lets users inspect and edit extracted text before formatting or simplification |
| `screens/output_screen.dart` | Dyslexia-friendly reading surface with accessibility profiles, TTS, word highlighting, and library saving |
| `services/ocr/ocr_router.dart` | Magic-byte image validation and platform routing (`shouldUseLocalMlkit`) |
| `services/ocr/local_ocr_pipeline.dart` | File size/format validation, cancellation checks, error sanitization, and orchestration |
| `services/mlkit_ocr_service.dart` | Singleton Latin & Devanagari `TextRecognizer` instances, small-text upscaling, dual-script fusion, selective crop retries, guaranteed temp file cleanup |
| `services/ocr/{recognition_fusion,ocr_rules,reading_order,region_retry,mlkit_adapter}.dart` | Script fusion, confidence/number heuristics, baseline ordering, background-isolate cropping/upscaling, and `FormatResult` adaptation |
| `services/layout/` | Generalized Layout V2: `coordinate_normalizer`, `typography_estimator`, `line_grouper`, `spatial_graph`, `grid_reconstructor`, `region_segmenter`, `reading_order_resolver`, `layout_engine`, `layout_config` |
| `services/validation/layout_validator.dart` | Verifies 100% word coverage and zero duplicate word ownership |
| `services/reconstruction/{structured_content_adapter,edit_reconciler}.dart` | Maps `LayoutDocument` to `StructuredContentView` blocks and reconciles user edits in `OcrReviewScreen` |
| `services/detection/layout_detector.dart` | Extensible visual layout detector interface (`NoOpLayoutDetector` default) |
| `services/fusion/region_word_matcher.dart` | Geometry-to-region word matching helper for future visual detectors |
| `services/formatting/local_formatter.dart` | Offline dyslexia formatting profile generator |
| `services/api_service.dart` | HTTP client for `/health`, `/api/extraction-jobs`, and `/api/simplify-text` with request deduplication, timeouts, and cancellation |
| `widgets/structured_content_view.dart` | Renders headings, paragraphs, tables, key-value rows, lists, centered groups, and footer groups |

## 4. Python Backend Structure (`AksharBuddy/backend/`)

| Directory / File | Responsibility |
|---|---|
| `app.py` / `run_local.py` | Flask application factory, `/health` endpoint with build fingerprint, and local LAN server entry point |
| `runtime_build.py` | Computes deterministic backend build fingerprint from Git HEAD and runtime source hashes |
| `routes/simplify_text_routes.py` | `/api/simplify-text` (legacy + structured) and `/simplify` (V2 canonical) endpoints with strict HTTP status codes (`400`, `413`, `422`, `503`, `504`) |
| `routes/extraction_jobs.py` | Asynchronous document extraction jobs with bounded polling and automatic job cleanup |
| `services/text_simplifier.py` | Singleton IndicBART V2 loader (`local_files_only=True`, `model.eval()`, `torch.inference_mode()`), sentence segmentation, beam search, and timeout/concurrency guards |
| `services/semantic_validator.py` | Multilingual MPNet cosine similarity (`>= 0.97`), number/date/currency preservation, negation/obligation checks, and name protection |
| `services/readability.py` & `lexical_fallback.py` | Readability gain checks and validated lexical fallback |
| `document_intelligence/` | Local OpenCV + Tesseract `layout_v1` pipeline (perspective correction, deskewing, table/column/menu reconstruction, selective retries) |
| `ocr_providers/` | Provider configuration (`OCR_PROVIDER=local` default) and strict opt-in cloud consent guard |
| `input_processing/` | PDF (`pdf_processor.py`), DOCX, image preprocessing, and dyslexia text formatting |

## 5. Android Release Configuration

- `AksharBuddy/aksharally_ui/android/app/build.gradle.kts` bundles both `com.google.mlkit:text-recognition:16.0.1` and `com.google.mlkit:text-recognition-devanagari:16.0.1`.
- `AksharBuddy/aksharally_ui/android/app/proguard-rules.pro` preserves ML Kit `ComponentRegistrar` and internal vision classes under R8 release minification while suppressing unused CJK warnings.
