# Google ML Kit On-Device OCR Integration (Phase 1)

## Overview
AksharBuddy integrates bundled on-device **Google ML Kit Text Recognition** (Latin + Devanagari) into the existing Flutter Android application (`AksharBuddy/aksharally_ui/`) on branch `feature/mlkit-ocr-integration`, adapted from the teammate reference implementation (`HadeelB06/ML_KIT_AKSHARBUDDY`, commit `cc315248552fcb1effb4215e4091e85a8649715a`).

## What Changed
- **Android Image OCR (Camera & Gallery):** Now executes **entirely on the Android device** via `LocalOcrPipeline` → `MlkitOcrService` (Latin + Devanagari bundled recognizers) → `RecognitionFusion` → `MlkitAdapter` → `LocalFormatter`. **No Flask backend or laptop IP address is required for image OCR or format-only reading.**
- **Supported Languages:** English (`en`), Hindi (`hi`), Marathi (`mr`), and mixed Latin + Devanagari documents.
- **Preserved Components:**
  - Existing UI/UX (`ReadingScreen`, `OcrReviewScreen`, `OutputScreen`, `StructuredContentView`, themes, fonts, buttons, navigation, TTS) — **zero visual changes**.
  - Fine-tuned **IndicBART V2** + **MPNet** semantic validator (`POST /api/simplify-text`, `ApiService.simplifyText`, `ApiService.simplifyStructuredText`) — invoked only when the user selects **Simplify with AI**, receiving only reviewed text (never raw image paths or local geometry).
  - **PDF, DOCX, and TXT** uploads — routed unchanged to `ApiService.processImage` on the Flask backend.
  - **Tesseract `layout_v1`** backend — preserved intact and selectable as a reversible fallback via `--dart-define=OCR_ENGINE=legacy`.

## Dependencies Added
- `AksharBuddy/aksharally_ui/pubspec.yaml`:
  - `google_mlkit_text_recognition: 0.16.0`
  - `image: ^4.5.4`
- `AksharBuddy/aksharally_ui/android/app/build.gradle.kts`:
  - `implementation("com.google.mlkit:text-recognition:16.0.1")`
  - `implementation("com.google.mlkit:text-recognition-devanagari:16.0.1")`

## Reversible Rollback
- **Runtime/Build Flag Rollback (zero code change):**
  ```powershell
  flutter build apk --release --dart-define=OCR_ENGINE=legacy
  ```
- **Git Branch Rollback:**
  ```powershell
  git switch main
  ```
  All Pre-MLKit files and `repository.bundle` are backed up outside Git in `AksharBuddy_Backups/Pre_MLKit_20261225_144600`.
