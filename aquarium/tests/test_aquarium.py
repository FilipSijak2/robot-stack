import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "app"))

from detector import FishDetector, color_mask, learn_color, to_work_hsv
from server import parse_zones

RED, PLANT = (40, 30, 200), (30, 20, 190)


def tank(fish=None, plant=None):
    img = np.full((720, 1280, 3), (90, 110, 60), np.uint8)
    if plant:
        cv2.rectangle(img, plant, (plant[0] + 70, plant[1] + 70), PLANT, -1)
    if fish:
        cv2.ellipse(img, fish, (45, 18), 0, 0, 360, RED, -1)
    return img


def center(box):
    return (box[0] + box[2]) / 2 * 1280, (box[1] + box[3]) / 2 * 720


def test_finds_fish():
    assert center(FishDetector().detect(tank((800, 300)), 0)) == pytest.approx((800, 300), abs=5)


def test_empty_tank():
    assert FishDetector().detect(tank(), 0) is None


def test_moving_fish_beats_larger_static_plant():
    d = FishDetector()
    for i in range(300):
        x = 500 + (i * 37) % 600
        box = d.detect(tank((x, 300), plant=(100, 500)), i * 12.0)
    assert center(box) == pytest.approx((x, 300), abs=5)


def test_resting_fish_is_still_found():
    d = FishDetector()
    for i in range(60):
        box = d.detect(tank((800, 300)), i * 300.0)
    assert box is not None


def test_zones():
    d = FishDetector()
    img = tank((800, 300))
    assert d.detect(img, 0, tank=[0, 0, 0.5, 1]) is None
    assert d.detect(img, 1, ignore=[[0.5, 0.2, 0.8, 0.6]]) is None
    assert d.detect(img, 2, tank=[0.5, 0, 1, 1]) is not None


def test_learns_colour_from_tap():
    img = tank((800, 300), plant=(100, 500))
    img[:] = np.where(img == RED, (150, 40, 120), img)  # purple fish, red plant
    assert FishDetector().detect(tank(), 0) is None
    color, box = learn_color(img, 800 / 1280, 300 / 720)
    assert center(box) == pytest.approx((800, 300), abs=5)
    assert center(FishDetector(color).detect(img, 0)) == pytest.approx((800, 300), abs=5)


def test_learned_red_wraps_around_zero():
    color, _ = learn_color(tank((800, 300)), 800 / 1280, 300 / 720)
    mask = color_mask(to_work_hsv(tank((800, 300))), color)
    assert 0 < (mask > 0).mean() < 0.02


@pytest.mark.parametrize("fill", [(120, 120, 120), (5, 5, 20), (90, 180, 60)])
def test_rejects_tap_on_grey_dark_or_background(fill):
    with pytest.raises(ValueError):
        learn_color(np.full((800, 1280, 3), fill, np.uint8), 0.5, 0.5)


@pytest.mark.parametrize("bad", [[], {"tank": [0, 0, 2, 1]}, {"tank": [0.5, 0, 0.1, 1]}, {"ignore": "x"}])
def test_rejects_bad_zones(bad):
    with pytest.raises(ValueError):
        parse_zones(bad)
