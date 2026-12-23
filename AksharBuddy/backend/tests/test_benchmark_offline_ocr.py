"""Step 12 unit tests for the offline OCR & layout benchmark runner."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from scripts.benchmark_offline_ocr import (
    build_synthetic_fixtures,
    compute_cer,
    format_markdown_comparison,
    multiset_prf1,
    run_benchmark,
    validate_manifest_path,
)


class OfflineBenchmarkTests(unittest.TestCase):
    def test_manifest_path_rejects_escape_outside_fixture_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            safe = validate_manifest_path(root, "sub/doc.png")
            self.assertTrue(str(safe).startswith(str(root.resolve())))
            with self.assertRaises(ValueError):
                validate_manifest_path(root, "../outside_secret.png")

    def test_cer_and_multiset_scoring_accuracy(self):
        self.assertEqual(compute_cer("Dosa — ₹80", "Dosa — ₹80"), 0.0)
        self.assertGreater(compute_cer("Dosa — ₹80", "Dosa — ₹90"), 0.0)
        p, r, f1, fp, fn = multiset_prf1([("SNACKS", "Dosa", "", "₹80")], [("SNACKS", "Dosa", "", "₹80")])
        self.assertEqual((p, r, f1, fp, fn), (1.0, 1.0, 1.0, 0, 0))

    def test_layout_v1_achieves_100_percent_on_deterministic_fixtures(self):
        report = run_benchmark(build_synthetic_fixtures(), modes=("legacy", "layout_v1"))
        self.assertTrue(report["network_denied"])
        legacy = report["modes"]["legacy"]
        v1 = report["modes"]["layout_v1"]

        # layout_v1 must achieve 100% on deterministic fixtures with zero corrupted numbers.
        self.assertEqual(v1["mean_cer"], 0.0)
        self.assertEqual(v1["exact_match_rate"], 1.0)
        self.assertEqual(v1["cell_f1"], 1.0)
        self.assertEqual(v1["pair_f1"], 1.0)
        self.assertEqual(v1["wrong_numbers"], 0)

        # layout_v1 strictly improves over legacy on CER, Cell F1, and Pair F1.
        self.assertLess(v1["mean_cer"], legacy["mean_cer"])
        self.assertGreater(v1["pair_f1"], legacy["pair_f1"])
        self.assertGreater(v1["cell_f1"], legacy["cell_f1"])

        md = format_markdown_comparison(report)
        self.assertIn("| layout_v1 |", md)
        self.assertIn("| legacy |", md)


if __name__ == "__main__":
    unittest.main()
