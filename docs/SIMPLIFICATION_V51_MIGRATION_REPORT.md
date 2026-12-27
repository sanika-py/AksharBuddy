# AksharBuddy Native IndicBART V5.1 Migration Report

**Date:** 2026-12-27  
**Branch:** `feat/indicbart-v51-native-integration`  
**App Baseline Commit:** `c76e75d4aaa49762a88272175bf87841149a9573` (branched from `feature/ocr-stabilization`)  
**Upstream Model Source (`sanika-py/IndicBART`):** `42d0f0e27b4a3dae1f0dd8795215cde63a236189` (`main`)

---

## 1. File-by-File Changes

| Action | File | Rationale |
|---|---|---|
| Added | `AksharBuddy/backend/services/indicbart_v51_guards.py` | Verbatim Cell 7 deterministic safety guards from `sanika-py/IndicBART/guards.py@42d0f0e`. |
| Added | `AksharBuddy/backend/services/indicbart_v51.py` | Native `V51TextSimplifierService` with SHA-256 + lineage verification (`verify_v51`), offline `AlbertTokenizer` (no V2 task prefix), `MBartForConditionalGeneration`, language token IDs (`en=64004`, `hi=64006`, `mr=64009`), exact `inference_config.json` generation, and Cell 7 + MPNet validation. |
| Added | `AksharBuddy/backend/tests/test_v51_provider.py` | 12 unit/contract tests covering deterministic guards, checkpoint verification/tampering/lineage/prefix rejection, lazy factory, offline MPNet fallback, structured content `model_version=5.1`, and 503/504 errors. |
| Added | `AksharBuddy/backend/scripts/verify_indicbart_v51.py` | Live offline V5.1 verification & 30-sample multilingual evaluation script. |
| Added | `docs/SIMPLIFICATION_V51.md` | Operational documentation for V5.1 provenance, local installation, env vars, and safety semantics. |
| Added | `docs/SIMPLIFICATION_V51_MIGRATION_REPORT.md` | This migration and evaluation report. |
| Modified | `AksharBuddy/backend/services/text_simplifier.py` | Switched `get_text_simplifier()` to lazy `V51TextSimplifierService`, updated `DEFAULT_MODEL_DIR` to `models/indicbart-v51-epoch1`, updated `SimplificationResult.model_version` default to `"5.1"`, cleared legacy V2 `DEFAULT_TASK_PREFIXES`, updated docstrings. |
| Modified | `AksharBuddy/backend/routes/simplify_text_routes.py` | Set `model_version="5.1"` and `experimental=True` explicitly in structured-content `SimplificationResult` and default payload fallback; preserved all API contracts and error codes. |
| Modified | `AksharBuddy/backend/modules/local_model.py` | Updated docstrings to V5.1; preserved all public signatures and structured-content protections. |
| Modified | `AksharBuddy/backend/modules/simplifier.py` | Updated docstring to V5.1. |
| Modified | `AksharBuddy/backend/services/semantic_validator.py` | Updated module docstring to V5.1; preserved `0.97` threshold and offline-only behavior. |
| Modified | `AksharBuddy/backend/tests/test_text_simplifier_v2.py` | Updated script comment to `scripts/verify_indicbart_v51.py`. |
| Modified | `AksharBuddy/backend/.env.example` | Added optional V5.1 runtime and offline environment variables. |
| Modified | `.gitignore` | Ignored `/AksharBuddy/backend/models/indicbart-v51-epoch1/` and `/AksharBuddy/backend/.simplification-evaluation-private/`. |
| Deleted | `AksharBuddy/backend/scripts/verify_indicbart_v2.py` | Obsolete V2-specific verification script superseded by `scripts/verify_indicbart_v51.py`. |

**Unchanged by design:** Zero Dart/Flutter UI files, zero OCR engines/pipelines/datasets, zero auth/Firebase/TTS/word-help modules were modified. Local V2 weights at `AksharBuddy/backend/models/aksharbuddy-indicbart-v2/` (gitignored) remain intact for rollback.

---

## 2. Checkpoint Verification Log

- **Source export:** `MyDrive/AksharBuddy/IndicBART/V5_1/20261225T170848Z_ede944/AksharBuddy_IndicBART_V5_1_Epoch1.zip` + `checkpoint_sha256.json`
- **Assembled & verified via:** `sanika-py/IndicBART/checkpoint.py` (`build()` + `verify()` -> `Verified V5.1 Epoch 1`; all 8 upstream `IndicBART` unit tests passed in `0.425s`)
- **Installed path (gitignored):** `AksharBuddy/backend/models/indicbart-v51-epoch1/`
- **Gitignore check:** `git check-ignore -v AksharBuddy/backend/models/indicbart-v51-epoch1/model.safetensors` matched `.gitignore:26:/AksharBuddy/backend/models/indicbart-v51-epoch1/`
- **Exact `model.safetensors` SHA-256:** `aba1df0e4b36920c8ab9aa383206d6e02927d9f047bc9c3b19198e3880ffbae2` (matched)
- **Lineage verified:** `model_version=V5.1`, `selected_epoch=1`, `parent_epoch=8`, `checkpoint_accepted=True`
- **Verify time:** `0.805s` | **Cold load time:** `12.995s` (CPU)

---

## 3. Tested Environment

- **Python packages (`AksharBuddy/backend/.venv`):** `torch==2.15.0+cpu`, `transformers==5.27.1`, `sentencepiece==0.2.1`, `safetensors==0.8.0`, `sentence-transformers==6.3.0`, `flask==3.1.3`
- **Compatibility note:** `AlbertTokenizer`, `MBartForConditionalGeneration`, and deterministic beam generation worked cleanly on `transformers==5.27.1` with no dependency downgrades required.
- **Device:** CPU (`torch.cuda.is_available() == False`)
- **Offline MPNet cache:** `sentence-transformers/paraphrase-multilingual-mpnet-base-v2` verified locally with `HF_HUB_OFFLINE=1` and `TRANSFORMERS_OFFLINE=1`.

---

## 4. Live API Sample Requests and Responses (EN / HI / MR + Structured)

All endpoints were tested live against the real verified V5.1 weights and offline MPNet validator (both via Flask `test_client` and live HTTP on `127.0.0.1:5099`).

### `POST /api/simplify-text`

- **EN:** `"The meeting will commence on 15 January."` -> `"The meeting will start on 15 January."` (`status: "success"`, `validation_status: "accepted"`, `model_version: "5.1"`, `changed: true`, `semantic_similarity: 0.9978`, `numbers_preserved: true`)
- **HI:** `"विद्यार्थियों को 30 मिनट पहले आना अनिवार्य है।"` -> `"विद्यार्थियों को 30 मिनट पहले आना जरूरी है।"` (`status: "success"`, `validation_status: "accepted"`, `model_version: "5.1"`, `changed: true`, `semantic_similarity: 0.981`, `numbers_preserved: true`)
- **MR:** `"विद्यार्थ्यांनी 30 मिनिटे आधी येणे बंधनकारक आहे."` -> `"विद्यार्थ्यांनी 30 मिनिटे आधी येणे गरजेचे आहे."` (`status: "success"`, `validation_status: "accepted"`, `model_version: "5.1"`, `changed: true`, `semantic_similarity: 0.978`, `numbers_preserved: true`)
- **Structured document (`POST /api/simplify-text` with `structured_content`):** Paragraph simplified (`"The meeting will start on 15 January."`), table headers `["Fee", "Due Date"]` and row `["₹500", "12 May"]` preserved verbatim, `model_version: "5.1"`, `experimental: true`.
- **`POST /simplify` & `POST /process/text-format`:** Returned HTTP `200` with matching simplified text and preserved schemas.

---

## 5. Live Evaluation: V2 Baseline vs V5.1 and 30-Sample Unseen Multilingual Set

### A. 6-Case Live Comparison (Real Local V2 vs Real Local V5.1)

| Case | V2 Live Baseline | V5.1 Live |
|---|---|---|
| 1. EN (`experiment yielded...`) | `accepted` (`sim=0.9888`) | `accepted` (`sim=0.9801`) |
| 2. HI (`संतुलित आहार...`) | `accepted` (`sim=0.9811`) | `accepted` (`sim=0.9986`) |
| 3. MR (`संसाधनांचा योग्य वापर...`) | `fallback` (`below_similarity_threshold`, `0.9466`) | `accepted` (`sim=0.9957`, `आवश्यक` -> `गरजेचे`) |
| 4. EN (`weather unfavorable...`) | `fallback` (hallucinated `"walked the ramp"`) | `accepted` (`sim=0.9988`, `Although` -> `While`, no hallucination) |
| 5. EN (`₹1,500.00 / 15/08/2026 / 10%`) | `fallback` (`negation_or_obligation_changed`) | `fallback` (`unchanged`, critical values preserved) |
| 6. EN Multi-paragraph | `partial` (1/2 accepted) | `accepted` (2/2 accepted, `sim=0.9894`) |

### B. 6-Case Critical-Value & Negation Challenge Set (V5.1)

- All 3 obligation/date/time cases (EN, HI, MR): `accepted`, 0 guard issues.
- All 3 negation cases (`Do not pay ₹500 before 12 May.`, `कल परीक्षा नहीं होगी।`, `उद्या परीक्षा होणार नाही.`): `fallback` (`unchanged`), 0 unsafe changes, all numbers/dates/currency/negations preserved.

### C. 30-Sample Unseen Multilingual Evaluation (10 EN, 10 HI, 10 MR)

| Language | Total | Model-Gen Change Rate | Validated Accept Rate | Neural vs Lexical/Split | Copy / Fallback Rate | Unsafe Final Changes | Median / p95 Latency |
|---|---|---|---|---|---|---|---|
| `en` | 10 | 60% | 40% | 4 neural / 0 lexical | 60% | 0 | 0.762s / 0.904s |
| `hi` | 10 | 90% | 90% | 9 neural / 0 lexical | 10% | 0 | 0.694s / 1.420s |
| `mr` | 10 | 90% | 70% | 7 neural / 0 lexical | 30% | 0 | 0.661s / 1.302s |

**Honest qualitative findings (experimental status):**
- All accepted simplifications across EN/HI/MR were produced by the neural V5.1 model (0 lexical fallbacks needed on this set), with 0 critical-value or negation regressions.
- Manual review noted minor phrasing drift on 2 accepted samples despite passing `>= 0.97` cosine similarity and deterministic guards:
  - EN sample 2: `"submit two photographs along with their original identity card"` -> `"submit two photographs to their original identity card"` (`sim=0.9928`).
  - HI sample 3: `"डॉक्टर की सलाह के बिना"` -> `"डॉक्टर की सलाह की बिना"` (minor postposition agreement error, `sim=0.9993`).
- V5.1 remains labeled `experimental: true` with user review notices intact; `similarity_threshold` was kept at `0.97`.

---

## 6. Regression Results

- **Backend unit & OCR regression suite (`python -m unittest discover -s tests -v`):** **223 tests run, OK (1 skipped)** — `test_production_reader.ReaderIntegration.test_png_to_job_to_real_ocr` skipped with `'DejaVu Sans required for live fixture'` (identical to pre-migration baseline).
- **Upstream `IndicBART` verification suite:** **8 tests run, OK**.
- **`flutter analyze --no-pub`:** **0 errors** (only pre-existing Flutter 3.47+ `deprecated_member_use` info lints; no Dart files modified).
- **`flutter test --no-pub`:** **69 passed, 9 failed** in untouched `test/buddy_ui_test.dart` due to a pre-existing Flutter 3.47 SDK `_SystemFontsNotifier` / `RelayoutWhenSystemFontsChangeMixin` transient frame callback exception after widget disposal (`An animation is still running even after the widget tree was disposed`).
- **Android debug APK (`flutter build apk --debug --no-pub`):** **Succeeded** (`build\app\outputs\flutter-apk\app-debug.apk`, 40.1s).
- **Physical Android phone test:** **Not run** (`adb` not on PATH / no physical device attached in this environment).

---

## 7. PowerShell Commands (Windows LAN Backend + Android Phone Test)

### Start Flask Backend on Trusted Private LAN

```powershell
Set-Location "C:\Users\Sanika V Chougule\OneDrive\Desktop\Eng.Sanika\AksharBuddy2.0\AksharBuddy\backend"
$env:HF_HUB_OFFLINE = "1"
$env:TRANSFORMERS_OFFLINE = "1"
$env:AKSHARBUDDY_DEVICE = "cpu"
$env:AKSHARBUDDY_CPU_THREADS = "4"
.\.venv\Scripts\python.exe run_local.py
```

### Find Your Laptop's Private LAN IPv4 Address

```powershell
ipconfig | Select-String "IPv4"
```

### Quick Local Smoke Test via PowerShell

```powershell
$body = @{ text = "The meeting will commence on 15 January."; language = "en" } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:5000/api/simplify-text" -ContentType "application/json" -Body $body
```

### Install & Test Debug APK on Phone

1. Connect your Android phone to the same private Wi-Fi/hotspot as your laptop.
2. Install `AksharBuddy\aksharally_ui\build\app\outputs\flutter-apk\app-debug.apk` (via `adb install -r` or USB file transfer).
3. In AksharBuddy **Settings**, set the backend URL to `http://<PRIVATE_LAN_IPV4>:5000` and verify connection.
4. Test typed EN/HI/MR text, image OCR + explicit Simplify, PDF/DOCX extraction + explicit Simplify, and structured tables.

---

## 8. Rollback Instructions

1. Stop the running Flask backend.
2. Switch back to the recorded baseline branch/commit safely (without force-resetting uncommitted work):
   ```powershell
   git switch feature/ocr-stabilization
   ```
3. The local V2 model folder (`AksharBuddy/backend/models/aksharbuddy-indicbart-v2/`) was preserved untouched for immediate rollback.
4. Restart the backend with `.\.venv\Scripts\python.exe run_local.py`.
