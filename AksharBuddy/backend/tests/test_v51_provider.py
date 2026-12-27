"""Unit and contract tests for the native IndicBART V5.1 Epoch 1 provider.

Covers deterministic Cell 7 guards, strict checkpoint verification (missing,
corrupt, wrong epoch, wrong hash, legacy V2 prefix, unexpected files),
V5.1 no-prefix encoding, generation config handling, offline mode, missing
MPNet validator, structured-document model_version=5.1, and API error codes.

Real-model inference is verified separately via scripts/verify_indicbart_v51.py.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

from app import app
from services import indicbart_v51 as module
from services.indicbart_v51_guards import problems
from services.semantic_validator import (
    SemanticValidator,
    SemanticValidatorUnavailableError,
)
from services.text_simplifier import (
    InferenceTimeoutError,
    ModelBusyError,
    ModelUnavailableError,
    get_text_simplifier,
    reset_text_simplifier,
)


def _create_fixture_dir(
    folder: Path,
    *,
    training_override: dict | None = None,
    inference_override: dict | None = None,
    extra_file: tuple[str, bytes] | None = None,
) -> dict[str, str]:
    training = {
        "model_version": "V5.1",
        "selected_epoch": 1,
        "parent_epoch": 8,
        "checkpoint_accepted": True,
    }
    if training_override:
        training.update(training_override)
    inference = {
        "version": "5.1",
        "model_status": "experimental",
        "supported_languages": ["en", "hi", "mr"],
        "max_input_length": 256,
        "similarity_threshold": 0.97,
        "language_tokens": {lang: f"<2{lang}>" for lang in ("en", "hi", "mr")},
        "task_prefixes": {lang: "" for lang in ("en", "hi", "mr")},
        "generation": {
            "num_beams": 4,
            "max_new_tokens": 256,
            "do_sample": False,
            "early_stopping": True,
            "length_penalty": 1.0,
            "no_repeat_ngram_size": 0,
            "repetition_penalty": 1.0,
        },
    }
    if inference_override:
        inference.update(inference_override)
    files = {
        "model.safetensors": b"fixture-not-real-weights",
        "config.json": b"{}",
        "training_config.json": json.dumps(training).encode("utf-8"),
        "spiece.model": b"fake-spiece",
        "tokenizer_config.json": b"{}",
        "inference_config.json": json.dumps(inference).encode("utf-8"),
    }
    for name, data in files.items():
        (folder / name).write_bytes(data)
    manifest = {
        name: hashlib.sha256(data).hexdigest() for name, data in files.items()
    }
    (folder / "verified_files.json").write_text(json.dumps(manifest), encoding="utf-8")
    if extra_file is not None:
        (folder / extra_file[0]).write_bytes(extra_file[1])
    return manifest


class V51GuardTests(unittest.TestCase):
    def test_guard_rejects_meaning_changes(self):
        cases = [
            (
                "en",
                "Students must arrive 30 minutes early.",
                "Students may arrive 30 minutes early.",
            ),
            ("en", "Do not pay ₹500 before 12 May.", "Pay ₹500 before 12 May."),
            ("en", "Do not pay ₹500 before 12 May.", "Do not pay ₹500 before 15 May."),
            (
                "hi",
                "विद्यार्थियों को 30 मिनट पहले आना अनिवार्य है।",
                "विद्यार्थियों को 20 मिनट पहले आना अनिवार्य है।",
            ),
            ("hi", "कल परीक्षा नहीं होगी।", "कल परीक्षा होगी।"),
            (
                "mr",
                "विद्यार्थ्यांनी 30 मिनिटे आधी येणे बंधनकारक आहे.",
                "विद्यार्थ्यांनी 20 मिनिटे आधी येणे बंधनकारक आहे.",
            ),
            ("mr", "उद्या परीक्षा होणार नाही.", "उद्या परीक्षा होईल."),
            ("en", "You must pay 10% tax.", "You must pay 10 tax."),
            ("en", "Submit two copies.", "Submit three copies."),
        ]
        for lang, original, changed in cases:
            with self.subTest(lang=lang, original=original):
                self.assertTrue(problems(original, changed, lang))

    def test_guard_allows_nonsemantic_word_change(self):
        self.assertEqual(
            problems("Classes commence today.", "Classes begin today.", "en"),
            [],
        )


class V51CheckpointVerificationTests(unittest.TestCase):
    def test_checkpoint_verifier_accepts_complete_fixture_and_rejects_tampering(self):
        with TemporaryDirectory() as td:
            folder = Path(td)
            manifest = _create_fixture_dir(folder)
            with patch.object(
                module, "EXPECTED_WEIGHTS_SHA256", manifest["model.safetensors"]
            ):
                self.assertEqual(module.verify_v51(folder)["version"], "5.1")
                (folder / "config.json").write_text('{"modified": true}', encoding="utf-8")
                with self.assertRaises(ModelUnavailableError):
                    module.verify_v51(folder)

    def test_missing_directory_and_wrong_weight_hash_rejected(self):
        with self.assertRaises(ModelUnavailableError):
            module.verify_v51(Path("/nonexistent/indicbart-v51-epoch1"))
        with TemporaryDirectory() as td:
            folder = Path(td)
            _create_fixture_dir(folder)
            # EXPECTED_WEIGHTS_SHA256 does not match fixture bytes
            with self.assertRaises(ModelUnavailableError):
                module.verify_v51(folder)

    def test_wrong_epoch_lineage_rejected(self):
        with TemporaryDirectory() as td:
            folder = Path(td)
            manifest = _create_fixture_dir(
                folder, training_override={"selected_epoch": 2}
            )
            with patch.object(
                module, "EXPECTED_WEIGHTS_SHA256", manifest["model.safetensors"]
            ):
                with self.assertRaises(ModelUnavailableError):
                    module.verify_v51(folder)

    def test_legacy_v2_task_prefix_rejected(self):
        with TemporaryDirectory() as td:
            folder = Path(td)
            manifest = _create_fixture_dir(
                folder,
                inference_override={
                    "task_prefixes": {
                        "en": "Simplify the following text: ",
                        "hi": "",
                        "mr": "",
                    }
                },
            )
            with patch.object(
                module, "EXPECTED_WEIGHTS_SHA256", manifest["model.safetensors"]
            ):
                with self.assertRaises(ModelUnavailableError):
                    module.verify_v51(folder)

    def test_unexpected_extra_file_rejected(self):
        with TemporaryDirectory() as td:
            folder = Path(td)
            manifest = _create_fixture_dir(
                folder, extra_file=("stray.bin", b"untracked")
            )
            with patch.object(
                module, "EXPECTED_WEIGHTS_SHA256", manifest["model.safetensors"]
            ):
                with self.assertRaises(ModelUnavailableError):
                    module.verify_v51(folder)


class V51ProviderBehaviorTests(unittest.TestCase):
    def tearDown(self):
        reset_text_simplifier()

    def test_factory_returns_v51_service_lazily(self):
        reset_text_simplifier()
        svc = get_text_simplifier()
        self.assertIsInstance(svc, module.V51TextSimplifierService)
        self.assertFalse(svc.is_loaded)

    def test_no_v2_prefix_is_inserted_for_all_languages(self):
        class FakeTokenizer:
            def encode(self, text, add_special_tokens=False):
                self.last_text = text
                return [10, 20]

        service = module.V51TextSimplifierService()
        service._tokenizer = FakeTokenizer()
        service._control = {"eos": 64001}
        for lang, expected_id in (("en", 64004), ("hi", 64006), ("mr", 64009)):
            self.assertEqual(service._encode("Hello", lang), [10, 20, 64001, expected_id])
            self.assertEqual(service._tokenizer.last_text, "Hello")

    def test_missing_mpnet_falls_back_conservatively(self):
        validator = SemanticValidator(threshold=0.97)
        validator.compute_similarity = MagicMock(
            side_effect=SemanticValidatorUnavailableError("offline cache missing")
        )
        service = module.V51TextSimplifierService(validator=validator)
        service._model = MagicMock()
        service._tokenizer = MagicMock()
        service._tokenizer.encode.return_value = [10, 20, 30]
        service._control = {"pad": 0, "bos": 64000, "eos": 64001}
        service._inference_config = {
            "version": "5.1",
            "model_status": "experimental",
            "supported_languages": ["en", "hi", "mr"],
            "max_input_length": 256,
        }
        service._generate_candidates = lambda seg, lang: [("Classes begin today.", False)]
        result = service.simplify("Classes commence today.", "en")
        self.assertEqual(result.status, "fallback")
        self.assertFalse(result.changed)
        self.assertEqual(result.simplified_text, "Classes commence today.")
        self.assertEqual(result.model_version, "5.1")
        self.assertIn("semantic_validator_unavailable", result.fallback_reasons)


class V51ApiContractTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def test_structured_content_reports_v51_and_preserves_tables(self):
        validator = SemanticValidator(threshold=0.97)
        validator.compute_similarity = MagicMock(return_value=0.99)
        service = module.V51TextSimplifierService(validator=validator)
        service._model = MagicMock()
        service._tokenizer = MagicMock()
        service._tokenizer.encode.return_value = [10, 20, 30]
        service._control = {"pad": 0, "bos": 64000, "eos": 64001}
        service._inference_config = {
            "version": "5.1",
            "model_status": "experimental",
            "supported_languages": ["en", "hi", "mr"],
            "max_input_length": 256,
        }
        service._generate_candidates = lambda seg, lang: [("Classes begin today.", False)]

        structure = {
            "type": "document",
            "blocks": [
                {"type": "paragraph", "text": "Classes commence today."},
                {"type": "table", "headers": ["Item", "Price"], "rows": [["Book", "₹500"]]},
            ],
        }
        with patch("modules.local_model.get_text_simplifier", return_value=service):
            res = self.client.post(
                "/api/simplify-text",
                json={
                    "text": "Classes commence today.",
                    "language": "en",
                    "structured_content": structure,
                },
            )
        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        self.assertEqual(body["status"], "success")
        self.assertEqual(body["model_version"], "5.1")
        self.assertTrue(body["experimental"])
        self.assertEqual(body["structured_content"]["blocks"][1]["rows"], [["Book", "₹500"]])

    def test_busy_and_timeout_errors_return_503_and_504(self):
        with patch(
            "routes.simplify_text_routes.process_text_detailed",
            side_effect=ModelBusyError("busy"),
        ):
            r_busy = self.client.post(
                "/api/simplify-text", json={"text": "Hello.", "language": "en"}
            )
            self.assertEqual(r_busy.status_code, 503)
        with patch(
            "routes.simplify_text_routes.process_text_detailed",
            side_effect=InferenceTimeoutError("timeout"),
        ):
            r_to = self.client.post(
                "/simplify", json={"text": "Hello.", "language": "en"}
            )
            self.assertEqual(r_to.status_code, 504)


if __name__ == "__main__":
    unittest.main()
