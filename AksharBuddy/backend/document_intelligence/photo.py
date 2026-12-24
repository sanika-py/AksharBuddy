"""Conservative page geometry and illumination correction for offline OCR."""
import cv2
import numpy as np


def flatten_page(rgb):
    """Rectify a dominant convex sheet when the paper is brighter than its surround."""
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    h, w = gray.shape
    if min(h, w) < 150:
        return rgb, None
    rim = np.concatenate((gray[0], gray[-1], gray[:, 0], gray[:, -1]))
    outside = np.percentile(rim, 85)
    if np.median(gray) - outside < (18 if np.std(rim) < 5 else 32):
        return rgb, None
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    for level in (outside + 18, (outside + np.median(gray)) / 2):
        mask = (blurred > level).astype(np.uint8)
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if not contours:
            continue
        outline = max(contours, key=cv2.contourArea)
        corners = cv2.approxPolyDP(outline, .015*cv2.arcLength(outline, True), True)
        if len(corners) != 4 or not cv2.isContourConvex(corners):
            continue
        area = cv2.contourArea(corners)
        if not .50*w*h < area < .985*w*h:
            continue
        points = corners.reshape(4, 2).astype(np.float32)
        if (points < 2).any() or (points >= [w-2, h-2]).any():
            continue
        # Do not crop text or other substantial bright regions off the page.
        cv2.fillConvexPoly(mask, corners, 0)
        if mask.mean() > .012:
            continue
        sums = points.sum(axis=1)
        diff = points[:, 0] - points[:, 1]
        src = points[[sums.argmin(), diff.argmax(), sums.argmax(), diff.argmin()]]
        sides = np.linalg.norm(src-np.roll(src, -1, axis=0), axis=1)
        if any(min(pair) < .65*max(pair) for pair in (sides[::2], sides[1::2])) or min(sides) < 90:
            continue
        width, height = [int(max(s)) for s in (sides[::2], sides[1::2])]
        dst = np.float32([[0, 0], [width-1, 0], [width-1, height-1], [0, height-1]])
        matrix = cv2.getPerspectiveTransform(src, dst)
        flat = cv2.warpPerspective(rgb, matrix, (width, height), flags=cv2.INTER_CUBIC)
        # Interpolation at the detected contour can retain a dark hairline.
        cv2.rectangle(flat, (0, 0), (width-1, height-1), (255,255,255), 3)
        return flat, matrix
    return rgb, None


def normalize_light(gray):
    """Estimate paper brightness on a reduced image, preserving dark text."""
    h, w = gray.shape
    if min(h, w) < 100 or np.median(gray) < 125:
        return gray
    small = cv2.resize(gray, (max(20,w//5), max(20,h//5)), interpolation=cv2.INTER_AREA)
    paper = cv2.morphologyEx(small, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))
    paper = cv2.GaussianBlur(paper, (15, 15), 0)
    low, high = np.percentile(paper, (8, 92))
    if high-low < 17 or low < 80:
        return gray
    background = cv2.resize(paper, (w,h))
    return cv2.divide(gray, np.maximum(background, 80), scale=248)


def suppress_patterns(gray):
    """Suppress repetitive border ornaments and tightly packed barcode strokes."""
    h, w = gray.shape
    if min(h, w) < 200:
        return gray
    ink = (gray < 170).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(ink)
    if count > 40000:
        return gray
    drop = np.zeros(count, dtype=bool)
    for side in (0, 1):
        candidates = []
        for idx, (x, y, a, b, pixels) in enumerate(stats[1:].tolist(), 1):
            if not (w*.012 < a < w*.10 and .82 < a/b < 1.22 and .07 < pixels/(a*b) < .65):
                continue
            if (x+a < w*.16 if not side else x > w*.84):
                candidates.append((idx, x, y, a))
        if len(candidates) < 6:
            continue
        ids, xs, ys, sizes = np.array(candidates).T
        if (np.ptp(ys) > h*.58 and np.ptp(xs) < .3*np.median(sizes)
                and sizes.std() < .15*sizes.mean()
                and np.std(np.diff(sorted(ys))) < .3*np.median(sizes)):
            drop[ids] = True
    # Long parallel strokes with nearly identical top and bottom boundaries.
    bars = [i for i, (x,y,a,b,_) in enumerate(stats[1:].tolist(), 1)
            if b >= max(24, h*.045) and b > 9*a]
    if len(bars) >= 12:
        # Exclude unrelated tall characters above the repeated pattern.
        typical = np.median(stats[bars, 3])
        bars = [i for i in bars if abs(stats[i, 3]-typical) < .10*typical]
    if len(bars) >= 12:
        centers = stats[bars, 1] + stats[bars, 3] / 2
        middle = np.median(centers)
        tolerance = .09*np.median(stats[bars, 3])
        bars = [i for i, center in zip(bars, centers)
                if abs(center-middle) < tolerance]
    if len(bars) >= 12:
        xs, ys, widths, heights, _ = stats[bars].T
        if (np.ptp(xs) >= .15*w and np.ptp(ys) < .1*np.median(heights)
                and np.ptp(heights) < .15*np.median(heights)
                and np.median(np.diff(sorted(xs))) < .22*np.median(heights)):
            y0, y1 = min(ys), max(ys+heights)
            x0, x1 = min(xs), max(xs+widths)
            if np.max(np.diff(sorted(xs))) < np.median(heights):
                gray = gray.copy()
                gray[max(0,y0-2):y1+2,max(0,x0-2):x1+2] = 255
    if not drop.any():
        return gray
    view = gray.copy()
    erase = cv2.dilate(drop[labels].astype(np.uint8), np.ones((3,3), np.uint8))
    view[erase > 0] = 255
    return view


def article_under_rule(gray):
    """Identify open gutters below a spanning headline and separator."""
    h, w = gray.shape
    if min(h,w) < 240:
        return None
    ink = gray < 184
    rules = np.flatnonzero((gray[:h//3] < 210).mean(axis=1) > .61)
    if not len(rules) or not ink[:max(0, rules[0]-3)].any():
        return None
    top = int(rules[-1])+3
    body = ink[top:]
    gaps = body.mean(axis=0) < .007
    runs = np.flatnonzero(np.diff(np.r_[0, gaps, 0])).reshape(-1, 2)
    cuts = [int((a+b)//2) for a,b in runs if a > w*.10 and b < w*.90 and b-a > .028*w]
    edges = [0, *cuts, w]
    if not 1 <= len(cuts) <= 5 or min(np.diff(edges)) < .12*w:
        return None
    for a,b in zip(edges,edges[1:]):
        band = body[:, a:b]
        active = band.mean(axis=1) > .025
        if (band.any(axis=0).mean() < .24 or active.mean() < .10
                or np.count_nonzero(active[1:] & ~active[:-1]) < 3):
            return None
    return {"columnCuts":edges, "bodyTop":top}

def small_print_scale(gray):
    """Use measured component height for large canvases with fine print."""
    h, w = gray.shape
    if not 900 <= max(h, w) <= 1450:
        return 1
    _, _, stats, _ = cv2.connectedComponentsWithStats((gray < 155).astype(np.uint8))
    widths, heights = stats[1:, 2:4].T
    letters = heights[(heights >= 6) & (widths >= 2) & (widths < heights*2)]
    return 2 if len(letters) >= 24 and np.median(letters) < 15 else 1


def edge_sheet(rgb):
    """Second hypothesis for coloured desks or small receipts. Verify with OCR."""
    h, w = rgb.shape[:2]
    if min(h, w) < 240:
        return None
    scale = min(1., 1200 / max(w, h))
    small = cv2.resize(rgb, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(small, cv2.COLOR_RGB2GRAY)
    edges = cv2.Canny(cv2.GaussianBlur(gray, (7, 7), 0), 15, 45)
    mask = cv2.dilate(edges, np.ones((5, 5), np.uint8))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    c = max(contours, key=cv2.contourArea)
    poly = cv2.approxPolyDP(c, .025*cv2.arcLength(c, True), True)
    if len(poly) != 4 or not cv2.isContourConvex(poly) or not .16 < cv2.contourArea(poly)/gray.size < .94:
        return None
    points = poly.reshape(4, 2).astype(np.float32) / scale
    if (points < 2).any() or (points >= [w-2, h-2]).any():
        return None
    # Reject insets surrounded by substantial text or fine edges.
    cv2.fillConvexPoly(edges, poly, 0)
    if np.count_nonzero(edges) > .012 * edges.size:
        return None
    sums, diff = points.sum(axis=1), points[:, 0] - points[:, 1]
    src = points[[sums.argmin(), diff.argmax(), sums.argmax(), diff.argmin()]]
    sides = np.linalg.norm(src - np.roll(src, -1, axis=0), axis=1)
    if min(sides) < 130 or any(min(pair) < .6*max(pair) for pair in (sides[::2], sides[1::2])):
        return None
    a, b = [int(max(pair)) for pair in (sides[::2], sides[1::2])]
    dst = np.float32([[0, 0], [a-1, 0], [a-1, b-1], [0, b-1]])
    return cv2.getPerspectiveTransform(src, dst), (a, b)
