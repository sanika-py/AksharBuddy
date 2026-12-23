# AksharBuddy 2.0 — Hybrid OCR Deployment, Operations & Rollback Guide

This guide covers safe local/LAN deployment, operational monitoring, key rotation, hosted-milestone prerequisites, and verified rollback for the hybrid OCR upgrade.

---

## 1. Local / LAN Demonstration Setup (First Release)

Retain the existing Windows launcher workflow (`Setup AksharBuddy.ps1`, `Start AksharBuddy.cmd`, `Start AksharBuddy.ps1`) and local Python virtual environment (`AksharBuddy/backend/.venv`).

### Install / Verify Backend Dependencies

From `AksharBuddy/backend`:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

### Configure Private `.env` (Never Commit)

1. Copy `AksharBuddy/backend/.env.example` to `AksharBuddy/backend/.env` (already ignored by `AksharBuddy/.gitignore`).
2. Keep defaults for **local-only offline mode**:
   ```dotenv
   OCR_PROVIDER=local
   OCRSPACE_API_KEY=
   OCRSPACE_ENABLE_ENGINE3=false
   ```
3. To enable opt-in **cloud OCR (Engine 2)** on the laptop backend:
   ```dotenv
   OCR_PROVIDER=ocrspace
   OCRSPACE_API_KEY=your_private_free_ocrspace_key
   OCRSPACE_ENGINE=2
   OCRSPACE_ENABLE_ENGINE3=false
   OCRSPACE_MAX_UPLOAD_BYTES=900000
   OCRSPACE_DAILY_REQUEST_BUDGET=400
   OCRSPACE_ENGINE2_MONTHLY_BUDGET=20000
   OCRSPACE_ENGINE3_MONTHLY_BUDGET=800
   OCRSPACE_MAX_CLOUD_PAGES_PER_JOB=20
   ```
   - Users must **also** opt in explicitly in the Flutter app (**Settings → Text recognition (OCR) → Allow cloud OCR** or the Photo/Document toggle). Declining consent keeps all processing local.
   - Use local-only mode for sensitive or personal student documents.
   - Keep the phone and laptop on a trusted Private Wi-Fi/hotspot; **do not** expose port `5000` to the public internet.
   - Internet is required only when cloud OCR is enabled; the mobile app still connects to the laptop backend over LAN.

### Post-Start Health & Readiness Check

After starting the backend (`Start AksharBuddy.cmd` or `python run_local.py`), run:

```powershell
Invoke-RestMethod http://127.0.0.1:5000/health | ConvertTo-Json -Depth 4
```

Expected fields (no API key is ever returned):
- `status`: `"ok"`
- `service`: `"aksharbuddy"`, `version`: `"lan-repair-1"` (required by Flutter handshake)
- `ocr.localAvailable`: `true`
- `ocr.cloudConfigured`: `true` if `OCRSPACE_API_KEY` is present
- `ocr.cloudEnabled`: `true` only when `OCR_PROVIDER=ocrspace` AND key is present
- `ocr.engine3Enabled`: `false` by default

### Local Demo Smoke Checklist
1. Verify `/health` shows local readiness and expected `cloudEnabled` state.
2. Run a synthetic image with cloud consent enabled (Engine 2).
3. Block internet / disable Wi-Fi WAN and re-run the same synthetic image to verify bounded local fallback (requires native Tesseract with `eng`, `hin`, `mar` installed on the laptop).
4. Test a native digital PDF (verify `cloudPages: 0`).
5. Edit extracted text on **Check your text** (`OcrReviewScreen`) and verify reader + Marathi/Hindi/English TTS use the corrected text.

---

## 2. Sanitized Monitoring & Key Rotation

- **Logged metrics (sanitized):** Request path, HTTP status, stage durations (`decode_resize`, `preprocessing`, `ocr_recognition`, `pdf_native_text`, `pdf_rasterize`), OCR provider/engine, uploaded byte size, provider latency, and quota-denial events.
- **Never logged or committed:** `OCRSPACE_API_KEY`, request headers, uploaded images, or extracted OCR text.
- **Quota ledger:** Stored locally in `AksharBuddy/backend/.ocr_quota.sqlite3` (ignored by `*.sqlite3` in `AksharBuddy/.gitignore`). Uses UTC calendar daily/monthly budgets and persistent 429 cooldowns.
- **Key rotation / revocation:**
  1. Revoke or replace the key via OCR.space.
  2. Update `OCRSPACE_API_KEY` in `AksharBuddy/backend/.env`.
  3. Restart the backend and re-check `/health`.

---

## 3. Rollback Procedure (Verified)

### Immediate Config Rollback (No Code Changes)
1. In `AksharBuddy/backend/.env`, set:
   ```dotenv
   OCR_PROVIDER=local
   OCRSPACE_ENABLE_ENGINE3=false
   ```
2. Restart the backend (`Start AksharBuddy.cmd` or `python run_local.py`).
3. Verify `GET http://127.0.0.1:5000/health` reports:
   - `"provider": "local"`
   - `"cloudEnabled": false`
   - `"engine3Enabled": false`
   - `"version": "lan-repair-1"`
4. Run `.\.venv\Scripts\python.exe -m unittest discover -s tests -q` to confirm baseline regressions pass.

### Git Branch Rollback
- The untouched baseline remains on `main` (`8306128`). Run `git switch main` (or revert specific feature commits on `feature/hybrid-ocr-api`) if contract issues are discovered.
- Retain Tesseract and EasyOCR fallback packages until offline behavior is fully validated and approved by the team.

---

## 4. Hosted Backend Prerequisites (Future Separate Milestone)

Do **not** deploy the current local LAN backend directly to the public internet. Before any hosted deployment:
1. Complete a student-data privacy and retention threat model (OCR.space FAQ states images are not stored, but transmission/processing risk must be reviewed and disclosed).
2. Put the backend behind HTTPS, use a secret manager (no `.env` on disk), narrow CORS origins, enforce verified authentication / restricted guest rate limits, and bind extraction job IDs to authenticated user/session owners with TTL cleanup.
3. **Do NOT run multiple Gunicorn worker processes with the current in-memory `_jobs` dict and single-worker `ThreadPoolExecutor`.** Job polling (`GET /api/extraction-jobs/<id>`) and SQLite quota reservation are single-process/single-host designs; migrate both jobs and quota state to shared persistent services (e.g., Redis/Postgres) before scaling horizontally.
4. Separate lightweight OCR job workers from heavy IndicBART CPU/RAM inference workers.
