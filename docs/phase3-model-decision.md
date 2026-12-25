# Phase 3 — Evidence-Based Model Adoption Decision

## Final Decision: **DECISION D**
> **Available evidence is insufficient to determine whether a learned visual layout detector is necessary on real physical photographs. Preserve the optimized geometry-only pipeline (`LAYOUT_ENGINE=geometry_optimized`) as the verified default, keep the optional `LayoutDetector` + `RegionWordMatcher` + failure-safe fallback interface ready behind `LAYOUT_ENGINE=hybrid_v3`, and collect real physical-device Android ML Kit snapshots before deciding whether to bundle a learned model.**

## Supporting Evidence
1. **Generalized Geometry Fixes Resolved 100% of Synthetic Snapshot Failures:**
   - Phase 2 baseline (`generalized_v2`): `35/44` (`79.55%`) whole-doc pass, `92.97%` reading order, `81.25%` structure accuracy.
   - Phase 3 optimized (`geometry_optimized`): **`44/44` (`100.0%`) whole-doc pass** (`22/22` Dev, `11/11` Val, `11/11` Locked Test), **`100.0%` reading order**, **`100.0%` structure accuracy**, **`100.0%` word coverage**, `0` duplicates, `p50 = 0.372 ms`, `p95 = 1.390 ms`.
2. **Missing Real-World Evidence Gap:**
   - No physical Android device was connected (`adb devices` empty), so `0` real physical phone photographs have been evaluated through native Android ML Kit yet.
   - Bundling a 15–25 MB learned layout detector without measured `L10` visual-boundary failures on real phone captures would violate evidence-based engineering and inflate APK size (`110 MB` -> `130+ MB`) without proven gain.
3. **Future Readiness:**
   - `LayoutDetector`, `GeometryOnlyLayoutDetector`, and `RegionWordMatcher` (word-centre containment + intersection-over-word-area + letterbox coordinate reversal + 100% residual word preservation) are implemented and unit-tested so a qualifying Apache-2.0 ONNX/LiteRT model can be plugged into `LAYOUT_ENGINE=hybrid_v3` with automatic fallback to `geometry_optimized`.
