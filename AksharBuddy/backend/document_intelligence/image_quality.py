"""Image preparation, invertible geometry transforms, and gentle crop enhancement.

Keeps original RGB pixels, grayscale, and optional grid mask separate so
clean pages avoid destructive preprocessing and crop retries always work from
the original un-binarized pixels.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

import cv2
import numpy as np
from PIL import Image, ImageOps


MAX_PAGE_SIDE = 2400
BLANK_PAGE_STD = 5.0


@dataclass(frozen=True)
class AffineTransform:
    """Invertible 2x3 affine transform between source and working coordinates."""

    forward: np.ndarray  # shape (2, 3), float64
    inverse: np.ndarray  # shape (2, 3), float64
    angle_degrees: float = 0.0

    @classmethod
    def identity(cls) -> "AffineTransform":
        eye = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float64)
        return cls(forward=eye, inverse=eye.copy(), angle_degrees=0.0)

    @classmethod
    def from_matrix(cls, matrix: np.ndarray, angle_degrees: float = 0.0) -> "AffineTransform":
        fwd = np.asarray(matrix, dtype=np.float64).reshape(2, 3)
        inv = cv2.invertAffineTransform(fwd)
        return cls(forward=fwd, inverse=inv, angle_degrees=angle_degrees)

    def map_point_forward(self, x: float, y: float) -> tuple[float, float]:
        nx = float(self.forward[0, 0] * x + self.forward[0, 1] * y + self.forward[0, 2])
        ny = float(self.forward[1, 0] * x + self.forward[1, 1] * y + self.forward[1, 2])
        return nx, ny

    def map_point_inverse(self, x: float, y: float) -> tuple[float, float]:
        nx = float(self.inverse[0, 0] * x + self.inverse[0, 1] * y + self.inverse[0, 2])
        ny = float(self.inverse[1, 0] * x + self.inverse[1, 1] * y + self.inverse[1, 2])
        return nx, ny

    def map_box_forward(self, box: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
        return _map_box(box, self.map_point_forward)

    def map_box_inverse(self, box: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
        return _map_box(box, self.map_point_inverse)


def _map_box(
    box: tuple[int, int, int, int],
    fn,
) -> tuple[int, int, int, int]:
    left, top, width, height = box
    corners = [
        fn(float(left), float(top)),
        fn(float(left + width), float(top)),
        fn(float(left), float(top + height)),
        fn(float(left + width), float(top + height)),
    ]
    xs = [pt[0] for pt in corners]
    ys = [pt[1] for pt in corners]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    return (
        int(round(min_x)),
        int(round(min_y)),
        max(1, int(round(max_x - min_x))),
        max(1, int(round(max_y - min_y))),
    )


@dataclass
class PreparedPage:
    """Separated image views for recognition and selective crop retries."""

    original_rgb: np.ndarray
    working_rgb: np.ndarray
    gray: np.ndarray
    grid: dict[str, Any] | None
    ocr_gray: np.ndarray
    transform: AffineTransform
    is_blank: bool


def deskew_with_transform(image_rgb: np.ndarray) -> tuple[np.ndarray, AffineTransform]:
    """Conservative projection deskew returning both image and invertible transform."""
    gray = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2GRAY)
    if float(np.std(gray)) <= BLANK_PAGE_STD:
        return image_rgb, AffineTransform.identity()

    scale = min(1.0, 800.0 / max(gray.shape))
    small = cv2.resize(gray, None, fx=scale, fy=scale) if scale < 1.0 else gray
    _, ink = cv2.threshold(small, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    ratio = float(np.count_nonzero(ink)) / float(ink.size)
    if not 0.003 < ratio < 0.30:
        return image_rgb, AffineTransform.identity()

    h, w = ink.shape
    scores: list[float] = []
    for angle in range(-12, 13):
        mat = cv2.getRotationMatrix2D((w / 2.0, h / 2.0), angle, 1.0)
        rotated = cv2.warpAffine(ink, mat, (w, h), flags=cv2.INTER_NEAREST)
        projection = np.sum(rotated > 0, axis=1).astype(np.float64)
        scores.append(float(np.sum(projection ** 2)))

    best_idx = int(np.argmax(scores))
    angle = best_idx - 12
    # Dense schedules can lose every vertical divider at a one-degree
    # tilt. Require a family of long parallel lines before fine deskew.
    if abs(angle) < 2 and min(h, w) >= 160:
        def rule_count(degrees):
            rotation = cv2.getRotationMatrix2D((w / 2, h / 2), degrees, 1)
            view = cv2.warpAffine(small, rotation, (w, h), borderValue=255)
            rules = cv2.morphologyEx((view < 205).astype(np.uint8), cv2.MORPH_OPEN,
                                     np.ones((1, w // 12), np.uint8))
            active = rules.mean(axis=1) > .45
            return int(np.count_nonzero(active[1:] & ~active[:-1]))

        baseline = rule_count(0)
        count, tilt = max((rule_count(i / 4), i / 4) for i in (-6,-5,-4,-3,-2,2,3,4,5,6))
        if count >= max(8, baseline * 1.5):
            angle = tilt
            best_idx = None
    # Require strong confidence before rotating so clean pages stay untouched.
    if best_idx is not None and (abs(angle) < 2 or abs(angle) == 12 or scores[best_idx] < scores[12] * 1.30):
        return image_rgb, AffineTransform.identity()

    src_h, src_w = image_rgb.shape[:2]
    mat = cv2.getRotationMatrix2D((src_w / 2.0, src_h / 2.0), angle, 1.0)
    cosine, sine = abs(mat[0, 0]), abs(mat[0, 1])
    dst_w = int(src_h * sine + src_w * cosine)
    dst_h = int(src_h * cosine + src_w * sine)
    mat[0, 2] += dst_w / 2.0 - src_w / 2.0
    mat[1, 2] += dst_h / 2.0 - src_h / 2.0
    warped = cv2.warpAffine(
        image_rgb,
        mat,
        (dst_w, dst_h),
        flags=cv2.INTER_CUBIC,
        borderValue=(255, 255, 255),
    )
    return warped, AffineTransform.from_matrix(mat, angle_degrees=float(angle))


def prepare_page(image_input: Any, *, detect_grid_fn=None, remove_lines_fn=None) -> PreparedPage:
    """Decode, apply EXIF orientation, bound size, deskew conservatively, and keep views separate."""
    if isinstance(image_input, np.ndarray):
        image = Image.fromarray(image_input)
    elif isinstance(image_input, Image.Image):
        image = image_input
    else:
        image = Image.open(image_input)
        image.draft("RGB", (MAX_PAGE_SIDE, MAX_PAGE_SIDE))

    image = ImageOps.exif_transpose(image)
    image.thumbnail((MAX_PAGE_SIDE, MAX_PAGE_SIDE), Image.Resampling.LANCZOS)
    original_rgb = np.array(image.convert("RGB"))

    working_rgb, transform = deskew_with_transform(original_rgb)
    gray = cv2.cvtColor(working_rgb, cv2.COLOR_RGB2GRAY)
    is_blank = float(np.std(gray)) <= BLANK_PAGE_STD

    grid = None
    ocr_gray = gray
    if not is_blank and detect_grid_fn is not None:
        grid = detect_grid_fn(gray)
        if grid is not None and remove_lines_fn is not None:
            ocr_gray = remove_lines_fn(gray, grid)

    return PreparedPage(
        original_rgb=original_rgb,
        working_rgb=working_rgb,
        gray=gray,
        grid=grid,
        ocr_gray=ocr_gray,
        transform=transform,
        is_blank=is_blank,
    )


def enhance_uncertain_crop(crop_gray: np.ndarray) -> tuple[np.ndarray, float]:
    """Gentle contrast enhancement for uncertain crops preserving decimals, ₹, and matras.

    Returns ``(enhanced_crop, scale_factor)``. Never applies aggressive thin-line
    erosion or heavy denoising that destroys Devanagari matras or decimal points.
    """
    h, w = crop_gray.shape[:2]
    scale = 2.0 if min(h, w) < 120 else 1.0
    work = (
        cv2.resize(crop_gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        if scale > 1.0
        else crop_gray.copy()
    )
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    enhanced = clahe.apply(work)
    return enhanced, scale


def map_crop_detection_to_page(
    det: Mapping[str, Any],
    *,
    crop_left: int,
    crop_top: int,
    scale: float = 1.0,
) -> dict[str, Any]:
    """Map a detection box from crop coordinates back into page coordinates."""
    inv_scale = 1.0 / max(1e-6, float(scale))
    return {
        "text": str(det["text"]).strip(),
        "left": int(round(crop_left + int(det["left"]) * inv_scale)),
        "top": int(round(crop_top + int(det["top"]) * inv_scale)),
        "width": max(1, int(round(int(det["width"]) * inv_scale))),
        "height": max(1, int(round(int(det["height"]) * inv_scale))),
        "confidence": float(det.get("confidence", -1.0)),
        "lineKey": det.get("lineKey", (0, 0, 0)),
        "order": int(det.get("order", 0)),
    }
