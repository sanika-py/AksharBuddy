"""Unit and Flask integration tests for IndicBART V2 simplification pipeline.

Covers mocked inference, semantic validation, deterministic safety checks,
token-aware long-text segmentation, partial acceptance, concurrency,
missing weights, unavailable semantic validator, and API error handling.
Real-model inference is verified separately via scripts/verify_indicbart_v51.py.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from app import app
from services.semantic_validator import (
    SemanticValidator,
    SemanticValidatorUnavailableError,
    ValidationResult,
    has_control_tokens,
    is_severely_repetitive,
    negation_or_obligation_changed,
    numbers_are_preserved,
)
from services.text_simplifier import (
    ModelUnavailableError,
    TextSimplifierService,
    clean_generated_text,
    split_sentences,
    verify_model_files,
)


class _StubTokenizer:
    """Deterministic whitespace tokenizer for fast unit tests."""

    def __init__(self) -> None:
        self._ids = {
            "<pad>": 0,
            "<s>": 64000,
            "</s>": 64001,
            "<2en>": 64004,
            "<2hi>": 64006,
            "<2mr>": 64009,
        }

    def __len__(self) -> int:
        return 64014

    def encode(self, text: str, add_special_tokens: bool = False):
        return [100 + i for i, _ in enumerate(text.split())]

    def convert_tokens_to_ids(self, tok: str) -> int:
        return self._ids.get(tok, 1)


def _make_mocked_service(
    candidate_fn,
    similarity_fn,
    *,
    threshold: float = 0.97,
    max_input_length: int = 256,
) -> TextSimplifierService:
    validator = SemanticValidator(threshold=threshold)
    validator.compute_similarity = similarity_fn  # type: ignore[method-assign]

    service = TextSimplifierService(validator=validator)
    service._tokenizer = _StubTokenizer()
    service._model = MagicMock()
    service._inference_config = {
        "model_name": "AksharBuddy IndicBART V2",
        "version": "2.0",
        "supported_languages": ["en", "hi", "mr"],
        "task_prefixes": {
            "en": "Simplify the following text: ",
            "hi": "इस पाठ को सरल बनाएं: ",
            "mr": "हा मजकूर सोपा करा: ",
        },
        "language_tokens": {"en": "<2en>", "hi": "<2hi>", "mr": "<2mr>"},
        "max_input_length": max_input_length,
        "similarity_threshold": threshold,
        "generation": {
            "max_new_tokens": 256,
            "num_beams": 5,
            "do_sample": False,
            "repetition_penalty": 1.2,
            "no_repeat_ngram_size": 3,
            "length_penalty": 1.0,
            "early_stopping": True,
            "eos_token_id": 64001,
            "pad_token_id": 0,
        },
        "model_status": "experimental",
    }
    service._generate_candidates = lambda text, lang: [candidate_fn(text, lang)]  # type: ignore[method-assign]
    return service


class DeterministicChecksTests(unittest.TestCase):
    def test_opposite_status_and_smart_apostrophe(self):
        validator = SemanticValidator(threshold=0.97)
        verdict = validator.validate("The library is operational.", "The library is closed.", "en")
        self.assertEqual(verdict.reason, "opposite_meaning")
        self.assertTrue(negation_or_obligation_changed("Don’t run.", "Run.", "en"))

    def test_controlled_alternatives_require_validation(self):
        source = "Students obtain permission in order to enter."
        service = _make_mocked_service(lambda t, l: (t, False), lambda a, b: .99)
        self.assertEqual(service.simplify(source, "en").simplified_text,
                         "Students get permission to enter.")
        service = _make_mocked_service(lambda t, l: (t, False), lambda a, b: .50)
        self.assertEqual(service.simplify(source, "en").simplified_text, source)

    def test_numbers_dates_currency_percentages_and_devanagari_digits(self):
        self.assertTrue(
            numbers_are_preserved(
                "Pay ₹1,250.50 on 12/05/2026 (15% off).",
                "Please pay ₹1,250.50 by 12/05/2026 for 15% off.",
            )
        )
        self.assertFalse(
            numbers_are_preserved(
                "Pay ₹1,250.50 on 12/05/2026 (15% off).",
                "Pay ₹1,250.50 on 13/05/2026 (15% off).",
            )
        )
        self.assertTrue(
            numbers_are_preserved("फीस ₹५०० आहे.", "फीस ₹500 आहे.")
        )
        self.assertFalse(
            numbers_are_preserved("फीस ₹५०० आहे.", "फीस ₹६०० आहे.")
        )
        self.assertFalse(
            numbers_are_preserved("Discount is $49.99.", "Discount is $49.90.")
        )

    def test_negation_preservation_en_hi_mr(self):
        self.assertFalse(
            negation_or_obligation_changed(
                "The conditions were not identical.",
                "The conditions were not the same.",
                "en",
            )
        )
        self.assertTrue(
            negation_or_obligation_changed(
                "Do not enter the room.",
                "Enter the room.",
                "en",
            )
        )
        self.assertTrue(
            negation_or_obligation_changed(
                "यहाँ मत जाइए।",
                "यहाँ जाइए।",
                "hi",
            )
        )
        self.assertTrue(
            negation_or_obligation_changed(
                "इथे जाऊ नका.",
                "इथे जा.",
                "mr",
            )
        )

    def test_control_tokens_and_repetition_checks(self):
        self.assertTrue(has_control_tokens("Hello <2en> world"))
        self.assertTrue(has_control_tokens("Hello </s>"))
        self.assertFalse(has_control_tokens("Hello world."))
        self.assertEqual(
            clean_generated_text("<2en> Hello world. </s> <pad>"),
            "Hello world.",
        )
        self.assertTrue(
            is_severely_repetitive(
                "Take medicine daily.",
                "take medicine daily take medicine daily take medicine daily take medicine daily",
            )
        )


class SegmentationTests(unittest.TestCase):
    def test_copied_first_beam_only_accepts_valid_alternative(self):
        service = _make_mocked_service(lambda t, l: (t, False), lambda a, b: .99)
        text = "Students must obtain permission before entering."
        service._generate_candidates = lambda t, l: [
            (t, False), ("Students can enter.", False),
            ("Students must get permission before entering.", False)]
        result = service.simplify(text, "en")
        self.assertEqual(result.simplified_text, "Students must get permission before entering.")
        self.assertEqual(result.status, "accepted")


    def test_split_sentences_preserves_decimals_abbreviations_and_devanagari(self):
        en = "Dr. Sharma measured 3.14 kg on 01.05.2025. The result was clear! Was it repeated?"
        self.assertEqual(
            split_sentences(en),
            [
                "Dr. Sharma measured 3.14 kg on 01.05.2025.",
                "The result was clear!",
                "Was it repeated?",
            ],
        )
        hi = "स्वस्थ जीवन के लिए संतुलित आहार आवश्यक है। रोज़ाना व्यायाम करें।"
        self.assertEqual(
            split_sentences(hi),
            [
                "स्वस्थ जीवन के लिए संतुलित आहार आवश्यक है।",
                "रोज़ाना व्यायाम करें।",
            ],
        )
        mr = "विद्यार्थ्यांनी अभ्यास करावा. वेळेचे पालन करणे आवश्यक आहे."
        self.assertEqual(
            split_sentences(mr),
            [
                "विद्यार्थ्यांनी अभ्यास करावा.",
                "वेळेचे पालन करणे आवश्यक आहे.",
            ],
        )

    def test_long_text_segmentation_and_partial_acceptance(self):
        def fake_gen(seg, lang):
            if "yielded" in seg:
                return ("The experiment gave different results.", False)
            if "hallucinate" in seg:
                return ("They walked the ramp.", False)
            return (seg, False)

        def fake_sim(orig, cand):
            if "gave different results" in cand:
                return 0.985
            return 0.45

        service = _make_mocked_service(fake_gen, fake_sim, max_input_length=20)
        text = (
            "The experiment yielded different results.\n\n"
            "This sentence will hallucinate badly."
        )
        res = service.simplify(text, "en")
        self.assertEqual(res.status, "partial")
        self.assertEqual(res.segments_total, 2)
        self.assertEqual(res.segments_accepted, 1)
        self.assertEqual(res.segments_fallback, 1)
        self.assertIn("The experiment gave different results.", res.simplified_text)
        self.assertIn("This sentence will hallucinate badly.", res.simplified_text)
        self.assertIn("\n\n", res.simplified_text)

    def test_oversized_single_sentence_is_not_silently_truncated(self):
        long_sentence = " ".join(f"word{i}" for i in range(40)) + "."
        service = _make_mocked_service(
            lambda seg, lang: ("short", False),
            lambda o, c: 0.99,
            max_input_length=15,
        )
        res = service.simplify(long_sentence, "en")
        self.assertEqual(res.status, "fallback")
        self.assertEqual(res.simplified_text, long_sentence)
        self.assertIn("segment_exceeds_token_limit", res.fallback_reasons)


class SemanticValidatorBehaviorTests(unittest.TestCase):
    def test_semantic_validator_unavailable_never_accepts_candidate(self):
        validator = SemanticValidator(threshold=0.97)
        validator.compute_similarity = MagicMock(  # type: ignore[method-assign]
            side_effect=SemanticValidatorUnavailableError("not cached")
        )
        result = validator.validate(
            "The experiment yielded different results.",
            "The experiment gave different results.",
            "en",
        )
        self.assertFalse(result.accepted)
        self.assertEqual(result.reason, "semantic_validator_unavailable")
        self.assertIsNone(result.semantic_similarity)

    def test_truncated_candidate_is_rejected(self):
        validator = SemanticValidator(threshold=0.97)
        validator.compute_similarity = MagicMock(return_value=0.99)  # type: ignore[method-assign]
        result = validator.validate(
            "Original sentence here.",
            "Cut off output",
            "en",
            truncated=True,
        )
        self.assertFalse(result.accepted)
        self.assertEqual(result.reason, "truncated_at_token_limit")

    def test_four_canonical_cases_validation(self):
        # Case 1: EN accepted (>= 0.97)
        v_accept = SemanticValidator(threshold=0.97)
        v_accept.compute_similarity = MagicMock(return_value=0.982)  # type: ignore[method-assign]
        r1 = v_accept.validate(
            "The experiment yielded different results because the conditions were not identical.",
            "The experiment gave different results because the conditions were not the same.",
            "en",
        )
        self.assertTrue(r1.accepted)
        self.assertEqual(r1.semantic_similarity, 0.982)

        # Case 2: HI accepted (>= 0.97)
        r2 = v_accept.validate(
            "स्वस्थ जीवन के लिए संतुलित आहार का सेवन करना आवश्यक है।",
            "स्वस्थ जीवन जीने के लिए संतुलित आहार लें।",
            "hi",
        )
        self.assertTrue(r2.accepted)

        # Case 3: MR semantic change rejected (< 0.97)
        v_reject = SemanticValidator(threshold=0.97)
        v_reject.compute_similarity = MagicMock(return_value=0.91)  # type: ignore[method-assign]
        r3 = v_reject.validate(
            "विद्यार्थ्यांनी उपलब्ध संसाधनांचा योग्य वापर करणे आवश्यक आहे.",
            "विद्यार्थ्यांनी उपलब्ध संसाधनांचा पुरेपूर वापर केला पाहिजे.",
            "mr",
        )
        self.assertFalse(r3.accepted)
        self.assertEqual(r3.reason, "below_similarity_threshold")

        # Case 4: Hallucination rejected (negation changed + low similarity)
        r4 = v_reject.validate(
            "Although the weather conditions were unfavorable, the participants continued their journey.",
            "Although the weather conditions were not the same, the participants walked the ramp.",
            "en",
        )
        self.assertFalse(r4.accepted)


class ModelFilesAndConcurrencyTests(unittest.TestCase):
    def test_missing_model_files_raises_clear_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ModelUnavailableError):
                verify_model_files(Path(tmp))

    def test_repeated_and_concurrent_requests_succeed_safely(self):
        service = _make_mocked_service(
            lambda seg, lang: ("The experiment gave different results.", False),
            lambda o, c: 0.985,
        )

        def call_once(_):
            return service.simplify(
                "The experiment yielded different results.", "en"
            )

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(call_once, range(8)))

        self.assertEqual(len(results), 8)
        for res in results:
            self.assertEqual(res.status, "accepted")
            self.assertEqual(
                res.simplified_text, "The experiment gave different results."
            )


class FlaskEndpointIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def test_simplify_v2_endpoint_validation_errors(self):
        self.assertEqual(
            self.client.post("/simplify", data="not-json", content_type="application/json").status_code,
            400,
        )
        self.assertEqual(
            self.client.post("/simplify", json={"text": "", "language": "en"}).status_code,
            400,
        )
        self.assertEqual(
            self.client.post("/simplify", json={"text": "   ", "language": "en"}).status_code,
            400,
        )
        self.assertEqual(
            self.client.post("/simplify", json={"text": "Hello"}).status_code,
            400,
        )
        self.assertEqual(
            self.client.post("/simplify", json={"text": "Hello", "language": "fr"}).status_code,
            400,
        )

    def test_simplify_v2_and_api_simplify_text_accepted_and_fallback(self):
        accepted_service = _make_mocked_service(
            lambda seg, lang: (
                "The experiment gave different results because the conditions were not the same.",
                False,
            ),
            lambda o, c: 0.985,
        )
        with patch("modules.local_model.get_text_simplifier", return_value=accepted_service):
            res_v2 = self.client.post(
                "/simplify",
                json={
                    "text": "The experiment yielded different results because the conditions were not identical.",
                    "language": "en",
                },
            )
            self.assertEqual(res_v2.status_code, 200)
            body = res_v2.get_json()
            self.assertEqual(body["status"], "accepted")
            self.assertEqual(body["model_version"], "2.0")
            self.assertTrue(body["experimental"])
            self.assertTrue(body["numbers_preserved"])
            self.assertEqual(body["semantic_similarity"], 0.985)

            res_api = self.client.post(
                "/api/simplify-text",
                json={
                    "text": "The experiment yielded different results because the conditions were not identical.",
                    "language": "en",
                },
            )
            self.assertEqual(res_api.status_code, 200)
            api_body = res_api.get_json()
            self.assertEqual(api_body["status"], "success")
            self.assertEqual(api_body["validation_status"], "accepted")
            self.assertEqual(api_body["provider"], "local-indicbart")
            self.assertTrue(api_body["changed"])
            self.assertEqual(api_body["model_version"], "2.0")

        fallback_service = _make_mocked_service(
            lambda seg, lang: ("Walked the ramp.", False),
            lambda o, c: 0.42,
        )
        with patch("modules.local_model.get_text_simplifier", return_value=fallback_service):
            res_fb = self.client.post(
                "/simplify",
                json={
                    "text": "Although the weather conditions were unfavorable, the participants continued their journey.",
                    "language": "en",
                },
            )
            self.assertEqual(res_fb.status_code, 200)
            fb = res_fb.get_json()
            self.assertEqual(fb["status"], "fallback")
            self.assertEqual(fb["simplified_text"], fb["original_text"])

    def test_oversized_request_returns_413_and_missing_model_returns_503(self):
        service = _make_mocked_service(
            lambda seg, lang: (seg, False),
            lambda o, c: 0.99,
        )
        service.max_input_chars = 50
        with patch("modules.local_model.get_text_simplifier", return_value=service):
            res = self.client.post(
                "/simplify",
                json={"text": "x" * 100, "language": "en"},
            )
            self.assertEqual(res.status_code, 413)

        missing_service = TextSimplifierService(model_path="/nonexistent/path/model")
        with patch("modules.local_model.get_text_simplifier", return_value=missing_service):
            res = self.client.post(
                "/simplify",
                json={"text": "Hello world.", "language": "en"},
            )
            self.assertEqual(res.status_code, 503)
            self.assertNotIn("nonexistent", res.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
