"""Frame sources. Each yields BGR frames and raises when the stream breaks."""

import glob
import os
import time

import cv2
import numpy as np

# 1280x800 is the full D455 colour sensor. The small mode also works on USB 2.
MODES = ((1280, 800, 15), (1280, 800, 10), (1280, 800, 5), (1280, 720, 15), (1280, 720, 5), (640, 480, 15))


def disable_usb_autosuspend():
    for product in glob.glob("/sys/bus/usb/devices/*/product"):
        try:
            with open(product, encoding="utf-8") as f:
                if "RealSense" not in f.read():
                    continue
            with open(os.path.join(os.path.dirname(product), "power/control"), "w", encoding="utf-8") as f:
                f.write("on")
        except OSError as exc:
            print(f"[camera] could not disable USB autosuspend: {exc}")


def slider_to_exposure(value, gain_min, gain_max):
    """Map the 0..100 slider to (exposure in 100 us units, gain).

    Up to 80 only the exposure time grows (0.2 to 66 ms, what 15 fps allows);
    the noisier gain is raised above that.
    """
    low_gain = min(gain_max, max(gain_min, 16))
    exposure = round(2 * 330 ** (min(value, 80) / 80))
    gain = low_gain + (gain_max - low_gain) * max(0, value - 80) / 20
    return exposure, round(gain)


def apply_exposure(rs, sensor, settings, width, height):
    """Raises RuntimeError when the camera refuses."""
    if not settings["auto"]:
        limits = sensor.get_option_range(rs.option.gain)
        exposure, gain = slider_to_exposure(settings["value"], limits.min, limits.max)
        sensor.set_option(rs.option.enable_auto_exposure, 0)
        sensor.set_option(rs.option.exposure, exposure)
        sensor.set_option(rs.option.gain, gain)
        return
    sensor.set_option(rs.option.enable_auto_exposure, 1)
    # Meter on the tank only, otherwise a dark room makes the tank burn out.
    x0, y0, x1, y1 = settings["tank"] or (0, 0, 1, 1)
    roi = rs.region_of_interest()
    roi.min_x, roi.min_y = int(x0 * (width - 1)), int(y0 * (height - 1))
    roi.max_x, roi.max_y = int(x1 * (width - 1)), int(y1 * (height - 1))
    sensor.as_roi_sensor().set_region_of_interest(roi)


def realsense_frames(get_settings, report):
    import pyrealsense2 as rs

    disable_usb_autosuspend()
    ctx = rs.context()
    if len(ctx.query_devices()) == 0:
        raise RuntimeError("RealSense kamera nije pronađena na USB-u")

    pipeline = rs.pipeline(ctx)
    serial = os.getenv("REALSENSE_SERIAL", "").strip()
    for width, height, fps in MODES:
        config = rs.config()
        if serial:
            config.enable_device(serial)
        config.enable_stream(rs.stream.color, width, height, rs.format.bgr8, fps)
        if config.can_resolve(rs.pipeline_wrapper(pipeline)):
            break
    else:
        raise RuntimeError("Kamera ne nudi nijedan podržani način rada")

    profile = pipeline.start(config)
    print(f"[camera] streaming {width}x{height}@{fps}")
    sensor = profile.get_device().first_color_sensor()
    applied, attempts, count = None, 0, 0
    try:
        while True:
            count += 1
            wanted = get_settings()
            # The metering region is refused during the first frames, so wait and retry.
            if wanted != applied and count % 15 == 0:
                try:
                    apply_exposure(rs, sensor, wanted, width, height)
                    applied, attempts = wanted, 0
                    report(None)
                except RuntimeError as exc:
                    attempts += 1
                    if attempts >= 5:
                        print(f"[camera] exposure {wanted} refused: {exc}")
                        applied, attempts = wanted, 0
                        report("Kamera nije prihvatila ekspoziciju.")
            try:
                color = pipeline.wait_for_frames(5000).get_color_frame()
            except RuntimeError:
                # The stream was ours and stalled, so a reset disturbs nobody else.
                print("[camera] stream stalled, resetting the device")
                profile.get_device().hardware_reset()
                raise
            if color:
                yield np.asanyarray(color.get_data()).copy()
    finally:
        try:
            pipeline.stop()
        except RuntimeError:
            pass


def opencv_frames(source):
    """Video file (looped) or V4L2 device, for testing without a RealSense."""
    cap = cv2.VideoCapture(source)
    if not cap.isOpened():
        raise RuntimeError(f"Ne mogu otvoriti {source}")
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                ok, frame = cap.read()
                if not ok:
                    raise RuntimeError(f"Nema slike iz {source}")
            yield frame
            if os.path.isfile(source):
                time.sleep(1 / 15)
    finally:
        cap.release()


def open_frames(get_settings, report):
    """get_settings returns the exposure settings; report receives an error text or None."""
    source = os.getenv("AQUARIUM_SOURCE", "realsense")
    return realsense_frames(get_settings, report) if source == "realsense" else opencv_frames(source)
