# AksharBuddy Phase 2 — Known Limitations

1. **Purely Geometric Inference (No Visual Line/Image Segmentation Yet):** `GridReconstructor` infers tables and empty cells from text-word spatial alignment and whitespace anchors rather than pixel-level OpenCV line detection on-device. Highly irregular borderless tables with sparse single-column rows may fall back conservatively to paragraphs.
2. **Non-Text Visual Elements:** Logos, seals, signatures, and illustrations are not classified as semantic objects because ML Kit provides text-only detections; the original image remains accessible in `OcrReviewScreen`.
3. **Severe Perspective Distortion & Curved Surfaces:** Circular-mean deskew handles affine tilt/rotation, not non-linear page curvature or strong 3D perspective warping.
4. **Handwriting & Decorative Scripts:** Recognition accuracy on cursive handwriting or heavily stylized decorative fonts is bounded by Google ML Kit's bundled Latin and Devanagari models.
5. **Physical-Device Real-World Evaluation Pending:** Automated tests verify algorithm invariants, word conservation, multi-layout reconstruction, edit reconciliation, and widget rendering on synthetic recorded detections; live physical-device evaluation on real camera photographs requires a connected Android device.
