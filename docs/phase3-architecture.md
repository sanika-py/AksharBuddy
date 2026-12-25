# Phase 3 — Final Architecture

## Active Default Pipeline (`OCR_ENGINE=mlkit`, `LAYOUT_ENGINE=geometry_optimized`)
```text
Android Camera / Gallery Image
  -> OcrRouter (magic-byte check -> LocalOcrPipeline; PDF/DOCX -> Flask backend)
  -> MlkitOcrService (bundled Latin + Devanagari ML Kit, isolate upscale & crop retries, 1-to-1 RecognitionFusion)
  -> MlkitAdapter -> LayoutEngine.reconstructFromOcrPage:
       1. CoordinateNormalizer (circular-mean deskew + [0, 1] normalization)
       2. TypographyEstimator (median, MAD, p75, gaps)
       3. LineGrouper (column-safe horizontal segmentation)
       4. SpatialGraph (10x16 spatial grid index)
       5. RegionSegmenter (spanning-headline peel + GridReconstructor [2-row empty-cell & right-anchor support, prose rejection, footer guard] + vertical gutter columns + typography shift)
       6. ReadingOrderResolver (directed precedence DAG + Kahn topological sort)
       7. LayoutValidator (100% word conservation + zero duplicate ownership)
  -> StructuredContentAdapter + AccessibleTextBuilder + SpeechTextBuilder
  -> OcrReviewScreen -> EditReconciler (preserves unaffected regions & tables)
  -> OutputScreen (StructuredContentView + TTS) [optional IndicBART V2 simplify via POST /api/simplify-text]
```

## Optional Hybrid Extension (`LAYOUT_ENGINE=hybrid_v3`)
- `lib/services/detection/layout_detector.dart`: `LayoutDetector` interface + `GeometryOnlyLayoutDetector` default.
- `lib/services/fusion/region_word_matcher.dart`: `RegionWordMatcher.reverseLetterbox` and `RegionWordMatcher.match` (intersection-over-word-area + centre containment + residual word preservation).
- Automatic failure-safe fallback to `geometry_optimized` if no model is bundled or inference fails/times out.
