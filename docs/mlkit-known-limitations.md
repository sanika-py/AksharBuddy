# AksharBuddy ML Kit OCR — Known Limitations & Phase 2 Roadmap

## Known Limitations (Phase 1)
1. **Android-Only On-Device OCR:** `google_mlkit_text_recognition` runs natively on Android (and iOS); desktop/Windows/Web runs automatically fall back to `ApiService.processImage` via `OcrRouter`.
2. **Baseline Layout Reconstruction Only:** Phase 1 intentionally preserves ML Kit's original `rawBlocks` and applies conservative XY-cut / row-based reading order (`reading_order.dart`) without template-specific parsers. Complex multi-column newspapers with insets, merged-header timetables, and decorative menus will benefit from the generalized spatial-graph layout engine planned for Phase 2.
3. **No Automatic Cloud Fallback on Failure:** By design, failed or empty ML Kit reads surface an explicit error on-device rather than silently uploading private images to a laptop or cloud server.
4. **Physical-Device Real-Image Evaluation Pending:** Unit/widget tests validate routing, fusion, rules, geometry, formatting, and zero-HTTP offline execution with mock recognizers; real physical-device accuracy across English/Hindi/Marathi certificates, timetables, menus, newspapers, and packaging must be measured on an attached Android phone.
5. **Debug Signing:** Release APKs remain signed with the existing `Android Debug` key (`337e0dcd...`) to preserve installed app data; Play Store release signing is separate.

## Recommended Phase 2 Improvements
- Build a generalized spatial-graph document layout engine consuming `FormatResult.ocrGeometry` (normalized boxes, line angles, block membership) to reconstruct tables, menus, and multi-column articles directly on-device without template hardcoding.
- Add optional word-level confidence highlighting in `OcrReviewScreen` backed by `ocrGeometry` word `suspect` flags and retry `alternatives`.
- Run paired on-device physical-phone benchmarks comparing `OCR_ENGINE=mlkit` vs `OCR_ENGINE=legacy` (Tesseract `layout_v1`) on identical real camera photographs.
