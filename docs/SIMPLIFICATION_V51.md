# AksharBuddy Native Text Simplification — IndicBART V5.1 Epoch 1

## Model Identity and Provenance

- **Model**: AksharBuddy IndicBART V5.1 Epoch 1 (`experimental`)
- **Parent checkpoint**: V5 Epoch 8 (`checkpoint_accepted: true`)
- **Upstream model repository**: `https://github.com/sanika-py/IndicBART` (pinned commit `42d0f0e27b4a3dae1f0dd8795215cde63a236189`)
- **Architecture**: `MBartForConditionalGeneration`
- **Tokenizer**: `AlbertTokenizer` (`do_lower_case=False`, `keep_accents=True`)
- **Language token IDs**: `en` (`<2en>`) = `64004`, `hi` (`<2hi>`) = `64006`, `mr` (`<2mr>`) = `64009`
- **Exact `model.safetensors` SHA-256**: `aba1df0e4b36920c8ab9aa383206d6e02927d9f047bc9c3b19198e3880ffbae2`
- **Input format**: `[tokens] + [</s>, <2lang>]` with **no legacy V2 task prefix** (`max_input_length=256`)
- **Generation config** (from verified `inference_config.json`): `num_beams=4`, `num_return_sequences=3`, `max_new_tokens=256`, `do_sample=False`, `early_stopping=True`, `length_penalty=1.0`, `no_repeat_ngram_size=0`, `repetition_penalty=1.0`
- **Semantic validation**: Local offline `sentence-transformers/paraphrase-multilingual-mpnet-base-v2`, cosine similarity threshold `0.97`, plus deterministic Cell 7 guards (`services/indicbart_v51_guards.py`) and readability/output guards.

## Local Installation (Private Weights — Never Committed)

1. Assemble and verify the accepted release folder using `IndicBART/checkpoint.py` against the accepted V5.1 Epoch 1 export (`checkpoint/` + `checkpoint_sha256.json`).
2. Copy the verified `models/indicbart-v51-epoch1/` directory to:
   `AksharBuddy/backend/models/indicbart-v51-epoch1/`
3. Ensure the directory contains `model.safetensors`, `config.json`, `training_config.json`, `inference_config.json`, `verified_files.json`, `spiece.model`, `tokenizer_config.json`, plus any additional files listed in `verified_files.json`.
4. Ensure `sentence-transformers/paraphrase-multilingual-mpnet-base-v2` is cached locally for offline validation.

## Runtime Configuration

Optional variables in `AksharBuddy/backend/.env` (see `.env.example`):

- `AKSHARBUDDY_V51_MODEL_PATH`: Override path to the verified V5.1 checkpoint folder (defaults to `AksharBuddy/backend/models/indicbart-v51-epoch1`).
- `AKSHARBUDDY_DEVICE`: `auto` (default), `cpu`, or `cuda`. On Windows laptops without NVIDIA CUDA (e.g., Intel Arc 140V), use `cpu`.
- `AKSHARBUDDY_CPU_THREADS`: CPU thread count for PyTorch inference (e.g., `4`).
- `AKSHARBUDDY_SEMANTIC_LOCAL_ONLY`: `true` (default; never downloads weights at request time).
- `HF_HUB_OFFLINE=1` and `TRANSFORMERS_OFFLINE=1`: Enforced during model loading.

## Safety and Error Semantics

- No remote model downloads, no cloud generative inference, and no silent fallback to V2 or base AI4Bharat weights.
- Missing, tampered, or wrong-lineage checkpoints return HTTP `503` with a sanitized message.
- Oversized requests (>12,000 chars) return HTTP `413`; invalid JSON/language returns `400`; timeouts return `504`.
- Rejected candidates fall back safely to the original input text with `status: "fallback"` (on `/simplify`) or `validation_status: "fallback"`, `changed: false` (on `/api/simplify-text`).
- OCR, extraction, formatting, tables, auth, TTS, and Flutter UI are unchanged.
