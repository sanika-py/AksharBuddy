"""Local semantic validation and conservative safety checks for IndicBART V5.1.

Uses a locally cached SentenceTransformer model
(default: sentence-transformers/paraphrase-multilingual-mpnet-base-v2)
combined with deterministic checks for numbers, negations, control tokens,
repetition, language/script preservation, and generation cutoff.

Never sends user text to external inference APIs. If the semantic validation
model is unavailable, candidates are never silently accepted.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import logging
import os
import re
import threading
import unicodedata
from typing import Optional

from modules.output_guard import critical_values

logger = logging.getLogger(__name__)

DEFAULT_SEMANTIC_MODEL = "sentence-transformers/paraphrase-multilingual-mpnet-base-v2"
DEFAULT_SIMILARITY_THRESHOLD = 0.97

CONTROL_TOKEN_PATTERN = re.compile(
    r"(?:<2(?:en|hi|mr|as|bn|gu|kn|ml|or|pa|ta|te)>|</s>|<s>|<pad>|<unk>|\[CLS\]|\[SEP\]|\[MASK\])",
    re.IGNORECASE,
)

NEGATION_AND_OBLIGATION_TOKENS = {
    "en": (
        "not",
        "never",
        "without",
        "no",
        "unless",
        "cannot",
        "can't",
        "don't",
        "doesn't",
        "didn't",
        "won't",
        "shouldn't",
        "must",
        "mustn't",
        "before",
        "after",
    ),
    "hi": (
        "नहीं",
        "नही",
        "न",
        "मत",
        "बिना",
    ),
    "mr": (
        "नाही",
        "नको",
        "नयेत",
        "नये",
        "नका",
        "नसल्यास",
        "शिवाय",
    ),
}

_DEVANAGARI_RE = re.compile(r"[\u0900-\u097f]")
_TOKEN_SPLIT_RE = re.compile(r"[\s,.;:!?।()\"“”‘’\[\]{}]+")
_RAW_NUMBER_RE = re.compile(r"\d+(?:[.,:/-]\d+)*")


class SemanticValidatorUnavailableError(RuntimeError):
    """Raised when the local semantic validation model cannot be loaded."""


@dataclass(frozen=True)
class ValidationResult:
    accepted: bool
    reason: str
    semantic_similarity: Optional[float]
    numbers_preserved: bool
    details: Optional[str] = None


def _normalize_digits_and_case(text: str) -> str:
    nfkc = unicodedata.normalize("NFKC", text).replace("’", "'").replace("‘", "'")
    return "".join(
        str(unicodedata.digit(ch)) if ch.isdecimal() else ch for ch in nfkc
    ).casefold()


def _normalize_whitespace(text: str) -> str:
    return " ".join(text.strip().split())


def numbers_are_preserved(original: str, candidate: str) -> bool:
    """Verify decimals, percentages, dates, times, currency, units, and Devanagari digits."""
    if critical_values(original) != critical_values(candidate):
        return False
    orig_norm = _normalize_digits_and_case(original)
    cand_norm = _normalize_digits_and_case(candidate)
    return Counter(_RAW_NUMBER_RE.findall(orig_norm)) == Counter(
        _RAW_NUMBER_RE.findall(cand_norm)
    )


def has_control_tokens(text: str) -> bool:
    return bool(CONTROL_TOKEN_PATTERN.search(text))


def is_severely_repetitive(original: str, candidate: str) -> bool:
    words = [w for w in _TOKEN_SPLIT_RE.split(candidate.casefold()) if w]
    if len(words) > 12 and len(set(words)) < len(words) / 4:
        return True
    if len(words) >= 9:
        orig_words = [w for w in _TOKEN_SPLIT_RE.split(original.casefold()) if w]
        orig_trigrams = Counter(
            tuple(orig_words[i : i + 3]) for i in range(max(0, len(orig_words) - 2))
        )
        cand_trigrams = Counter(
            tuple(words[i : i + 3]) for i in range(len(words) - 2)
        )
        for trigram, count in cand_trigrams.items():
            if count >= 3 and count > orig_trigrams.get(trigram, 0) + 1:
                return True
    return False


def negation_or_obligation_changed(
    original: str, candidate: str, language: str
) -> bool:
    markers = NEGATION_AND_OBLIGATION_TOKENS.get(language, ())
    if not markers:
        return False
    orig_tokens = [
        t for t in _TOKEN_SPLIT_RE.split(_normalize_digits_and_case(original)) if t
    ]
    cand_tokens = [
        t for t in _TOKEN_SPLIT_RE.split(_normalize_digits_and_case(candidate)) if t
    ]
    orig_counts = Counter(orig_tokens)
    cand_counts = Counter(cand_tokens)
    return any(orig_counts[m] != cand_counts[m] for m in markers)


def language_script_preserved(
    original: str, candidate: str, language: str
) -> bool:
    if language == "en":
        return not bool(_DEVANAGARI_RE.search(candidate))
    if language in ("hi", "mr"):
        if _DEVANAGARI_RE.search(original) and not _DEVANAGARI_RE.search(candidate):
            return False
    return True


def _resolve_device(configured_device: Optional[str] = None) -> str:
    requested = (
        configured_device or os.environ.get("AKSHARBUDDY_DEVICE", "auto")
    ).strip().lower()
    if requested in ("cpu", "cuda"):
        if requested == "cuda":
            import torch

            return "cuda" if torch.cuda.is_available() else "cpu"
        return requested
    try:
        import torch

        return "cuda" if torch.cuda.is_available() else "cpu"
    except Exception:
        return "cpu"


class SemanticValidator:
    """Thread-safe local semantic validator backed by SentenceTransformers."""

    def __init__(
        self,
        model_name: Optional[str] = None,
        threshold: Optional[float] = None,
        device: Optional[str] = None,
        local_files_only: Optional[bool] = None,
    ) -> None:
        self.model_name = (
            model_name
            or os.environ.get("AKSHARBUDDY_SEMANTIC_MODEL")
            or DEFAULT_SEMANTIC_MODEL
        )
        env_threshold = os.environ.get("AKSHARBUDDY_SIMILARITY_THRESHOLD")
        if threshold is not None:
            self.threshold = float(threshold)
        elif env_threshold is not None:
            self.threshold = float(env_threshold)
        else:
            self.threshold = DEFAULT_SIMILARITY_THRESHOLD

        if local_files_only is not None:
            self.local_files_only = local_files_only
        else:
            self.local_files_only = (
                os.environ.get("AKSHARBUDDY_SEMANTIC_LOCAL_ONLY", "true").strip().lower()
                not in ("0", "false", "no")
            )
        self._device_preference = device
        self._model = None
        self._lock = threading.Lock()
        self._load_error: Optional[str] = None

    def _ensure_loaded(self):
        if self._model is not None:
            return self._model
        with self._lock:
            if self._model is not None:
                return self._model
            try:
                from sentence_transformers import SentenceTransformer
            except ImportError as exc:
                self._load_error = (
                    "sentence-transformers is not installed. "
                    "Install it with: pip install sentence-transformers"
                )
                raise SemanticValidatorUnavailableError(self._load_error) from exc

            device = _resolve_device(self._device_preference)
            try:
                self._model = SentenceTransformer(
                    self.model_name,
                    device=device,
                    local_files_only=self.local_files_only,
                )
                self._load_error = None
                logger.info(
                    "Loaded semantic validation model=%s device=%s local_only=%s",
                    self.model_name,
                    device,
                    self.local_files_only,
                )
                return self._model
            except Exception as exc:
                setup_cmd = (
                    f'python -c "from sentence_transformers import SentenceTransformer; '
                    f"SentenceTransformer('{self.model_name}')\""
                )
                self._load_error = (
                    f"Local semantic validation model '{self.model_name}' is unavailable. "
                    f"Cache it once with: {setup_cmd}"
                )
                logger.warning("Semantic validator load failed: %s", exc)
                raise SemanticValidatorUnavailableError(self._load_error) from exc

    def compute_similarity(self, original: str, candidate: str) -> float:
        """Return cosine similarity in [-1.0, 1.0] using the local encoder."""
        model = self._ensure_loaded()
        import numpy as np
        import torch

        with torch.inference_mode():
            embeddings = model.encode(
                [original, candidate],
                convert_to_numpy=True,
                normalize_embeddings=True,
                show_progress_bar=False,
            )
        sim = float(np.dot(embeddings[0], embeddings[1]))
        return max(-1.0, min(1.0, sim))

    def validate(
        self,
        original: str,
        candidate: str,
        language: str,
        *,
        truncated: bool = False,
        threshold: Optional[float] = None,
    ) -> ValidationResult:
        """Run deterministic checks + local semantic similarity validation."""
        active_threshold = self.threshold if threshold is None else float(threshold)

        if truncated:
            return ValidationResult(
                accepted=False,
                reason="truncated_at_token_limit",
                semantic_similarity=None,
                numbers_preserved=numbers_are_preserved(original, candidate or ""),
                details="Generated text hit the token limit before EOS.",
            )

        if not isinstance(candidate, str) or not candidate.strip():
            return ValidationResult(
                accepted=False,
                reason="empty_output",
                semantic_similarity=None,
                numbers_preserved=False,
                details="Generated output was empty.",
            )

        if has_control_tokens(candidate):
            return ValidationResult(
                accepted=False,
                reason="control_token_leak",
                semantic_similarity=None,
                numbers_preserved=numbers_are_preserved(original, candidate),
                details="Unexpected model control tokens remained in output.",
            )

        nums_ok = numbers_are_preserved(original, candidate)

        if _normalize_whitespace(original) == _normalize_whitespace(candidate):
            return ValidationResult(
                accepted=False,
                reason="unchanged",
                semantic_similarity=1.0,
                numbers_preserved=nums_ok,
                details="Generated text is identical to the original.",
            )

        if not nums_ok:
            return ValidationResult(
                accepted=False,
                reason="numbers_changed",
                semantic_similarity=None,
                numbers_preserved=False,
                details="Numerical values, dates, currency, or units changed.",
            )

        if is_severely_repetitive(original, candidate):
            return ValidationResult(
                accepted=False,
                reason="repetitive_output",
                semantic_similarity=None,
                numbers_preserved=True,
                details="Generated text is excessively repetitive.",
            )

        if language == "en":
            source = set(_TOKEN_SPLIT_RE.split(original.casefold()))
            target = set(_TOKEN_SPLIT_RE.split(candidate.casefold()))
            for positive, negative in [
                ({"open", "operational"}, {"closed", "shut"}),
                ({"permitted", "allowed"}, {"forbidden", "prohibited"}),
            ]:
                if ((source & positive and target & negative - source) or
                        (source & negative and target & positive - source)):
                    return ValidationResult(
                        accepted=False, reason="opposite_meaning",
                        semantic_similarity=None, numbers_preserved=True,
                        details="A status or permission appears to have reversed.",
                    )

        if negation_or_obligation_changed(original, candidate, language):
            return ValidationResult(
                accepted=False,
                reason="negation_or_obligation_changed",
                semantic_similarity=None,
                numbers_preserved=True,
                details="Negation or obligation wording changed.",
            )

        if not language_script_preserved(original, candidate, language):
            return ValidationResult(
                accepted=False,
                reason="language_mismatch",
                semantic_similarity=None,
                numbers_preserved=True,
                details="Output script does not match requested language.",
            )

        try:
            similarity = self.compute_similarity(original, candidate)
        except SemanticValidatorUnavailableError as exc:
            return ValidationResult(
                accepted=False,
                reason="semantic_validator_unavailable",
                semantic_similarity=None,
                numbers_preserved=True,
                details=str(exc),
            )

        rounded_sim = round(similarity, 4)
        if similarity < active_threshold:
            return ValidationResult(
                accepted=False,
                reason="below_similarity_threshold",
                semantic_similarity=rounded_sim,
                numbers_preserved=True,
                details=(
                    f"Cosine similarity {rounded_sim:.4f} is below "
                    f"threshold {active_threshold:.2f}."
                ),
            )

        return ValidationResult(
            accepted=True,
            reason="accepted",
            semantic_similarity=rounded_sim,
            numbers_preserved=True,
        )


_validator_singleton: Optional[SemanticValidator] = None
_validator_lock = threading.Lock()


def get_semantic_validator(
    model_name: Optional[str] = None,
    threshold: Optional[float] = None,
) -> SemanticValidator:
    """Return the process-wide SemanticValidator singleton."""
    global _validator_singleton
    with _validator_lock:
        if _validator_singleton is None or (
            model_name is not None and _validator_singleton.model_name != model_name
        ):
            _validator_singleton = SemanticValidator(
                model_name=model_name,
                threshold=threshold,
            )
        elif threshold is not None:
            _validator_singleton.threshold = float(threshold)
        return _validator_singleton


def reset_semantic_validator() -> None:
    """Reset singleton (intended for tests)."""
    global _validator_singleton
    with _validator_lock:
        _validator_singleton = None
