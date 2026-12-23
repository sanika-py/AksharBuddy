"""Size-safe, layout-preserving image preparation for cloud OCR submission.

Validates real decoded content (not file extensions alone), guards against
decompression bombs and animated images, applies EXIF orientation exactly once,
flattens alpha onto white, converts WEBP to PNG/JPEG (since OCR.space excludes
WEBP), and encodes within the conservative upload byte cap while preserving
exact submitted pixel dimensions for downstream geometry analysis.
"""

from __future__ import annotations

from dataclasses import dataclass
import io
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps, UnidentifiedImageError

from .base import OCRInvalidInputError, OCRProviderUnavailableError


MAX_INPUT_BYTES = 10 * 1024 * 1024  # Matches AksharBuddy's 10 MB image cap
MAX_DECOMPRESSED_PIXELS = 40_000_000  # Guard against decompression bombs
MAX_DIMENSION = 2400
MIN_READABLE_MAX_SIDE = 800
ALLOWED_INPUT_FORMATS = frozenset({"JPEG", "PNG", "WEBP"})
JPEG_QUALITY_STEPS = (92, 85, 78, 70)
DOWNSCALE_MAX_SIDES = (2400, 2000, 1600, 1280, 1000)


@dataclass(frozen=True)
class PreparedImage:
    """Immutable payload and exact geometry metadata for a submitted image."""

    data: bytes
    filename: str
    content_type: str
    submitted_format: str
    submitted_width: int
    submitted_height: int
    original_format: str
    original_width: int
    original_height: int
    size_bytes: int
    exif_transposed: bool = False
    converted_from_webp: bool = False
    alpha_flattened: bool = False
    downscaled: bool = False
    deskewed: bool = False
    jpeg_quality: int | None = None
    warnings: tuple[str, ...] = ()

    @property
    def submitted_shape(self) -> tuple[int, int, int]:
        """Return (height, width, 3) matching NumPy/OpenCV RGB image shape."""
        return (self.submitted_height, self.submitted_width, 3)


def _flatten_to_rgb(img: Image.Image) -> tuple[Image.Image, bool]:
    """Convert any PIL image mode to RGB, compositing transparency onto white."""
    has_alpha = (
        img.mode in ("RGBA", "LA", "PA")
        or (img.mode == "P" and "transparency" in img.info)
    )
    if has_alpha:
        rgba = img.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background, True
    if img.mode != "RGB":
        return img.convert("RGB"), False
    return img.copy(), False


def _encode_png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def _encode_jpeg(img: Image.Image, quality: int) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=True)
    return buf.getvalue()


def _normalize_stem(filename: str | None) -> str:
    stem = Path(filename or "document").stem.strip()
    safe = "".join(ch if (ch.isalnum() or ch in ("-", "_")) else "_" for ch in stem)
    return (safe or "document")[:64]


def _load_source_image(
    image_input: bytes | bytearray | io.BytesIO | Path | Image.Image,
    *,
    max_input_bytes: int = MAX_INPUT_BYTES,
) -> tuple[Image.Image, str, bool]:
    """Decode and validate an image input while guarding size, format, bombs, and animation."""
    if isinstance(image_input, Image.Image):
        img = image_input
        original_format = (img.format or "PNG").upper()
        if getattr(img, "is_animated", False) or getattr(img, "n_frames", 1) > 1:
            raise OCRInvalidInputError(
                "Animated images are not supported. Upload a single still page."
            )
        w, h = img.size
        if w <= 0 or h <= 0 or (w * h) > MAX_DECOMPRESSED_PIXELS:
            raise OCRInvalidInputError(
                "Image dimensions exceed safe processing limits."
            )
        exif_before = img.size
        has_orientation = False
        try:
            exif = img.getexif()
            orientation = exif.get(274, 1) if exif else 1
            has_orientation = orientation not in (1, None)
        except Exception:
            has_orientation = False
        transposed = ImageOps.exif_transpose(img)
        transposed_flag = has_orientation or (transposed.size != exif_before)
        return transposed, original_format, transposed_flag

    if isinstance(image_input, Path):
        if not image_input.is_file():
            raise OCRInvalidInputError("Image file could not be found.")
        raw = image_input.read_bytes()
    elif isinstance(image_input, (bytes, bytearray)):
        raw = bytes(image_input)
    elif hasattr(image_input, "read"):
        raw = image_input.read(max_input_bytes + 1)
    else:
        raise OCRInvalidInputError("Unsupported image input type.")

    if not raw:
        raise OCRInvalidInputError("Uploaded image file is empty.")
    if len(raw) > max_input_bytes:
        raise OCRInvalidInputError(
            f"Image exceeds the maximum {max_input_bytes // (1024 * 1024)} MB input limit."
        )

    previous_limit = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = MAX_DECOMPRESSED_PIXELS
    try:
        with Image.open(io.BytesIO(raw)) as img:
            original_format = (img.format or "").upper()
            if original_format not in ALLOWED_INPUT_FORMATS:
                raise OCRInvalidInputError(
                    "Unsupported image format. Use JPG, PNG, or WEBP."
                )
            if getattr(img, "is_animated", False) or getattr(img, "n_frames", 1) > 1:
                raise OCRInvalidInputError(
                    "Animated images are not supported. Upload a single still page."
                )
            w, h = img.size
            if w <= 0 or h <= 0 or (w * h) > MAX_DECOMPRESSED_PIXELS:
                raise OCRInvalidInputError(
                    "Image dimensions exceed safe processing limits."
                )
            try:
                exif = img.getexif()
                orientation = exif.get(274, 1) if exif else 1
                has_orientation = orientation not in (1, None)
            except Exception:
                has_orientation = False

            img.load()
            before_size = img.size
            transposed = ImageOps.exif_transpose(img)
            transposed_flag = has_orientation or (transposed.size != before_size)
            return transposed.copy(), original_format, transposed_flag
    except OCRInvalidInputError:
        raise
    except Image.DecompressionBombError as exc:
        raise OCRInvalidInputError(
            "Image resolution is too large to process safely."
        ) from exc
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise OCRInvalidInputError(
            "Could not decode this image file. Check that it is a valid JPG, PNG, or WEBP."
        ) from exc
    finally:
        Image.MAX_IMAGE_PIXELS = previous_limit


def prepare_image_for_ocrspace(
    image_input: bytes | bytearray | io.BytesIO | Path | Image.Image,
    *,
    filename: str | None = None,
    max_upload_bytes: int = 900_000,
    max_dimension: int = MAX_DIMENSION,
    deskew: bool = False,
) -> PreparedImage:
    """Prepare a validated, size-safe PNG/JPEG payload for OCR.space submission.

    Never mutates the caller's source image. If the image cannot fit within
    ``max_upload_bytes`` without shrinking past readable bounds, raises
    ``OCRProviderUnavailableError`` (fallback-eligible) so the router can use
    local OCR instead of silently erasing small text.
    """
    if max_upload_bytes <= 0:
        raise OCRInvalidInputError("max_upload_bytes must be positive.")

    img, original_format, exif_transposed = _load_source_image(image_input)
    original_width, original_height = img.size
    rgb_img, alpha_flattened = _flatten_to_rgb(img)
    converted_from_webp = original_format == "WEBP"
    warnings: list[str] = []

    downscaled = False
    if max(rgb_img.size) > max_dimension:
        rgb_img = rgb_img.copy()
        rgb_img.thumbnail((max_dimension, max_dimension), Image.Resampling.LANCZOS)
        downscaled = True

    deskewed = False
    if deskew:
        import numpy as np
        from modules.ocr import _deskew_image

        before = np.asarray(rgb_img)
        after = _deskew_image(before)
        if after is not before and (
            after.shape != before.shape or not np.array_equal(after, before)
        ):
            rgb_img = Image.fromarray(after)
            deskewed = True

    stem = _normalize_stem(filename)

    # 1. Prefer lossless PNG when source was PNG or WEBP and fits comfortably under cap.
    if original_format in ("PNG", "WEBP"):
        png_bytes = _encode_png(rgb_img)
        if len(png_bytes) <= max_upload_bytes:
            return PreparedImage(
                data=png_bytes,
                filename=f"{stem}.png",
                content_type="image/png",
                submitted_format="PNG",
                submitted_width=rgb_img.width,
                submitted_height=rgb_img.height,
                original_format=original_format,
                original_width=original_width,
                original_height=original_height,
                size_bytes=len(png_bytes),
                exif_transposed=exif_transposed,
                converted_from_webp=converted_from_webp,
                alpha_flattened=alpha_flattened,
                downscaled=downscaled,
                deskewed=deskewed,
                jpeg_quality=None,
                warnings=tuple(warnings),
            )

    # 2. Try high-to-moderate JPEG quality steps at current resolution.
    for quality in JPEG_QUALITY_STEPS:
        jpg_bytes = _encode_jpeg(rgb_img, quality=quality)
        if len(jpg_bytes) <= max_upload_bytes:
            return PreparedImage(
                data=jpg_bytes,
                filename=f"{stem}.jpg",
                content_type="image/jpeg",
                submitted_format="JPEG",
                submitted_width=rgb_img.width,
                submitted_height=rgb_img.height,
                original_format=original_format,
                original_width=original_width,
                original_height=original_height,
                size_bytes=len(jpg_bytes),
                exif_transposed=exif_transposed,
                converted_from_webp=converted_from_webp,
                alpha_flattened=alpha_flattened,
                downscaled=downscaled,
                deskewed=deskewed,
                jpeg_quality=quality,
                warnings=tuple(warnings),
            )

    # 3. Bounded downscale steps while preserving a readable minimum resolution floor.
    current_max = max(rgb_img.size)
    for target_side in DOWNSCALE_MAX_SIDES:
        if target_side >= current_max or target_side < MIN_READABLE_MAX_SIDE:
            continue
        candidate = rgb_img.copy()
        candidate.thumbnail((target_side, target_side), Image.Resampling.LANCZOS)
        for quality in JPEG_QUALITY_STEPS:
            jpg_bytes = _encode_jpeg(candidate, quality=quality)
            if len(jpg_bytes) <= max_upload_bytes:
                warnings.append(
                    "Image was resized to fit cloud OCR size limits."
                )
                return PreparedImage(
                    data=jpg_bytes,
                    filename=f"{stem}.jpg",
                    content_type="image/jpeg",
                    submitted_format="JPEG",
                    submitted_width=candidate.width,
                    submitted_height=candidate.height,
                    original_format=original_format,
                    original_width=original_width,
                    original_height=original_height,
                    size_bytes=len(jpg_bytes),
                    exif_transposed=exif_transposed,
                    converted_from_webp=converted_from_webp,
                    alpha_flattened=alpha_flattened,
                    downscaled=True,
                    deskewed=deskewed,
                    jpeg_quality=quality,
                    warnings=tuple(warnings),
                )

    raise OCRProviderUnavailableError(
        "Image could not fit within cloud OCR upload size limits without losing small text. "
        "Use local OCR or take a closer photo."
    )
