# Phase 3 — Deployment, Feature Flags & Rollback

## Build Commands (`AksharBuddy/aksharally_ui/`)
- **Default Phase 3 Build (ML Kit + Optimized Geometry):**
  ```powershell
  flutter build apk --release --build-number=9 --dart-define=OCR_ENGINE=mlkit --dart-define=LAYOUT_ENGINE=geometry_optimized
  ```
- **Phase 1 Baseline Layout Rollback:**
  ```powershell
  flutter build apk --release --dart-define=OCR_ENGINE=mlkit --dart-define=LAYOUT_ENGINE=legacy
  ```
- **Backend Tesseract OCR Rollback:**
  ```powershell
  flutter build apk --release --dart-define=OCR_ENGINE=legacy
  ```

## Safe In-Place Phone Installation (Preserves All App Data)
```powershell
adb -s <device-serial> install -r "<external-releases>/AksharBuddy_Phase3_Optimized_20261225.apk"
```
Never run `adb uninstall` or `adb shell pm clear`.
