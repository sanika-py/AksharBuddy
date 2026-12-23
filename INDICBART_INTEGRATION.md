# AksharBuddy IndicBART V2 Integration Guide

This document describes the local integration of the fine-tuned **AksharBuddy IndicBART V2** multilingual text simplification model into the existing AksharBuddy 2.0 Flask backend and Flutter frontend.

> **Experimental Model Notice:** AksharBuddy IndicBART V2 is an experimental research model. Software integration, semantic validation, and deterministic safety guards reduce — but do not eliminate — semantic drift. Unvalidated or uncertain outputs fall back to the user's original text.

---

## 1. Model Architecture

- **Model name:** AksharBuddy IndicBART V2
- **Base model:** `ai4bharat/IndicBART`
- **Architecture:** `MBartForConditionalGeneration` (encoder-decoder Transformer, 6 encoder layers, 6 decoder layers, `d_model=1024`, 16 attention heads)
- **Parameters:** `244,017,152` (~244M, FP32 safetensors)
- **Tokenizer:** `AlbertTokenizer` (`tokenizer.json` + `tokenizer_config.json`), vocabulary size `64014`
- **Task:** Same-language multilingual text simplification (no cross-language translation)
- **Supported languages:** English (`en`), Hindi (`hi`), Marathi (`mr`)
- **Semantic validation model (local):** `sentence-transformers/paraphrase-multilingual-mpnet-base-v2`

---

## 2. Model Directory Location

Default model directory (resolved independently of the working directory):

```text
AksharBuddy/backend/models/aksharbuddy-indicbart-v2/
```

You can override this location using the environment variable:

```powershell
$env:AKSHARBUDDY_MODEL_PATH = "C:\path\to\aksharbuddy-indicbart-v2"
```

Model weight directories and large weight files (`*.safetensors`, `*.bin`, `*.zip`) are gitignored and must **never** be committed to Git history.

---

## 3. Required Model Files

Extract `aksharbuddy_indicbart_v2.zip` directly into `AksharBuddy/backend/models/aksharbuddy-indicbart-v2/` (avoid nested duplicate folders).

Required files:

- `config.json` — MBart architecture & token IDs (`vocab_size: 64014`, `bos_token_id: 64000`, `eos_token_id: 64001`, `pad_token_id: 0`)
- `model.safetensors` (or sharded `model.safetensors.index.json` + shard files) — trained fine-tuned weights
- `inference_config.json` — source of truth for task prefixes, language tokens, max input length, generation hyperparameters, semantic model name, and similarity threshold
- `generation_config.json` — exported generation defaults
- `tokenizer.json` and `tokenizer_config.json` (and `spiece.model` / `special_tokens_map.json` if present in future exports)

If required weights are missing, the backend raises `ModelUnavailableError` and returns HTTP `503`. It never downloads or substitutes the base pretrained `ai4bharat/IndicBART` model.

---

## 4. Dependency Installation & Python Environment Setup

Recommended environment: Windows/Linux/macOS with Python 3.12+ (verified on Windows Python 3.13.15, CPU-only Intel Core Ultra 7 256V, 16 GB RAM, no CUDA required).

```powershell
cd AksharBuddy\backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Key ML dependencies:

- `torch` (CPU build works out of the box; CUDA is used automatically if installed and available)
- `transformers==5.27.1`
- `sentencepiece==0.2.1`
- `safetensors==0.8.0`
- `sentence-transformers==6.3.0`

### One-Time Semantic Validation Model Cache

Because user-submitted text is never sent to external inference APIs, cache the semantic validation encoder once before running offline/locally:

```powershell
.\.venv\Scripts\python.exe -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('sentence-transformers/paraphrase-multilingual-mpnet-base-v2')"
```

If the semantic model is not cached locally, semantic validation fails safely and returns the original text as a fallback rather than exposing unvalidated generated output.

---

## 5. Backend Startup Commands

```powershell
cd AksharBuddy\backend
.\.venv\Scripts\python.exe app.py
```

The Flask server runs on `http://0.0.0.0:5000` with `debug=False` (preventing reloader double-loading of the model). The model and tokenizer are lazily loaded once per worker process and reused across requests.

### Optional Environment Variables

| Variable | Default | Purpose |
|---|---|---|
| `AKSHARBUDDY_MODEL_PATH` | `AksharBuddy/backend/models/aksharbuddy-indicbart-v2` | Path to trained V2 checkpoint |
| `AKSHARBUDDY_DEVICE` | `auto` | `auto` (CUDA if available else CPU), `cpu`, or `cuda` |
| `AKSHARBUDDY_CPU_THREADS` | PyTorch default | Optional CPU thread limit |
| `AKSHARBUDDY_SEMANTIC_MODEL` | From `inference_config.json` | Local SentenceTransformer model name/path |
| `AKSHARBUDDY_SIMILARITY_THRESHOLD` | `0.97` (from `inference_config.json`) | Provisional cosine similarity threshold |
| `AKSHARBUDDY_SEMANTIC_LOCAL_ONLY` | `true` | Enforce local cache only for semantic validator |
| `AKSHARBUDDY_MAX_INPUT_CHARS` | `12000` | Maximum input text length per request |
| `AKSHARBUDDY_INFERENCE_TIMEOUT_SECONDS` | `150` | Per-request inference deadline |
| `AKSHARBUDDY_LOCK_TIMEOUT_SECONDS` | `60` | Concurrency lock wait timeout |

---

## 6. Frontend Startup Commands

```powershell
cd AksharBuddy\aksharally_ui
flutter pub get
flutter run --dart-define=API_BASE_URL=http://<YOUR_LAPTOP_LAN_IP>:5000
```

You can also configure the laptop backend URL directly inside the app's **Settings** screen (do not hardcode `localhost` when testing from a physical Android device).

---

## 7. API Request & Response Examples

### Primary Flutter Endpoint: `POST /api/simplify-text`

Preserves full backward compatibility with `ApiService.simplifyText` and `ApiService.simplifyStructuredText`.

**Request:**

```json
{
  "text": "The experiment yielded different results because the conditions were not identical.",
  "language": "en"
}
```

**Response (200 OK):**

```json
{
  "status": "success",
  "validation_status": "accepted",
  "provider": "local-indicbart",
  "model_version": "2.0",
  "experimental": true,
  "changed": true,
  "semantic_similarity": 0.9812,
  "numbers_preserved": true,
  "segments_total": 1,
  "segments_accepted": 1,
  "segments_fallback": 0,
  "notice": "Experimental simplification generated locally. Check important details against the original text.",
  "language": "en",
  "originalText": "The experiment yielded different results because the conditions were not identical.",
  "simplifiedText": "The experiment gave different results because the conditions were not the same."
}
```

### Canonical V2 Endpoint: `POST /simplify`

**Accepted response (200 OK):**

```json
{
  "original_text": "The experiment yielded different results because the conditions were not identical.",
  "simplified_text": "The experiment gave different results because the conditions were not the same.",
  "language": "en",
  "semantic_similarity": 0.9812,
  "numbers_preserved": true,
  "status": "accepted",
  "model_version": "2.0",
  "experimental": true,
  "segments_total": 1,
  "segments_accepted": 1,
  "segments_fallback": 0
}
```

**Fallback response (200 OK):**

```json
{
  "original_text": "Although the weather conditions were unfavorable, the participants continued their journey.",
  "simplified_text": "Although the weather conditions were unfavorable, the participants continued their journey.",
  "language": "en",
  "semantic_similarity": 0.62,
  "numbers_preserved": true,
  "status": "fallback",
  "model_version": "2.0",
  "experimental": true,
  "segments_total": 1,
  "segments_accepted": 0,
  "segments_fallback": 1,
  "fallback_reasons": ["below_similarity_threshold"]
}
```

**Partially accepted long document:** returns `"status": "partial"` with exact `segments_total`, `segments_accepted`, and `segments_fallback` counts so callers never mistake partial fallback for full simplification.

**Legacy Endpoint:** `POST /process/text-format` continues delegating to `/api/simplify-text` with its legacy response keys (`success`, `original_text`, `formatted_text`, `provider`, `changed`, `notice`).

### Error Responses

- `400` — Invalid JSON, empty/whitespace text, missing/unsupported language
- `413` — Input text exceeds `AKSHARBUDDY_MAX_INPUT_CHARS`
- `422` — Validation error
- `503` — Local model unavailable or busy
- `504` — Local inference timed out

Internal filesystem paths and stack traces are never exposed in API responses.

---

## 8. Supported Languages & Exact Training Preprocessing

| Language | Code | Task Prefix | Language Token | Verified Token ID |
|---|---|---|---|---|
| English | `en` | `Simplify the following text: ` | `<2en>` | `64004` |
| Hindi | `hi` | `इस पाठ को सरल बनाएं: ` | `<2hi>` | `64006` |
| Marathi | `mr` | `हा मजकूर सोपा करा: ` | `<2mr>` | `64009` |

Input string format (read from `inference_config.json`):

```text
{task_prefix}{segment} </s> {language_token}
```

Tokenization uses `return_tensors="pt"`, `add_special_tokens=False`, and `truncation=False`. `decoder_start_token_id` is set to the language token ID, while `eos_token_id` is explicitly `64001` (not the tokenizer's default `3`) and `pad_token_id` is `0`.

---

## 9. Inference Configuration

Loaded directly from `inference_config.json`:

- `max_input_length`: `256`
- `max_new_tokens`: `256`
- `num_beams`: `5`
- `do_sample`: `false`
- `repetition_penalty`: `1.2`
- `no_repeat_ngram_size`: `3`
- `length_penalty`: `1.0`
- `early_stopping`: `true`
- `eos_token_id`: `64001`
- `pad_token_id`: `0`

Long inputs are split into paragraph-preserving, token-aware segments (handling English `.!?`, Hindi/Marathi `।`, decimals, dates, and abbreviations) so user text is never silently truncated.

---

## 10. Semantic Validation & Fallback Behaviour

Every generated segment must pass all checks before replacing the original segment:

1. Not cut off at `max_new_tokens` before EOS (`64001`).
2. Non-empty output.
3. No residual control tokens (`<2en>`, `<2hi>`, `<2mr>`, `</s>`, `<s>`, `<pad>`, `<unk>`).
4. Differs from the original text (identical output is marked `unchanged` / fallback).
5. Numbers preserved (integers, decimals, percentages, dates, times, currency symbols, units, and Devanagari digits `०-९`).
6. Not severely repetitive (unique-token ratio and repeated 3-gram guard).
7. Negation and obligation markers preserved conservatively (`en`, `hi`, `mr`).
8. Language/script preserved (no Devanagari in English; Devanagari retained for Hindi/Marathi).
9. Local cosine similarity (`paraphrase-multilingual-mpnet-base-v2`) meets `similarity_threshold` (`0.97` provisional).

If any check fails — or if the semantic validator model is unavailable — the original segment is returned unchanged.

---

## 11. Known Limitations

- **Experimental accuracy:** IndicBART V2 can occasionally omit details, alter obligation/intensity (e.g., Marathi `योग्य वापर` -> `पुरेपूर वापर`), or hallucinate; the `0.97` similarity threshold intentionally favors conservative fallback over risky rewrites.
- **CPU latency:** Beam search (`num_beams=5`) on CPU takes several seconds per segment.
- **RAM usage:** Loading both IndicBART V2 (~244M FP32) and `paraphrase-multilingual-mpnet-base-v2` (~278M) uses ~2.5–3.5 GB RAM.
- **Single-worker serialization:** Concurrent requests are serialized by an inference lock to prevent CPU thrashing and OOM on 16 GB laptops.

---

## 12. Troubleshooting

- **HTTP 503 ("Local simplification model is currently unavailable"):** Verify `AksharBuddy/backend/models/aksharbuddy-indicbart-v2/` contains `config.json`, `inference_config.json`, `model.safetensors`, `tokenizer.json`, and `tokenizer_config.json` (not inside a nested subfolder).
- **`fallback_reasons: ["semantic_validator_unavailable"]`:** Run the one-time semantic model cache command in Section 4 while connected to the internet.
- **Slow first request:** The first request lazily loads both IndicBART V2 and the semantic encoder into memory; subsequent requests reuse the loaded singletons.
- **Phone cannot reach laptop:** Ensure both devices are on the same Wi-Fi/hotspot, backend is listening on `0.0.0.0:5000`, and Windows Firewall allows inbound TCP port 5000 on Private networks.

---

## 13. Upgrading from V2 to a Future V3 Model

1. Extract the new V3 checkpoint (including its `config.json`, `inference_config.json`, weights, and tokenizer files) into `AksharBuddy/backend/models/aksharbuddy-indicbart-v3/`.
2. Add `AksharBuddy/backend/models/aksharbuddy-indicbart-v3/` to `.gitignore` if not already covered by the `models/**/*.safetensors` rules.
3. Point `AKSHARBUDDY_MODEL_PATH` to the V3 directory (or update `DEFAULT_MODEL_DIR` in `services/text_simplifier.py`).
4. Run `python -m unittest discover -s tests -v` and `python scripts/verify_indicbart_v2.py` to verify token IDs, generation parameters, semantic validation behavior, and latency before rollout.
