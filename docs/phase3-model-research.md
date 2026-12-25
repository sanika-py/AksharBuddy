# Phase 3 — Lightweight Visual Layout Detection Model Research

## Candidates Evaluated (Literature & Deployment Review)

| Candidate | Official Source | License | Approx. Size | Primary Training Domain | Mobile Runtime Path | Key Caveat for AksharBuddy |
|---|---|---|---|---|---|---|
| **PP-DocLayout-S** | PaddlePaddle / PaddleOCR | Apache-2.0 | ~15–25 MB (ONNX/FP16) | General multi-domain documents (Chinese + English) | ONNX Runtime Mobile (via Paddle2ONNX) | Requires Paddle-to-ONNX export & custom native/FFI bridge; limited verified Devanagari certificate/packaging benchmarks |
| **DocLayout-YOLO (DocStructBench)** | opendatalab/DocLayout-YOLO | AGPL-3.0 | ~20–40 MB (FP16/INT8) | DocStructBench / academic + mixed documents | ONNX Runtime Mobile / LiteRT | **AGPL-3.0 copyleft license** imposes strict redistribution obligations incompatible with permissive app distribution |
| **YOLOv8n / YOLOv11n fine-tuned on DocLayNet** | Ultralytics / IBM DocLayNet (CDLA-Permissive) | AGPL-3.0 (Ultralytics) / Apache-2.0 (custom) | ~6–12 MB (INT8/FP16) | DocLayNet (financial reports, manuals, papers, tenders, patents) | LiteRT / ONNX Runtime Mobile | DocLayNet under-represents Indian certificates, restaurant menus, and snack packaging |
| **RT-DETR / LayoutLMv3** | Hugging Face / Microsoft | Apache-2.0 / MIT | > 100–400 MB | Academic / forms | Too heavy for mobile APK | Exceeds 25 MB APK & 500 ms CPU mobile budget |

## Operational Takeaway
Bundling an on-device layout detector adds **12–25+ MB** to the APK (already `110 MB` with bundled ML Kit Latin + Devanagari models), requires native ONNX Runtime or LiteRT integration across 3 ABIs (`arm64-v8a`, `armeabi-v7a`, `x86_64`), and adds `150–450 ms` of mobile CPU latency per scan. It should only be enabled in production once real physical-device camera photographs demonstrate persistent visual-boundary (`L10`) failures that `geometry_optimized` cannot solve.
