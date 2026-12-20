"""
media_actions.py - media keys via Win32 keybd_event (ctypes).

These are the same virtual keys a keyboard's media buttons send, so they
work with Spotify, YouTube, VLC, browsers, etc., and volume changes show the
normal Windows volume popup. Every function returns True on success and
never raises.
"""

from __future__ import annotations

import ctypes
import logging
from ctypes import wintypes

log = logging.getLogger("aircontrol.media")

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t]
user32.keybd_event.restype = None

VK_MEDIA_PLAY_PAUSE = 0xB3
VK_MEDIA_NEXT_TRACK = 0xB0
VK_MEDIA_PREV_TRACK = 0xB1
VK_VOLUME_UP = 0xAF
VK_VOLUME_DOWN = 0xAE
KEYEVENTF_EXTENDEDKEY = 0x0001      # media keys are "extended" keys
KEYEVENTF_KEYUP = 0x0002


def _tap(vk: int, name: str) -> bool:
    """Press and release one virtual key."""
    try:
        user32.keybd_event(vk, 0, KEYEVENTF_EXTENDEDKEY, 0)
        user32.keybd_event(vk, 0, KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP, 0)
        log.info("media key: %s", name)
        return True
    except Exception as e:
        log.error("media key %s failed: %s", name, e)
        return False


def play_pause() -> bool:
    return _tap(VK_MEDIA_PLAY_PAUSE, "play/pause")


def next_track() -> bool:
    return _tap(VK_MEDIA_NEXT_TRACK, "next track")


def prev_track() -> bool:
    return _tap(VK_MEDIA_PREV_TRACK, "previous track")


def volume_up() -> bool:
    return _tap(VK_VOLUME_UP, "volume up")


def volume_down() -> bool:
    return _tap(VK_VOLUME_DOWN, "volume down")


# --- next / previous VIDEO ----------------------------------------------------------
# Many video players and sites ignore the media track keys, so for those we
# send the app's own shortcut instead.
VK_SHIFT, VK_CONTROL, VK_MENU = 0x10, 0x11, 0x12
VK_LEFT, VK_UP, VK_RIGHT, VK_DOWN = 0x25, 0x26, 0x27, 0x28
VK_B, VK_F, VK_N, VK_P = 0x42, 0x46, 0x4E, 0x50
_EXTENDED = {VK_LEFT, VK_UP, VK_RIGHT, VK_DOWN}

BROWSERS = {"msedge.exe", "chrome.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe"}
MEDIA_PLAYERS = {"wmplayer.exe", "microsoft.media.player.exe"}

Keys = tuple[tuple[int, ...], int]          # (modifier keys, main key)


def video_keys(process: str, title: str, url: str, forward: bool) -> Keys | None:
    """
    The app's own shortcut for next (forward=True) / previous video, or None
    when the foreground app isn't a known video app (then the song keys are used).
    """
    process, title, url = process.lower(), title.lower(), url.lower().strip()
    if " " in url or "." not in url:
        url = ""     # not an address (fullscreen hides the bar; we may have read a search box)
    if process in BROWSERS:
        if "music.youtube.com" in url or "youtube music" in title:
            return None                                   # music: media keys work there
        if "youtube.com/shorts/" in url or ("instagram.com" in url and "/reel" in url):
            return ((), VK_DOWN if forward else VK_UP)
        if "youtube.com/watch" in url:
            if forward:
                return ((VK_SHIFT,), VK_N)
            return ((VK_SHIFT,), VK_P) if "list=" in url else ((VK_MENU,), VK_LEFT)
        if not url:                                       # address bar unreadable: go by title
            if "youtube" in title:      # playlist unknown: Back always works for previous
                return ((VK_SHIFT,), VK_N) if forward else ((VK_MENU,), VK_LEFT)
            if "instagram" in title:
                return ((), VK_DOWN if forward else VK_UP)
        return None
    if process == "vlc.exe":
        return ((), VK_N if forward else VK_P)
    if process in MEDIA_PLAYERS or (process == "applicationframehost.exe" and "media player" in title):
        return ((VK_CONTROL,), VK_F if forward else VK_B)
    return None


user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
user32.MapVirtualKeyW.restype = wintypes.UINT


def _scan(vk: int) -> int:
    """Hardware scan code for a virtual key (like a real keyboard sends)."""
    try:
        return user32.MapVirtualKeyW(vk, 0) & 0xFF     # MAPVK_VK_TO_VSC
    except Exception:
        return 0


def _combo(mods: tuple[int, ...], vk: int) -> bool:
    """Press modifiers + key, then release everything (always, even on error)."""
    pressed: list[int] = []
    try:
        for m in mods:
            user32.keybd_event(m, _scan(m), 0, 0)
            pressed.append(m)
        flag = KEYEVENTF_EXTENDEDKEY if vk in _EXTENDED else 0
        user32.keybd_event(vk, _scan(vk), flag, 0)
        user32.keybd_event(vk, _scan(vk), flag | KEYEVENTF_KEYUP, 0)
        return True
    except Exception as e:
        log.error("key combo %s+%#x failed: %s", mods, vk, e)
        return False
    finally:
        for m in reversed(pressed):
            try:
                user32.keybd_event(m, _scan(m), KEYEVENTF_KEYUP, 0)
            except Exception:
                pass


def _skip(forward: bool) -> str | None:
    """Next/previous video in a video app, otherwise next/previous song.
    Returns the popup text, or None if the key press failed."""
    import window_actions as wa              # lazy: keeps this module light for tests
    hwnd, proc, title, url = wa.foreground_info()
    keys = video_keys(proc, title, url, forward)
    word = "Next" if forward else "Previous"
    icon = "⏭" if forward else "⏮"
    if keys:
        log.info("%s video in %s (url %r): keys %s", word.lower(), proc, url[:80], keys)
        # The app's own shortcut only works if that window has keyboard focus
        # (our preview window may have it).
        if not wa.ensure_foreground(hwnd):
            log.warning("could not focus %s; keys may go elsewhere", proc)
        if proc in BROWSERS:
            wa.focus_web_page(hwnd)
        return f"{icon} {word} video" if _combo(*keys) else None
    log.info("no video app in front (%s, %r, url %r): song key", proc, title[:60], url[:80])
    ok = next_track() if forward else prev_track()
    return f"{icon} {word} song" if ok else None


def skip_next() -> str | None:
    return _skip(True)


def skip_prev() -> str | None:
    return _skip(False)
