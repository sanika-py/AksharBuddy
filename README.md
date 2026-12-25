# AksharBuddy

AksharBuddy is a multilingual reading assistance application designed for individuals with dyslexia, supporting **English (`en`)**, **Hindi (`hi`)**, and **Marathi (`mr`)**.

It combines **on-device Android OCR** (Google ML Kit Latin + Devanagari with generalized geometry-based layout reconstruction), **local desktop document OCR fallback** (OpenCV + Tesseract `layout_v1`), and **local multilingual text simplification** (fine-tuned **IndicBART V2** with **multilingual MPNet** semantic validation).

## Architecture Overview

| Component | Stack | Role |
|---|---|---|
| Mobile Frontend | Flutter / Dart (`AksharBuddy/aksharally_ui/`) | Dyslexia-friendly reader, TTS with word highlighting, on-device ML Kit OCR, Generalized Layout V2 reconstruction, OCR review & edit reconciliation |
| Local Backend | Python / Flask (`AksharBuddy/backend/`) | Fine-tuned IndicBART V2 simplification, MPNet semantic validation, PDF/DOCX extraction, local Tesseract `layout_v1` fallback |
| On-Device OCR | Google ML Kit (`text-recognition` + `text-recognition-devanagari`) | Offline Android image OCR for English, Hindi, Marathi, and mixed-script documents (zero backend dependency for image OCR) |
| Layout Engine | Generalized Layout V2 (`lib/services/layout/`) | Template-independent coordinate normalization, line grouping, column/grid reconstruction, reading order resolution, and word-ownership validation |

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the complete architecture diagram and data flow.

## Prerequisites

- **Windows 10/11** (backend host)
- **Python 3.11+** with virtual environment (`AksharBuddy/backend/.venv`)
- **Tesseract OCR** (`eng`, `hin`, `mar` language packs) for PDF/desktop fallback OCR
- **Flutter SDK** + **Android SDK** + **JDK 17** (for building the Android APK)
- **Local Model Weights** (excluded from Git via `.gitignore`):
  - `AksharBuddy/backend/models/aksharbuddy-indicbart-v2/` (fine-tuned IndicBART V2 weights + SentencePiece tokenizer + `inference_config.json`)
  - Local Hugging Face cache for `sentence-transformers/paraphrase-multilingual-mpnet-base-v2` (for offline semantic validation)

## Setup & Running Locally

### 1. Backend First-Time Setup

```powershell
powershell -ExecutionPolicy Bypass -File ".\Setup AksharBuddy.ps1"
```

Create `AksharBuddy/backend/.env` locally if needed (never commit `.env` to Git). Default local offline operation uses `OCR_PROVIDER=local` and `AKSHARBUDDY_OCR_PIPELINE=layout_v1`.

### 2. Allow Local Network Access (Windows Firewall)

Set your Wi-Fi network profile to **Private**, then run once as Administrator:

```powershell
powershell -ExecutionPolicy Bypass -File ".\Enable LAN Firewall.ps1"
```

### 3. Start the Local Backend

Double-click `Start AksharBuddy.cmd` (or run `python run_local.py` inside `AksharBuddy/backend/`). Keep the window open when using **Simplify with AI** or PDF/DOCX extraction. The launcher prints your LAN URL (e.g., `http://192.168.x.x:5000`).

> **Note:** On Android, camera and gallery **image OCR runs completely on-device** via Google ML Kit and does not require the laptop backend. The laptop backend is required for **Simplify with AI** (IndicBART V2) and PDF/DOCX extraction.

### 4. Build & Install the Android APK

```powershell
cd AksharBuddy\aksharally_ui
flutter pub get
flutter build apk --release
```

Install the generated APK on your Android device and, in **Settings → Laptop connection**, enter the LAN URL displayed by `Start AksharBuddy.cmd` and tap **Save and check connection**.

## Running Tests

### Flutter Tests & Static Analysis

```powershell
cd AksharBuddy\aksharally_ui
flutter analyze --no-fatal-infos
flutter test
```

### Backend Tests & Offline OCR Benchmark

```powershell
cd AksharBuddy\backend
.\.venv\Scripts\python.exe -m unittest discover -s tests
.\.venv\Scripts\python.exe scripts\benchmark_offline_ocr.py --markdown
```

### Live Backend + IndicBART V2 Verification

With the backend running on `http://127.0.0.1:5000`:

```powershell
cd AksharBuddy\backend
.\.venv\Scripts\python.exe scripts\verify_live_reader.py --live --model
```

## Known Limitations

- **IndicBART V2 simplification** runs on the local laptop backend (CPU inference takes ~1.2–2.0 s/sentence) and enforces a strict `0.97` semantic similarity threshold plus number/negation/name preservation guards; when a candidate fails validation, the original text is safely returned unchanged.
- **PDF and DOCX extraction** still routes through the local laptop backend.
- **Visual layout detection** currently uses the optimized geometry-based Layout V2 engine (`LayoutDetector` interface is ready for future learned layout models if ever needed).

## Documentation

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — End-to-end system architecture and runtime paths
- [docs/FINAL_AUDIT.md](docs/FINAL_AUDIT.md) — Codebase audit, fixes, and cleanup summary
- [docs/REGRESSION_REPORT.md](docs/REGRESSION_REPORT.md) — Flutter, backend, OCR, and live IndicBART V2 test results
- [docs/RELEASE_CHECKLIST.md](docs/RELEASE_CHECKLIST.md) — Pre-release and GitHub submission checklist
