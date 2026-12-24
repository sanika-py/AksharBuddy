"""Evidence-based alternatives for poorly recognized pages. No document vocabulary."""
import cv2
import numpy as np
from .photo import edge_sheet


def evidence(words):
    return sum(min(20, sum(c.isalnum() for c in word["text"]))
               * max(0., float(word.get("confidence", 0)) - 50) / 50
               for word in words)


def preferable(original, alternative):
    # Require a clear gain, and retain high-confidence numeric fields.
    from collections import Counter
    import re

    def digits(items):
        return Counter(n for word in items if float(word.get("confidence", 0)) >= 85
                       for n in re.findall(r"\d+", word["text"]))

    return (evidence(alternative) > 1.12 * evidence(original) + 6
            and not (digits(original) - digits(alternative)))


def hypotheses(page, words):
    if page.grid or page.is_blank:
        return
    gray = page.gray
    h, w = gray.shape
    if min(h, w) < 200:
        return
    useful = sum(float(d.get("confidence", -1)) >= 70 for d in words)
    if useful > 12 and useful > .65 * len(words):
        return
    # Try an alternate sheet only when the first detector did not rectify.
    if page.transform.forward.shape == (2, 3):
        sheet = edge_sheet(page.original_rgb)
        if sheet is not None:
            yield sheet
    if useful > 10 or min(h, w) < 300:
        return
    dx = np.abs(cv2.Sobel(gray, cv2.CV_32F, 1, 0)).mean()
    dy = np.abs(cv2.Sobel(gray, cv2.CV_32F, 0, 1)).mean()
    if dx > 1.23 * dy:
        yield np.float64([[0, 1, 0], [-1, 0, w-1], [0, 0, 1]]), (h, w)
        yield np.float64([[0, -1, h-1], [1, 0, 0], [0, 0, 1]]), (h, w)
