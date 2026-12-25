# AksharBuddy ML Kit OCR — Phase 1 Testing Report

**Date:** 2026-12-25  
**Branch:** `feature/mlkit-ocr-integration` (branched from `7a59581f113d82219c4cf046a37686a4420ed186`)  
**Reference Repo:** `HadeelB06/ML_KIT_AKSHARBUDDY` (`cc315248552fcb1effb4215e4091e85a8649715a`)

## 1. Static Analysis & Automated Tests
- **`flutter analyze --no-fatal-infos`:** **PASS** (exit `0`, 0 errors)
- **`flutter test` (8 suites):** **PASS — 46 / 46 tests passed** (`0` failures):
  - `test/mlkit_ocr_integration_test.dart`: **15 / 15 passed** (routing for PNG/extensionless JPEG/PDF/DOCX/legacy/non-Android, EN/HI/MR script mapping, 1-to-1 spatial Latin+Devanagari fusion without duplicate reuse, genuine repeated word/number preservation, mixed-script Marathi+English fusion, `strictNumbers` consensus protection, `deskewBoxes` orientation recovery, `MlkitAdapter` geometry + `[0, 1]` normalization + `rawBlocks` + warnings, empty/failed OCR rejection, `LocalFormatter` profiles + user edits, zero-HTTP offline execution with empty backend URL, and `ApiCancellationToken` cancellation).
  - Existing 7 regression suites (`api_test`, `buddy_test`, `core_test`, `final_reader_test`, `lan_test`, `word_service_test`, `ocr_hybrid_test`): **31 / 31 passed**.

## 2. Android APK Builds
- **Debug APK (`flutter build apk --debug --build-number=7`):** **PASS** (`189.49 MB`, `build/app/outputs/flutter-apk/app-debug.apk`).
- **Release APK (`flutter build apk --release --build-number=7 --dart-define=API_BASE_URL=http://127.0.0.1:5000`):** **PASS**
  - Archived Path: `<external-releases>/AksharBuddy_MLKit_Phase1_20261225.apk`
  - Size: `114,714,852` bytes (`109.40 MB` — includes bundled Latin + Devanagari ML Kit models)
  - SHA-256: `F99BCAE921B3FEEF6CA3B4B123239152034278DAD0B0243D71B2896756B555C5`
  - `apksigner verify`: **PASS** (`CN=Android Debug`, digest `337e0dcd...`)
  - `aapt2 dump badging`: `com.example.aksharally_ui`, `versionCode=7`, `versionName=1.0.0`, `targetSdkVersion=36`, ABIs `arm64-v8a`, `armeabi-v7a`, `x86_64`.

## 3. Physical Android Device Testing & Real-Image Comparison
- **Physical Device Status:** **NOT EXECUTED** (`adb devices -l` returned no connected Android device).
- **Real On-Device ML Kit vs Tesseract OCR Comparison:** **NOT EXECUTED** (requires a connected physical Android device to run native ML Kit inference on real images). No accuracy percentages are claimed for on-device ML Kit recognition until physical-device testing is run.
