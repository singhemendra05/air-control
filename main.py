"""
main.py - AirControl entry point.

Threads:
  * main thread    - tkinter: the feedback overlay + polling a queue.Queue
  * camera thread  - webcam -> MediaPipe -> gestures -> window actions
                     (+ the optional OpenCV preview window)
  * tray thread    - pystray icon with Enabled / Show preview / Quit

The camera and tray threads never touch tkinter directly; they post
messages to `ui_queue` and the main thread handles them.

Run:  .venv\\Scripts\\python main.py      (or pythonw main.py for no console)
"""

from __future__ import annotations

import ctypes
import json
import logging
import logging.handlers
import os
import queue
import signal
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox

import cv2
import pystray
from PIL import Image, ImageDraw, ImageFont

import gestures as g
import media_actions as media
import window_actions as wa
from camera import Camera
from gestures import GestureEngine, TOGGLE
from hand_tracker import HAND_CONNECTIONS, HandTracker
from overlay import Overlay, enable_dpi_awareness

ROOT = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(ROOT, "config.json")
LOG_PATH = os.path.join(ROOT, "air_control.log")
PREVIEW_TITLE = "AirControl preview"

DEFAULT_CONFIG = {
    "camera_index": 0,
    "frame_width": 640,
    "frame_height": 480,
    "target_fps": 20,
    "min_detection_confidence": 0.6,
    "shape_confirm_frames": 3,
    "thumb_out": 0.6,
    "thumb_tucked": 0.45,
    "sign_hold_seconds": 0.5,
    "fist_hold_seconds": 0.8,
    "toggle_hold_seconds": 1.0,
    "toggle_cooldown_seconds": 1.5,
    "rearm_seconds": 0.3,
    "action_cooldown_seconds": 0.6,
    "volume_first_delay": 0.3,
    "volume_repeat_seconds": 0.25,
    "swipe_distance": 0.20,
    "swipe_window_seconds": 0.4,
    "direction_ratio": 1.5,
    "return_block_seconds": 1.2,
    "show_preview": True,
    # Not in the default config.json, but can be added there:
    "idle_fps": 5,                 # used after `idle_after_seconds` without a hand
    "idle_after_seconds": 5,
    "model_path": "models/hand_landmarker.task",
}

log = logging.getLogger("aircontrol")


# --------------------------------------------------------------------------
# setup helpers
# --------------------------------------------------------------------------
def setup_logging() -> None:
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    fh = logging.handlers.RotatingFileHandler(LOG_PATH, maxBytes=1_000_000,
                                              backupCount=1, encoding="utf-8")
    fh.setFormatter(fmt)
    root.addHandler(fh)
    if sys.stderr:                                  # None under pythonw
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        root.addHandler(sh)


def load_config(path: str = CONFIG_PATH) -> dict:
    """config.json merged over the defaults; a missing/broken file never stops the app."""
    cfg = dict(DEFAULT_CONFIG)
    try:
        with open(path, encoding="utf-8") as f:
            user = json.load(f)
        unknown = set(user) - set(DEFAULT_CONFIG)
        if unknown:
            log.warning("Unknown config keys ignored: %s", ", ".join(sorted(unknown)))
        cfg.update({k: v for k, v in user.items() if k in DEFAULT_CONFIG})
    except FileNotFoundError:
        log.warning("config.json not found - using defaults")
    except Exception as e:
        log.error("config.json unreadable (%s) - using defaults", e)
    if not os.path.isabs(cfg["model_path"]):
        cfg["model_path"] = os.path.join(ROOT, cfg["model_path"])
    return cfg


def single_instance() -> bool:
    """Only one AirControl may own the webcam. Returns False if one is already running."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    single_instance.handle = kernel32.CreateMutexW(None, False, "Local\\AirControlSingleInstance")
    return ctypes.get_last_error() != 183           # ERROR_ALREADY_EXISTS


# --------------------------------------------------------------------------
# shared state
# --------------------------------------------------------------------------
class AppState:
    """Flags shared by the three threads (simple bools: assignment is atomic)."""

    def __init__(self, show_preview: bool):
        self.running = True
        self.enabled = True          # gesture control ON/OFF
        self.camera_wanted = True    # False only when turned OFF from the tray
        self.show_preview = show_preview


# --------------------------------------------------------------------------
# camera / gesture thread
# --------------------------------------------------------------------------
# event -> (function, toast on success, toast when nothing happened)
ACTIONS = {
    g.MINIMIZE: (wa.minimize_active, "☝ Minimized", "☝ Nothing to minimize"),
    g.RESTORE: (wa.restore_last, "✌ Restored", "✌ Nothing to restore"),
    g.VOLUME_UP: (media.volume_up, "🔊 Volume up", "⚠ Volume key failed"),
    g.VOLUME_DOWN: (media.volume_down, "🔉 Volume down", "⚠ Volume key failed"),
    # None: the function returns its own popup text ("Next video" / "Next song").
    g.NEXT_TRACK: (media.skip_next, None, "⚠ Media key failed"),
    g.PREV_TRACK: (media.skip_prev, None, "⚠ Media key failed"),
    g.PLAY_PAUSE: (media.play_pause, "✊ Play/Pause", "⚠ Media key failed"),
    g.PREV_APP: (wa.switch_prev, "⬅ Previous app", "⬅ No other app"),
    g.NEXT_APP: (wa.switch_next, "➡ Next app", "➡ No other app"),
}
# Progress-bar label for the sign being held.
HOLD_LABELS = {g.ONE: "minimize", g.TWO: "restore", g.THREE: "on/off",
               g.FIST: "play/pause", g.THUMB_RIGHT: "next song/video", g.THUMB_LEFT: "prev song/video"}


class CameraWorker(threading.Thread):
    def __init__(self, cfg: dict, state: AppState, tracker: HandTracker, ui_queue: queue.Queue):
        super().__init__(name="camera", daemon=True)
        self.cfg = cfg
        self.state = state
        self.tracker = tracker
        self.ui = ui_queue
        self.camera = Camera(cfg["camera_index"], cfg["frame_width"], cfg["frame_height"])
        self.engine = GestureEngine(cfg, enabled=state.enabled)
        self.preview_open = False
        self._fps = 0.0

    # ----- main loop -----
    def run(self) -> None:
        last_hand_t = time.monotonic()
        camera_error_shown = False
        try:
            while self.state.running:
                # Tray turned us OFF: free the webcam and idle.
                if not self.state.camera_wanted:
                    if self.camera.is_open:
                        self.camera.release()
                    self._close_preview()
                    self.engine.update(None, time.monotonic())   # forget any sign in progress
                    time.sleep(0.2)
                    continue

                if not self.camera.is_open:
                    if not self.camera.open():
                        if not camera_error_shown:
                            self.ui.put(("toast", "⚠ Camera not available"))
                            camera_error_shown = True
                        time.sleep(2.0)
                        continue
                    camera_error_shown = False
                    last_hand_t = time.monotonic()

                t0 = time.monotonic()
                try:
                    self._process_one_frame(t0)
                    if self._last_landmarks is not None:
                        last_hand_t = t0
                except Exception:
                    log.exception("Frame processing error (continuing)")

                # Pace: target FPS, or the low idle FPS when no hand for a while.
                idle = time.monotonic() - last_hand_t > self.cfg["idle_after_seconds"]
                fps = self.cfg["idle_fps"] if idle else self.cfg["target_fps"]
                spent = time.monotonic() - t0
                time.sleep(max(0.0, 1.0 / fps - spent))
                dt = time.monotonic() - t0
                self._fps = 0.9 * self._fps + 0.1 * (1.0 / dt) if dt > 0 else self._fps
        finally:
            self.camera.release()
            self._close_preview()
            log.info("Camera thread stopped")

    _last_landmarks = None

    def _process_one_frame(self, now: float) -> None:
        frame = self.camera.read()
        if frame is None:
            self._last_landmarks = None
            return

        landmarks = self.tracker.process(frame, int(now * 1000))
        self._last_landmarks = landmarks

        # Tray may have flipped ON/OFF since the last frame.
        if self.engine.enabled != self.state.enabled:
            self.engine.set_enabled(self.state.enabled)

        event = self.engine.update(landmarks, now)
        if event:
            log.info("gesture: %s (shape %s)", event, self.engine.shape)
        if event == TOGGLE:
            self.state.enabled = self.engine.enabled
            self.ui.put(("toast", "3️⃣ AirControl ON" if self.engine.enabled else "⏸ AirControl OFF"))
            self.ui.put(("state",))
        elif event in ACTIONS:
            func, ok_text, fail_text = ACTIONS[event]
            result = func()                          # never raises
            if not result:
                self.ui.put(("toast", fail_text))
            else:
                self.ui.put(("toast", ok_text or result))

        if self.state.show_preview:
            self._show_preview(frame, landmarks, now)
        else:
            self._close_preview()

    # ----- preview window (OpenCV, lives entirely in this thread) -----
    def _show_preview(self, frame, landmarks, now: float) -> None:
        h, w = frame.shape[:2]
        px = lambda p: (int(p[0] * w), int(p[1] * h))        # noqa: E731
        green, gray, white = (80, 220, 80), (150, 150, 150), (255, 255, 255)

        if landmarks:
            for a, b in HAND_CONNECTIONS:
                cv2.line(frame, px(landmarks[a]), px(landmarks[b]), (255, 200, 0), 2)
            for p in landmarks:
                cv2.circle(frame, px(p), 3, (0, 0, 255), -1)

            # Palm centre (the point window swipes follow).
            cv2.circle(frame, px(g.palm_center(landmarks)), 7, (255, 0, 255), -1)

        # Palm motion trail of the last 0.4 s (open-hand swipes).
        trail = self.engine.trail
        for a, b in zip(trail, trail[1:]):
            cv2.line(frame, px(a), px(b), (0, 255, 255), 3)

        # ON/OFF, detected shape, fps.
        on = self.engine.enabled
        cv2.putText(frame, "ON" if on else "OFF", (10, 30), cv2.FONT_HERSHEY_SIMPLEX,
                    0.9, green if on else gray, 2)
        shape = self.engine.shape
        cv2.putText(frame, shape, (10, 62), cv2.FONT_HERSHEY_SIMPLEX, 0.8,
                    gray if shape == g.NONE else white, 2)
        if landmarks and g.three_needs_thumb_fold(landmarks, self.engine.thumb_tucked):
            cv2.putText(frame, "Fold your thumb", (10, 92), cv2.FONT_HERSHEY_SIMPLEX, 0.7,
                        (0, 200, 255), 2)
        cv2.putText(frame, f"{self._fps:4.1f} fps", (w - 110, 25), cv2.FONT_HERSHEY_SIMPLEX,
                    0.55, white, 1)

        # Progress bar while a sign is being held.
        prog = self.engine.hold_progress(now)
        if prog > 0:
            label = HOLD_LABELS.get(shape, "")
            cv2.rectangle(frame, (10, h - 20), (10 + int(200 * prog), h - 10), (0, 200, 255), -1)
            cv2.putText(frame, label, (215, h - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.5, white, 1)
        cv2.putText(frame, "Q = quit", (w - 90, h - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.45, gray, 1)

        first_show = not self.preview_open
        prev_fg = wa.user32.GetForegroundWindow() if first_show else None
        cv2.imshow(PREVIEW_TITLE, frame)
        key = cv2.waitKey(1) & 0xFF
        self.preview_open = True
        if first_show and prev_fg:
            # A new OpenCV window grabs focus; hand it back so the first
            # "minimize" acts on the user's window, not our preview.
            wa.bring_to_front(prev_fg)

        if key in (ord("q"), ord("Q")):
            log.info("Q pressed in preview - quitting")
            self.ui.put(("quit",))
        elif cv2.getWindowProperty(PREVIEW_TITLE, cv2.WND_PROP_VISIBLE) < 1:
            # User closed the preview with its X button: just hide the preview.
            self.preview_open = False
            self.state.show_preview = False
            self.ui.put(("state",))

    def _close_preview(self) -> None:
        if self.preview_open:
            try:
                cv2.destroyWindow(PREVIEW_TITLE)
                cv2.waitKey(1)
            except Exception:
                pass
            self.preview_open = False


# --------------------------------------------------------------------------
# tray icon
# --------------------------------------------------------------------------
def make_icon_image(on: bool) -> Image.Image:
    """Round icon: green = ON, gray = OFF, with a white 'A'."""
    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((2, 2, size - 2, size - 2), fill=(46, 204, 113) if on else (128, 128, 128))
    try:
        font = ImageFont.truetype("segoeuib.ttf", 40)
    except OSError:
        font = ImageFont.load_default()
    d.text((size / 2, size / 2 + 1), "A", font=font, fill="white", anchor="mm")
    return img


class Tray:
    def __init__(self, state: AppState, ui_queue: queue.Queue):
        self.state = state
        self.ui = ui_queue
        menu = pystray.Menu(
            pystray.MenuItem("Enabled", self._toggle_enabled,
                             checked=lambda item: self.state.enabled, default=True),
            pystray.MenuItem("Show preview", self._toggle_preview,
                             checked=lambda item: self.state.show_preview),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", self._quit),
        )
        self.icon = pystray.Icon("AirControl", make_icon_image(True), "AirControl", menu)

    def start(self) -> None:
        threading.Thread(target=self.icon.run, name="tray", daemon=True).start()

    def refresh(self) -> None:
        """Re-colour the icon and re-read the checkboxes."""
        try:
            self.icon.icon = make_icon_image(self.state.enabled)
            self.icon.title = "AirControl - " + ("ON" if self.state.enabled else "OFF")
            self.icon.update_menu()
        except Exception as e:
            log.error("tray refresh failed: %s", e)

    # Menu callbacks run on the tray thread: change flags, then notify main.
    def _toggle_enabled(self, icon, item) -> None:
        on = not self.state.enabled
        self.state.enabled = on
        self.state.camera_wanted = on     # OFF from the tray releases the camera
        self.ui.put(("toast", "3️⃣ AirControl ON" if on else "⏸ AirControl OFF"))
        self.ui.put(("state",))

    def _toggle_preview(self, icon, item) -> None:
        self.state.show_preview = not self.state.show_preview
        self.ui.put(("state",))

    def _quit(self, icon, item) -> None:
        self.ui.put(("quit",))

    def stop(self) -> None:
        try:
            self.icon.stop()
        except Exception:
            pass


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------
def main() -> int:
    setup_logging()
    enable_dpi_awareness()
    cfg = load_config()

    if not single_instance():
        log.error("AirControl is already running")
        return 1

    try:
        tracker = HandTracker(cfg["model_path"], cfg["min_detection_confidence"])
    except Exception as e:
        log.error("%s", e)
        r = tk.Tk(); r.withdraw()
        messagebox.showerror("AirControl", str(e))
        r.destroy()
        return 1

    state = AppState(show_preview=bool(cfg["show_preview"]))
    ui_queue: queue.Queue = queue.Queue()

    root = tk.Tk()
    root.withdraw()                               # only the overlay is ever visible
    overlay = Overlay(root)
    tray = Tray(state, ui_queue)
    worker = CameraWorker(cfg, state, tracker, ui_queue)

    def shutdown() -> None:
        if not state.running:
            return
        log.info("Shutting down")
        state.running = False
        worker.join(timeout=3)                    # releases the camera
        tracker.close()
        tray.stop()
        root.destroy()

    def poll_queue() -> None:
        try:
            while True:
                msg = ui_queue.get_nowait()
                if msg[0] == "toast":
                    overlay.show(msg[1])
                elif msg[0] == "state":
                    tray.refresh()
                elif msg[0] == "quit":
                    shutdown()
                    return
        except queue.Empty:
            pass
        root.after(50, poll_queue)                # also lets Ctrl+C get through

    signal.signal(signal.SIGINT, lambda *_: ui_queue.put(("quit",)))

    tray.start()
    worker.start()
    ui_queue.put(("toast", "3️⃣ AirControl ON"))
    log.info("AirControl started (pid %d)", os.getpid())
    root.after(50, poll_queue)
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
