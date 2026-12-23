"""Unit tests for Phase 4 size-safe image preparation."""

from __future__ import annotations

import io
import unittest

import numpy as np
from PIL import Image

from ocr_providers.base import OCRInvalidInputError, OCRProviderUnavailableError
from ocr_providers.image_preparation import prepare_image_for_ocrspace


def _encode(img: Image.Image, fmt: str, **kwargs) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format=fmt, **kwargs)
    return buf.getvalue()


class ImagePreparationTests(unittest.TestCase):
    def test_png_stays_lossless_when_under_cap(self):
        raw = _encode(Image.new("RGB", (320, 180), color=(240, 240, 240)), "PNG")
        prep = prepare_image_for_ocrspace(raw, filename="note.png", max_upload_bytes=900_000)
        self.assertEqual(prep.submitted_format, "PNG")
        self.assertEqual(prep.content_type, "image/png")
        self.assertEqual(prep.filename, "note.png")
        self.assertEqual((prep.submitted_width, prep.submitted_height), (320, 180))
        self.assertEqual(prep.submitted_shape, (180, 320, 3))
        self.assertLessEqual(prep.size_bytes, 900_000)
        self.assertFalse(prep.converted_from_webp)
        self.assertFalse(prep.downscaled)

    def test_webp_is_converted_to_supported_format_with_matching_mime(self):
        raw = _encode(Image.new("RGB", (240, 160), color="white"), "WEBP")
        prep = prepare_image_for_ocrspace(raw, filename="scan.webp", max_upload_bytes=900_000)
        self.assertTrue(prep.converted_from_webp)
        self.assertEqual(prep.original_format, "WEBP")
        self.assertIn(prep.submitted_format, ("PNG", "JPEG"))
        self.assertIn(prep.content_type, ("image/png", "image/jpeg"))
        self.assertTrue(prep.filename.endswith((".png", ".jpg")))
        with Image.open(io.BytesIO(prep.data)) as decoded:
            self.assertEqual(decoded.format, prep.submitted_format)
            self.assertEqual(decoded.size, (prep.submitted_width, prep.submitted_height))

    def test_rgba_alpha_flattened_onto_white(self):
        img = Image.new("RGBA", (60, 40), color=(0, 0, 0, 0))
        raw = _encode(img, "PNG")
        prep = prepare_image_for_ocrspace(raw, filename="transparent.png")
        self.assertTrue(prep.alpha_flattened)
        with Image.open(io.BytesIO(prep.data)) as decoded:
            self.assertEqual(decoded.mode, "RGB")
            self.assertEqual(decoded.getpixel((0, 0)), (255, 255, 255))

    def test_exif_orientation_transposed_once_and_exact_dimensions_recorded(self):
        img = Image.new("RGB", (120, 60), color="white")
        exif = img.getexif()
        exif[274] = 6  # Rotate 90 degrees CW -> 60x120
        raw = _encode(img, "JPEG", exif=exif.tobytes())

        prep = prepare_image_for_ocrspace(raw, filename="rotated.jpg")
        self.assertTrue(prep.exif_transposed)
        self.assertEqual((prep.submitted_width, prep.submitted_height), (60, 120))
        self.assertEqual(prep.submitted_shape, (120, 60, 3))
        with Image.open(io.BytesIO(prep.data)) as decoded:
            self.assertEqual(decoded.size, (60, 120))

    def test_large_noisy_image_compressed_and_downscaled_under_budget(self):
        rng = np.random.default_rng(42)
        arr = rng.integers(0, 256, size=(1800, 1400, 3), dtype=np.uint8)
        raw = _encode(Image.fromarray(arr), "PNG")
        self.assertGreater(len(raw), 900_000)
        self.assertLess(len(raw), 10 * 1024 * 1024)

        prep = prepare_image_for_ocrspace(raw, filename="dense_scan.png", max_upload_bytes=350_000)
        self.assertEqual(prep.submitted_format, "JPEG")
        self.assertEqual(prep.content_type, "image/jpeg")
        self.assertTrue(prep.filename.endswith(".jpg"))
        self.assertLessEqual(prep.size_bytes, 350_000)
        self.assertTrue(prep.downscaled)
        with Image.open(io.BytesIO(prep.data)) as decoded:
            self.assertEqual(decoded.size, (prep.submitted_width, prep.submitted_height))

    def test_unfit_tiny_cap_raises_fallback_eligible_error_instead_of_destroying_text(self):
        rng = np.random.default_rng(7)
        arr = rng.integers(0, 256, size=(1200, 1200, 3), dtype=np.uint8)
        raw = _encode(Image.fromarray(arr), "PNG")
        with self.assertRaises(OCRProviderUnavailableError) as ctx:
            prepare_image_for_ocrspace(raw, filename="huge.png", max_upload_bytes=2_000)
        self.assertTrue(ctx.exception.fallback_eligible)

    def test_rejects_corrupt_empty_unsupported_animated_and_oversized_inputs(self):
        with self.assertRaises(OCRInvalidInputError):
            prepare_image_for_ocrspace(b"", filename="empty.png")

        with self.assertRaises(OCRInvalidInputError):
            prepare_image_for_ocrspace(b"not an image at all", filename="fake.png")

        bmp = _encode(Image.new("RGB", (40, 40), color="white"), "BMP")
        with self.assertRaises(OCRInvalidInputError):
            prepare_image_for_ocrspace(bmp, filename="renamed.png")

        # Animated WEBP (2 frames) must be rejected explicitly
        f1 = Image.new("RGB", (40, 40), color="white")
        f2 = Image.new("RGB", (40, 40), color="black")
        anim_buf = io.BytesIO()
        f1.save(anim_buf, format="WEBP", save_all=True, append_images=[f2], duration=100)
        with self.assertRaises(OCRInvalidInputError):
            prepare_image_for_ocrspace(anim_buf.getvalue(), filename="anim.webp")


if __name__ == "__main__":
    unittest.main()
