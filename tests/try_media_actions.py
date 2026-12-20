"""
Manual check of media_actions.py.

By default sends only volume up then volume down (net change: none) - you
should see the Windows volume popup. With --all it also sends next track,
previous track and play/pause twice (start something in Spotify/YouTube first).

Run:  .venv\\Scripts\\python tests\\try_media_actions.py [--all]
"""

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import media_actions as m  # noqa: E402

steps = [("volume up", m.volume_up), ("volume down", m.volume_down)]
if "--all" in sys.argv:
    steps += [("next track", m.next_track), ("previous track", m.prev_track),
              ("play/pause", m.play_pause), ("play/pause", m.play_pause)]

ok = True
for name, fn in steps:
    r = fn()
    ok &= r
    print(f"  [{'PASS' if r else 'FAIL'}] {name}")
    time.sleep(0.8)
sys.exit(0 if ok else 1)
