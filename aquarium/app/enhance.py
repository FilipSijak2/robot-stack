"""Sharper zoom: merges recent frames to remove noise, then upscales the crop."""

import cv2
import numpy as np

MAX_WIDTH = 1920
MAX_UPSCALE = 4
# Limits the work per picture: small crops merge many frames, large ones few.
MAX_PIXELS = 2_400_000


def merge_frames(current, previous):
    """Average the frames where they agree; where something moved, keep the current one."""
    total = current.astype(np.float32)
    count = np.ones(current.shape[:2], np.float32)
    for frame in previous:
        diff = cv2.blur(cv2.absdiff(current, frame), (5, 5)).max(axis=2).astype(np.float32)
        # Most of the picture stands still, so the median difference is the noise level.
        noise = max(2.0, float(np.median(diff)))
        weight = np.clip((3.0 * noise - diff) / (1.5 * noise), 0.0, 1.0)
        total += frame * weight[:, :, None]
        count += weight
    return np.clip(total / count[:, :, None] + 0.5, 0, 255).astype(np.uint8)


def zoom_crop(frames, box, width):
    """Return (picture, exact normalised box) for the newest of frames, at about width pixels."""
    h, w = frames[-1].shape[:2]
    x0, y0 = int(box[0] * w), int(box[1] * h)
    x1, y1 = min(w, int(np.ceil(box[2] * w))), min(h, int(np.ceil(box[3] * h)))
    x1, y1 = max(x1, x0 + 1), max(y1, y0 + 1)
    use = max(2, MAX_PIXELS // ((x1 - x0) * (y1 - y0)))
    crops = [f[y0:y1, x0:x1] for f in frames[-use:] if f.shape == frames[-1].shape]
    picture = merge_frames(crops[-1], crops[:-1])
    scale = min(width, MAX_WIDTH) / (x1 - x0)
    scale = min(MAX_UPSCALE, max(1.0, scale), 4 * MAX_WIDTH / (y1 - y0))
    if scale > 1.0:
        size = (round((x1 - x0) * scale), round((y1 - y0) * scale))
        picture = cv2.resize(picture, size, interpolation=cv2.INTER_CUBIC)
    soft = cv2.GaussianBlur(picture, (0, 0), 1.1 * scale)
    picture = cv2.addWeighted(picture, 1.7, soft, -0.7, 0)
    return picture, [x0 / w, y0 / h, x1 / w, y1 / h]
