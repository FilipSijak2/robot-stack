"""Finds a red betta by colour, preferring red things that move."""

import math
import os

import cv2
import numpy as np

WORK_WIDTH = 640
# Red that stays put this long (plants, heater light) loses most of its score.
STATIC_TAU_S = 1800.0


class FishDetector:
    def __init__(self):
        self.hue_low_max = int(os.getenv("FISH_HUE_LOW_MAX", "10"))
        self.hue_high_min = int(os.getenv("FISH_HUE_HIGH_MIN", "165"))
        self.sat_min = int(os.getenv("FISH_SAT_MIN", "110"))
        self.val_min = int(os.getenv("FISH_VAL_MIN", "50"))
        self.static = None
        self.last_ts = None
        self.last_center = None

    def _red_mask(self, small):
        hsv = cv2.cvtColor(cv2.GaussianBlur(small, (5, 5), 0), cv2.COLOR_BGR2HSV)
        low = cv2.inRange(hsv, (0, self.sat_min, self.val_min), (self.hue_low_max, 255, 255))
        high = cv2.inRange(hsv, (self.hue_high_min, self.sat_min, self.val_min), (179, 255, 255))
        mask = cv2.bitwise_or(low, high)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        return cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))

    def detect(self, frame, ts, tank=None, ignore=()):
        """Return the fish as a normalised [x0, y0, x1, y1] box, or None.

        tank and ignore use the same normalised box format. ts is in seconds.
        """
        h, w = frame.shape[:2]
        scale = WORK_WIDTH / w
        small = cv2.resize(frame, (WORK_WIDTH, round(h * scale)), interpolation=cv2.INTER_AREA)
        sh, sw = small.shape[:2]
        mask = self._red_mask(small)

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

        best, best_score = None, 0.0
        count, labels, stats, centers = cv2.connectedComponentsWithStats(mask)
        for i in range(1, count):
            x, y, bw, bh, area = stats[i]
            if area < 80 or area > 0.1 * sw * sh:
                continue
            novelty = 1.0 - float(self.static[labels == i].mean())
            score = math.sqrt(area) * (0.15 + novelty)
            if self.last_center is not None and math.dist(self.last_center, centers[i]) < 0.12 * sw:
                score *= 1.3
            if score > best_score:
                best_score = score
                best = (x, y, x + bw, y + bh, centers[i])

        if best is None:
            return None
        self.last_center = tuple(best[4])
        return [best[0] / sw, best[1] / sh, best[2] / sw, best[3] / sh]
