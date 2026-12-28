# AksharBuddy — Security Remediation & History Plan

**Date:** 2026-12-29  
**Security Branch:** `security/repository-sanitization` (branched from `sanika/main` @ `b480767`)  
**Private Backup:** Created outside Git repository (`repo_all_refs.bundle` verified OK across all 25 refs + `BACKUP_MANIFEST.csv` with `499` file checksums; `.env`, `local-logs/`, and `indicbart-v51-epoch1/` verified present).

## 1. Remediations Applied on `security/repository-sanitization`
1. **Legacy IndicBART Manifests Sanitized:**
   - Replaced 5 legacy Google Drive file IDs in `AksharBuddy/backend/models/aksharbuddy-indicbart/DOWNLOAD_FILES.json` and `SOURCE_MANIFEST.json` with `<PRIVATE_DRIVE_FILE_ID>` while preserving all filenames, byte sizes, and SHA-256 checksums.
   - Added `DOWNLOAD_FILES.local.json` and `SOURCE_MANIFEST.local.json` to `.gitignore` for private local overrides.
   - Zero active runtime code reads these legacy V1 manifests; active IndicBART V5.1 weights (`indicbart-v51-epoch1/`) are completely untouched.
2. **Documentation & Verification Reports Sanitized:**
   - Replaced personal Windows paths, developer LAN IP, physical device serial, and extraction job IDs with safe placeholders (`<LOCAL_PROJECT_PATH>`, `<LOCAL_USER_PATH>`, `<LOCAL_BACKUP_PATH>`, `<LOCAL_BACKEND_HOST>`, `<TEST_DEVICE_ID>`, `<EXTRACTION_JOB_ID>`) in:
     - `START HERE.md`
     - `docs/FINAL_AUDIT.md`
     - `docs/SIMPLIFICATION_V51_MIGRATION_REPORT.md`
     - `verification/REPORT.md`
     - `verification/lan-smoke.json`
     - `verification/lan-smoke-console.txt`
     - `verification/flutter-tests.txt`
     - `verification/before-console.txt`
     - `verification/package-summary.json`
   - Updated `verification/lan_smoke.py` to read `AKSHARBUDDY_LAN_HOST` (default `127.0.0.1`) instead of hardcoding a private LAN IP.
3. **Strengthened `.gitignore`:**
   - Added explicit protections for `.env.*` (preserving `!.env.example`), `firebase_key.json`, `*service-account*.json`, `*.pem`, `*.p12`, `*.pfx`, `*.key`, `*.log`, `crash-reports/`, `*.bundle`, `private-backups/`, `security-reports-private/`, `research-data-private/`, `participant-data/`, `signed-consents/`, `evaluation/document-scanner/private/`, and backend upload directories.
   - Verified exclusions with `git check-ignore -v`.
4. **Minimal Backend Hardening (Backward-Compatible):**
   - `AksharBuddy/backend/app.py`: Redacted `/api/extraction-jobs/<key>` to `/api/extraction-jobs/<redacted>` in request timing logs.
   - `AksharBuddy/backend/routes/auth_routes.py`: Used `request.get_json(silent=True) or {}` and sanitized unexpected exceptions.
   - `AksharBuddy/backend/routes/ocr_routes.py`: Guarded missing filename and replaced raw 500 exception strings with a safe generic message.
   - `AksharBuddy/backend/routes/extraction_jobs.py`: Stripped directory components from uploaded filenames (`os.path.basename`) and sanitized unexpected non-`ValueError` failures.
5. **Automated CI Secret & Hygiene Gate:**
   - Added `.gitleaks.toml` (allowlisting legitimate `firebase_options.dart`, `.env.example`, and sanitized placeholders) and `.github/workflows/security-scan.yml` (pinned `actions/checkout` SHA, `contents: read`, blocks tracked sensitive/participant files, runs official Gitleaks binary with `--redact`).

## 2. Git History & Remote Branch Remediation Plan (Requires Separate Owner Approval)
Because removing files in a new commit does **not** purge historical Git objects, the following historical exposures remain until explicitly approved and executed by the repository owner:
- **Affected Files in History:** `local-logs/backend.log`, `local-logs/backend-error.log` (introduced in `570de7a`, removed from `main` in `378b2a5`).
- **Affected Remote Branches Still Tracking Logs:**
  - `sanika/fix/generalize-reader-geometry`
  - `sanika/fix/ocr-photo-layout`
  - `sanika/fix/offline-reader-4be7408`
  - `sanika/fix/reader-layout-and-dense-prose`
  - `sanika/fix/reader-quality`
  - `sanika/qa/paired-document-dataset`
  - `origin/main` (upstream fork reference)
- **Recommended Safe Remediation Procedure (Run ONLY after explicit approval):**
  1. Confirm all unique commits from merged `fix/*` branches are already in `main` (verified: PR #5, #6, #7, #8, #9 are merged). Archive or delete obsolete merged remote branches if no longer needed.
  2. Use `git-filter-repo` on a fresh mirror clone to remove `local-logs/backend.log` and `local-logs/backend-error.log` from history:
     ```bash
     git clone --mirror https://github.com/sanika-py/AksharBuddy.git aksharbuddy-mirror.git
     cd aksharbuddy-mirror.git
     git filter-repo --invert-paths --path local-logs/backend.log --path local-logs/backend-error.log
     git push --force --all
     git push --force --tags
     ```
  3. Notify any collaborators to re-clone (not merge old clones), and note that forks or GitHub cached PR views may retain old commits until GitHub Support garbage-collects unreachable references.
