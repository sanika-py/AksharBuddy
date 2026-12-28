# AksharBuddy — Research Participant Data Handling Policy

## 1. Purpose & Scope
This policy governs data handling during AksharBuddy's user testing and research validation phase involving participants with reading difficulties or dyslexia. It establishes practical privacy-preserving safeguards for developers and researchers. *(Note: This document is an engineering and research hygiene guideline and does not constitute formal legal or regulatory certification.)*

## 2. Strict Separation of Data Classes

| Data Class | Allowed in Public Git? | Storage Location | Examples |
|---|---|---|---|
| **1. Public Anonymized Outputs** | Yes | `docs/`, `evaluation/` (aggregates only) | Aggregate CER/WER tables, anonymized latency statistics, methodology docs |
| **2. Synthetic Test Fixtures** | Yes | `verification/fixtures/`, `tests/` | Synthetic PNG/PDF pages with no real personal names or identifiers |
| **3. Blank Research Templates** | Yes | `docs/` | Blank consent form templates, blank questionnaire schemas |
| **4. Restricted Participant Data** | **NEVER** | Encrypted local storage outside Git (`research-data-private/`, `signed-consents/`, `participant-data/` — all gitignored) | Signed consent forms, participant names, contact details, diagnostic/educational records, raw participant documents, audio recordings, raw unanonymized OCR text, credentials |

## 3. Core Privacy Safeguards
- **Data Minimization:** Collect only the minimum data needed to evaluate reading comprehension, OCR accuracy, and usability. Never collect government IDs, personal certificates, or unrelated medical records.
- **Pseudonymization:** Assign opaque participant codes (e.g., `P001`, `P002`). Store the code-to-identity key separately from evaluation logs on encrypted local storage outside the repository.
- **Informed Consent:** Obtain informed consent prior to testing. Store signed consent forms strictly offline/outside Git in restricted local storage.
- **On-Device & Local-First Processing:** Keep Android image OCR strictly on-device (Google ML Kit) and text simplification strictly on the local laptop backend (IndicBART V5.1). Keep Cloud OCR (`OCR.space`) **OFF** during participant sessions unless explicit informed consent is documented.
- **Temporary File Hygiene:** Delete temporary scanned images and uploaded participant documents immediately after session evaluation. Do not commit runtime logs (`local-logs/`).
- **Retention & Deletion:** Define a fixed retention window per study protocol and securely delete raw participant images, recordings, and identity keys upon study completion or participant withdrawal.
- **Accidental Disclosure Response:** If any participant file or PII is accidentally staged or pushed, immediately stop further pushes, remove the file from the index, rotate any affected credentials, notify the study lead, and execute Git history purge (`git-filter-repo`) plus GitHub Support cache clearance.
