# Phase 3 — Benchmark Results

**Report JSON:** `<eval-output-dir>/phase3_optimized_report.json`  
**Diagnostic SVG Overlays:** `<eval-output-dir>/visualizations/` (`cert_1`, `timetable_1`, `news_1`, `news_3`, `menu_1`)

## Before-and-After Layout-Only Benchmark (44 Immutable Snapshots — 11 Categories, EN/HI/MR)

| Configuration | Split | n | Word Coverage | Duplicates | Reading Order | Structure Acc | Whole-Doc Pass | p50 ms | p95 ms |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| B: Phase 1 `orderLines` | All | 44 | 100.0% | 0 | 92.19% | 0.00% | 0/44 (0.00%) | 0.049 | 0.741 |
| C: Phase 2 `generalized_v2` | All | 44 | 100.0% | 0 | 92.97% | 81.25% | 35/44 (79.55%) | 0.378 | 1.201 |
| **D: Phase 3 `geometry_optimized`** | **All** | **44** | **100.0%** | **0** | **100.0%** | **100.0%** | **44/44 (100.0%)** | **0.372** | **1.390** |
| D: Phase 3 `geometry_optimized` | Development | 22 | 100.0% | 0 | 100.0% | 100.0% | 22/22 (100.0%) | 0.194 | 0.415 |
| D: Phase 3 `geometry_optimized` | Validation | 11 | 100.0% | 0 | 100.0% | 100.0% | 11/11 (100.0%) | 0.188 | 0.901 |
| D: Phase 3 `geometry_optimized` | Locked Test | 11 | 100.0% | 0 | 100.0% | 100.0% | 11/11 (100.0%) | 0.243 | 2.187 |

## Automated Suite Summary
- `flutter analyze --no-fatal-infos`: **PASS** (0 errors)
- `flutter test` (10 suites): **PASS — 64 / 64 tests passed** (`0` failures)
- End-to-End Physical Android ML Kit Testing: **NOT EXECUTED** (no Android device connected via USB).
