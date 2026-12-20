"""
gestures.py - pure gesture logic for AirControl.

No camera, no Win32, no threads: feed it hand landmarks plus a timestamp,
get back an event name (or None). Fully unit-testable with fake landmarks
(see tests/test_gestures.py).

Every action has its OWN hand shape (no shape does two things):

    ONE          index only                     held 0.5 s -> "minimize"
    TWO          index + middle                 held 0.5 s -> "restore"
    THREE        index + middle + ring up, pinky folded, thumb TUCKED
                                                held 1.0 s -> "toggle" (ON/OFF)
                 (thumb out or half out -> NONE, so it is never misread)
    FIST         4 fingers folded, thumb TUCKED held 0.8 s -> "play_pause"
    THUMB_UP     4 folded, thumb OUT, pointing up    -> "volume_up"   (repeats)
    THUMB_DOWN   ... pointing down                   -> "volume_down" (repeats)
    THUMB_RIGHT  ... pointing right     held 0.5 s -> "next_track"
    THUMB_LEFT   ... pointing left      held 0.5 s -> "prev_track"
    OPEN         all 4 fingers extended, fast horizontal swipe
                                                   -> "next_app" / "prev_app"
    NONE         anything else (incl. a thumb that is neither clearly
                 tucked nor clearly out - that gap keeps FIST and THUMB apart)

A shape only counts after it is seen `shape_confirm_frames` frames in a row.
One-shot signs fire once, then are "used" until the hand shows a different
shape, or no hand / no clear shape for `rearm_seconds`.

Landmarks: 0 wrist, 2 thumb MCP, 4 thumb tip, 5/9/13/17 finger MCPs,
6/10/14/18 PIP joints, 8/12/16/20 fingertips. Coordinates are normalised
0..1 in the mirrored frame (your right = screen right), y grows downward.
"""

from __future__ import annotations

import math
from collections import deque
from typing import Optional, Sequence

# --- landmark indexes -------------------------------------------------------
WRIST = 0
THUMB_MCP, THUMB_TIP = 2, 4
INDEX_MCP, INDEX_PIP, INDEX_TIP = 5, 6, 8
MIDDLE_MCP, MIDDLE_PIP, MIDDLE_TIP = 9, 10, 12
RING_MCP, RING_PIP, RING_TIP = 13, 14, 16
PINKY_MCP, PINKY_PIP, PINKY_TIP = 17, 18, 20
FINGERS = [(INDEX_TIP, INDEX_PIP), (MIDDLE_TIP, MIDDLE_PIP),
           (RING_TIP, RING_PIP), (PINKY_TIP, PINKY_PIP)]
PALM_POINTS = (WRIST, INDEX_MCP, MIDDLE_MCP, RING_MCP, PINKY_MCP)

# --- hand shapes ---------------------------------------------------------------
OPEN, ONE, TWO, THREE, FIST, NONE = "OPEN", "ONE", "TWO", "THREE", "FIST", "NONE"
THUMB_UP, THUMB_DOWN = "THUMB_UP", "THUMB_DOWN"
THUMB_LEFT, THUMB_RIGHT = "THUMB_LEFT", "THUMB_RIGHT"
ALL_SHAPES = (OPEN, ONE, TWO, THREE, FIST, THUMB_UP, THUMB_DOWN, THUMB_LEFT, THUMB_RIGHT)

# --- events ----------------------------------------------------------------------
MINIMIZE, RESTORE, TOGGLE, PLAY_PAUSE = "minimize", "restore", "toggle", "play_pause"
NEXT_TRACK, PREV_TRACK = "next_track", "prev_track"
VOLUME_UP, VOLUME_DOWN = "volume_up", "volume_down"
NEXT_APP, PREV_APP = "next_app", "prev_app"

VOLUME_SIGNS = {THUMB_UP: VOLUME_UP, THUMB_DOWN: VOLUME_DOWN}
THUMB_DIRECTION_RATIO = 1.3    # bigger axis of the thumb vector vs the smaller one

DEFAULTS = {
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
}


# --------------------------------------------------------------------------
# geometry + shape classification
# --------------------------------------------------------------------------
def _xy(p) -> tuple[float, float]:
    """Accept a MediaPipe landmark (has .x/.y) or a plain (x, y[, z]) tuple."""
    if hasattr(p, "x"):
        return float(p.x), float(p.y)
    return float(p[0]), float(p[1])


def _dist(a, b) -> float:
    ax, ay = _xy(a)
    bx, by = _xy(b)
    return math.hypot(ax - bx, ay - by)


def hand_size(lm: Sequence) -> float:
    """Wrist -> middle-finger base; every distance is divided by this."""
    return _dist(lm[WRIST], lm[MIDDLE_MCP])


def extended_fingers(lm: Sequence) -> list[bool]:
    """[index, middle, ring, pinky]: tip farther from the wrist than its PIP joint."""
    return [_dist(lm[WRIST], lm[tip]) > _dist(lm[WRIST], lm[pip]) for tip, pip in FINGERS]


def thumb_ratio(lm: Sequence) -> float:
    """Thumb tip -> index base distance, in hand sizes (big = thumb sticks out)."""
    return _dist(lm[THUMB_TIP], lm[INDEX_MCP]) / hand_size(lm)


def palm_center(lm: Sequence) -> tuple[float, float]:
    pts = [_xy(lm[i]) for i in PALM_POINTS]
    return sum(p[0] for p in pts) / 5.0, sum(p[1] for p in pts) / 5.0


def thumb_direction(lm: Sequence) -> str:
    """Direction of thumb base (2) -> tip (4), or NONE if it is unclear (diagonal)."""
    (bx, by), (tx, ty) = _xy(lm[THUMB_MCP]), _xy(lm[THUMB_TIP])
    dx, dy = tx - bx, ty - by
    big, small = max(abs(dx), abs(dy)), min(abs(dx), abs(dy))
    if big < 1e-6 or big < THUMB_DIRECTION_RATIO * small:
        return NONE
    if abs(dy) > abs(dx):
        return THUMB_UP if dy < 0 else THUMB_DOWN     # y grows downward
    return THUMB_RIGHT if dx > 0 else THUMB_LEFT


def classify(lm: Sequence, thumb_out: float = 0.6, thumb_tucked: float = 0.45) -> str:
    """Raw (unconfirmed) hand shape of one frame."""
    if hand_size(lm) < 1e-6:
        return NONE
    ext = extended_fingers(lm)
    if all(ext):
        return OPEN
    if ext == [True, False, False, False]:
        return ONE
    if ext == [True, True, False, False]:
        return TWO
    if ext == [True, True, True, False]:
        # THREE needs the thumb clearly tucked; out or half out = NONE.
        return THREE if thumb_ratio(lm) < thumb_tucked else NONE
    if not any(ext):
        ratio = thumb_ratio(lm)
        if ratio < thumb_tucked:
            return FIST
        if ratio > thumb_out:
            return thumb_direction(lm)
        return NONE                    # thumb half out: unclear, never FIST or THUMB
    return NONE


def three_needs_thumb_fold(lm: Sequence, thumb_tucked: float = 0.45) -> bool:
    """True when index + middle + ring are up, pinky folded, but the thumb is not tucked."""
    if not lm or hand_size(lm) < 1e-6:
        return False
    return (extended_fingers(lm) == [True, True, True, False]
            and thumb_ratio(lm) >= thumb_tucked)


# --------------------------------------------------------------------------
# the engine
# --------------------------------------------------------------------------
class GestureEngine:
    """State machine turning landmark frames into gesture events."""

    def __init__(self, config: Optional[dict] = None, enabled: bool = True):
        cfg = dict(DEFAULTS)
        if config:
            cfg.update({k: v for k, v in config.items() if k in DEFAULTS})
        self.confirm_frames = int(cfg["shape_confirm_frames"])
        self.thumb_out = float(cfg["thumb_out"])
        self.thumb_tucked = float(cfg["thumb_tucked"])
        self.rearm = float(cfg["rearm_seconds"])
        self.action_cooldown = float(cfg["action_cooldown_seconds"])
        self.toggle_cooldown = float(cfg["toggle_cooldown_seconds"])
        self.volume_first = float(cfg["volume_first_delay"])
        self.volume_repeat = float(cfg["volume_repeat_seconds"])
        self.swipe_distance = float(cfg["swipe_distance"])
        self.swipe_window = float(cfg["swipe_window_seconds"])
        self.direction_ratio = float(cfg["direction_ratio"])
        self.return_block = float(cfg["return_block_seconds"])
        # One-shot signs: shape -> (event, hold time)
        sign, fist, toggle = (float(cfg["sign_hold_seconds"]), float(cfg["fist_hold_seconds"]),
                              float(cfg["toggle_hold_seconds"]))
        self.one_shots = {ONE: (MINIMIZE, sign), TWO: (RESTORE, sign),
                          THUMB_RIGHT: (NEXT_TRACK, sign), THUMB_LEFT: (PREV_TRACK, sign),
                          FIST: (PLAY_PAUSE, fist), THREE: (TOGGLE, toggle)}

        self.enabled = enabled
        self.shape = NONE                    # confirmed shape (NONE = no hand / unclear)
        self.raw_shape: Optional[str] = None
        self._raw_count = 0
        self._shape_since: Optional[float] = None
        self._used: Optional[str] = None     # shape whose one-shot already fired
        self._blank_since: Optional[float] = None   # no hand / NONE since
        self._cooldown_until = -math.inf     # global, after any action
        self._toggle_until = -math.inf       # extra cooldown after ON/OFF
        self._next_volume_t: Optional[float] = None
        self.history: deque[tuple[float, float, float]] = deque()   # swipe (t, x, y)
        self._last_swipe_t = -math.inf
        self._last_swipe_dx = 0.0

    # ----- for the preview window -----
    @property
    def trail(self) -> list[tuple[float, float]]:
        return [(x, y) for _, x, y in self.history]

    def hold_progress(self, t: float) -> float:
        """0..1 progress of the one-shot sign being held (0 if none / already used)."""
        if (self.shape in self.one_shots and self.shape != self._used
                and self._shape_since is not None):
            return min(1.0, (t - self._shape_since) / self.one_shots[self.shape][1])
        return 0.0

    # ----- public API -----
    def set_enabled(self, enabled: bool) -> None:
        self.enabled = enabled
        self.history.clear()

    def update(self, landmarks: Optional[Sequence], t: float) -> Optional[str]:
        """
        Process one frame.

        landmarks: 21 points (MediaPipe landmarks or (x, y) tuples), or None
                   when no hand is visible.
        t:         timestamp in seconds (monotonic).
        Returns an event name or None.
        """
        if landmarks is None or len(landmarks) < 21:
            # No hand: drop the shape at once (no confirmation needed).
            self.raw_shape, self._raw_count = None, 0
            self._set_shape(NONE, t)
        else:
            self._confirm(classify(landmarks, self.thumb_out, self.thumb_tucked), t)

        # Re-arm one-shot signs after `rearm_seconds` of no hand / no clear shape.
        if self.shape == NONE:
            if self._blank_since is None:
                self._blank_since = t
            if t - self._blank_since >= self.rearm:
                self._used = None
            return None
        self._blank_since = None

        if not self.enabled and self.shape != THREE:
            return None                      # while OFF only THREE (toggle) works
        if self.shape in self.one_shots:
            return self._one_shot(t)
        if self.shape in VOLUME_SIGNS:
            return self._volume(t)
        if self.shape == OPEN:
            return self._swipe(palm_center(landmarks), t)
        return None

    # ----- internals -----
    def _confirm(self, raw: str, t: float) -> None:
        """A shape only counts after `confirm_frames` identical frames in a row."""
        if raw == self.raw_shape:
            self._raw_count += 1
        else:
            self.raw_shape, self._raw_count = raw, 1
        if self._raw_count >= self.confirm_frames and raw != self.shape:
            self._set_shape(raw, t)

    def _set_shape(self, shape: str, t: float) -> None:
        if shape == self.shape:
            return
        self.shape = shape
        self._shape_since = t
        self._next_volume_t = None
        self.history.clear()
        # Showing a *different* real shape re-arms the used one-shot.
        if shape != NONE and shape != self._used:
            self._used = None

    def _one_shot(self, t: float) -> Optional[str]:
        """Fire the current sign's event once, after its hold time."""
        event, need = self.one_shots[self.shape]
        if self._used == self.shape or t < self._cooldown_until:
            return None
        if event == TOGGLE and t < self._toggle_until:
            return None
        if t - self._shape_since < need:
            return None
        self._used = self.shape
        self._cooldown_until = t + self.action_cooldown
        if event == TOGGLE:
            self._toggle_until = t + self.toggle_cooldown
            self.set_enabled(not self.enabled)
        return event

    def _volume(self, t: float) -> Optional[str]:
        # Stop the moment the raw frame is no longer the same thumb shape.
        if self.raw_shape != self.shape:
            self._next_volume_t = None
            return None
        if self._next_volume_t is None:
            self._next_volume_t = self._shape_since + self.volume_first
        if t >= self._next_volume_t:
            self._next_volume_t += self.volume_repeat
            if self._next_volume_t <= t:          # slow frames: don't burst
                self._next_volume_t = t + self.volume_repeat
            # Volume repeats ignore the global cooldown but still start it,
            # so another sign right after volume has to wait 0.6 s.
            self._cooldown_until = t + self.action_cooldown
            return VOLUME_SIGNS[self.shape]
        return None

    def _swipe(self, palm: tuple[float, float], t: float) -> Optional[str]:
        # In the global cooldown collect nothing: a swipe must start afresh.
        if t < self._cooldown_until:
            self.history.clear()
            return None
        self.history.append((t, palm[0], palm[1]))
        while t - self.history[0][0] > self.swipe_window:
            self.history.popleft()
        _, x0, y0 = self.history[0]
        dx, dy = palm[0] - x0, palm[1] - y0
        if abs(dx) <= self.swipe_distance or abs(dx) < self.direction_ratio * abs(dy):
            return None                          # too short/slow, or not horizontal
        self.history.clear()
        # Return stroke: the hand coming back must not undo the switch.
        if dx * self._last_swipe_dx < 0 and t - self._last_swipe_t < self.return_block:
            return None
        self._last_swipe_t, self._last_swipe_dx = t, dx
        self._cooldown_until = t + self.action_cooldown
        return NEXT_APP if dx > 0 else PREV_APP
