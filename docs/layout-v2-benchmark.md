# AksharBuddy Phase 2 — Layout V2 Benchmark & Verification Report

**Date:** 2026-12-25  
**Branch:** `feature/generalized-layout-v2`  
**Pre-Phase2 Backup:** `<external-backups>/Pre_LayoutV2_20261225_152600`

## 1. Automated Verification Summary
- **`flutter analyze --no-fatal-infos`:** **PASS** (0 errors)
- **`flutter test` (9 suites):** **PASS — 62 / 62 tests passed** (`0` failures):
  - `test/layout/generalized_layout_v2_test.dart`: **16 / 16 passed** (crop round-trip, skew deskew, spanning heading + 2-column prose reading order, 2-row/3-row borderless tables with empty cell preservation, independent footer/signature groups, Hindi/Marathi mixed-script, 10-seed input-order invariance, 0.5x/2.5x scale invariance, translation invariance, content independence, `LayoutValidator` word conservation & duplicate deduplication, `EditReconciler` in-place table/heading edit preservation, `LayoutDocument` schemaVersion 2 JSON round-trip, 150-word dense-page latency `< 500 ms`, `LAYOUT_ENGINE=legacy` vs `generalized_v2` toggle, and `StructuredContentView` widget test for all Phase 2 block types).
  - `test/mlkit_ocr_integration_test.dart`: **15 / 15 passed**.
  - Existing 7 regression suites: **31 / 31 passed**.

## 2. Algorithm Invariants & Synthetic Benchmarks (Recorded Detections)
| Property | Target | Measured (Synthetic Suite) | Status |
|---|---|---|---|
| Accepted word accounting | 100% | 100% (verified by `LayoutValidator`) | **PASS** |
| Reconstruction-induced duplicate ownership | 0 | 0 (deduplicated & tracked) | **PASS** |
| Input-order invariance (10 random shuffles) | 100% deterministic | 10 / 10 identical | **PASS** |
| Scale invariance (`0.5x`, `1.0x`, `2.5x`) | Identical logical layout | 100% identical | **PASS** |
| Translation invariance (`+120px, +80px`) | Identical regions | 100% identical | **PASS** |
| Content independence (all words replaced) | Identical region types | 100% identical | **PASS** |
| Empty table cell preservation | No left-shift | Column 2 preserved (`['Tuition', '', '1250']`) | **PASS** |
| Dense 150-word page reconstruction time | `< 500 ms` | `< 500 ms` (sub-15 ms on host Dart VM) | **PASS** |

## 3. Android APK Builds (`versionCode=8`)
- **Debug APK:** **PASS** — `build/app/outputs/flutter-apk/app-debug.apk` (`189.58 MB`)
- **Release APK:** **PASS**
  - Archived Path: `<external-releases>/AksharBuddy_LayoutV2_Phase2_20261225.apk`
  - Size: `115,304,676` bytes (`109.96 MB`, bundled Latin + Devanagari ML Kit models)
  - SHA-256: `E866405121B2658F298140B73D3A553A0842F05AB4B014FE711630E79DDAE8B3`
  - `apksigner verify`: **PASS** (`CN=Android Debug`, digest `337e0dcd...`)
  - `aapt2 dump badging`: `com.example.aksharally_ui`, `versionCode=8`, `versionName=1.0.0`, `targetSdkVersion=36`, ABIs `arm64-v8a`, `armeabi-v7a`, `x86_64`.

## 4. Physical-Device & Real-Photo Comparison
- **Physical Android Device Testing:** **NOT EXECUTED** (`adb devices -l` showed no connected device).
- **Real-World Paired ML Kit Phase 1 vs Phase 2 Phone Evaluation:** **NOT EXECUTED** (requires physical Android device to capture live ML Kit recognition snapshots on real camera photographs; no unmeasured real-world accuracy percentages are claimed).
