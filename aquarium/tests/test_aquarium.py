import sys
import types
from pathlib import Path

import cv2
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "app"))

import camera
from detector import FishDetector, color_mask, learn_color, to_work_hsv
from enhance import merge_frames, zoom_crop
from server import parse_exposure, parse_zones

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


def test_small_vivid_fish_beats_sparse_dull_roots():
    img = tank((1000, 300))
    for i in range(12):  # reddish brown, larger than the fish in total
        cv2.line(img, (200 + i * 14, 450), (260 + i * 10, 620), (60, 85, 150), 8)
    assert center(FishDetector().detect(img, 0)) == pytest.approx((1000, 300), abs=5)


def test_resting_fish_stays_selected_after_tap():
    # Same red everywhere; the user pointed at the smaller blob, which never moves.
    d = FishDetector(position=(800 / 1280, 300 / 720))
    img = tank((800, 300), plant=(100, 500))
    for i in range(60):
        box = d.detect(img, i * 120.0)
    assert center(box) == pytest.approx((800, 300), abs=5)


def test_merge_removes_noise_but_not_motion():
    rng = np.random.default_rng(0)
    noisy = [np.clip(tank((x, 300)) + rng.normal(0, 8, (720, 1280, 3)), 0, 255).astype(np.uint8) for x in range(300, 1000, 100)]
    merged = merge_frames(noisy[-1], noisy[:-1])
    clean = tank((900, 300))
    assert cv2.PSNR(merged, clean) > cv2.PSNR(noisy[-1], clean) + 5
    assert merged[300, 900, 2] > 170  # fish is where it is now
    assert merged[300, 500, 2] < 90  # and left no ghost behind


@pytest.mark.parametrize("box", [[0, 0, 1, 1], [0.99, 0.99, 1, 1], [0.4, 0.4, 0.6, 0.6]])
def test_zoom_crop_bounds(box):
    picture, exact = zoom_crop([tank()] * 3, box, 5000)
    assert picture.shape[1] <= 1920 and picture.shape[0] > 0
    assert exact[0] <= box[0] and exact[2] >= box[2] - 1e-6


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


class FakeSensor:
    def __init__(self):
        self.options, self.roi = {}, None

    def get_option_range(self, _):
        return types.SimpleNamespace(min=0, max=128)

    def set_option(self, option, value):
        self.options[option] = value

    def as_roi_sensor(self):
        return self

    def set_region_of_interest(self, roi):
        self.roi = roi


def test_exposure_is_sent_to_the_camera():
    import pyrealsense2 as rs

    sensor = FakeSensor()
    camera.apply_exposure(rs, sensor, {"auto": True, "value": 50, "tank": [0.25, 0.5, 0.75, 1]}, 1280, 800)
    roi = sensor.roi
    assert sensor.options == {rs.option.enable_auto_exposure: 1}
    assert (roi.min_x, roi.min_y, roi.max_x, roi.max_y) == (319, 399, 959, 799)

    camera.apply_exposure(rs, sensor, {"auto": False, "value": 0, "tank": None}, 1280, 800)
    assert sensor.options[rs.option.enable_auto_exposure] == 0
    assert (sensor.options[rs.option.exposure], sensor.options[rs.option.gain]) == (2, 16)


def test_exposure_slider_only_gets_brighter():
    steps = [camera.slider_to_exposure(v, 0, 128) for v in range(101)]
    assert steps[-1] == (660, 128)
    assert all(a[0] <= b[0] and a[1] <= b[1] for a, b in zip(steps, steps[1:]))


@pytest.mark.parametrize("bad", [{}, {"auto": 1, "value": 5}, {"auto": True, "value": 101}, {"auto": True, "value": True}])
def test_rejects_bad_exposure(bad):
    with pytest.raises(ValueError):
        parse_exposure(bad)


@pytest.mark.parametrize("bad", [[], {"tank": [0, 0, 2, 1]}, {"tank": [0.5, 0, 0.1, 1]}, {"ignore": "x"}])
def test_rejects_bad_zones(bad):
    with pytest.raises(ValueError):
        parse_zones(bad)
