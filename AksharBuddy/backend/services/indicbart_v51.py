"""Native AksharBuddy IndicBART V5.1 Epoch 1 provider.

Reuses the application's token-aware segmentation, local MPNet semantic
validator, readability checks, and response metadata, while using the
accepted IndicBART V5.1 Epoch 1 checkpoint (parent V5 Epoch 8), AlbertTokenizer
without legacy V2 task prefixes, MBartForConditionalGeneration, and Cell 7
deterministic guards.
"""
from __future__ import annotations

from dataclasses import replace
import hashlib
import json
import logging
import os
from pathlib import Path
import time

from services.indicbart_v51_guards import problems
from services.text_simplifier import (
    ModelUnavailableError,
    TextSimplifierService,
    _select_device,
    clean_generated_text,
)

LOG = logging.getLogger(__name__)
LANGUAGE_IDS = {"en": 64004, "hi": 64006, "mr": 64009}
EXPECTED_WEIGHTS_SHA256 = (
    "aba1df0e4b36920c8ab9aa383206d6e02927d9f047bc9c3b19198e3880ffbae2"
)
MODEL_DIRECTORY = (
    Path(__file__).resolve().parents[1] / "models" / "indicbart-v51-epoch1"
)
MANDATORY = {
    "model.safetensors",
    "config.json",
    "training_config.json",
    "spiece.model",
    "tokenizer_config.json",
    "inference_config.json",
    "verified_files.json",
}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        while block := source.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def verify_v51(model_dir: Path) -> dict:
    """Reject absent, incomplete, modified or wrong-lineage checkpoints.

    Hashing the approximately 1 GB weight file is an intentional startup cost.
    No network download or fallback to a generic base model is permitted.
    """
    if not model_dir.is_dir():
        raise ModelUnavailableError(f"V5.1 checkpoint folder missing: {model_dir.name}")
    missing = sorted(name for name in MANDATORY if not (model_dir / name).is_file())
    if missing:
        raise ModelUnavailableError("Missing V5.1 files: " + ", ".join(missing))
    try:
        manifest = json.loads((model_dir / "verified_files.json").read_text("utf-8"))
        training = json.loads((model_dir / "training_config.json").read_text("utf-8"))
        inference = json.loads((model_dir / "inference_config.json").read_text("utf-8"))
    except (OSError, ValueError, TypeError) as exc:
        raise ModelUnavailableError("V5.1 metadata is unreadable") from exc

    if not isinstance(manifest, dict) or not manifest:
        raise ModelUnavailableError("Invalid verified_files.json")
    if manifest.get("model.safetensors") != EXPECTED_WEIGHTS_SHA256:
        raise ModelUnavailableError(
            "V5.1 weight checksum does not match selected Cell 7 checkpoint"
        )
    if not (
        training.get("model_version") == "V5.1"
        and training.get("selected_epoch") == 1
        and training.get("parent_epoch") == 8
        and training.get("checkpoint_accepted") is True
    ):
        raise ModelUnavailableError(
            "Checkpoint lineage is not V5.1 Epoch 1 from V5 Epoch 8"
        )
    if str(inference.get("version")) != "5.1":
        raise ModelUnavailableError("Incorrect inference config version")
    if set(inference.get("supported_languages", [])) != set(LANGUAGE_IDS):
        raise ModelUnavailableError("Unexpected supported languages")
    if int(inference.get("max_input_length", -1)) != 256:
        raise ModelUnavailableError("Unexpected encoder token limit")
    generation = inference.get("generation", {})
    if not isinstance(generation, dict):
        raise ModelUnavailableError("Invalid generation config")
    for key, expected in (
        ("num_beams", 4),
        ("max_new_tokens", 256),
        ("do_sample", False),
    ):
        if generation.get(key) != expected:
            raise ModelUnavailableError(f"Unexpected generation option: {key}")
    for lang in LANGUAGE_IDS:
        if inference.get("language_tokens", {}).get(lang) != f"<2{lang}>":
            raise ModelUnavailableError(f"Incorrect language token mapping: {lang}")
        if inference.get("task_prefixes", {}).get(lang, None) != "":
            raise ModelUnavailableError(f"Legacy V2 prompt prefix present for {lang}")
    expected_names = set(manifest) | {"verified_files.json"}
    actual_names = {p.name for p in model_dir.iterdir() if p.is_file()}
    if actual_names != expected_names:
        raise ModelUnavailableError("Unexpected or missing files in model directory")
    for filename, expected_hash in manifest.items():
        if Path(filename).name != filename or not isinstance(expected_hash, str):
            raise ModelUnavailableError("Invalid checkpoint manifest entry")
        if sha256_file(model_dir / filename) != expected_hash:
            raise ModelUnavailableError(f"Checkpoint verification failed: {filename}")
    return inference


class V51TextSimplifierService(TextSimplifierService):
    """V5.1 inference with inherited segmentation and validated fallback logic."""

    def __init__(self, *args, **kwargs):
        raw = os.getenv("AKSHARBUDDY_V51_MODEL_PATH")
        model_path = kwargs.pop("model_path", None) or (
            Path(raw) if raw else MODEL_DIRECTORY
        )
        super().__init__(*args, model_path=model_path, **kwargs)
        self._control: dict[str, int] = {}

    def load(self) -> None:
        if self.is_loaded:
            return
        with self._load_lock:
            if self.is_loaded:
                return
            started = time.perf_counter()
            os.environ.setdefault("HF_HUB_OFFLINE", "1")
            os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
            config = verify_v51(self.model_dir)
            import torch
            from transformers import AlbertTokenizer, MBartForConditionalGeneration

            threads = os.getenv("AKSHARBUDDY_CPU_THREADS")
            if threads:
                try:
                    torch.set_num_threads(max(1, int(threads)))
                except ValueError:
                    pass
            tokenizer = AlbertTokenizer.from_pretrained(
                str(self.model_dir),
                local_files_only=True,
                do_lower_case=False,
                keep_accents=True,
            )
            language_actual = {
                lang: tokenizer.convert_tokens_to_ids(f"<2{lang}>")
                for lang in LANGUAGE_IDS
            }
            if language_actual != LANGUAGE_IDS:
                raise ModelUnavailableError("V5.1 tokenizer language IDs mismatch")
            pad = tokenizer.convert_tokens_to_ids("<pad>")
            bos = tokenizer.convert_tokens_to_ids("<s>")
            eos = tokenizer.convert_tokens_to_ids("</s>")
            if len({pad, bos, eos}) != 3 or tokenizer.unk_token_id in {pad, bos, eos}:
                raise ModelUnavailableError("V5.1 control tokens invalid")

            device = _select_device(self._device_preference)
            model = MBartForConditionalGeneration.from_pretrained(
                str(self.model_dir),
                local_files_only=True,
                use_safetensors=True,
                trust_remote_code=False,
            )
            if model.config.vocab_size <= max(LANGUAGE_IDS.values()):
                raise ModelUnavailableError(
                    "V5.1 vocabulary does not contain language IDs"
                )
            model = model.to(device).eval()
            self._control = {"pad": pad, "bos": bos, "eos": eos}
            self._tokenizer = tokenizer
            self._model = model
            self._device = device
            self._inference_config = config
            self._load_time_seconds = round(time.perf_counter() - started, 3)
            LOG.info(
                "Loaded verified IndicBART v5.1 on device=%s in %.2fs",
                device,
                self._load_time_seconds,
            )

    def _encode(self, segment: str, language: str) -> list[int]:
        # Exact V5.1 preprocessing, with NO V2 instruction prefix.
        return self._tokenizer.encode(segment, add_special_tokens=False) + [
            self._control["eos"],
            LANGUAGE_IDS[language],
        ]

    def _count_input_tokens(self, segment: str, language: str) -> int:
        return len(self._encode(segment, language))

    def _generate_candidates(
        self, segment: str, language: str
    ) -> list[tuple[str, bool]]:
        import torch

        ids = self._encode(segment, language)
        if len(ids) > 256:
            return [(segment, True)]
        tensor = torch.tensor([ids], dtype=torch.long, device=self._device)
        config = dict(self._inference_config["generation"])
        # Use exact accepted configuration; these IDs are set explicitly.
        for key in (
            "num_return_sequences",
            "decoder_start_token_id",
            "pad_token_id",
            "eos_token_id",
            "bos_token_id",
            "forced_bos_token_id",
            "forced_eos_token_id",
        ):
            config.pop(key, None)
        with torch.inference_mode():
            beams = self._model.generate(
                input_ids=tensor,
                attention_mask=torch.ones_like(tensor),
                decoder_start_token_id=LANGUAGE_IDS[language],
                pad_token_id=self._control["pad"],
                bos_token_id=self._control["bos"],
                eos_token_id=self._control["eos"],
                forced_bos_token_id=None,
                forced_eos_token_id=self._control["eos"],
                num_return_sequences=3,
                use_cache=True,
                return_dict_in_generate=False,
                **config,
            )
        outputs = []
        eos = self._control["eos"]
        for output in beams:
            token_ids = output.tolist()[1:]
            # An EOS induced solely by forced_eos at the final position indicates
            # that the output may have reached its length cap. Reject conservatively.
            final_eos_index = token_ids.index(eos) if eos in token_ids else -1
            truncated = final_eos_index < 0 or final_eos_index >= 255
            decoded = clean_generated_text(
                self._tokenizer.decode(
                    token_ids,
                    skip_special_tokens=True,
                    clean_up_tokenization_spaces=False,
                )
            )
            if not truncated and not problems(segment, decoded, language):
                outputs.append((decoded, False))
        return outputs or [(segment, False)]

    def simplify(self, text: str, language: str = "en"):
        result = super().simplify(text, language)
        if not result.changed:
            return result
        failures = problems(text, result.simplified_text, language)
        if result.semantic_similarity is None:
            failures.append("missing_similarity")
        if not failures:
            return result
        return replace(
            result,
            simplified_text=text,
            changed=False,
            semantic_similarity=None,
            numbers_preserved=True,
            status="fallback",
            segments_accepted=0,
            segments_fallback=result.segments_total,
            fallback_reasons=sorted(set(failures)),
        )
