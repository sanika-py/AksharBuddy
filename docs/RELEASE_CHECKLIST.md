# AksharBuddy Pre-Release & GitHub Submission Checklist

## 1. Repository & Secrets Hygiene

- [x] `.env` files are NOT tracked in Git (`git ls-files` verified) and are ignored by `.gitignore`.
- [x] Trained model weights (`AksharBuddy/backend/models/aksharbuddy-indicbart-v2/`, `*.safetensors`, `*.bin`, `*.zip`) are NOT tracked in Git and are ignored by `.gitignore`.
- [x] Android APK artifacts (`*.apk`) and signing keystores (`*.jks`, `*.keystore`, `key.properties`) are NOT tracked in Git and are ignored by `.gitignore`.
- [x] Python virtual environment (`AksharBuddy/backend/.venv/`) and `__pycache__/` are NOT tracked in Git.
- [x] Personal Windows filesystem paths (`C:\Users\...`) removed from all source, test, and documentation files.
- [ ] **Action before final Git commit:** Untrack pre-existing runtime logs from the Git index (without deleting local files) so they are not pushed to GitHub:
  ```powershell
  git rm --cached local-logs/backend.log local-logs/backend-error.log
  ```
- [ ] **Review before push:** `AksharBuddy/aksharally_ui/lib/firebase_options.dart` is already tracked on `main` (standard FlutterFire client config); confirm with your team whether it should remain tracked for builds.

## 2. Build & Automated Test Verification

- [x] Backend unit tests pass (`210` passed, `1` skipped, `0` failed).
- [x] Offline OCR benchmark (`scripts/benchmark_offline_ocr.py`) passes (`layout_v1`: `0.0000` CER, `100%` exact match, `0` wrong numbers).
- [x] Live backend reader verification (`scripts/verify_live_reader.py --live --model`) passes for `en`, `hi`, and `mr`.
- [x] Live 30-sentence IndicBART V2 suite (`10` EN, `10` HI, `10` MR) executed against real local weights (`30/30` HTTP 200; Marathi known limitations documented).
- [x] Flutter static analysis (`flutter analyze --no-fatal-infos`) exits `0` (zero errors, zero warnings).
- [x] Flutter test suite (`flutter test`) passes across all suites including new error-hardening tests.
- [x] Debug APK (`flutter build apk --debug`) builds cleanly.
- [x] Release APK (`flutter build apk --release`) builds cleanly with ML Kit ProGuard/R8 rules (`proguard-rules.pro`).

## 3. Physical Device Verification

- [x] Working release APK (`v10`) verified on physical Android device (`moto g64 5G`) by user — OCR satisfactory.
- [ ] Re-test updated `v11` release APK (with error-handling & OCR-preservation hardening) on physical phone:
  1. Scan an English, Hindi, and Marathi image with backend **stopped** → confirm on-device ML Kit OCR + review + reader work offline.
  2. Start laptop backend (`Start AksharBuddy.cmd`), verify **Settings → Laptop connection**, and run **Simplify with AI** on EN/HI/MR text.
  3. Stop laptop backend, scan an image with **Simplify with AI** selected → confirm SnackBar appears and scanned OCR text is preserved in `OutputScreen`.
  4. Tap **Cancel** during OCR → confirm loading indicator stops cleanly and UI remains responsive.

## 4. Documentation & Recovery

- [x] Timestamped recovery backup created outside the repository with `SHA256_MANIFEST.csv`, Git bundle, configs, model weights, and working `v10` APK.
- [x] `README.md` updated to accurately reflect current ML Kit + Layout V2 + IndicBART V2 architecture.
- [x] `docs/ARCHITECTURE.md`, `docs/FINAL_AUDIT.md`, `docs/REGRESSION_REPORT.md`, and `docs/RELEASE_CHECKLIST.md` created.
- [x] No commits, merges, or pushes executed without explicit user authorization.
