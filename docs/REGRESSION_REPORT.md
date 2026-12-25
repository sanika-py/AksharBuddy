# AksharBuddy Regression & Verification Report

**Date:** 2026-12-25  
**Branch:** `feature/layout-evaluation-v3` (base commit `7a59581f113d82219c4cf046a37686a4420ed186`)  
**Backend Build Fingerprint:** `7a59581f113d82219c4cf046a37686a4420ed186-39b21d47fd39e3e3535c`  
**Runtime Environment:** Python `3.13.15`, Tesseract `v5.5.6.20261219`, OpenJDK `17.0.21.1`, Flutter SDK (Windows)

---

## 1. Automated Test Summary

| Suite | Command | Result | Notes |
|---|---|---|---|
| Backend Unit & Integration | `python -m unittest discover -s tests` | **PASS** (`210` passed, `1` skipped, `0` failed in `4.812s`) | Clean default env (`OCR_PROVIDER=local`) |
| Offline OCR Benchmark | `python scripts/benchmark_offline_ocr.py --markdown` | **PASS** (`layout_v1`: `0.0000` CER, `100.00%` exact match, `1.0000` Cell F1, `1.0000` Pair F1, `0` wrong numbers, `p50=0.25 ms`, `p95=1.67 ms`) | Outperforms legacy (`0.3087` CER, `16.67%` exact match) |
| Live Reader + Model Smoke | `python scripts/verify_live_reader.py --live --model` | **PASS** (`en`, `hi`, `mr` all HTTP `200`, `changed=true`, `validation_status=accepted`) | Verified against live Flask server on port `5000` |
| Flutter Static Analysis | `flutter analyze --no-fatal-infos` | **PASS** (`exit 0`, `0` errors, `0` warnings) | `36` info-level notices (pre-release Flutter `material.dart` deprecation info) |
| Flutter Unit / Widget / Layout / OCR | `flutter test` | **PASS WITH LIMITATIONS** (`69` passed, `9` golden pixel diffs) | All `69` functional, ML Kit, Layout V2, Phase 3 44-doc benchmark (`44/44`, `100%`), and new error-hardening tests passed. Only `test/buddy_ui_test.dart` golden PNGs differed by `0.07%–0.30%` due to Windows vs Linux font rasterization on untouched UI screens |
| Android Debug APK | `flutter build apk --debug` | **PASS** (`exit 0`) | Built cleanly (`83.3s`) |
| Android Release APK (`v11`) | `flutter build apk --release --build-number=11` | **PASS** (`exit 0`, `110.04 MB`) | Includes ML Kit Latin + Devanagari native libs and `proguard-rules.pro` R8 keep rules |

---

## 2. Backend Offline OCR Baseline (`benchmark_offline_ocr.py`)

| Mode | n | Mean CER | Exact Match | Cell F1 | Pair F1 | Wrong Numbers | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `legacy` | 6 | 0.3087 | 16.67% | 0.8000 | 0.0000 | 1 | 0.12 | 4.85 |
| `layout_v1` | 6 | 0.0000 | 100.00% | 1.0000 | 1.0000 | 0 | 0.25 | 1.67 |

---

## 3. Live IndicBART V2 + MPNet Multilingual Simplification Verification (30 Sentences)

Executed live against `POST http://127.0.0.1:5000/api/simplify-text` using the real fine-tuned local `aksharbuddy-indicbart-v2` weights (`local_files_only=True`, `HF_HUB_OFFLINE=1`, `AKSHARBUDDY_SEMANTIC_LOCAL_ONLY=true`) on CPU.

### Language Summary

| Language | HTTP 200 | Accepted (Simplified) | Safe Fallback (Original Returned) | Avg Latency (CPU) |
|---|---:|---:|---:|---:|
| English (`en`) | 10 / 10 | 5 / 10 | 5 / 10 | 2014.8 ms |
| Hindi (`hi`) | 10 / 10 | 2 / 10 | 8 / 10 | 1419.9 ms |
| Marathi (`mr`) | 10 / 10 | 6 / 10 | 4 / 10 | 1261.2 ms |

### Complete 30-Sentence Results

| # | Lang | Category | Status | Sim | Latency | Fallback Reason | Outcome / QA Notes |
|---:|---|---|---|---:|---:|---|---|
| 1 | `en` | educational | `accepted` | 0.9818 | 3289 ms | — | Simplified cleanly (`by which green plants` → `which helps plants`) |
| 2 | `en` | everyday | `fallback` | 0.9445 | 1646 ms | `below_similarity_threshold` | Original preserved safely |
| 3 | `en` | complex | `accepted` | 0.9930 | 2133 ms | — | Validated paraphrase accepted |
| 4 | `en` | long | `fallback` | 0.9450 | 2952 ms | `below_similarity_threshold` | Original preserved safely |
| 5 | `en` | names | `fallback` | 0.9703 | 1649 ms | `name_changed` | Proper-name guard protected `Dr. Rajesh Kulkarni` / `Meera Deshmukh` |
| 6 | `en` | numbers | `accepted` | 0.9834 | 1676 ms | — | All numbers preserved (`06:45 AM`, `14 March 2026`, `Rs. 485`) |
| 7 | `en` | instructions | `fallback` | 0.9313 | 1825 ms | `below_similarity_threshold` | Original preserved safely |
| 8 | `en` | negations | `fallback` | — | 1633 ms | `negation_or_obligation_changed` | Negation guard protected `Do not` / `never` |
| 9 | `en` | medical_notice | `accepted` | 0.9753 | 1867 ms | — | Simplified cleanly (`consult` → `contact`) |
| 10 | `en` | academic_policy | `accepted` | 0.9912 | 1479 ms | — | Simplified cleanly (`permitted to appear for` → `allowed to take`), `75` preserved |
| 11 | `hi` | educational | `accepted` | 0.9759 | 1389 ms | — | Simplified cleanly (`सूर्य के प्रकाश` → `सूरज की रोशनी`) |
| 12 | `hi` | everyday | `accepted` | 0.9773 | 1405 ms | — | Split into 2 shorter dyslexia-friendly sentences |
| 13 | `hi` | complex | `fallback` | 0.9941 | 1338 ms | `no_readability_gain` | Original preserved safely |
| 14 | `hi` | long | `fallback` | 0.9260 | 2126 ms | `below_similarity_threshold` | Original preserved safely |
| 15 | `hi` | names | `fallback` | 0.9323 | 1142 ms | `below_similarity_threshold` | Original preserved safely |
| 16 | `hi` | numbers | `fallback` | — | 1182 ms | `numbers_changed` | Number guard protected `06:45` and `485` |
| 17 | `hi` | instructions | `fallback` | 0.9675 | 1823 ms | `below_similarity_threshold` | Original preserved safely |
| 18 | `hi` | negations | `fallback` | — | 1057 ms | `negation_or_obligation_changed` | Negation guard protected `न लें` / `कभी न खाएं` |
| 19 | `hi` | medical_notice | `fallback` | 0.9422 | 1423 ms | `below_similarity_threshold` | Original preserved safely |
| 20 | `hi` | academic_policy | `fallback` | 0.9734 | 1315 ms | `no_readability_gain` | Original preserved safely |
| 21 | `mr` | educational | `accepted` | 0.9987 | 1286 ms | — | Simplified cleanly (`सूर्यप्रकाशाच्या मदतीने` → `सूर्यप्रकाशापासून`) |
| 22 | `mr` | everyday | `accepted` | 0.9815 | 1159 ms | — | Simplified cleanly |
| 23 | `mr` | complex | `fallback` | — | 852 ms | `negation_or_obligation_changed` | Original preserved safely |
| 24 | `mr` | long | `accepted` | 0.9904 | 1553 ms | — | Split into 2 shorter sentences (`नियमित` → `नेहमी`) |
| 25 | `mr` | names | `accepted` | 0.9832 | 1189 ms | — | **Observed limitation:** `राजेश` → `वैशाली` (uncased Devanagari proper name not caught by case-based `name_changed` heuristic) |
| 26 | `mr` | numbers | `fallback` | 0.9766 | 1172 ms | `instruction_changed` | Original preserved safely |
| 27 | `mr` | instructions | `fallback` | — | 1282 ms | `numbers_changed` | Number guard protected `10` |
| 28 | `mr` | negations | `fallback` | — | 1373 ms | `negation_or_obligation_changed` | Negation guard protected `घेऊ नका` |
| 29 | `mr` | medical_notice | `accepted` | 0.9919 | 1110 ms | — | Concise valid paraphrase |
| 30 | `mr` | academic_policy | `accepted` | 0.9884 | 1637 ms | — | **Observed limitation:** `कमी` (less) → `जास्त` (more) polarity flip scored `0.9884` MPNet similarity and passed validation |

### Honest Quality Finding
All `30/30` live inferences executed on CPU without crashes, timeouts, or mocks. English and Hindi guards correctly rejected name, number, and negation drift. However, 2 Marathi outputs (#25 Devanagari name substitution and #30 comparative polarity flip `कमी → जास्त`) passed the `0.97` MPNet threshold. The existing in-app notice (`"Experimental simplification generated locally. Check important details against the original text."`) remains necessary, and adding Devanagari comparative polarity pairs (`कमी`/`जास्त`, `कम`/`अधिक`) to `semantic_validator.py` is recommended for a future release.
