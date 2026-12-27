<div align="center">

# AksharBuddy

**Multilingual reading assistance for more accessible everyday reading**

English · हिन्दी · मराठी

[![Flutter](https://img.shields.io/badge/Frontend-Flutter-02569B?logo=flutter&logoColor=white)](AksharBuddy/aksharally_ui/)
[![Python](https://img.shields.io/badge/Backend-Python%20%2B%20Flask-3776AB?logo=python&logoColor=white)](AksharBuddy/backend/)
[![Android OCR](https://img.shields.io/badge/Android%20OCR-On--device-2E7D32)](docs/ARCHITECTURE.md)
[![Status](https://img.shields.io/badge/Status-Research%20prototype-F0AD4E)](#project-status)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

*A dyslexia-oriented reader combining optical character recognition, structured reading, text-to-speech and experimental multilingual text simplification.*

[Overview](#overview) · [Features](#features) · [Architecture](#architecture) · [Getting started](#getting-started) · [Limitations](#known-limitations) · [Roadmap](#roadmap)

</div>

---

## Overview

AksharBuddy is an **Android-first reading assistance prototype** designed for readers who benefit from clearer text presentation, audio support and simplified language. It supports **English, Hindi and Marathi**.

The app can extract text from camera/gallery images using **on-device Google ML Kit OCR**, reconstruct reading order and basic document structure, let users review recognized text, and present content through an accessibility-oriented reading interface with text-to-speech (TTS) and word highlighting. An optional **Simplify with AI** action uses a locally hosted, fine-tuned **IndicBART V5.1 Epoch 1** model, protected by semantic and rule-based validation.

**The project is experimental, not a clinically validated dyslexia intervention or a production-ready accessibility product.** OCR and generated simplifications can contain errors; users should verify important information against the original source.

## Preview

<div align="center">
  <img src="screenshots/02-home.png" width="23%" alt="AksharBuddy home screen" />
  <img src="screenshots/06-input.png" width="23%" alt="Text input screen" />
  <img src="screenshots/12-ocr-review.png" width="23%" alt="OCR review screen" />
  <img src="screenshots/07-reader.png" width="23%" alt="Reading interface" />
</div>

> Screenshots illustrate repository UI assets; some screens may differ from current builds.

## Features

| Capability | Current implementation | Connection required |
| --- | --- | --- |
| Camera and gallery OCR | Android ML Kit Latin + Devanagari recognition with selective retries | **No** for Android image OCR |
| Structured OCR reading | Geometry-based Layout V2: reading order, columns, grids and content groups | **No** for Android image OCR |
| OCR review | Inspect and edit extracted text before reading | **No** |
| Accessible reading | Reading appearance options, TTS and word-level highlighting | Generally on-device; voice availability depends on device |
| Multilingual simplification | Experimental local IndicBART **V5.1 Epoch 1** with multilingual MPNet validation | **Yes** — laptop backend over a trusted LAN |
| PDF/DOCX processing | Backend extraction and document handling | **Yes** — laptop backend |
| Desktop OCR fallback | OpenCV + Tesseract `layout_v1` | **Yes** — laptop backend |

The project does **not** claim that all features work entirely offline *on the phone*. Image recognition is on-device; neural simplification and document extraction still depend on a separate local computer.

## Architecture

```mermaid
flowchart LR
    A[Camera / Gallery] --> B[Android ML Kit OCR]
    B --> C[Layout V2 reconstruction]
    C --> D[Review and edit]
    E[PDF / DOCX] --> F[Local Flask backend]
    F --> D
    G[Typed text] --> H{Reading mode}
    D --> H
    H -->|Keep original wording| I[Reader + TTS]
    H -->|Simplify with AI| J[Flask simplification API]
    J --> K[IndicBART V5.1]
    K --> L[MPNet + deterministic guards]
    L -->|Accepted or original-text fallback| I
```

| Layer | Technology | Location |
| --- | --- | --- |
| Android application | Flutter / Dart | [`AksharBuddy/aksharally_ui/`](AksharBuddy/aksharally_ui/) |
| Image OCR | Google ML Kit: Latin and Devanagari | Android application |
| Layout understanding | Generalized Layout V2 | `lib/services/layout/` |
| Local API and document pipeline | Python, Flask, OpenCV, Tesseract | [`AksharBuddy/backend/`](AksharBuddy/backend/) |
| Text simplification | Verified local IndicBART V5.1 Epoch 1 checkpoint | `backend/services/indicbart_v51.py` |
| Output validation | Local multilingual MPNet + explicit preservation guards | `backend/services/` |

See [the architecture guide](docs/ARCHITECTURE.md) and [V5.1 integration notes](docs/SIMPLIFICATION_V51.md). **Note:** some older guides still describe V2; V5.1 documentation and the current backend implementation take precedence.

## Project status

**Research prototype — active development (December 2026).**

| Workstream | Status | Evidence / next step |
| --- | --- | --- |
| Android ML Kit OCR | Implemented; further field evaluation | Previous physical-device OCR checks and regression documentation; broader real-photo testing needed |
| Layout reconstruction | Implemented; benchmarked on controlled fixtures | [Layout evaluation](docs/layout-v2-benchmark.md); complex real-world layouts remain challenging |
| Reading interface and TTS | Implemented | Device-level accessibility validation remains necessary |
| IndicBART V5.1 backend | **Integrated and locally evaluated; experimental** | [Migration and evaluation report](docs/SIMPLIFICATION_V51_MIGRATION_REPORT.md) |
| V5.1 on an actual Android phone | **Not yet verified in the V5.1 migration report** | Repeat end-to-end physical device testing |
| Automated Flutter tests | **Not fully passing in latest migration report** | 69 passed, 9 failed; resolve widget-test lifecycle issues |
| Production release | **Not ready** | Complete regression, device, accessibility and privacy reviews |

### Latest reported simplification evaluation

The [27 December 2026 migration report](docs/SIMPLIFICATION_V51_MIGRATION_REPORT.md) records an **internal 30-sample evaluation** (10 samples per language) against the actual local V5.1 checkpoint:

| Language | Validated acceptance | Original-text copy / fallback |
| --- | ---: | ---: |
| English | 4/10 | 6/10 |
| Hindi | 9/10 | 1/10 |
| Marathi | 7/10 | 3/10 |

These are **validation acceptance rates, not reading-comprehension scores or proof of semantic correctness**. Manual review still found minor wording/grammar problems in accepted outputs. The same report records **223 backend tests run (one skipped)**, a successful Android debug APK build, and **9 failing Flutter widget tests**. It did **not** verify V5.1 through a physical phone.

## Getting started

### Prerequisites

- Windows 10/11 computer for the documented launcher flow
- Python and the backend dependencies in [`requirements.txt`](AksharBuddy/backend/requirements.txt)
- Flutter SDK, Android SDK and JDK 17 to build the Android application
- Tesseract OCR with `eng`, `hin` and `mar` language data for desktop document/OCR fallback
- **Privately obtained, verified IndicBART V5.1 checkpoint** and cached local MPNet semantic validator for simplification

> Large model weights are intentionally **not included** in Git. The application does not silently download or replace missing V5.1 weights. Follow [the V5.1 model installation guide](docs/SIMPLIFICATION_V51.md) for checkpoint verification and file requirements.

### 1. Clone and configure

```powershell
git clone https://github.com/sanika-py/AksharBuddy.git
cd AksharBuddy
powershell -ExecutionPolicy Bypass -File ".\Setup AksharBuddy.ps1"
```

Copy or configure the backend's local `.env` using [`.env.example`](AksharBuddy/backend/.env.example). Never commit credentials, local model weights or user documents.

### 2. Start the backend

```powershell
powershell -ExecutionPolicy Bypass -File ".\Start AksharBuddy.ps1"
```

Alternatively, use `Start AksharBuddy.cmd`. The local backend serves simplification and document extraction. Connect the phone and computer to the same **trusted private network**; use the laptop's LAN IPv4 address in the app's **Settings → Laptop connection**. Do not expose the development Flask service directly to the public internet.

### 3. Build the Android app

```powershell
cd AksharBuddy\aksharally_ui
flutter pub get
flutter build apk --release
```

Install the generated APK on Android. **Camera/gallery OCR does not need the laptop backend**; optional simplification and PDF/DOCX extraction do.

### 4. Run checks

From `AksharBuddy/aksharally_ui/`:

```powershell
flutter analyze --no-fatal-infos
flutter test
```

From `AksharBuddy/backend/`:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
.\.venv\Scripts\python.exe scripts\benchmark_offline_ocr.py --markdown
.\.venv\Scripts\python.exe scripts\verify_indicbart_v51.py
```

The V5.1 verification script requires the private verified weights and local semantic-model cache. Tests are commands to run, **not** a claim that the current checkout passes every test.

## Known limitations

1. **OCR is not equally reliable on every document.** Small or blurred text, glare, tilted images, handwriting, decorative backgrounds, multi-column articles, tables, schedules, receipts and mixed-language layouts can result in recognition or reading-order errors.
2. **Text simplification is experimental.** Generated text may remain unchanged when validation rejects it; accepted text can still introduce awkward phrasing, grammatical errors or subtle meaning shifts. The cosine similarity threshold (`0.97`) is a heuristic, not a correctness guarantee.
3. **Backend dependence.** The app's Android OCR is offline-capable, but V5.1 simplification and PDF/DOCX extraction require a running laptop backend on the same reachable network.
4. **Local model setup is not turnkey.** Users must provide an integrity-verified private checkpoint and local semantic validator cache. Missing or invalid weights produce service-unavailable responses rather than a substitute model.
5. **Performance depends on hardware.** Model loading, CPU inference, document size and request contention affect speed and memory usage. Numbers reported in development tests are environment-specific.
6. **Testing gaps remain.** The latest V5.1 migration did not include an end-to-end physical-phone run, and the Flutter test suite recorded nine failures. Controlled datasets do not fully represent real-world photography or diverse accessibility needs.
7. **Accessibility effectiveness is not clinically validated.** Font choices, speech, highlighting and simplification may be helpful to some readers, but effectiveness varies by individual and has not been established through a controlled user study.
8. **Data and deployment scope.** The backend is designed for local use; privacy practices, network security, retention behavior and release hardening require review before public distribution.

## Roadmap

- [x] On-device Android OCR with Latin and Devanagari recognition
- [x] Generalized geometry-based layout reconstruction and editable OCR review
- [x] Accessible reading UI with speech and highlighting
- [x] Integrate local IndicBART V5.1 Epoch 1 provider and preserve the existing API contract
- [ ] Resolve Flutter widget-test failures and rerun the complete CI matrix
- [ ] Verify V5.1 end-to-end on physical Android hardware in English, Hindi and Marathi
- [ ] Expand genuinely unseen camera-photo benchmarks: timetables, menus, certificates, packaging and newspapers
- [ ] Quantify OCR character/word error rate, layout fidelity and regressions by document type and language
- [ ] Improve simplification's readability, meaning preservation, human evaluation and fallback behavior
- [ ] Conduct usability testing with readers with dyslexia and review accessibility across device settings
- [ ] Prepare reproducible model distribution, security/privacy documentation and a reliable release process

These are planned activities, **not promised release dates**.

## Repository layout

```text
AksharBuddy/
├── AksharBuddy/
│   ├── aksharally_ui/        # Flutter / Android application
│   └── backend/              # Flask API, document pipeline, IndicBART
├── docs/                     # Architecture, benchmarks, migration and QA
├── screenshots/              # UI previews
├── verification/             # Development verification artifacts
├── .github/workflows/        # CI workflows
├── INDICBART_INTEGRATION.md  # Legacy V2 guide; refer to V5.1 docs for current model
└── README.md
```

## Documentation

| Document | Purpose |
| --- | --- |
| [System architecture](docs/ARCHITECTURE.md) | OCR, backend and reader data flow (some V2-era references) |
| [V5.1 model integration](docs/SIMPLIFICATION_V51.md) | Current checkpoint, preprocessing, local setup and guard behavior |
| [V5.1 migration report](docs/SIMPLIFICATION_V51_MIGRATION_REPORT.md) | Migration changes, actual evaluations and outstanding verification |
| [OCR regression report](docs/REGRESSION_REPORT.md) | Earlier OCR and reader verification |
| [Release checklist](docs/RELEASE_CHECKLIST.md) | Earlier pre-release audit; revalidate for the V5.1 build |
| [Final pre-release audit](docs/FINAL_AUDIT.md) | December 25 snapshot; **not** a final V5.1 release certification |

## Contributing and feedback

Issues and reproducible bug reports are welcome. For OCR issues, include the document type, language, expected reading order and observed result **without uploading private personal documents**. For simplification, include a short non-sensitive example and explain the meaning or readability problem. Run relevant tests before opening a pull request.

## License

Licensed under the [MIT License](LICENSE). Model weights, training datasets, third-party OCR/TTS dependencies, fonts and upstream model artifacts may have separate licenses and distribution terms; verify those independently before redistribution.

---

<div align="center">
  <sub>AksharBuddy · Multilingual reading accessibility research · Built and maintained as an evolving prototype</sub>
</div>
