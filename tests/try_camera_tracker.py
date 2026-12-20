"""
Manual check of camera.py (+ hand_tracker.py if the model is present).

Grabs ~3 seconds of frames, prints size / FPS / whether a hand was seen,
then releases the camera. No frames are saved or shown.

Run:  .venv\\Scripts\\python tests\\try_camera_tracker.py
"""

import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from camera import Camera  # noqa: E402

MODEL = os.path.join(ROOT, "models", "hand_landmarker.task")

cam = Camera(0, 640, 480)
t0 = time.perf_counter()
if not cam.open():
    sys.exit("FAIL: camera did not open")
print(f"camera opened in {time.perf_counter() - t0:.2f}s")

tracker = None
if os.path.isfile(MODEL):
    from hand_tracker import HandTracker
    tracker = HandTracker(MODEL)
else:
    print("model not downloaded yet - testing camera only")

frames = hands = 0
shape = None
t0 = time.perf_counter()
while time.perf_counter() - t0 < 3.0:
    f = cam.read()
    if f is None:
        continue
    frames += 1
    shape = f.shape
    if tracker and tracker.process(f, int((time.perf_counter() - t0) * 1000)):
        hands += 1
elapsed = time.perf_counter() - t0
cam.release()
if tracker:
    tracker.close()

print(f"frames={frames} shape={shape} fps={frames / elapsed:.1f}")
if tracker:
    print(f"frames with a hand: {hands}/{frames}")
print("camera released:", not cam.is_open)
sys.exit(0 if frames > 0 and not cam.is_open else 1)
