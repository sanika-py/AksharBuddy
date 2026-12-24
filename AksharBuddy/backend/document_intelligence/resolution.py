"""Project native greyscale pixels directly into bounded recognition crops."""
from dataclasses import dataclass

import cv2
import numpy as np


@dataclass
class NativeSource:
    gray: np.ndarray
    matrix: np.ndarray
    ratio: float

    @classmethod
    def build(cls, native, preview, transform):
        h, w = preview.shape[:2]
        sy, sx = native.shape[0] / h, native.shape[1] / w
        matrix = transform.forward
        if matrix.shape == (2, 3):
            matrix = np.vstack([matrix, [0., 0., 1.]])
        return cls(native, matrix @ np.diag([1/sx, 1/sy, 1.]), min(sx, sy))

    def crop(self, fallback, x, y):
        h, w = fallback.shape
        factor = min(self.ratio, 3., (3_000_000 / (h*w)) ** .5)
        if factor < 1.1:
            return fallback, 1.
        local = np.array([[factor, 0, -x*factor], [0, factor, -y*factor], [0, 0, 1.]])
        crop = cv2.warpPerspective(self.gray, local @ self.matrix,
                                   (round(w*factor), round(h*factor)),
                                   flags=cv2.INTER_CUBIC, borderValue=255)
        return crop, factor
