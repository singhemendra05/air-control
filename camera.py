"""
camera.py - webcam capture for AirControl.

Opens the camera at the configured size, returns mirrored BGR frames (so
moving your hand to the right moves it right on screen) and releases the
device cleanly. Frames only ever live in memory: nothing is saved.
"""

from __future__ import annotations

import logging
from typing import Optional

import cv2
import numpy as np

log = logging.getLogger("aircontrol.camera")


class Camera:
    def __init__(self, index: int = 0, width: int = 640, height: int = 480):
        self.index = index
        self.width = width
        self.height = height
        self._cap: Optional[cv2.VideoCapture] = None

    @property
    def is_open(self) -> bool:
        return self._cap is not None and self._cap.isOpened()

    def open(self) -> bool:
        """Open the webcam. Returns False (and logs) if it isn't available."""
        if self.is_open:
            return True
        try:
            # Passing the size as open-params avoids a slow camera restart
            # that cap.set() after opening can cause on some webcams.
            params = [cv2.CAP_PROP_FRAME_WIDTH, self.width,
                      cv2.CAP_PROP_FRAME_HEIGHT, self.height]
            cap = cv2.VideoCapture(self.index, cv2.CAP_DSHOW, params)
            if not cap.isOpened():
                cap.release()
                cap = cv2.VideoCapture(self.index)          # any backend
            if not cap.isOpened():
                log.error("Could not open camera %d", self.index)
                return False
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)              # low latency
            self._cap = cap
            log.info("Camera %d opened (%dx%d)", self.index,
                     int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
                     int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)))
            return True
        except Exception as e:
            log.error("Camera open failed: %s", e)
            return False

    def read(self) -> Optional[np.ndarray]:
        """Return one mirrored BGR frame, or None if no frame is available."""
        if not self.is_open:
            return None
        try:
            ok, frame = self._cap.read()
            if not ok or frame is None:
                return None
            return cv2.flip(frame, 1)                        # mirror
        except Exception as e:
            log.error("Camera read failed: %s", e)
            return None

    def release(self) -> None:
        """Free the webcam (its light turns off)."""
        if self._cap is not None:
            try:
                self._cap.release()
            except Exception as e:
                log.error("Camera release failed: %s", e)
            self._cap = None
            log.info("Camera released")
