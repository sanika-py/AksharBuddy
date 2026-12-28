# AksharBuddy — Security Audit Report

**Audit Date:** 2026-12-29  
**Baseline Commit:** `b480767` (`sanika/main`)  
**Security Branch:** `security/repository-sanitization`  
**Audit Scope:** `399` tracked files, `24` local and remote Git references, full reachable commit history, Python backend routes, Flutter/Android configuration, model manifests, binary fixtures, and GitHub Actions workflows.

## 1. Executive Summary
- **Active Critical Secrets in Tracked Files or Git History:** **0 confirmed** (no private key blocks, GitHub PATs, Hugging Face tokens, AWS keys, `OCR_SPACE_API_KEY` assignments, or Firebase Admin `firebase_key.json` credentials found).
- **Medium / Low Privacy & Operational Hygiene Findings:** Personal Windows paths, a developer LAN IPv4 address, a physical Android test device serial number, extraction job IDs in verification console logs, and 5 legacy V1 IndicBART Google Drive file IDs were identified in tracked documentation/verification/manifest files and **remediated** on `security/repository-sanitization`.
- **Historical Exposure Remaining:** Pre-existing `local-logs/backend.log` and `local-logs/backend-error.log` were removed from `sanika/main` in `378b2a5`, but remain accessible in historical commit `570de7a` and on 6 legacy remote branches (`sanika/fix/*`, `sanika/qa/paired-document-dataset`) plus `origin/main`. History rewriting was **not** executed without explicit owner approval.

## 2. Findings by Severity

| Severity | Finding | Location / Reference | Tracked on `security/repository-sanitization`? | Status |
|---|---|---|---|---|
| **MEDIUM** | Historical runtime logs (`local-logs/backend.log`, `local-logs/backend-error.log`) containing local paths, LAN IPs, and job IDs | Commit `570de7a`; 6 remote branches (`sanika/fix/generalize-reader-geometry`, `sanika/fix/ocr-photo-layout`, `sanika/fix/offline-reader-4be7408`, `sanika/fix/reader-layout-and-dense-prose`, `sanika/fix/reader-quality`, `sanika/qa/paired-document-dataset`) + `origin/main` | No (removed in `378b2a5`) | **MANUAL_REVIEW_REQUIRED** (history/branch cleanup plan in Remediation Report) |
| **MEDIUM** | Backend request timing log recorded plaintext `/api/extraction-jobs/<key>` job tokens | `AksharBuddy/backend/app.py` | Remediated | **FIXED** (redacted to `/api/extraction-jobs/<redacted>`) |
| **MEDIUM** | Raw exception messages returned on unexpected errors in auth, legacy OCR, and extraction job routes; missing JSON-body null guard in `auth_routes.py`; unsanitized upload filename in `extraction_jobs.py` | `routes/auth_routes.py`, `routes/ocr_routes.py`, `routes/extraction_jobs.py` | Remediated | **FIXED** (backward-compatible) |
| **MEDIUM** | Permissive CORS (`CORS(app)`) and unauthenticated local extraction endpoints (intentional for offline/guest LAN mode) | `AksharBuddy/backend/app.py`, `routes/extraction_jobs.py` | Documented | **MANUAL_REVIEW_REQUIRED** (tighten only if deployed beyond trusted single-user LAN) |
| **LOW** | Legacy V1 IndicBART Google Drive file IDs in manifests (`DOWNLOAD_FILES.json`, `SOURCE_MANIFEST.json`) | `AksharBuddy/backend/models/aksharbuddy-indicbart/` | Remediated | **FIXED** (replaced with `<PRIVATE_DRIVE_FILE_ID>`; owner must manually verify Drive sharing permissions) |
| **LOW** | Personal Windows paths, developer LAN IP, device serial, and job IDs in docs & verification logs | `START HERE.md`, `docs/FINAL_AUDIT.md`, `docs/SIMPLIFICATION_V51_MIGRATION_REPORT.md`, `verification/*` | Remediated | **FIXED** (replaced with safe placeholders; `lan_smoke.py` now reads `AKSHARBUDDY_LAN_HOST`) |
| **INTENTIONALLY_PUBLIC** | Firebase Web & Android client API keys (`AIza...`) | `AksharBuddy/aksharally_ui/lib/firebase_options.dart` | Yes (required for builds) | **VERIFIED SAFE** (client identifiers per Firebase docs; `firebase_key.json` is not tracked) |
| **FALSE_POSITIVE** | UI placeholder IP hints (`192.168.1.10`), OpenAPI example emails (`support@aksharally.com`, `student@aksharally.com`), synthetic unit-test fixtures, `file_id` variable name, third-party package metadata | `settings_screen.dart`, `core_test.dart`, `app.py`, `auth_routes.py`, `benchmark_offline_ocr.py`, `verification/package-manifest.json` | Yes | **VERIFIED FALSE POSITIVE** |

## 3. Binary Fixture & Metadata Audit
- `AksharBuddy/backend/sample.png`, `verification/fixtures/normal.png`, `verification/fixtures/tiny.png`: Verified **0 EXIF keys** and no author, device, or GPS metadata.
- `verification/fixtures/digital.pdf`, `verification/fixtures/scanned.pdf`: Verified clean synthetic PDF 1.7 fixtures with empty `author`, `creator`, `producer`, `title`, and `creationDate` fields.

## 4. Firebase Security Review
- `AksharBuddy/aksharally_ui/lib/firebase_options.dart` contains standard FlutterFire client identifiers (`projectId: aksharally`), which are intentionally public per [Firebase API key documentation](https://firebase.google.com/docs/projects/api-keys).
- Private Firebase Admin SDK credentials (`firebase_key.json`) are **not** tracked on any branch and are excluded by `.gitignore`.
- **Manual Firebase Console Verification Required (console access unavailable in CLI environment):**
  1. Confirm Android & Web API key application restrictions in Google Cloud Console.
  2. Review Firestore and Cloud Storage Security Rules to enforce authenticated `request.auth.uid` ownership.
  3. Evaluate enabling Firebase App Check before broader pilot rollout.
  4. Verify Firebase Authentication email/password abuse protections and authorized domains.
