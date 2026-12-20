"""
Unit tests for gestures.py using fake landmark sequences (no camera needed).

Run:  .venv\\Scripts\\python -m pytest -q
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import gestures as g  # noqa: E402

FPS = 20
DT = 1.0 / FPS


# ---------------------------------------------------------------------------
# Fake hands. Normalised coords, y grows downward. (cx, cy) = the line of
# finger bases; the wrist is 0.15 below it, so hand_size = 0.15 always.
# ---------------------------------------------------------------------------
MCP_X = {g.INDEX_MCP: 0.045, g.MIDDLE_MCP: 0.0, g.RING_MCP: -0.03, g.PINKY_MCP: -0.06}
FINGER_JOINTS = [(g.INDEX_MCP, g.INDEX_PIP, g.INDEX_TIP),
                 (g.MIDDLE_MCP, g.MIDDLE_PIP, g.MIDDLE_TIP),
                 (g.RING_MCP, g.RING_PIP, g.RING_TIP),
                 (g.PINKY_MCP, g.PINKY_PIP, g.PINKY_TIP)]
THUMB_BASE = (0.05, 0.08)            # landmark 2, relative to (cx, cy)
TUCKED = (0.03, 0.03)                # thumb tip against the index base: ratio ~0.22
SHAPES = {   # shape: (fingers extended [index, middle, ring, pinky], thumb tip offset)
    g.OPEN: ([1, 1, 1, 1], (0.14, 0.08)),
    g.ONE: ([1, 0, 0, 0], TUCKED),
    g.TWO: ([1, 1, 0, 0], TUCKED),
    g.THREE: ([1, 1, 1, 0], TUCKED),
    g.FIST: ([0, 0, 0, 0], TUCKED),
    g.THUMB_UP: ([0, 0, 0, 0], (0.05, -0.12)),      # thumb ratio ~0.8
    g.THUMB_DOWN: ([0, 0, 0, 0], (0.05, 0.25)),
    g.THUMB_RIGHT: ([0, 0, 0, 0], (0.20, 0.08)),
    g.THUMB_LEFT: ([0, 0, 0, 0], (-0.12, 0.08)),
}


def make_hand(shape, cx=0.5, cy=0.5, thumb=None):
    fingers, thumb_tip = SHAPES[shape]
    thumb_tip = thumb if thumb is not None else thumb_tip
    pts = [(cx, cy)] * 21
    pts[g.WRIST] = (cx, cy + 0.15)
    for (mcp, pip, tip), up in zip(FINGER_JOINTS, fingers):
        x = cx + MCP_X[mcp]
        pts[mcp] = (x, cy)
        pts[pip] = (x, cy - 0.05)
        pts[tip] = (x, cy - 0.11) if up else (x, cy - 0.01)   # folded: tip near base
    pts[g.THUMB_MCP] = (cx + THUMB_BASE[0], cy + THUMB_BASE[1])
    pts[g.THUMB_TIP] = (cx + thumb_tip[0], cy + thumb_tip[1])
    return pts


class Sim:
    """Feeds frames at 20 FPS and records every event."""

    def __init__(self, enabled=True, **cfg):
        self.engine = g.GestureEngine(cfg or None, enabled=enabled)
        self.t = 100.0
        self.events = []

    def frame(self, hand):
        ev = self.engine.update(hand, self.t)
        if ev:
            self.events.append(ev)
        self.t += DT

    def hold(self, shape, seconds, x=0.5, y=0.5):
        for _ in range(round(seconds * FPS)):
            self.frame(make_hand(shape, x, y))

    def away(self, seconds):
        for _ in range(round(seconds * FPS)):
            self.frame(None)

    def move(self, shape, start, end, seconds):
        n = max(1, round(seconds * FPS))
        for i in range(1, n + 1):
            self.frame(make_hand(shape, start[0] + (end[0] - start[0]) * i / n,
                                 start[1] + (end[1] - start[1]) * i / n))

    def swipe(self, dx, dy=0.0, seconds=0.2, start=(0.5, 0.5), shape=g.OPEN):
        """Show the shape briefly, move fast, then hand away."""
        end = (start[0] + dx, start[1] + dy)
        self.hold(shape, 0.2, *start)
        self.move(shape, start, end, seconds)
        self.away(0.1)


# --- shape detection --------------------------------------------------------------
@pytest.mark.parametrize("shape", g.ALL_SHAPES)
def test_each_shape_is_detected_as_itself(shape):
    assert g.classify(make_hand(shape)) == shape


def test_fist_and_thumb_never_confused():
    for shape in (g.THUMB_UP, g.THUMB_DOWN, g.THUMB_LEFT, g.THUMB_RIGHT):
        assert g.classify(make_hand(shape)) != g.FIST
    assert not g.classify(make_hand(g.FIST)).startswith("THUMB")
    # Thumb half out (ratio 0.52, inside the 0.45..0.6 gap): neither FIST nor THUMB.
    half = make_hand(g.FIST, thumb=(0.045, 0.078))
    assert 0.45 < g.thumb_ratio(half) < 0.6
    assert g.classify(half) == g.NONE


def test_diagonal_thumb_is_none():
    hand = make_hand(g.THUMB_UP)
    bx, by = hand[g.THUMB_MCP]
    hand[g.THUMB_TIP] = (bx + 0.12, by - 0.12)        # 45 degrees: unclear
    assert g.classify(hand) == g.NONE


# --- ONE / TWO -----------------------------------------------------------------------
def test_one_held_minimizes_exactly_once():
    s = Sim()
    s.hold(g.ONE, 0.8)
    assert s.events == ["minimize"]
    s.hold(g.ONE, 2.2)                                # 3 s in total: still once
    assert s.events == ["minimize"]


def test_one_away_one_again_minimizes_twice():
    s = Sim()
    s.hold(g.ONE, 0.8)
    s.away(0.5)
    s.hold(g.ONE, 0.8)
    assert s.events == ["minimize", "minimize"]


def test_brief_dropout_does_not_rearm():
    s = Sim()
    s.hold(g.ONE, 0.8)
    s.away(0.15)                                      # < rearm_seconds (0.3)
    s.hold(g.ONE, 1.0)
    assert s.events == ["minimize"]


def test_two_held_restores():
    s = Sim()
    s.hold(g.TWO, 0.8)
    assert s.events == ["restore"]


# --- THREE: ON/OFF -------------------------------------------------------------------
def test_three_held_one_second_toggles_once():
    s = Sim()
    s.hold(g.THREE, 1.3)
    assert s.events == ["toggle"] and s.engine.enabled is False
    s.hold(g.THREE, 1.7)                              # 3 s in total: still once
    assert s.events == ["toggle"]


def test_three_held_half_second_does_nothing():
    s = Sim()
    s.hold(g.THREE, 0.5)
    s.away(0.5)
    assert s.events == [] and s.engine.enabled is True


def test_toggle_cooldown():
    # Short hold so the 1.5 s cooldown, not the hold time, is what blocks.
    s = Sim(toggle_hold_seconds=0.3)
    s.hold(g.THREE, 0.5)                              # OFF at ~0.45 s
    s.away(0.4)                                       # re-armed
    s.hold(g.THREE, 0.9)                              # ends ~1.8 s: inside the cooldown
    assert s.events == ["toggle"]
    s.hold(g.THREE, 0.3)                              # cooldown over -> toggles back ON
    assert s.events == ["toggle", "toggle"] and s.engine.enabled is True


# --- THREE needs a tucked thumb ---------------------------------------------------------
THUMB_OUT_TIP = (0.14, 0.08)         # ratio ~0.83 > thumb_out 0.6
THUMB_UNCLEAR_TIP = (0.123, 0.0)     # ratio ~0.52: between thumb_tucked 0.45 and thumb_out 0.6


def hold_hand(s, hand, seconds):
    for _ in range(round(seconds * FPS)):
        s.frame(hand)


def test_fake_three_is_index_middle_ring_up_pinky_folded_thumb_tucked():
    hand = make_hand(g.THREE)
    assert g.extended_fingers(hand) == [True, True, True, False]
    assert g.thumb_ratio(hand) < g.DEFAULTS["thumb_tucked"]
    assert g.classify(hand) == g.THREE
    assert not g.three_needs_thumb_fold(hand)


def test_three_held_three_seconds_toggles_once():
    s = Sim()
    s.hold(g.THREE, 3.0)
    assert s.events == ["toggle"]


@pytest.mark.parametrize("thumb", [THUMB_OUT_TIP, THUMB_UNCLEAR_TIP], ids=["out", "unclear"])
def test_three_fingers_with_thumb_not_tucked_is_none_and_never_toggles(thumb):
    hand = make_hand(g.THREE, thumb=thumb)
    assert g.thumb_ratio(hand) >= g.DEFAULTS["thumb_tucked"]
    assert g.classify(hand) == g.NONE
    assert g.three_needs_thumb_fold(hand)            # preview shows "Fold your thumb"
    s = Sim()
    hold_hand(s, hand, 3.0)
    assert s.events == [] and s.engine.enabled is True
    off = Sim(enabled=False)                         # can't turn it ON either
    hold_hand(off, hand, 3.0)
    assert off.events == [] and off.engine.enabled is False


@pytest.mark.parametrize("thumb", [None, (0.03, 0.03)], ids=["thumb_out", "thumb_tucked"])
def test_open_hand_is_never_three(thumb):
    hand = make_hand(g.OPEN, thumb=thumb)
    assert g.classify(hand) == g.OPEN
    s = Sim()
    hold_hand(s, hand, 3.0)
    assert "toggle" not in s.events


def test_two_restores_and_never_toggles():
    s = Sim()
    s.hold(g.TWO, 3.0)
    assert s.events == ["restore"]


# --- FIST: play/pause ----------------------------------------------------------------
def test_fist_held_play_pause_once():
    s = Sim()
    s.hold(g.FIST, 1.1)                               # 0.15 s confirm + 0.8 s hold
    assert s.events == ["play_pause"]
    s.hold(g.FIST, 2.0)
    assert s.events == ["play_pause"]


def test_fist_held_half_second_does_nothing():
    s = Sim()
    s.hold(g.FIST, 0.5)
    s.away(0.5)
    assert s.events == []


def test_passing_through_fist_into_thumb_is_not_play_pause():
    s = Sim()
    s.hold(g.FIST, 0.4)                               # hand closes on the way...
    s.hold(g.THUMB_RIGHT, 1.0)                        # ...to a thumb sign
    assert s.events == ["next_track"]


# --- thumbs ----------------------------------------------------------------------------
def test_thumb_right_next_track_once():
    s = Sim()
    s.hold(g.THUMB_RIGHT, 2.0)
    assert s.events == ["next_track"]


def test_thumb_left_prev_track_once():
    s = Sim()
    s.hold(g.THUMB_LEFT, 2.0)
    assert s.events == ["prev_track"]


def test_thumb_up_held_one_second_about_three_volume_ups():
    s = Sim()
    s.hold(g.THUMB_UP, 1.0)
    assert 2 <= len(s.events) <= 4 and set(s.events) == {"volume_up"}, s.events


def test_thumb_down_volume_down_and_stops_when_shape_changes():
    s = Sim()
    s.hold(g.THUMB_DOWN, 1.0)
    n = len(s.events)
    assert n >= 2 and set(s.events) == {"volume_down"}
    s.hold(g.OPEN, 0.5)                               # shape changed -> stops
    assert s.events.count("volume_down") == n and len(s.events) == n


# --- OPEN: app swipes only ---------------------------------------------------------------
def test_open_fast_right_and_left_switch_apps():
    s = Sim()
    s.swipe(0.35)
    assert s.events == ["next_app"]
    s.away(1.5)
    s.swipe(-0.35)
    assert s.events == ["next_app", "prev_app"]


def test_open_held_still_does_nothing():
    s = Sim()
    s.hold(g.OPEN, 3.0)
    assert s.events == []


def test_open_fast_up_down_does_nothing():
    s = Sim()
    s.swipe(0, 0.35)
    s.away(1.5)
    s.swipe(0, -0.35)
    assert s.events == []


def _right_then_back_left(s):
    s.hold(g.OPEN, 0.2, 0.3, 0.5)
    s.move(g.OPEN, (0.3, 0.5), (0.65, 0.5), 0.2)      # swipe right
    s.hold(g.OPEN, 0.55, 0.65, 0.5)                   # pause: global cooldown runs out
    s.move(g.OPEN, (0.65, 0.5), (0.3, 0.5), 0.2)      # back left ~0.85 s after
    s.away(0.1)


def test_return_stroke_is_ignored():
    s = Sim()
    _right_then_back_left(s)
    assert s.events == ["next_app"]
    # Control: without the block the same motion would switch back.
    s = Sim(return_block_seconds=0)
    _right_then_back_left(s)
    assert s.events == ["next_app", "prev_app"]


def test_slow_open_hand_movement_does_nothing():
    s = Sim()
    s.hold(g.OPEN, 0.2, 0.2, 0.5)
    s.move(g.OPEN, (0.2, 0.5), (0.7, 0.5), 1.5)       # 0.5 across in 1.5 s
    s.away(0.1)
    assert s.events == []


@pytest.mark.parametrize("shape", [s for s in g.ALL_SHAPES if s != g.OPEN])
def test_fast_movement_with_other_shapes_is_no_swipe(shape):
    s = Sim()
    s.swipe(0.35, shape=shape)                        # too short to fire the sign itself
    s.away(1.0)
    s.swipe(-0.35, shape=shape)
    assert not ({"next_app", "prev_app"} & set(s.events)), s.events


# --- robustness ----------------------------------------------------------------------------
def test_shape_seen_for_only_two_frames_does_nothing():
    s = Sim()
    for _ in range(20):                               # ONE for 2 frames, then gone
        s.frame(make_hand(g.ONE))
        s.frame(make_hand(g.ONE))
        s.frame(None)
    assert s.events == [] and s.engine.shape == g.NONE


def test_while_off_only_three_works():
    s = Sim(enabled=False)
    for shape in (g.ONE, g.TWO, g.FIST, g.THUMB_UP, g.THUMB_DOWN, g.THUMB_RIGHT, g.THUMB_LEFT):
        s.hold(shape, 1.2)
        s.away(0.5)
    s.swipe(0.35)
    assert s.events == []
    s.hold(g.THREE, 1.3)
    assert s.events == ["toggle"] and s.engine.enabled is True


def test_each_sign_triggers_only_its_own_action():
    expected = {g.ONE: ["minimize"], g.TWO: ["restore"], g.THREE: ["toggle"],
                g.FIST: ["play_pause"], g.THUMB_RIGHT: ["next_track"],
                g.THUMB_LEFT: ["prev_track"], g.OPEN: []}
    for shape, want in expected.items():
        s = Sim()
        s.hold(shape, 1.5)
        assert s.events == want, shape


def test_config_overrides():
    s = Sim(sign_hold_seconds=2.0, thumb_tucked=0.1)
    s.hold(g.ONE, 1.0)
    assert s.events == []                             # hold time now 2 s
    assert g.classify(make_hand(g.FIST), thumb_tucked=0.1) == g.NONE
