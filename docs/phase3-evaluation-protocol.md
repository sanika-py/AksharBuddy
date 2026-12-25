# Phase 3 — Evaluation Protocol

## Scope & Mode Separation
AksharBuddy Phase 3 separates **Mode 1 (Layout-Only Evaluation on immutable OCR snapshots)** from **Mode 2 (End-to-End Physical Android Evaluation)**.
- **Mode 1 (Executed):** 44 independently constructed multi-category layout snapshots across 11 document families (`certificate`, `timetable`, `newspaper`, `menu`, `textbook`, `packaging`, `receipt`, `question_paper`, `notice`, `form`, `mixed_layout`) and 3 languages (`en`, `hi`, `mr`), grouped strictly into:
  - Development: `22` documents (50%)
  - Validation: `11` documents (25%)
  - Locked Test: `11` documents (25%)
- **Mode 2 (Pending Physical Device):** Real handheld camera photographs through native Android Google ML Kit (`NOT EXECUTED` because no Android phone was connected via USB during this session).

## Metrics
- **Word Conservation:** Assigned source words / total source words (`100%` target, `0` duplicates).
- **Pairwise Reading-Order Accuracy:** Fraction of required `(A before B)` reading-order pairs satisfied in `AccessibleTextBuilder.build(doc)`.
- **Structural Accuracy:** Exact region-type presence (`table`, `column`, `footerGroup`, `keyValueGroup`, `list`, `paragraph`) + exact empty-cell count + exact footer-group count.
- **Whole-Document Pass:** Document passes only when ALL required reading-order pairs AND ALL structural checks pass.
- **Latency:** Median (`p50`) and `p95` reconstruction time in milliseconds.

## Leakage Prevention
Production code (`lib/services/layout/`) receives only normalized word bounding boxes and strings; it never reads evaluation manifests, filenames, or ground-truth pairs.
