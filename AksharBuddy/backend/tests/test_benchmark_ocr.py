"""Deterministic unit tests for Phase 2 OCR benchmark scorer and harness."""

from __future__ import annotations

import contextlib
import csv
import io
import json
from pathlib import Path
import tempfile
import unittest

from PIL import Image
import pymupdf

from scripts.benchmark_ocr import (
    CSV_COLUMNS,
    ConsentOrQuotaError,
    ManifestError,
    compute_cer,
    compute_critical_token_preservation,
    compute_indic_cluster_cer,
    compute_reading_order_score,
    compute_table_score,
    compute_wer,
    load_manifest,
    main,
    normalize_text,
    parse_markdown_table,
    percentile,
    run_benchmark,
    segment_indic_clusters,
    strip_markdown_markup,
)


def _write_png(path: Path) -> Path:
    Image.new("RGB", (80, 40), color="white").save(path, format="PNG")
    return path


def _write_digital_pdf(path: Path, text: str) -> Path:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 50), text)
    doc.save(path)
    doc.close()
    return path


class _FakeOcrResponse:
    def __init__(self, text: str, status_code: int = 200):
        self.status_code = status_code
        self._text = text

    def json(self):
        return {
            "OCRExitCode": 1,
            "IsErroredOnProcessing": False,
            "ProcessingTimeInMilliseconds": "120",
            "ParsedResults": [
                {
                    "FileParseExitCode": 1,
                    "ParsedText": self._text,
                    "TextOverlay": {"HasOverlay": False, "Lines": []},
                }
            ],
        }


class ScorerMetricTests(unittest.TestCase):
    def test_unicode_nfc_normalization_matches_decomposed_devanagari(self):
        # Engine 3 can emit NFD-decomposed nukta (ढ + U+093C) vs NFC (ढ़ U+095D)
        nfc_ref = "प\u095dने का अभ्यास"
        nfd_pred = "प\u0922\u093cने  का\r\nअभ्यास"
        cer = compute_cer(nfc_ref, nfd_pred)
        wer = compute_wer(nfc_ref, nfd_pred)
        self.assertEqual(cer["cer"], 0.0)
        self.assertEqual(cer["edits"], 0)
        self.assertEqual(wer["wer"], 0.0)
        self.assertEqual(normalize_text("a  b\r\n\r\nc  d", whitespace_policy="preserve_newlines"), "a b\nc d")

    def test_cer_substitutions_deletions_and_insertions(self):
        sub = compute_cer("cat", "bat")
        self.assertEqual((sub["edits"], sub["substitutions"], sub["deletions"], sub["insertions"]), (1, 1, 0, 0))
        self.assertAlmostEqual(sub["cer"], 1 / 3, places=5)

        deletion = compute_cer("books", "boks")
        self.assertEqual((deletion["edits"], deletion["substitutions"], deletion["deletions"], deletion["insertions"]), (1, 0, 1, 0))
        self.assertAlmostEqual(deletion["cer"], 0.2, places=5)

        insertion = compute_cer("book", "books")
        self.assertEqual((insertion["edits"], insertion["substitutions"], insertion["deletions"], insertion["insertions"]), (1, 0, 0, 1))
        self.assertAlmostEqual(insertion["cer"], 0.25, places=5)

    def test_wer_substitutions_deletions_insertions_multilingual(self):
        sub = compute_wer("सूरज पूर्व में उगता है", "सूरज पश्चिम में उगता है")
        self.assertEqual((sub["edits"], sub["substitutions"], sub["deletions"], sub["insertions"]), (1, 1, 0, 0))
        self.assertAlmostEqual(sub["wer"], 0.2, places=5)

        deletion = compute_wer("Nina has 12 books", "Nina has books")
        self.assertEqual((deletion["edits"], deletion["deletions"]), (1, 1))
        self.assertAlmostEqual(deletion["wer"], 0.25, places=5)

        insertion = compute_wer("सूर्य उगवतो", "सूर्य रोज उगवतो")
        self.assertEqual((insertion["edits"], insertion["insertions"]), (1, 1))
        self.assertAlmostEqual(insertion["wer"], 0.5, places=5)

    def test_indic_akshara_cluster_segmentation_and_cer(self):
        # प्रकाश -> प्र + का + श (3 clusters)
        clusters = segment_indic_clusters("प्रकाश")
        self.assertEqual(clusters, ["प्र", "का", "श"])
        score = compute_indic_cluster_cer("प्रकाश", "प्रकास")
        self.assertEqual(score["ref_length"], 3)
        self.assertEqual(score["edits"], 1)
        self.assertAlmostEqual(score["cluster_cer"], 1 / 3, places=5)

    def test_blank_reference_never_divides_by_zero_and_flags_hallucination(self):
        clean_blank = compute_cer("", "   ")
        self.assertIsNone(clean_blank["cer"])
        self.assertTrue(clean_blank["is_blank_reference"])
        self.assertTrue(clean_blank["blank_correct"])
        self.assertFalse(clean_blank["hallucinated_on_blank"])

        noisy_blank = compute_cer("", "phantom text")
        self.assertIsNone(noisy_blank["cer"])
        self.assertFalse(noisy_blank["blank_correct"])
        self.assertTrue(noisy_blank["hallucinated_on_blank"])

        noisy_wer = compute_wer("", "phantom text")
        self.assertIsNone(noisy_wer["wer"])
        self.assertTrue(noisy_wer["hallucinated_on_blank"])

    def test_reading_order_penalizes_inversions_and_missing_blocks(self):
        blocks = ["Morning plan", "Read a story", "Evening plan"]
        self.assertEqual(
            compute_reading_order_score(blocks, "Morning plan\nRead a story\nEvening plan"),
            1.0,
        )
        # Swap last two blocks -> 2 of 3 pairs remain in order
        self.assertAlmostEqual(
            compute_reading_order_score(blocks, "Morning plan\nEvening plan\nRead a story"),
            2 / 3,
            places=5,
        )
        # Drop middle block -> only (Morning, Evening) survives = 1 of 3 pairs
        self.assertAlmostEqual(
            compute_reading_order_score(blocks, "Morning plan\nEvening plan"),
            1 / 3,
            places=5,
        )

    def test_markdown_table_parsing_and_empty_cell_scoring(self):
        md = (
            "# साहित्य यादी\n\n"
            "| वस्तू | संख्या | किंमत | शेरा |\n"
            "|---|---|---|---|\n"
            "| पुस्तक | 2 | 140 | मराठी |\n"
            "| पेन्सिल | 6 | 30 |  |\n"
        )
        parsed = parse_markdown_table(md)
        expected = {
            "headers": ["वस्तू", "संख्या", "किंमत", "शेरा"],
            "rows": [
                ["पुस्तक", "2", "140", "मराठी"],
                ["पेन्सिल", "6", "30", ""],
            ],
        }
        score = compute_table_score(expected, parsed)
        self.assertEqual(score["cell_accuracy"], 1.0)
        self.assertTrue(score["row_aligned"])
        self.assertTrue(score["col_aligned"])
        self.assertEqual(score["empty_cell_preservation"], 1.0)

        # Missing table -> 0.0 cell accuracy and 0.0 empty cell preservation
        missed = compute_table_score(expected, None)
        self.assertEqual(missed["cell_accuracy"], 0.0)
        self.assertEqual(missed["empty_cell_preservation"], 0.0)

        stripped = strip_markdown_markup(md)
        self.assertNotIn("|", stripped)
        self.assertNotIn("#", stripped)

    def test_critical_tokens_and_percentile(self):
        tokens = compute_critical_token_preservation(["Mira", "14 March 2026", "12"], "Mira arrived on 14 March 2026.")
        self.assertEqual(tokens["preserved_count"], 2)
        self.assertEqual(tokens["missing_tokens"], ["12"])
        self.assertAlmostEqual(tokens["preservation_rate"], 2 / 3, places=5)
        self.assertEqual(percentile([100.0, 200.0, 300.0, 400.0, 5000.0], 95.0), 5000.0)


class BenchmarkHarnessTests(unittest.TestCase):
    def _build_temp_manifest(self, root: Path, entries: list[dict]) -> Path:
        manifest_path = root / "manifest.json"
        manifest_path.write_text(json.dumps({"samples": entries}, ensure_ascii=False), encoding="utf-8")
        return manifest_path

    def test_manifest_validation_and_split_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_png(root / "a.png")
            (root / "a.txt").write_text("Hello world", encoding="utf-8")

            # Missing boolean synthetic -> rejected
            bad = self._build_temp_manifest(
                root,
                [{"sample_id": "s1", "language": "en", "category": "clean", "split": "dev", "source_path": "a.png", "reference_path": "a.txt"}],
            )
            with self.assertRaises(ManifestError):
                load_manifest(bad)

            # Dev vs heldout split filtering
            good = self._build_temp_manifest(
                root,
                [
                    {"sample_id": "dev-1", "language": "en", "category": "clean", "split": "dev", "synthetic": True, "source_path": "a.png", "reference_path": "a.txt"},
                    {"sample_id": "held-1", "language": "hi", "category": "clean", "split": "heldout", "synthetic": True, "source_path": "a.png", "reference_path": "a.txt"},
                ],
            )
            dev_only = load_manifest(good, split="dev")
            self.assertEqual([s.sample_id for s in dev_only], ["dev-1"])
            held_only = load_manifest(good, split="heldout")
            self.assertEqual([s.sample_id for s in held_only], ["held-1"])

    def test_failed_and_blank_pages_never_excluded_from_success_rate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_png(root / "ok.png")
            _write_png(root / "fail.png")
            _write_png(root / "blank.png")
            (root / "ok.txt").write_text("Hello world", encoding="utf-8")
            (root / "fail.txt").write_text("Missing page", encoding="utf-8")

            manifest = self._build_temp_manifest(
                root,
                [
                    {"sample_id": "s-ok", "language": "en", "category": "clean", "split": "dev", "synthetic": True, "source_path": "ok.png", "reference_path": "ok.txt"},
                    {"sample_id": "s-fail", "language": "en", "category": "clean", "split": "dev", "synthetic": True, "source_path": "fail.png", "reference_path": "fail.txt"},
                    {"sample_id": "s-blank", "language": "en", "category": "blank", "split": "dev", "synthetic": True, "is_blank": True, "source_path": "blank.png"},
                ],
            )
            samples = load_manifest(manifest, split="dev")

            def fake_runner(sample):
                if sample.sample_id == "s-ok":
                    return {"status": "ok", "text": "Hello world", "structure": None, "latency_ms": 150.0, "engine": "tesseract", "cloud_requests": 0, "error": ""}
                if sample.sample_id == "s-fail":
                    return {"status": "error", "text": "", "structure": None, "latency_ms": 50.0, "engine": "tesseract", "cloud_requests": 0, "error": "OCR error"}
                return {"status": "no_text", "text": "", "structure": None, "latency_ms": 40.0, "engine": "tesseract", "cloud_requests": 0, "error": "No text"}

            out_dir = root / "out"
            summary = run_benchmark(samples, provider="local", engine="tesseract", output_dir=out_dir, runner=fake_runner)

            # 2 of 3 succeeded (s-ok + correctly empty s-blank); s-fail counted as failure
            self.assertAlmostEqual(summary["overall"]["success_rate"], 2 / 3, places=5)
            self.assertEqual(summary["overall"]["failed_sample_ids"], ["s-fail"])
            self.assertEqual(summary["overall"]["aggregate_cer"], 0.0)
            self.assertEqual(summary["overall"]["blank_correct_pages"], 1)

            # Verify Build Book CSV schema
            with Path(summary["csv_path"]).open("r", encoding="utf-8", newline="") as handle:
                reader = csv.DictReader(handle)
                self.assertEqual(reader.fieldnames, CSV_COLUMNS)
                rows = list(reader)
            self.assertEqual(len(rows), 3)
            self.assertEqual(rows[1]["status"], "error")
            self.assertEqual(rows[1]["cer"], "")

    def test_cloud_requires_consent_synthetic_flag_quota_and_skips_native_pdf(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_png(root / "img1.png")
            _write_png(root / "img2.png")
            _write_digital_pdf(root / "native.pdf", "Native 12 books")
            (root / "img1.txt").write_text("First page", encoding="utf-8")
            (root / "img2.txt").write_text("Second page", encoding="utf-8")
            (root / "native.txt").write_text("Native 12 books", encoding="utf-8")

            # 1) Non-synthetic sample rejected for cloud
            non_synth_manifest = self._build_temp_manifest(
                root,
                [{"sample_id": "priv-1", "language": "en", "category": "clean", "split": "dev", "synthetic": False, "source_path": "img1.png", "reference_path": "img1.txt"}],
            )
            with self.assertRaises(ConsentOrQuotaError):
                run_benchmark(
                    load_manifest(non_synth_manifest),
                    provider="ocrspace",
                    engine="2",
                    output_dir=root / "out1",
                    live_consent=True,
                )

            # 2) Missing --live-consent rejected
            synth_manifest = self._build_temp_manifest(
                root,
                [
                    {"sample_id": "pdf-1", "language": "en", "category": "digital_pdf", "split": "dev", "synthetic": True, "source_path": "native.pdf", "reference_path": "native.txt"},
                    {"sample_id": "img-1", "language": "en", "category": "clean", "split": "dev", "synthetic": True, "source_path": "img1.png", "reference_path": "img1.txt"},
                    {"sample_id": "img-2", "language": "en", "category": "clean", "split": "dev", "synthetic": True, "source_path": "img2.png", "reference_path": "img2.txt"},
                ],
            )
            with self.assertRaises(ConsentOrQuotaError):
                run_benchmark(
                    load_manifest(synth_manifest),
                    provider="ocrspace",
                    engine="2",
                    output_dir=root / "out2",
                    live_consent=False,
                )

            # 3) Quota cap max_requests=1 + native digital PDF makes 0 cloud calls
            calls = []

            def fake_http_post(url, **kwargs):
                calls.append(url)
                return _FakeOcrResponse("First page")

            out_buf = io.StringIO()
            err_buf = io.StringIO()
            with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
                exit_code = main(
                    [
                        "--manifest", str(synth_manifest),
                        "--output-dir", str(root / "out3"),
                        "--provider", "ocrspace",
                        "--engine", "2",
                        "--split", "dev",
                        "--live-consent",
                        "--max-requests", "1",
                    ],
                    http_post=fake_http_post,
                    environ={"OCRSPACE_API_KEY": "synthetic-key"},
                )

            self.assertEqual(exit_code, 0, err_buf.getvalue())
            self.assertEqual(len(calls), 1)  # Only img-1 hit mocked cloud; pdf-1 stayed native, img-2 hit quota cap
            summary = json.loads((root / "out3" / "summary_ocrspace_2.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["native_doc_cloud_calls"], 0)
            self.assertEqual(summary["overall"]["cloud_requests"], 1)
            by_id = {s["sample_id"]: s for s in summary["samples"]}
            self.assertEqual(by_id["pdf-1"]["status"], "ok")
            self.assertEqual(by_id["pdf-1"]["cloud_requests"], 0)
            self.assertEqual(by_id["img-1"]["status"], "ok")
            self.assertEqual(by_id["img-2"]["status"], "skipped_quota")


if __name__ == "__main__":
    unittest.main()
