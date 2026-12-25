# Phase 3 — Baseline Results & Root Cause Analysis

## Baseline Comparison (44-Document Snapshot Suite)

| Configuration | Docs | Word Coverage | Duplicates | Reading Order | Structure Acc | Whole-Doc Pass | p50 ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| B: Phase 1 `orderLines` | 44 | 100.0% | 0 | 92.19% | 0.00% | 0/44 (0.00%) | 0.049 | 0.741 |
| C: Phase 2 `generalized_v2` | 44 | 100.0% | 0 | 92.97% | 81.25% | 35/44 (79.55%) | 0.378 | 1.201 |

## Root Cause Analysis of All 9 Phase 2 Failures
1. **L6 — Independent Footer/Signature Groups Misclassified as `table` (`cert_1..4`, 4 failures):**
   - *Cause:* `GridReconstructor` only exempted 2-column footers without digits; 3-signatory footers (`cert_3`) or labels with digits (`SignA1`) were forced into a 2-row table, mixing names and designations across rows.
   - *Fix:* Exempt lower-page bands (`top >= 0.68`, `<= 3` stacked lines, `<= 4` groups) lacking pure numeric/currency cells so `RegionSegmenter` preserves each signatory stack as an independent `footerGroup`.
2. **L1/L2/L9 — Tight Spanning Headlines Glued to Multi-Column Prose & Prose Columns Classified as `table` (`news_1..4`, 4 failures):**
   - *Cause:* Headlines within `1.35 * medH` of columns merged into the same band, blocking vertical gutter cuts; and multi-word prose columns (`>= 3.5` words/segment with punctuation) were accepted by `GridReconstructor`.
   - *Fix:* Added `_peelSpanningHeadlines()` in `RegionSegmenter` to peel full-width/heading-scale top lines before column/table analysis, and rejected multi-word punctuated prose columns inside `GridReconstructor`.
3. **L5 — 2-Row Table with Empty Cell Lost Column Anchor (`timetable_1`, 1 failure):**
   - *Cause:* `_clusterColumnAnchors` required `minSupport >= 2`, dropping the middle column header (`Room`) when Row 1 had an empty middle cell.
   - *Fix:* Set `minSupport = 1` for 2-row tables and added right-edge anchor clustering for right-aligned price/numeric columns.
