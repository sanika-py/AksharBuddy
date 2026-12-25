# Phase 3 — Known Limitations & Required Next Steps

1. **Physical-Device Real-Photograph Evaluation Pending:** No Android device was attached during Phase 3 execution (`adb devices` empty), so `0` real camera photographs were evaluated end-to-end through native Android ML Kit. All 44 Phase 3 layout benchmark documents are synthetic recorded snapshots.
2. **No Learned Visual Detector Bundled Yet (`DECISION D`):** `LayoutDetector` and `RegionWordMatcher` are implemented and tested, but no ONNX/LiteRT model is bundled into the APK until real physical-phone captures prove persistent visual-boundary (`L10`) errors that justify the 15–25 MB size and latency cost.
3. **Curved Surfaces, Strong Perspective & Decorative Elements:** Purely geometric deskew handles affine tilt, not non-linear page curvature or non-text logos/seals/illustrations.
4. **Debug Signing:** Release APKs remain signed with the existing `Android Debug` certificate (`337e0dcd...`) to preserve installed app data on your test phone.
