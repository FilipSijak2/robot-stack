"""Aquarium camera: phone-friendly web page with red betta detection."""

import base64
import hmac
import json
import os
import signal
import sys
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import cv2
from camera import open_frames
from detector import FishDetector, learn_color
from enhance import zoom_crop

PORT = 8090
DATA_DIR = Path(os.getenv("AQUARIUM_DATA", "/data"))
ZONES_FILE = DATA_DIR / "zones.json"
COLOR_FILE = DATA_DIR / "color.json"
EXPOSURE_FILE = DATA_DIR / "exposure.json"
LAST_PHOTO = DATA_DIR / "last_fish.jpg"
LAST_SEEN = DATA_DIR / "last_seen.json"
PASSWORD = os.getenv("AQUARIUM_PASSWORD", "")
INDEX = (Path(__file__).parent / "index.html").read_bytes()

DETECT_INTERVAL_S = 0.5
PHOTO_INTERVAL_S = 60.0
FRAME_STALE_S = 15.0
# The camera thread reconnects by itself; this is for when it hangs in the driver.
WATCHDOG_S = 180.0
DARK_LEVEL = 18
MAX_IGNORE = 20
ZOOM_FRAMES = 8  # about half a second
# The camera delivers 4:2:2 colour. JPEG's default 4:2:0 would halve it again,
# which smears saturated red in particular.
JPEG_BEST = [
    cv2.IMWRITE_JPEG_QUALITY,
    95,
    cv2.IMWRITE_JPEG_SAMPLING_FACTOR,
    cv2.IMWRITE_JPEG_SAMPLING_FACTOR_422,
]
JPEG_SMALL = [cv2.IMWRITE_JPEG_QUALITY, 70]


def valid_box(box):
    return (
        isinstance(box, list)
        and len(box) == 4
        and all(isinstance(v, (int, float)) and 0 <= v <= 1 for v in box)
        and box[2] - box[0] > 0.005
        and box[3] - box[1] > 0.005
    )


def parse_zones(data):
    if not isinstance(data, dict):
        raise ValueError("zones must be an object")
    tank, ignore = data.get("tank"), data.get("ignore", [])
    if tank is not None and not valid_box(tank):
        raise ValueError("invalid tank")
    if not isinstance(ignore, list) or len(ignore) > MAX_IGNORE or not all(map(valid_box, ignore)):
        raise ValueError("invalid ignore list")
    return {"tank": tank, "ignore": ignore}


def parse_color(data):
    keys = {"hue_from": 179, "hue_to": 179, "sat_min": 255, "val_min": 255}
    if set(data) != set(keys) or not all(isinstance(data[k], int) and 0 <= data[k] <= top for k, top in keys.items()):
        raise ValueError("invalid color")
    return data


def parse_exposure(data):
    if (
        set(data) != {"auto", "value"}
        or not isinstance(data["auto"], bool)
        or type(data["value"]) is not int
        or not 0 <= data["value"] <= 100
    ):
        raise ValueError("invalid exposure")
    return data


def parse_last_seen(data):
    x, y = data["position"]
    return {"time": float(data["time"]), "position": (float(x), float(y))}


def write_atomic(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def load_json(path, parse, default):
    try:
        return parse(json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return default
    except (ValueError, TypeError, OSError) as exc:
        print(f"[server] ignoring {path}: {exc}")
        return default


class Monitor:
    def __init__(self):
        self.lock = threading.Lock()
        self.frame = None
        self.recent = deque(maxlen=ZOOM_FRAMES)
        self.frame_ts = 0.0  # monotonic
        self.alive_ts = time.monotonic()
        self.error = "Kamera se pokreće"
        self.box = None
        self.box_ts = 0.0  # monotonic
        self.dark = False
        self.brightness = 0.0
        self.photo_ts = -PHOTO_INTERVAL_S  # monotonic
        seen = load_json(LAST_SEEN, parse_last_seen, None)
        self.last_seen = seen["time"] if seen else None  # wall clock
        # Where to look first after a restart or after the user pointed at the fish.
        self.position = seen["position"] if seen else None
        self.zones = load_json(ZONES_FILE, parse_zones, {"tank": None, "ignore": []})
        self.color = load_json(COLOR_FILE, parse_color, None)  # None: default red
        self.exposure = load_json(EXPOSURE_FILE, parse_exposure, {"auto": True, "value": 50})
        self.exposure_error = None
        self.frozen = None
        self.frozen_id = 0

    def camera_settings(self):
        with self.lock:
            # The tank only matters for automatic metering.
            return {**self.exposure, "tank": self.zones["tank"] if self.exposure["auto"] else None}

    def set_exposure_error(self, text):
        with self.lock:
            self.exposure_error = text

    def set_exposure(self, exposure):
        write_atomic(EXPOSURE_FILE, json.dumps(exposure).encode())
        with self.lock:
            self.exposure = exposure

    def capture_loop(self):
        while True:
            self.alive_ts = time.monotonic()
            frames = None
            try:
                frames = open_frames(self.camera_settings, self.set_exposure_error)
                for frame in frames:
                    now = time.monotonic()
                    with self.lock:
                        self.frame, self.frame_ts, self.error = frame, now, None
                        self.recent.append(frame)
                    self.alive_ts = now
            except Exception as exc:  # any driver error means: reconnect
                print(f"[camera] {type(exc).__name__}: {exc}")
                with self.lock:
                    self.error = str(exc)
            finally:
                if frames is not None:
                    frames.close()
            time.sleep(5)

    def detect_loop(self):
        def new_detector():
            # A position is only trusted together with a colour the user confirmed.
            return FishDetector(self.color, self.position if self.color else None)

        detector, color = new_detector(), self.color
        hits, seen_frame_ts = 0, 0.0
        while True:
            time.sleep(DETECT_INTERVAL_S)
            with self.lock:
                frame, frame_ts, zones, new_color = self.frame, self.frame_ts, self.zones, self.color
            if frame is None or frame_ts == seen_frame_ts:
                continue
            seen_frame_ts = frame_ts
            if new_color is not color:
                detector, color, hits = new_detector(), new_color, 0
            try:
                brightness = float(frame[::8, ::8].mean())
                dark = brightness < DARK_LEVEL
                box = None if dark else detector.detect(frame, frame_ts, zones["tank"], zones["ignore"])
                hits = hits + 1 if box else 0
                with self.lock:
                    if zones is not self.zones or color is not self.color:  # changed meanwhile: result is outdated
                        hits = 0
                        continue
                    self.dark, self.brightness = dark, brightness
                    if hits >= 2:  # a single frame is often just a reflection
                        self.box, self.box_ts, self.last_seen = box, frame_ts, time.time()
                        self.position = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
                if hits >= 2 and frame_ts - self.photo_ts >= PHOTO_INTERVAL_S:
                    self.photo_ts = frame_ts
                    self.save_photo(frame, box)
            except Exception as exc:  # detection must never take the live view down
                print(f"[detector] {type(exc).__name__}: {exc}")

    def save_photo(self, frame, box):
        h, w = frame.shape[:2]
        cx, cy = (box[0] + box[2]) / 2 * w, (box[1] + box[3]) / 2 * h
        half = max((box[2] - box[0]) * w, (box[3] - box[1]) * h, 100)
        x0, y0 = max(0, int(cx - half)), max(0, int(cy - half))
        crop = frame[y0 : int(cy + half), x0 : int(cx + half)]
        ok, jpg = cv2.imencode(".jpg", crop, JPEG_BEST)
        if ok:
            write_atomic(LAST_PHOTO, jpg.tobytes())
            seen = {"time": time.time(), "position": [cx / w, cy / h]}
            write_atomic(LAST_SEEN, json.dumps(seen).encode())

    def watchdog_loop(self):
        while True:
            time.sleep(10)
            if time.monotonic() - self.alive_ts > WATCHDOG_S:
                print("[watchdog] camera thread is stuck, restarting the container")
                sys.stdout.flush()
                os._exit(1)

    def online(self):
        return self.frame is not None and time.monotonic() - self.frame_ts < FRAME_STALE_S

    def status(self):
        with self.lock:
            now = time.monotonic()
            online = self.online()
            visible = online and self.box is not None and now - self.box_ts < 3
            return {
                "online": online,
                "error": None if online else self.error or "Slika kasni",
                "dark": self.dark,
                "visible": visible,
                "box": self.box if visible else None,
                "seen_ago": None if self.last_seen is None else max(0, time.time() - self.last_seen),
                "zones": self.zones,
                "exposure": self.exposure,
                "exposure_error": self.exposure_error,
                "color_learned": self.color is not None,
            }

    def metrics(self):
        """Prometheus text format. Values that are unknown right now are left out."""
        with self.lock:
            online = self.online()
            box = self.box if online and time.monotonic() - self.box_ts < 3 else None
            values = {"camera_online": int(online)}
            if online:
                values["fish_visible"] = int(box is not None)
                values["brightness_ratio"] = round(self.brightness / 255, 4)
            if box:
                _, top, _, bottom = self.zones["tank"] or (0, 0, 1, 1)
                height = (bottom - (box[1] + box[3]) / 2) / (bottom - top)
                values["fish_height_ratio"] = round(min(1.0, max(0.0, height)), 4)
            if self.last_seen is not None:
                values["fish_last_seen_timestamp_seconds"] = round(self.last_seen, 1)
        return "".join(f"# TYPE aquarium_{k} gauge\naquarium_{k} {v}\n" for k, v in values.items())

    def freeze(self):
        """Keep the current frame, so a tap refers to the picture the user saw."""
        with self.lock:
            if not self.online():
                return None, 0
            self.frozen = self.frame
            self.frozen_id += 1
            return self.frozen, self.frozen_id

    def live(self):
        with self.lock:
            return self.frame if self.online() else None

    def zoom(self, box, width):
        with self.lock:
            frames = list(self.recent) if self.online() else []
        if not frames:
            return None, None
        picture, exact = zoom_crop(frames, box, width)
        ok, jpg = cv2.imencode(".jpg", picture, [cv2.IMWRITE_JPEG_QUALITY, 90])
        return (jpg.tobytes(), exact) if ok else (None, None)

    @staticmethod
    def jpeg(frame, hd):
        if not hd and frame.shape[1] > 640:
            height = round(frame.shape[0] * 640 / frame.shape[1])
            frame = cv2.resize(frame, (640, height), interpolation=cv2.INTER_AREA)
        ok, jpg = cv2.imencode(".jpg", frame, JPEG_BEST if hd else JPEG_SMALL)
        return jpg.tobytes() if ok else None

    def set_zones(self, zones):
        write_atomic(ZONES_FILE, json.dumps(zones).encode())
        with self.lock:
            self.zones = zones
        self.forget_sightings()

    def learn(self, frozen_id, x, y):
        with self.lock:
            frame = self.frozen if frozen_id == self.frozen_id else None
        if frame is None:
            raise ValueError("Slika je zastarjela. Pokušaj ponovno.")
        color, box = learn_color(frame, x, y)
        write_atomic(COLOR_FILE, json.dumps(color).encode())
        self.forget_sightings()
        with self.lock:
            self.position = (x, y)
            self.color = color
        print(f"[server] learned colour {color}")
        return box

    def reset_color(self):
        COLOR_FILE.unlink(missing_ok=True)
        with self.lock:
            self.color = None
        self.forget_sightings()

    def forget_sightings(self):
        with self.lock:
            # Earlier sightings may have been the very thing now marked as not a fish.
            self.box = self.last_seen = self.position = None
            self.photo_ts = -PHOTO_INTERVAL_S
        LAST_PHOTO.unlink(missing_ok=True)
        LAST_SEEN.unlink(missing_ok=True)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 30
    monitor = None

    def log_message(self, *args):
        pass

    def reply(self, code, body=b"", ctype="application/json", headers=()):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for name, value in headers:
            self.send_header(name, value)
        try:
            self.end_headers()
            self.wfile.write(body)
        except ConnectionError:  # the phone left in the middle of a picture
            self.close_connection = True

    def authorized(self):
        if not PASSWORD:
            return True
        scheme, _, value = self.headers.get("Authorization", "").partition(" ")
        if scheme.lower() == "basic":
            try:
                given = base64.b64decode(value).partition(b":")[2]
                if hmac.compare_digest(given, PASSWORD.encode()):
                    return True
            except ValueError:
                pass
        self.close_connection = True
        self.reply(401, b"{}", headers=[("WWW-Authenticate", 'Basic realm="Akvarij"')])
        return False

    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/healthz":
            self.reply(200 if self.monitor.online() else 503, b"{}")
            return
        if url.path == "/metrics":  # numbers only, no login so Prometheus can read it
            self.reply(200, self.monitor.metrics().encode(), "text/plain; version=0.0.4")
            return
        if not self.authorized():
            return
        if url.path == "/grafana":
            host = urlparse(f"//{self.headers.get('Host', '')}").hostname or "localhost"
            self.reply(302, headers=[("Location", f"http://{host}:{os.getenv('GRAFANA_PORT', '3001')}/")])
        elif url.path == "/":
            self.reply(200, INDEX, "text/html; charset=utf-8")
        elif url.path == "/status":
            self.reply(200, json.dumps(self.monitor.status()).encode())
        elif url.path == "/frame.jpg":
            query = parse_qs(url.query)
            headers = []
            if query.get("freeze") == ["1"]:
                frame, frozen_id = self.monitor.freeze()
                headers = [("X-Frame-Id", str(frozen_id))]
            else:
                frame = self.monitor.live()
            jpg = None if frame is None else self.monitor.jpeg(frame, query.get("hd") == ["1"])
            self.reply(200, jpg, "image/jpeg", headers) if jpg else self.reply(503, b"{}")
        elif url.path == "/zoom.jpg":
            query = parse_qs(url.query)
            try:
                box = [float(v) for v in query["box"][0].split(",")]
                width = int(query["w"][0])
                if not valid_box(box) or width < 1:
                    raise ValueError
            except (KeyError, ValueError):
                self.reply(400, b"{}")
                return
            jpg, exact = self.monitor.zoom(box, width)
            if jpg:
                self.reply(200, jpg, "image/jpeg", [("X-Box", ",".join(f"{v:.5f}" for v in exact))])
            else:
                self.reply(503, b"{}")
        elif url.path == "/last.jpg" and LAST_PHOTO.exists():
            self.reply(200, LAST_PHOTO.read_bytes(), "image/jpeg")
        else:
            self.reply(404, b"{}")

    def do_POST(self):
        self.close_connection = True
        if not self.authorized():
            return
        # Requiring JSON makes browsers preflight, and so block, cross-site posts.
        if self.path not in ("/zones", "/learn", "/color/reset", "/exposure") or self.headers.get("Content-Type") != "application/json":
            self.reply(404, b"{}")
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 10000:
                raise ValueError("bad length")
            data = json.loads(self.rfile.read(length))
            result = {}
            if self.path == "/zones":
                self.monitor.set_zones(parse_zones(data))
            elif self.path == "/exposure":
                self.monitor.set_exposure(parse_exposure(data))
            elif self.path == "/learn":
                x, y = data["x"], data["y"]
                if not all(isinstance(v, (int, float)) and 0 <= v <= 1 for v in (x, y)):
                    raise ValueError("bad point")
                result = {"box": self.monitor.learn(data["id"], x, y)}
            else:
                self.monitor.reset_color()
        except (ValueError, KeyError, TypeError) as exc:
            self.reply(400, json.dumps({"error": str(exc)}).encode())
            return
        self.reply(200, json.dumps(result).encode())


def main():
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    monitor = Monitor()
    Handler.monitor = monitor
    for loop in (monitor.capture_loop, monitor.detect_loop, monitor.watchdog_loop):
        threading.Thread(target=loop, daemon=True).start()
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    server.daemon_threads = True
    print(f"[server] listening on :{PORT}, password {'on' if PASSWORD else 'off'}")
    server.serve_forever()


if __name__ == "__main__":
    main()
