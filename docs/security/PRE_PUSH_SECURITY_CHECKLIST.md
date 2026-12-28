# AksharBuddy — Pre-Push Security Checklist

Run this checklist before pushing any branch or opening a pull request.

## 1. Local Secret & Hygiene Scan
```powershell
# Verify no sensitive or participant files are tracked
git ls-files | Select-String -Pattern '\.env($|\.(?!example$))|firebase_key\.json|service[-_]?account|\.keystore$|\.jks$|key\.properties|^local-logs/|research-data-private/|signed-consents/'

# Optional: run Gitleaks locally if installed
gitleaks detect --source . --config .gitleaks.toml --redact --no-banner
```

## 2. Files That Must NEVER Be Committed
- `.env`, `.env.local`, or any environment file other than `.env.example`
- `firebase_key.json` or any Google Cloud / Firebase service account JSON
- Android signing keystores (`*.jks`, `*.keystore`, `key.properties`) and private keys (`*.pem`, `*.p12`, `*.key`)
- Runtime logs (`local-logs/`, `*.log`), crash dumps, and local SQLite DBs (`*.sqlite3`, `*.db`)
- Private model weights (`*.safetensors`, `*.bin`) and local private Drive manifests (`*.local.json`)
- Participant records, signed consent forms, raw participant photographs, and unanonymized OCR transcripts

## 3. Legitimate Public / Allowlisted Files
- `AksharBuddy/aksharally_ui/lib/firebase_options.dart` (public FlutterFire client project config)
- `AksharBuddy/backend/.env.example` (placeholder keys only)
- Synthetic fixtures in `verification/fixtures/` and `tests/`

## 4. Incident Response (If a Secret Is Accidentally Committed)
1. **Revoke and rotate** the exposed credential immediately at the provider (Google Cloud, Firebase, OCR.Space, GitHub, Hugging Face).
2. Remove the secret from the working tree and verify `.gitignore` blocks it.
3. If already pushed, follow `docs/security/SECURITY_REMEDIATION_REPORT.md` to purge history via `git-filter-repo`.
