# AksharBuddy Phase 2 — Generalized Layout Reconstruction Architecture (`generalized_v2`)

## Pipeline Overview
```text
OcrPage (immutable ML Kit snapshot)
  -> CoordinateNormalizer (circular-mean skew estimation, deskew, [0, 1] normalization)
  -> TypographyEstimator (median, MAD, IQR, p75 height, char width, word/line gaps)
  -> LineGrouper (vertical overlap + adaptive horizontal gap split — never merges across columns)
  -> SpatialGraph (uniform 10x16 spatial grid index, deterministic edges)
  -> RegionSegmenter (vertical bands -> GridReconstructor | vertical gutters -> columns/footerGroups | typography shift -> heading/subheading/centeredGroup/keyValueGroup/list/paragraph)
  -> ReadingOrderResolver (directed precedence graph, cycle breaking, deterministic Kahn topological sort)
  -> LayoutValidator (100% word conservation, zero duplicate ownership, conservative recovery)
  -> LayoutDocument (schemaVersion: 2)
  -> StructuredContentAdapter + AccessibleTextBuilder + SpeechTextBuilder
  -> OutputScreen / StructuredContentView / TTS / EditReconciler
```

## Module Responsibilities (`AksharBuddy/aksharally_ui/lib/`)
- `models/layout/layout_models.dart`: Versioned `LayoutDocument` (`schemaVersion: 2`), `LayoutWord`, `LayoutLine`, `LayoutEdge`, `LayoutTable`, `LayoutRegion`, `LayoutDiagnostics` with full JSON round-trip.
- `services/layout/layout_config.dart`: Centralized scale-invariant parameters + `LAYOUT_ENGINE=generalized_v2|legacy` compile-time feature flag.
- `services/layout/coordinate_normalizer.dart`: Skew estimation, inverse rotation, crop-to-page mapping, canonical `[0, 1]` normalization, and deterministic input-order-invariant sorting.
- `services/layout/typography_estimator.dart`: Robust statistics (median, MAD, percentiles) for local & page-level typography.
- `services/layout/line_grouper.dart`: Groups words into physical line segments without crossing column gutters or table cell gaps.
- `services/layout/spatial_graph.dart`: Uniform spatial grid index ($O(N)$ neighborhood lookup) producing deterministic `sameLine`, `separatedByWhitespace`, `above`, `sameColumn` edges.
- `services/layout/grid_reconstructor.dart`: Template-independent grid inference supporting 2-row, 3-row, and N-row borderless/ruled tables, unequal column widths, and explicit empty-cell preservation (never shifts values left). Distinguishes 2-column prose and independent bottom footer/signature groups from tables.
- `services/layout/region_segmenter.dart`: Hybrid per-band segmentation allowing mixed layouts on a single page (spanning heading + multi-column prose + embedded table + independent footer groups).
- `services/layout/reading_order_resolver.dart`: Directed precedence graph + deterministic Kahn topological sort with cycle breaking.
- `services/validation/layout_validator.dart`: Enforces 100% source word accounting and zero duplicate word ownership.
- `services/reconstruction/structured_content_adapter.dart`: Adapts `LayoutDocument` to `structuredContent` (`table`, `columns`, `section`, `centered_group`, `key_value`, `list`, `footer_group`, `paragraph`) plus `AccessibleTextBuilder` and `SpeechTextBuilder`.
- `services/reconstruction/edit_reconciler.dart`: Aligns user edits from `OcrReviewScreen` back into unaffected `LayoutDocument` regions and tables, falling back conservatively on extensive structural rewrites.
