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


def realsense_frames():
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
    try:
        while True:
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


def open_frames():
    source = os.getenv("AQUARIUM_SOURCE", "realsense")
    return realsense_frames() if source == "realsense" else opencv_frames(source)
