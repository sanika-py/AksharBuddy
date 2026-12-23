"""Local IndicBART V2 inference adapter: no cloud generation or API fallback."""

from __future__ import annotations

import copy
import re

from .output_guard import validate
from .performance import span
from services.text_simplifier import (
    DEFAULT_MODEL_DIR,
    SimplificationResult,
    get_text_simplifier,
    resolve_model_dir,
)

MODEL_DIR = resolve_model_dir(DEFAULT_MODEL_DIR)


def _load():
    """Load the local IndicBART V2 model once (compatibility hook for tests)."""
    get_text_simplifier().load()


def _validate_output(original, candidate, language):
    """Conservative deterministic validation guard (preserved for compatibility)."""
    validate(original, candidate, language)
    if not candidate.strip():
        raise ValueError(
            "The model did not produce readable text. Your original is preserved."
        )
    if re.findall(r"\d+(?:[.,]\d+)*", original) != re.findall(
        r"\d+(?:[.,]\d+)*", candidate
    ):
        raise ValueError("The model changed a number. Your original is preserved.")
    negatives = {
        "en": ["not", "never", "without", "no"],
        "hi": ["नहीं", "मत", "बिना"],
        "mr": ["नाही", "नको", "नयेत", "नये"],
    }[language]
    for word in negatives:
        if word in original.lower().split() and word not in candidate.lower().split():
            raise ValueError(
                "The model may have changed a negative instruction. Your original is preserved."
            )
    if language == "en" and re.search(r"[\u0900-\u097f]", candidate):
        raise ValueError("The model changed the language. Your original is preserved.")
    if (
        language in ("hi", "mr")
        and re.search(r"[\u0900-\u097f]", original)
        and not re.search(r"[\u0900-\u097f]", candidate)
    ):
        raise ValueError("The model changed the script. Your original is preserved.")
    words = candidate.split()
    if len(words) > 12 and len(set(words)) < len(words) / 4:
        raise ValueError("The model produced repetitive text. Your original is preserved.")


def process_text_detailed(text: str, language: str = "en") -> SimplificationResult:
    """Run IndicBART V2 simplification with semantic validation and full metadata."""
    if language not in ("en", "hi", "mr"):
        raise ValueError("Choose English, Hindi or Marathi.")
    if not isinstance(text, str) or not text.strip():
        return SimplificationResult(
            original_text="",
            simplified_text="",
            language=language,
            status="fallback",
            changed=False,
            semantic_similarity=None,
            numbers_preserved=True,
            segments_total=0,
            segments_accepted=0,
            segments_fallback=0,
        )
    service = get_text_simplifier()
    with span("model_load_or_reuse"):
        _load()
    with span("model_inference"):
        return service.simplify(text, language=language)


def process_text(text: str, language: str = "en") -> str:
    """Simplify text using local IndicBART V2 and return the validated string."""
    if language not in ("en", "hi", "mr"):
        raise ValueError("Choose English, Hindi or Marathi.")
    if not isinstance(text, str) or not text.strip():
        return ""
    return process_text_detailed(text, language=language).simplified_text


def process_structured_content(structure, language: str = "en"):
    """Simplify prose blocks while preserving tables and document layout."""
    candidate = copy.deepcopy(structure)
    for block in candidate.get("blocks", []):
        if block.get("type") == "paragraph":
            block["text"] = process_text(block.get("text", ""), language)
        elif block.get("type") == "section":
            block["lines"] = [
                process_text(line, language) for line in block.get("lines", [])
            ]
        elif block.get("type") == "menu_section":
            for item in block.get("items", []):
                if item.get("description"):
                    item["description"] = process_text(item["description"], language)
    return candidate
