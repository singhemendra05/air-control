"""
hand_tracker.py - thin wrapper around MediaPipe's HandLandmarker (Tasks API).

Uses VIDEO running mode (tracks between frames, faster and steadier than
IMAGE mode). Returns the 21 landmarks of one hand as a list of (x, y, z)
tuples in normalised 0..1 image coordinates, or None if no hand is seen.
"""

from __future__ import annotations

import logging
import os
from typing import Optional

import cv2
import mediapipe as mp
import numpy as np
from mediapipe.tasks.python import BaseOptions
from mediapipe.tasks.python import vision

log = logging.getLogger("aircontrol.hand")

# Bone pairs for drawing the skeleton in the preview window.
HAND_CONNECTIONS = [(c.start, c.end) for c in vision.HandLandmarksConnections.HAND_CONNECTIONS]

Landmarks = list[tuple[float, float, float]]


class HandTracker:
    def __init__(self, model_path: str, min_detection_confidence: float = 0.6):
        if not os.path.isfile(model_path):
            raise FileNotFoundError(
                f"Hand model not found: {model_path}\n"
                "Download hand_landmarker.task into models/ (see README).")
        options = vision.HandLandmarkerOptions(
            base_options=BaseOptions(model_asset_path=model_path),
            running_mode=vision.RunningMode.VIDEO,
            num_hands=1,
            min_hand_detection_confidence=min_detection_confidence,
            min_hand_presence_confidence=0.5,
            min_tracking_confidence=0.5,
        )
        self._landmarker = vision.HandLandmarker.create_from_options(options)
        self._last_ts = -1
        log.info("HandLandmarker loaded from %s", model_path)

    def process(self, frame_bgr: np.ndarray, timestamp_ms: int) -> Optional[Landmarks]:
        """Detect one hand in a BGR frame. Timestamps must increase (VIDEO mode)."""
        try:
            ts = max(int(timestamp_ms), self._last_ts + 1)   # strictly increasing
            self._last_ts = ts
            rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
            image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
            result = self._landmarker.detect_for_video(image, ts)
            if not result.hand_landmarks:
                return None
            return [(p.x, p.y, p.z) for p in result.hand_landmarks[0]]
        except Exception as e:
            log.error("Hand tracking failed: %s", e)
            return None

    def close(self) -> None:
        try:
            self._landmarker.close()
        except Exception:
            pass
