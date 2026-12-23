# AksharBuddy Offline OCR Installation & Operations Guide (Windows PowerShell)

This guide covers offline setup, environment precedence, bundle transfer, and rollback for AksharBuddy's classical local OCR pipeline (`AKSHARBUDDY_OCR_PIPELINE=layout_v1`).

---

## 1. Online Provisioning (One-Time Setup Before Disconnecting WAN)

Perform these steps once while connected to the internet. **Never install packages or fetch weights at server startup.**

### A. Python Virtual Environment
```powershell
cd AksharBuddy\backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip check
```

### B. Tesseract OCR + Language Packs (`eng`, `hin`, `mar`)
Install Tesseract OCR for Windows (e.g., UB Mannheim Windows build) with English (`eng`), Hindi (`hin`), and Marathi (`mar`) traineddata selected, and add its install folder (typically `C:\Program Files\Tesseract-OCR`) to `PATH`.

Verify before disconnecting internet:
```powershell
tesseract --version
tesseract --list-langs
```
Confirm `eng`, `hin`, and `mar` appear in `--list-langs`. Under `layout_v1`, missing `mar` or `hin` raises an explicit unavailability error and never silently substitutes English.

### C. Local Model Assets (Optional for Simplification, Not Required for OCR)
- IndicBART V2 weights: extract into `AksharBuddy/backend/models/aksharbuddy-indicbart-v2/`.
- Semantic validator cache (one-time):
  ```powershell
  $env:HF_HUB_DISABLE_XET = '1'
  .\AksharBuddy\backend\.venv\Scripts\python.exe -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('sentence-transformers/paraphrase-multilingual-mpnet-base-v2')"
  ```

### D. Legacy Local Engine Offline Verification
`AksharBuddy/backend/modules/ocr.py` initializes optional EasyOCR with `download_enabled=False`. If optional EasyOCR weights are absent locally, both `legacy` and `layout_v1` skip EasyOCR with a bounded warning and perform **zero runtime downloads**.

---

## 2. Copying a Prepared Offline Bundle to Another Laptop

Copy these directories/installers to the target offline laptop:
1. Repository checkout (excluding personal scans and `.env` secrets)
2. Prepared `AksharBuddy/backend/.venv/` (for matching Python major/minor version + Windows x64) OR pre-downloaded wheelhouse (`pip download -r requirements.txt -d wheelhouse` → `pip install --no-index --find-links=wheelhouse -r requirements.txt`)
3. Tesseract Windows installer + `tessdata/{eng,hin,mar}.traineddata`
4. Optional: `AksharBuddy/backend/models/aksharbuddy-indicbart-v2/` and `%USERPROFILE%\.cache\huggingface\hub\models--sentence-transformers--paraphrase-multilingual-mpnet-base-v2\`

---

## 3. Environment Precedence & Enabling `layout_v1` Offline

Environment variables set in the PowerShell session take precedence over `AksharBuddy/backend/.env` (`load_dotenv(..., override=False)`).

### Verify Launcher & Enable `layout_v1`
```powershell
& '.\Start AksharBuddy.ps1' -CheckOnly

$env:OCR_PROVIDER = 'local'
$env:AKSHARBUDDY_OCR_PIPELINE = 'layout_v1'
& '.\Start AksharBuddy.ps1' -BackendOnly

Invoke-RestMethod 'http://127.0.0.1:5000/health'
```
Confirm `"ocr": { "provider": "local", "pipeline": "layout_v1", "cloudEnabled": false }` in `/health`.

> Setting `AKSHARBUDDY_OCR_PIPELINE=layout_v1` with `OCR_PROVIDER=ocrspace` is rejected at startup (`OCRConfigError`). Per-request `cloudConsent=true` or `mode=advanced` cannot override local-only execution under `layout_v1`.

### Roll Back to `legacy`
Stop the running AksharBuddy backend process cleanly, then restart with:
```powershell
$env:OCR_PROVIDER = 'local'
$env:AKSHARBUDDY_OCR_PIPELINE = 'legacy'
& '.\Start AksharBuddy.ps1' -BackendOnly
Invoke-RestMethod 'http://127.0.0.1:5000/health'
```

---

## 4. Evidence Categories
- **Deterministic CI (`.github/workflows/ocr-ci.yml`):** Mocked/synthetic backend tests, network-denied offline tests, `benchmark_offline_ocr.py` gate, and Flutter `analyze` + `test` (no API keys, no private scans, no downloaded weights).
- **Real Local OCR:** Requires local Tesseract (`eng`, `hin`, `mar`) on the laptop.
- **Optional Learned Layout Models (Steps 10–11):** Skipped (off); not required.
- **Physical Device Evidence:** Verified manually on phone over local Wi-Fi with WAN disconnected.
