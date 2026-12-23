"""Finds the betta by colour, staying with it while it rests."""

import math
import os

import cv2
import numpy as np

WORK_WIDTH = 640
# Fish colour that stays put this long (plants, wood) loses part of its score.
STATIC_TAU_S = 1800.0
# Beyond this many pixels a bigger blob is no better a candidate.
FULL_AREA = 400
# A blob longer than this share of the tank is wood, roots or a plant.
MAX_LENGTH = 0.35


def default_color():
    """Red. Hue is on OpenCV's 0..179 circle, so the range wraps around 0."""
    return {
        "hue_from": int(os.getenv("FISH_HUE_HIGH_MIN", "165")),
        "hue_to": int(os.getenv("FISH_HUE_LOW_MAX", "10")),
        "sat_min": int(os.getenv("FISH_SAT_MIN", "110")),
        "val_min": int(os.getenv("FISH_VAL_MIN", "50")),
    }


def to_work_hsv(frame):
    h, w = frame.shape[:2]
    small = cv2.resize(frame, (WORK_WIDTH, round(h * WORK_WIDTH / w)), interpolation=cv2.INTER_AREA)
    return cv2.cvtColor(cv2.GaussianBlur(small, (5, 5), 0), cv2.COLOR_BGR2HSV)


def color_mask(hsv, color):
    lo, hi, sat, val = (color[k] for k in ("hue_from", "hue_to", "sat_min", "val_min"))
    if lo <= hi:
        return cv2.inRange(hsv, (lo, sat, val), (hi, 255, 255))
    return cv2.bitwise_or(
        cv2.inRange(hsv, (0, sat, val), (hi, 255, 255)),
        cv2.inRange(hsv, (lo, sat, val), (179, 255, 255)),
    )


def learn_color(frame, x, y):
    """Learn the fish colour from a tap at normalised (x, y).

    Returns the colour and the normalised box of the area it was learned from.
    Raises ValueError with a message for the user when the tap is unusable.
    """
    hsv = to_work_hsv(frame)
    h, w = hsv.shape[:2]
    px, py = min(w - 1, int(x * w)), min(h - 1, int(y * h))
    seed = hsv[max(0, py - 2) : py + 3, max(0, px - 2) : px + 3].reshape(-1, 3).astype(int)
    # Averaging hues must respect the circle: 178 and 2 are neighbours.
    seed_hue = (int(seed[len(seed) // 2][0]) + np.median((seed[:, 0] - seed[len(seed) // 2][0] + 90) % 180 - 90)) % 180
    seed_sat, seed_val = np.median(seed[:, 1]), np.median(seed[:, 2])
    if seed_sat < 60 or seed_val < 35:
        raise ValueError("Tu nema dovoljno boje. Zumiraj i dodirni najcrveniji dio borca.")

    hue_diff = (hsv[:, :, 0].astype(int) - seed_hue + 90) % 180 - 90
    similar = (
        (np.abs(hue_diff) <= 12)
        & (hsv[:, :, 1] >= max(50, seed_sat - 80))
        & (hsv[:, :, 2] >= max(30, seed_val - 90))
    )
    # Only the patch connected to the tap, close to it.
    near = np.zeros(similar.shape, np.uint8)
    y0, x0 = max(0, py - 70), max(0, px - 70)
    near[y0 : py + 71, x0 : px + 71] = similar[y0 : py + 71, x0 : px + 71]
    _, labels, stats, _ = cv2.connectedComponentsWithStats(near)
    label = labels[py, px]
    if label == 0 or stats[label][4] < 20:
        raise ValueError("Premala površina. Zumiraj i dodirni sredinu borca.")
    region = labels == label

    lo, hi = np.percentile(hue_diff[region], [5, 95])
    color = {
        "hue_from": int(round(seed_hue + min(lo - 3, -6))) % 180,
        "hue_to": int(round(seed_hue + max(hi + 3, 6))) % 180,
        "sat_min": int(max(50, np.percentile(hsv[:, :, 1][region], 5) - 25)),
        "val_min": int(max(30, np.percentile(hsv[:, :, 2][region], 5) - 25)),
    }
    if (color_mask(hsv, color) > 0).mean() > 0.15:
        raise ValueError("Te boje ima posvuda na slici. Dodirni samog borca.")
    bx, by, bw, bh = stats[label][:4]
    return color, [float(v) for v in (bx / w, by / h, (bx + bw) / w, (by + bh) / h)]


class FishDetector:
    def __init__(self, color=None, position=None):
        """position: normalised (x, y) where the user pointed at the fish."""
        self.color = color or default_color()
        self.position = position
        # Once the user has pointed at the fish, hold on to that spot and barely
        # punish resting. Before that, movement is the best hint there is.
        self.stay_bonus, self.rest_score = (2.0, 0.5) if position else (1.3, 0.15)
        self.static = None
        self.last_ts = None
        self.last_center = None

    def _mask(self, hsv):
        mask = cv2.morphologyEx(color_mask(hsv, self.color), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        return cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))

    def detect(self, frame, ts, tank=None, ignore=()):
        """Return the fish as a normalised [x0, y0, x1, y1] box, or None.

        tank and ignore use the same normalised box format. ts is in seconds.
        """
        hsv = to_work_hsv(frame)
        sh, sw = hsv.shape[:2]
        mask = self._mask(hsv)

        def to_px(box):
            x0, y0, x1, y1 = box
            return round(x0 * sw), round(y0 * sh), round(x1 * sw), round(y1 * sh)

        if tank:
            x0, y0, x1, y1 = to_px(tank)
            inside = np.zeros_like(mask)
            inside[y0:y1, x0:x1] = mask[y0:y1, x0:x1]
            mask = inside
        for box in ignore:
            x0, y0, x1, y1 = to_px(box)
            mask[y0:y1, x0:x1] = 0

        red = (mask > 0).astype(np.float32)
        if self.static is None or self.static.shape != red.shape:
            self.static = np.zeros_like(red)
            self.last_ts = ts
        alpha = 1.0 - math.exp(-max(0.0, ts - self.last_ts) / STATIC_TAU_S)
        self.static += alpha * (red - self.static)
        self.last_ts = ts

        if self.position:
            self.last_center = (self.position[0] * sw, self.position[1] * sh)
            self.position = None
        hue_half = ((self.color["hue_to"] - self.color["hue_from"]) % 180) / 2 or 1
        hue_mid = self.color["hue_from"] + hue_half
        max_length = MAX_LENGTH * sw * (tank[2] - tank[0] if tank else 1.0)
        best, best_score = None, 0.0
        count, labels, stats, centers = cv2.connectedComponentsWithStats(mask)
        for i in range(1, count):
            x, y, bw, bh, area = stats[i]
            if area < 80 or area > 0.1 * sw * sh or max(bw, bh) > max_length:
                continue
            blob = labels == i
            novelty = 1.0 - float(self.static[blob].mean())
            # The fish is a compact, vivid patch; reddish roots are sparse and dull.
            _, sat, val = hsv[blob].mean(axis=0) / 255.0
            # The edge of the hue range is where orange wood sits.
            off = np.median(np.abs((hsv[:, :, 0][blob].astype(int) - hue_mid + 90) % 180 - 90))
            hue = 1.0 - 0.6 * min(1.0, off / hue_half)
            compact = area / (bw * bh)
            score = math.sqrt(min(area, FULL_AREA)) * compact * sat * math.sqrt(val) * hue * (self.rest_score + (1 - self.rest_score) * novelty)
            if self.last_center is not None:
                near = math.exp(-((math.dist(self.last_center, centers[i]) / (0.05 * sw)) ** 2))
                score *= 1 + (self.stay_bonus - 1) * near
            if score > best_score:
                best_score = score
                best = (x, y, x + bw, y + bh, centers[i])

        if best is None:
            return None
        self.last_center = tuple(best[4])
        return [best[0] / sw, best[1] / sh, best[2] / sw, best[3] / sh]
