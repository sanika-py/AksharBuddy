# Security Policy — AksharBuddy

## Reporting a Vulnerability
If you discover a security vulnerability or accidental exposure of sensitive data in AksharBuddy, please do **not** open a public GitHub issue containing sensitive details or credentials. Instead, contact the repository maintainer privately via GitHub security advisories or direct maintainer contact.

## Security Architecture Highlights
- **On-Device Image OCR:** Android image OCR runs locally via Google ML Kit (Latin + Devanagari) without uploading images to cloud servers.
- **Local Text Simplification:** IndicBART V5.1 and semantic validation run locally on the paired desktop backend over a trusted private LAN.
- **Opt-In Cloud OCR:** Cloud OCR fallback (`OCR.space`) defaults to `OFF` and requires explicit user consent.
- **Automated Secret Prevention:** Pull requests and pushes are scanned by `.github/workflows/security-scan.yml` using Gitleaks (`.gitleaks.toml`) and tracked-file hygiene checks.

## Additional Security Documentation
- [Security Audit Report](docs/security/SECURITY_AUDIT_REPORT.md)
- [Security Remediation & History Plan](docs/security/SECURITY_REMEDIATION_REPORT.md)
- [Research Participant Data Handling Policy](docs/security/RESEARCH_DATA_HANDLING.md)
- [Pre-Push Security Checklist](docs/security/PRE_PUSH_SECURITY_CHECKLIST.md)
