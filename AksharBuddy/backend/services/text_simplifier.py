"""AksharBuddy IndicBART V5.1 local text simplification service.

Loads the verified local IndicBART V5.1 Epoch 1 checkpoint once per worker,
preserves exact training preprocessing and generation configuration from
``inference_config.json``, performs token-aware long-text segmentation without
silent truncation, and validates every generated segment through deterministic
guards and the local ``SemanticValidator`` before returning it.

Never downloads pretrained weights as a replacement and never calls external
inference APIs.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
import json
import logging
import os
from pathlib import Path
import re
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from services.lexical_fallback import alternatives
from services.readability import risk, split_coordination, longest
from services.semantic_validator import (
    DEFAULT_SEMANTIC_MODEL,
    DEFAULT_SIMILARITY_THRESHOLD,
    SemanticValidator,
    get_semantic_validator,
    numbers_are_preserved,
)

logger = logging.getLogger(__name__)

DEFAULT_MODEL_DIR = (
    Path(__file__).resolve().parents[1] / "models" / "indicbart-v51-epoch1"
)

DEFAULT_TASK_PREFIXES = {
    "en": "",
    "hi": "",
    "mr": "",
}

DEFAULT_LANGUAGE_TOKENS = {
    "en": "<2en>",
    "hi": "<2hi>",
    "mr": "<2mr>",
}

DEFAULT_GENERATION_CONFIG = {
    "max_new_tokens": 256,
    "num_beams": 5,
    "do_sample": False,
    "repetition_penalty": 1.2,
    "no_repeat_ngram_size": 3,
    "length_penalty": 1.0,
    "early_stopping": True,
    "eos_token_id": 64001,
    "pad_token_id": 0,
}

_RESIDUAL_CONTROL_RE = re.compile(
    r"(?:<2(?:en|hi|mr|as|bn|gu|kn|ml|or|pa|ta|te)>|</s>|<s>|<pad>|<unk>)",
    re.IGNORECASE,
)

# Abbreviations whose trailing dot should not trigger a sentence split.
_ABBREV_RE = re.compile(
    r"\b(Dr|Mr|Mrs|Ms|Prof|Sr|Jr|vs|etc|Fig|No|St|Jan|Feb|Mar|Apr|Aug|Sept|Oct|Nov|Dec|e\.g|i\.e)\.",
    re.IGNORECASE,
)
_DOT_PLACEHOLDER = "\uE000"


class ModelUnavailableError(RuntimeError):
    """Raised when the local trained IndicBART weights are missing or invalid."""


class ModelBusyError(RuntimeError):
    """Raised when the inference lock cannot be acquired within the timeout."""


class InferenceTimeoutError(TimeoutError):
    """Raised when a simplification request exceeds the configured timeout."""


@dataclass
class SegmentOutcome:
    original: str
    output: str
    accepted: bool
    reason: str
    semantic_similarity: Optional[float]
    numbers_preserved: bool


@dataclass
class SimplificationResult:
    original_text: str
    simplified_text: str
    language: str
    status: str  # "accepted" | "partial" | "fallback"
    changed: bool
    semantic_similarity: Optional[float]
    numbers_preserved: bool
    model_version: str = "5.1"
    experimental: bool = True
    segments_total: int = 0
    segments_accepted: int = 0
    segments_fallback: int = 0
    fallback_reasons: List[str] = field(default_factory=list)
    latency_seconds: float = 0.0

    def to_api_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "original_text": self.original_text,
            "simplified_text": self.simplified_text,
            "language": self.language,
            "semantic_similarity": self.semantic_similarity,
            "numbers_preserved": self.numbers_preserved,
            "status": self.status,
            "model_version": self.model_version,
            "experimental": self.experimental,
            "segments_total": self.segments_total,
            "segments_accepted": self.segments_accepted,
            "segments_fallback": self.segments_fallback,
        }
        if self.fallback_reasons:
            payload["fallback_reasons"] = self.fallback_reasons
        return payload


def _protect_dots(text: str) -> str:
    # Protect decimals, dotted dates, version numbers, and abbreviations.
    protected = re.sub(
        r"(?<=[\d\u0966-\u096F])\.(?=[\d\u0966-\u096F])",
        _DOT_PLACEHOLDER,
        text,
    )
    protected = _ABBREV_RE.sub(lambda m: f"{m.group(1)}{_DOT_PLACEHOLDER}", protected)
    return protected


def _restore_dots(text: str) -> str:
    return text.replace(_DOT_PLACEHOLDER, ".")


def split_sentences(paragraph: str) -> List[str]:
    """Split a paragraph into sentences for English, Hindi, and Marathi."""
    stripped = paragraph.strip()
    if not stripped:
        return []
    protected = _protect_dots(stripped)
    parts = re.split(r"(?<=[.!?।])\s+", protected)
    return [_restore_dots(p).strip() for p in parts if p.strip()]


def _split_clauses(sentence: str) -> List[str]:
    """Conservative clause split for an oversized single sentence."""
    parts = re.split(r"(?<=[;:,])\s+", sentence.strip())
    return [p.strip() for p in parts if p.strip()]


def clean_generated_text(text: str) -> str:
    """Remove any residual IndicBART control tokens while preserving Unicode text."""
    cleaned = _RESIDUAL_CONTROL_RE.sub("", text)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    return cleaned.strip()


def resolve_model_dir(model_path: Optional[str | Path] = None) -> Path:
    raw = model_path or os.environ.get("AKSHARBUDDY_MODEL_PATH")
    if raw:
        p = Path(raw)
        if not p.is_absolute():
            p = (Path(__file__).resolve().parents[1] / p).resolve()
        return p
    return DEFAULT_MODEL_DIR


def verify_model_files(model_dir: Path) -> Dict[str, Any]:
    """Verify required trained V2 files exist; never fall back to pretrained weights."""
    if not model_dir.is_dir():
        raise ModelUnavailableError(
            f"Trained IndicBART model directory not found: {model_dir.name}"
        )

    config_path = model_dir / "config.json"
    inference_config_path = model_dir / "inference_config.json"
    if not config_path.is_file():
        raise ModelUnavailableError("Model config.json is missing.")
    if not inference_config_path.is_file():
        raise ModelUnavailableError("Model inference_config.json is missing.")

    has_single_safetensors = (model_dir / "model.safetensors").is_file()
    has_sharded_safetensors = (model_dir / "model.safetensors.index.json").is_file()
    has_bin = (model_dir / "pytorch_model.bin").is_file()
    if not (has_single_safetensors or has_sharded_safetensors or has_bin):
        raise ModelUnavailableError(
            "Trained model weights (model.safetensors) are missing."
        )

    if has_sharded_safetensors:
        index_data = json.loads(
            (model_dir / "model.safetensors.index.json").read_text(encoding="utf-8")
        )
        weight_map = index_data.get("weight_map", {})
        missing_shards = [
            shard
            for shard in sorted(set(weight_map.values()))
            if not (model_dir / shard).is_file()
        ]
        if missing_shards:
            raise ModelUnavailableError(
                f"Sharded safetensors weights are incomplete ({len(missing_shards)} missing)."
            )

    has_tokenizer = any(
        (model_dir / name).is_file()
        for name in ("tokenizer.json", "spiece.model", "tokenizer_config.json")
    )
    if not has_tokenizer:
        raise ModelUnavailableError("Model tokenizer files are missing.")

    try:
        inference_cfg = json.loads(inference_config_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ModelUnavailableError("Model inference_config.json is unreadable.") from exc

    return inference_cfg


def _select_device(configured_device: Optional[str] = None) -> str:
    requested = (
        configured_device or os.environ.get("AKSHARBUDDY_DEVICE", "auto")
    ).strip().lower()
    import torch

    if requested == "cpu":
        return "cpu"
    if requested == "cuda":
        if torch.cuda.is_available():
            return "cuda"
        logger.warning("AKSHARBUDDY_DEVICE=cuda requested but CUDA unavailable; using CPU.")
        return "cpu"
    return "cuda" if torch.cuda.is_available() else "cpu"


class TextSimplifierService:
    """Reusable local IndicBART simplification base service (one instance per worker)."""

    def __init__(
        self,
        model_path: Optional[str | Path] = None,
        *,
        validator: Optional[SemanticValidator] = None,
        device: Optional[str] = None,
        max_input_chars: Optional[int] = None,
        inference_timeout_seconds: Optional[float] = None,
        lock_timeout_seconds: Optional[float] = None,
    ) -> None:
        self.model_dir = resolve_model_dir(model_path)
        self._device_preference = device
        self._validator = validator
        self.max_input_chars = int(
            max_input_chars
            if max_input_chars is not None
            else os.environ.get("AKSHARBUDDY_MAX_INPUT_CHARS", "12000")
        )
        self.inference_timeout_seconds = float(
            inference_timeout_seconds
            if inference_timeout_seconds is not None
            else os.environ.get("AKSHARBUDDY_INFERENCE_TIMEOUT_SECONDS", "150")
        )
        self.lock_timeout_seconds = float(
            lock_timeout_seconds
            if lock_timeout_seconds is not None
            else os.environ.get("AKSHARBUDDY_LOCK_TIMEOUT_SECONDS", "60")
        )

        self._model = None
        self._tokenizer = None
        self._device = "cpu"
        self._inference_config: Dict[str, Any] = {}
        self._load_lock = threading.Lock()
        self._infer_lock = threading.Lock()
        self._load_time_seconds: Optional[float] = None

    @property
    def is_loaded(self) -> bool:
        return self._model is not None and self._tokenizer is not None

    @property
    def load_time_seconds(self) -> Optional[float]:
        return self._load_time_seconds

    @property
    def inference_config(self) -> Dict[str, Any]:
        if not self._inference_config and (self.model_dir / "inference_config.json").is_file():
            self._inference_config = verify_model_files(self.model_dir)
        return self._inference_config

    def _get_validator(self) -> SemanticValidator:
        if self._validator is not None:
            return self._validator
        cfg = self._inference_config
        semantic_model = os.environ.get("AKSHARBUDDY_SEMANTIC_MODEL") or cfg.get("semantic_model", DEFAULT_SEMANTIC_MODEL)
        threshold = cfg.get("similarity_threshold", DEFAULT_SIMILARITY_THRESHOLD)
        return get_semantic_validator(model_name=semantic_model, threshold=threshold)

    def load(self) -> None:
        """Load the trained local IndicBART model and tokenizer once."""
        if self.is_loaded:
            return
        with self._load_lock:
            if self.is_loaded:
                return
            started = time.perf_counter()
            cfg = verify_model_files(self.model_dir)

            import torch
            from transformers import AutoModelForSeq2SeqLM, AutoTokenizer

            cpu_threads_env = os.environ.get("AKSHARBUDDY_CPU_THREADS")
            if cpu_threads_env:
                try:
                    torch.set_num_threads(max(1, int(cpu_threads_env)))
                except ValueError:
                    pass

            device = _select_device(self._device_preference)
            tokenizer = AutoTokenizer.from_pretrained(
                str(self.model_dir),
                use_fast=False,
                local_files_only=True,
            )
            model = AutoModelForSeq2SeqLM.from_pretrained(
                str(self.model_dir),
                local_files_only=True,
                trust_remote_code=False,
            )
            model.to(device)
            model.eval()

            self._inference_config = cfg
            self._tokenizer = tokenizer
            self._model = model
            self._device = device
            self._load_time_seconds = round(time.perf_counter() - started, 3)

            logger.info(
                "Loaded %s v%s on device=%s in %.2fs (vocab=%s)",
                cfg.get("model_name", "AksharBuddy IndicBART V5.1"),
                cfg.get("version", "5.1"),
                device,
                self._load_time_seconds,
                len(tokenizer),
            )

    def _supported_languages(self) -> Tuple[str, ...]:
        langs = self._inference_config.get("supported_languages", ["en", "hi", "mr"])
        return tuple(langs)

    def _build_input_text(self, segment: str, language: str) -> str:
        prefixes = self._inference_config.get("task_prefixes", DEFAULT_TASK_PREFIXES)
        lang_tokens = self._inference_config.get("language_tokens", DEFAULT_LANGUAGE_TOKENS)
        return f"{prefixes[language]}{segment} </s> {lang_tokens[language]}"

    def _count_input_tokens(self, segment: str, language: str) -> int:
        input_text = self._build_input_text(segment, language)
        ids = self._tokenizer.encode(input_text, add_special_tokens=False)
        return len(ids)

    def segment_paragraph(self, paragraph: str, language: str) -> List[Tuple[str, bool]]:
        """Token-aware segmentation preserving sentence boundaries without silent truncation.

        Returns a list of ``(segment_text, can_process)`` tuples. If an atomic
        segment still exceeds ``max_input_length``, ``can_process`` is ``False``
        so the caller retains it unchanged rather than truncating.
        """
        max_input_length = int(self._inference_config.get("max_input_length", 256))
        sentences = split_sentences(paragraph)
        if not sentences:
            return []

        segments: List[Tuple[str, bool]] = []
        current = ""

        for sentence in sentences:
            if self._count_input_tokens(sentence, language) > max_input_length:
                if current:
                    segments.append((current, True))
                    current = ""
                # Conservative clause-level fallback for an oversized sentence.
                clauses = _split_clauses(sentence)
                if len(clauses) > 1 and all(
                    self._count_input_tokens(c, language) <= max_input_length
                    for c in clauses
                ):
                    clause_buf = ""
                    for clause in clauses:
                        trial = f"{clause_buf} {clause}".strip() if clause_buf else clause
                        if self._count_input_tokens(trial, language) <= max_input_length:
                            clause_buf = trial
                        else:
                            if clause_buf:
                                segments.append((clause_buf, True))
                            clause_buf = clause
                    if clause_buf:
                        segments.append((clause_buf, True))
                else:
                    # Never silently truncate user input.
                    segments.append((sentence, False))
                continue

            trial = f"{current} {sentence}".strip() if current else sentence
            # Dense sentences should not invalidate unrelated neighbours.
            if (not current or max(len(current.split()), len(sentence.split())) < 24) and (
                self._count_input_tokens(trial, language) <= max_input_length
            ):
                current = trial
            else:
                if current:
                    segments.append((current, True))
                current = sentence

        if current:
            segments.append((current, True))
        return segments

    def _generate_segment(self, segment: str, language: str) -> Tuple[str, bool]:
        """Top beam for the existing diagnostic script."""
        return self._generate_candidates(segment, language)[0]

    def _generate_candidates(self, segment: str, language: str) -> List[Tuple[str, bool]]:
        """Reuse up to three ranked beams from the same local generation."""
        import torch

        gen_cfg = {
            **DEFAULT_GENERATION_CONFIG,
            **self._inference_config.get("generation", {}),
        }
        lang_tokens = self._inference_config.get("language_tokens", DEFAULT_LANGUAGE_TOKENS)
        lang_token = lang_tokens[language]
        lang_token_id = self._tokenizer.convert_tokens_to_ids(lang_token)
        eos_token_id = int(gen_cfg["eos_token_id"])
        pad_token_id = int(gen_cfg["pad_token_id"])
        max_new_tokens = int(gen_cfg["max_new_tokens"])

        input_text = self._build_input_text(segment, language)
        inputs = self._tokenizer(
            input_text,
            return_tensors="pt",
            add_special_tokens=False,
            truncation=False,
        )
        inputs.pop("token_type_ids", None)
        inputs = {k: v.to(self._device) for k, v in inputs.items()}

        with torch.inference_mode():
            output_ids = self._model.generate(
                **inputs,
                decoder_start_token_id=lang_token_id,
                max_new_tokens=max_new_tokens,
                num_beams=int(gen_cfg["num_beams"]),
                num_return_sequences=min(3, int(gen_cfg["num_beams"])),
                do_sample=bool(gen_cfg["do_sample"]),
                repetition_penalty=float(gen_cfg["repetition_penalty"]),
                no_repeat_ngram_size=int(gen_cfg["no_repeat_ngram_size"]),
                length_penalty=float(gen_cfg["length_penalty"]),
                early_stopping=bool(gen_cfg["early_stopping"]),
                eos_token_id=eos_token_id,
                pad_token_id=pad_token_id,
                forced_eos_token_id=None,
            )

        control_ids = {
            pad_token_id,
            eos_token_id,
            int(getattr(self._model.config, "bos_token_id", 64000) or 64000),
            lang_token_id,
        }
        for tok_str in lang_tokens.values():
            tid = self._tokenizer.convert_tokens_to_ids(tok_str)
            if isinstance(tid, int) and tid >= 0:
                control_ids.add(tid)

        candidates = []
        for sequence in output_ids:
            token_ids = sequence.tolist()
            generated = token_ids[1:]
            truncated = eos_token_id not in generated and len(generated) >= max_new_tokens
            filtered_ids = [tid for tid in token_ids if tid not in control_ids]
            decoded = self._tokenizer.decode(filtered_ids, skip_special_tokens=True)
            candidates.append((clean_generated_text(decoded), truncated))
        return candidates

    def simplify(self, text: str, language: str = "en") -> SimplificationResult:
        """Simplify input text in ``language`` (en, hi, mr) with semantic validation."""
        started = time.perf_counter()

        if not isinstance(text, str) or not text.strip():
            raise ValueError("Input text must be a non-empty string.")
        if len(text) > self.max_input_chars:
            raise ValueError(
                f"Input text exceeds the maximum limit of {self.max_input_chars:,} characters."
            )

        self.load()

        supported = self._supported_languages()
        if language not in supported:
            raise ValueError(
                f"Unsupported language '{language}'. Supported languages: {', '.join(supported)}."
            )

        acquired = self._infer_lock.acquire(timeout=self.lock_timeout_seconds)
        if not acquired:
            raise ModelBusyError("The simplification model is busy. Please try again shortly.")

        try:
            validator = self._get_validator()
            deadline = started + self.inference_timeout_seconds
            reconstructed_paragraphs: List[str] = []
            outcomes: List[SegmentOutcome] = []

            for paragraph in text.splitlines():
                if not paragraph.strip():
                    reconstructed_paragraphs.append("")
                    continue

                seg_items = self.segment_paragraph(paragraph, language)
                para_outputs: List[str] = []

                for seg_text, can_process in seg_items:
                    if time.perf_counter() > deadline:
                        raise InferenceTimeoutError(
                            "Simplification timed out before completing all segments."
                        )

                    if not can_process:
                        outcomes.append(
                            SegmentOutcome(
                                original=seg_text,
                                output=seg_text,
                                accepted=False,
                                reason="segment_exceeds_token_limit",
                                semantic_similarity=None,
                                numbers_preserved=True,
                            )
                        )
                        para_outputs.append(seg_text)
                        continue

                    candidates = self._generate_candidates(seg_text, language)
                    def validate(output, cut):
                        if time.perf_counter() > deadline:
                            raise InferenceTimeoutError("Simplification timed out during validation.")
                        verdict = validator.validate(seg_text, output, language, truncated=cut)
                        if verdict.accepted:
                            issue = risk(seg_text, output, language)
                            if issue:
                                return replace(verdict, accepted=False, reason=issue)
                        return verdict

                    candidate, truncated = candidates[0]
                    val = validate(candidate, truncated)
                    # Prefer a meaning-preserving split to an equally long paraphrase.
                    split = split_coordination(seg_text, language)
                    if (split and val.reason != "semantic_validator_unavailable"
                            and (not val.accepted or longest(split) < longest(candidate))):
                        check = validate(split, False)
                        if check.accepted:
                            candidate, val = split, check

                    if val.reason in {"unchanged", "below_similarity_threshold",
                                      "no_readability_gain", "cosmetic_change"}:
                        for alternative, cut in candidates[1:]:
                            if len(alternative.split()) > len(seg_text.split()):
                                continue
                            check = validate(alternative, cut)
                            if check.accepted or check.reason == "semantic_validator_unavailable":
                                candidate, val = alternative, check
                                break

                    if not val.accepted and val.reason in {
                        "unchanged", "below_similarity_threshold", "cosmetic_change",
                        "negation_or_obligation_changed", "opposite_meaning",
                        "instruction_changed", "name_changed", "no_readability_gain",
                    }:
                        for alternative in alternatives(seg_text, language):
                            check = validate(alternative, False)
                            if check.accepted or check.reason == "semantic_validator_unavailable":
                                candidate, val = alternative, check
                                break

                    if val.accepted:
                        outcomes.append(
                            SegmentOutcome(
                                original=seg_text,
                                output=candidate,
                                accepted=True,
                                reason=val.reason,
                                semantic_similarity=val.semantic_similarity,
                                numbers_preserved=val.numbers_preserved,
                            )
                        )
                        para_outputs.append(candidate)
                    else:
                        outcomes.append(
                            SegmentOutcome(
                                original=seg_text,
                                output=seg_text,
                                accepted=False,
                                reason=val.reason,
                                semantic_similarity=val.semantic_similarity,
                                numbers_preserved=val.numbers_preserved,
                            )
                        )
                        para_outputs.append(seg_text)

                reconstructed_paragraphs.append(" ".join(para_outputs))

            simplified_text = "\n".join(reconstructed_paragraphs)
            total = len(outcomes)
            accepted_count = sum(1 for o in outcomes if o.accepted)
            fallback_count = total - accepted_count

            if total > 0 and accepted_count == total:
                status = "accepted"
            elif accepted_count > 0:
                status = "partial"
            else:
                status = "fallback"

            sims = [
                o.semantic_similarity
                for o in outcomes
                if o.semantic_similarity is not None
            ]
            avg_sim = round(sum(sims) / len(sims), 4) if sims else None
            fallback_reasons = sorted(
                {o.reason for o in outcomes if not o.accepted and o.reason}
            )
            elapsed = round(time.perf_counter() - started, 3)

            logger.info(
                "simplify lang=%s chars=%d segments=%d accepted=%d fallback=%d status=%s seconds=%.3f",
                language,
                len(text),
                total,
                accepted_count,
                fallback_count,
                status,
                elapsed,
            )

            return SimplificationResult(
                original_text=text,
                simplified_text=simplified_text,
                language=language,
                status=status,
                changed=" ".join(text.split()) != " ".join(simplified_text.split()),
                semantic_similarity=avg_sim,
                numbers_preserved=numbers_are_preserved(text, simplified_text),
                model_version=str(self._inference_config.get("version", "5.1")),
                experimental=self._inference_config.get("model_status", "experimental")
                == "experimental",
                segments_total=total,
                segments_accepted=accepted_count,
                segments_fallback=fallback_count,
                fallback_reasons=fallback_reasons,
                latency_seconds=elapsed,
            )
        finally:
            self._infer_lock.release()


_service_singleton: Optional[TextSimplifierService] = None
_service_lock = threading.Lock()


def get_text_simplifier() -> TextSimplifierService:
    """Return the verified V5.1 text-simplification service singleton."""
    global _service_singleton
    with _service_lock:
        if _service_singleton is None:
            # Deliberately a function-local import to avoid a circular import.
            from services.indicbart_v51 import V51TextSimplifierService

            _service_singleton = V51TextSimplifierService()
        return _service_singleton


def reset_text_simplifier() -> None:
    """Reset singleton (intended for tests)."""
    global _service_singleton
    with _service_lock:
        _service_singleton = None
