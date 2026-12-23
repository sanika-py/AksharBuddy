"""Step 05 tests for image quality, affine box round-trip, and selective crop retries."""

from __future__ import annotations

import time
import unittest
from unittest.mock import MagicMock

import cv2
import numpy as np
from PIL import Image, ImageDraw

from document_intelligence.image_quality import (
    AffineTransform,
    deskew_with_transform,
    enhance_uncertain_crop,
    prepare_page,
)
from document_intelligence.pipeline import recognize_with_selective_retries
from document_intelligence.selective_retry import (
    find_uncertain_regions,
    run_selective_crop_retries,
    verify_tesseract_language_pack,
)
from modules.performance import progress
from ocr_providers.base import OCRCancelledError, OCRProviderUnavailableError, OCRTimeoutError


def _draw_two_band_page() -> np.ndarray:
    """Create a synthetic grayscale page with two distinct text-like ink bands."""
    img = Image.new("RGB", (600, 260), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    # Band 1 (top): simulated words
    for x in range(40, 260, 22):
        draw.rectangle([x, 40, x + 14, 62], fill=(0, 0, 0))
    # Band 2 (bottom): simulated words missed on first pass
    for x in range(40, 260, 22):
        draw.rectangle([x, 150, x + 14, 172], fill=(0, 0, 0))
    return np.array(img)


class AffineTransformAndPreparationTests(unittest.TestCase):
    def test_affine_transform_round_trip_on_corners_and_rotated_boxes(self):
        mat = cv2.getRotationMatrix2D((300.0, 200.0), 7.5, 1.0)
        tf = AffineTransform.from_matrix(mat, angle_degrees=7.5)
        for x, y in [(0.0, 0.0), (599.0, 0.0), (0.0, 399.0), (599.0, 399.0), (145.5, 212.3)]:
            fx, fy = tf.map_point_forward(x, y)
            rx, ry = tf.map_point_inverse(fx, fy)
            self.assertAlmostEqual(rx, x, places=4)
            self.assertAlmostEqual(ry, y, places=4)

        box = (100, 120, 80, 24)
        fwd_box = tf.map_box_forward(box)
        back_box = tf.map_box_inverse(fwd_box)
        # Axis-aligned bounding box inflation under rotation stays tightly centered.
        self.assertAlmostEqual(back_box[0] + back_box[2] / 2, box[0] + box[2] / 2, delta=2.0)
        self.assertAlmostEqual(back_box[1] + back_box[3] / 2, box[1] + box[3] / 2, delta=2.0)

    def test_clean_page_deskew_keeps_identity_and_blank_page_flagged(self):
        blank = np.full((200, 300, 3), 255, dtype=np.uint8)
        prepared_blank = prepare_page(blank)
        self.assertTrue(prepared_blank.is_blank)
        self.assertEqual(prepared_blank.transform.angle_degrees, 0.0)

        crop = np.full((60, 140), 220, dtype=np.uint8)
        crop[20:40, 30:110] = 40
        enhanced, scale = enhance_uncertain_crop(crop)
        self.assertEqual(scale, 2.0)
        self.assertEqual(enhanced.shape, (120, 280))


class SelectiveRetryTests(unittest.TestCase):
    def test_clean_page_triggers_zero_extra_crops(self):
        rgb = _draw_two_band_page()
        page = prepare_page(rgb)
        # First pass covers BOTH ink bands with high confidence.
        full_dets = [
            {"text": "Dosa", "left": 38, "top": 38, "width": 230, "height": 28, "confidence": 96.0, "lineKey": (1, 1, 1), "order": 0},
            {"text": "Idli", "left": 38, "top": 148, "width": 230, "height": 28, "confidence": 95.0, "lineKey": (1, 1, 2), "order": 1},
        ]
        crop_mock = MagicMock(return_value=[])
        outcome = recognize_with_selective_retries(
            page,
            "en",
            first_pass_fn=lambda img, lang, psm: full_dets,
            crop_recognize_fn=crop_mock,
        )
        self.assertEqual(outcome.crops_attempted, 0)
        self.assertEqual(outcome.skipped_reason, "clean_page")
        crop_mock.assert_not_called()

    def test_blank_page_triggers_zero_retries(self):
        blank = np.full((200, 300, 3), 255, dtype=np.uint8)
        page = prepare_page(blank)
        first_mock = MagicMock(return_value=[])
        crop_mock = MagicMock(return_value=[])
        outcome = recognize_with_selective_retries(
            page,
            "en",
            first_pass_fn=first_mock,
            crop_recognize_fn=crop_mock,
        )
        self.assertEqual(outcome.crops_attempted, 0)
        self.assertEqual(outcome.skipped_reason, "blank_page")
        first_mock.assert_not_called()
        crop_mock.assert_not_called()

    def test_partially_read_page_retries_missed_band_and_recovers_word(self):
        rgb = _draw_two_band_page()
        page = prepare_page(rgb)
        # First pass reads top band only; misses bottom band.
        partial_dets = [
            {"text": "Dosa", "left": 38, "top": 38, "width": 230, "height": 28, "confidence": 96.0, "lineKey": (1, 1, 1), "order": 0},
        ]

        def fake_crop_ocr(crop, lang, psm, timeout):
            return [
                {"text": "₹80", "left": 10, "top": 10, "width": 60, "height": 24, "confidence": 92.0, "lineKey": (1, 1, 1), "order": 0}
            ]

        outcome = recognize_with_selective_retries(
            page,
            "en",
            first_pass_fn=lambda img, lang, psm: partial_dets,
            crop_recognize_fn=fake_crop_ocr,
            max_crops=8,
        )
        self.assertGreaterEqual(outcome.crops_attempted, 1)
        self.assertLessEqual(outcome.crops_attempted, 8)
        self.assertEqual(outcome.crops_improved, 1)
        texts = [d["text"] for d in outcome.detections]
        self.assertIn("Dosa", texts)
        self.assertIn("₹80", texts)

    def test_tesseract_minus_one_confidence_handled_separately(self):
        rgb = _draw_two_band_page()
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        dets = [
            {"text": "Dosa", "left": 38, "top": 38, "width": 230, "height": 28, "confidence": -1.0},
            {"text": "Idli", "left": 38, "top": 148, "width": 230, "height": 28, "confidence": 95.0},
        ]
        regions = find_uncertain_regions(gray, dets)
        # -1 must NOT be treated as a low-confidence word retry.
        self.assertEqual(regions, [])

    def test_missing_marathi_pack_never_substitutes_english(self):
        self.assertEqual(
            verify_tesseract_language_pack("mr", installed_langs=["eng", "hin", "mar"]),
            "mar+eng",
        )
        with self.assertRaises(OCRProviderUnavailableError):
            verify_tesseract_language_pack("mr", installed_langs=["eng", "hin"])

    def test_cancellation_and_timeout_stop_retries_immediately(self):
        rgb = _draw_two_band_page()
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        partial_dets = [
            {"text": "Dosa", "left": 38, "top": 38, "width": 230, "height": 28, "confidence": 96.0},
        ]

        # Cancellation check
        def cancel_cb(stage, **kwargs):
            raise OCRCancelledError("Reading cancelled.")

        tok = progress.set(cancel_cb)
        try:
            with self.assertRaises(OCRCancelledError):
                run_selective_crop_retries(
                    gray,
                    partial_dets,
                    "en",
                    recognize_crop_fn=lambda *a: [],
                )
        finally:
            progress.reset(tok)

        # Expired deadline check
        with self.assertRaises(OCRTimeoutError):
            run_selective_crop_retries(
                gray,
                partial_dets,
                "en",
                recognize_crop_fn=lambda *a: [],
                deadline_monotonic=time.monotonic() - 1.0,
            )


if __name__ == "__main__":
    unittest.main()
