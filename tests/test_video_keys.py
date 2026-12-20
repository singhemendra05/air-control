"""
Unit tests for media_actions.video_keys (which key goes to which app).
Pure logic: no keys are pressed.

Run:  .venv\\Scripts\\python -m pytest -q
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import media_actions as m  # noqa: E402

SHIFT_N = ((m.VK_SHIFT,), m.VK_N)
SHIFT_P = ((m.VK_SHIFT,), m.VK_P)
ALT_LEFT = ((m.VK_MENU,), m.VK_LEFT)
DOWN = ((), m.VK_DOWN)
UP = ((), m.VK_UP)


@pytest.mark.parametrize("proc,title,url,forward,expected", [
    # YouTube watch page
    ("msedge.exe", "Cat video - YouTube", "https://www.youtube.com/watch?v=abc", True, SHIFT_N),
    ("chrome.exe", "Cat video - YouTube", "youtube.com/watch?v=abc", False, ALT_LEFT),
    ("msedge.exe", "Cat video - YouTube", "youtube.com/watch?v=abc&list=PL1", False, SHIFT_P),
    # Shorts and Reels
    ("msedge.exe", "#shorts - YouTube", "youtube.com/shorts/xyz", True, DOWN),
    ("firefox.exe", "#shorts - YouTube", "https://www.youtube.com/shorts/xyz", False, UP),
    ("msedge.exe", "Instagram", "instagram.com/reels/C1abc/", True, DOWN),
    ("brave.exe", "Instagram", "https://www.instagram.com/reel/C1abc/", False, UP),
    # address bar unreadable: decide by title
    ("msedge.exe", "Cat video - YouTube", "", True, SHIFT_N),
    ("msedge.exe", "Cat video - YouTube", "", False, ALT_LEFT),
    # fullscreen: we read YouTube's search box instead of the address bar
    ("msedge.exe", "Cat video - YouTube", "darts world cup", True, SHIFT_N),
    ("msedge.exe", "Cat video - YouTube", "darts", False, ALT_LEFT),
    ("msedge.exe", "Instagram", "", True, DOWN),
    # desktop players
    ("vlc.exe", "movie.mp4 - VLC media player", "", True, ((), m.VK_N)),
    ("VLC.EXE", "movie.mp4 - VLC media player", "", False, ((), m.VK_P)),
    ("wmplayer.exe", "Windows Media Player", "", True, ((m.VK_CONTROL,), m.VK_F)),
    ("Microsoft.Media.Player.exe", "Media Player", "", False, ((m.VK_CONTROL,), m.VK_B)),
    ("ApplicationFrameHost.exe", "Media Player", "", True, ((m.VK_CONTROL,), m.VK_F)),
])
def test_video_apps(proc, title, url, forward, expected):
    assert m.video_keys(proc, title, url, forward) == expected


@pytest.mark.parametrize("proc,title,url", [
    ("spotify.exe", "Spotify Premium", ""),                       # music app: songs
    ("msedge.exe", "YouTube Music", "music.youtube.com/watch?v=abc"),
    ("msedge.exe", "YouTube Music", ""),
    ("msedge.exe", "Google", "google.com/search?q=cats"),         # ordinary web page
    ("msedge.exe", "YouTube", "youtube.com/"),                    # YouTube home, no video
    ("instagram.com", "", ""),                                    # junk process name
    ("", "", ""),                                                 # nothing in front
    ("applicationframehost.exe", "Settings", ""),
])
def test_everything_else_uses_song_keys(proc, title, url):
    assert m.video_keys(proc, title, url, True) is None
    assert m.video_keys(proc, title, url, False) is None
