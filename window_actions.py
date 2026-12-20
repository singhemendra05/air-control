"""
window_actions.py - minimize / restore / switch windows with Win32 via ctypes.

Every public function returns the title of the window it acted on (a str)
or None if nothing was done. Errors are logged and never raised, so a closed
or misbehaving window can never crash AirControl.
"""

from __future__ import annotations

import ctypes
import logging
import os
import threading
import time
from ctypes import wintypes

log = logging.getLogger("aircontrol.windows")

user32 = ctypes.WinDLL("user32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")

# --- Win32 constants -------------------------------------------------------
SW_MINIMIZE = 6
SW_RESTORE = 9
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
WS_EX_NOACTIVATE = 0x08000000
GW_OWNER = 4
DWMWA_CLOAKED = 14
VK_UNASSIGNED = 0x88                # no meaning to any app; only lifts the focus lock
KEYEVENTF_KEYUP = 0x0002
SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}

# --- function prototypes (explicit types = no 64-bit handle truncation) -----
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetShellWindow.restype = wintypes.HWND
user32.GetDesktopWindow.restype = wintypes.HWND
user32.GetWindow.restype = wintypes.HWND
user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsIconic.argtypes = [wintypes.HWND]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.BringWindowToTop.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t]
dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD,
                                         ctypes.c_void_p, wintypes.DWORD]

_OWN_PID = os.getpid()

# Stack of windows WE minimized (last-in, first-out). Lock: the camera thread
# and a manual test script may both use it.
_minimized_stack: list[int] = []
_stack_lock = threading.Lock()


# --- small helpers ------------------------------------------------------------
def _title(hwnd) -> str:
    try:
        n = user32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        return buf.value
    except Exception:
        return ""


def _class_name(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def _pid(hwnd) -> int:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def _is_cloaked(hwnd) -> bool:
    """Hidden UWP / other-virtual-desktop windows are 'cloaked' by DWM."""
    cloaked = ctypes.c_int(0)
    hr = dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED,
                                      ctypes.byref(cloaked), ctypes.sizeof(cloaked))
    return hr == 0 and cloaked.value != 0


def _is_shell(hwnd) -> bool:
    """Desktop, taskbar and friends."""
    return (hwnd == user32.GetShellWindow()
            or hwnd == user32.GetDesktopWindow()
            or _class_name(hwnd) in SHELL_CLASSES)


def is_own(hwnd) -> bool:
    return _pid(hwnd) == _OWN_PID


def is_app_window(hwnd) -> bool:
    """A 'real' app window, roughly what Alt+Tab shows."""
    try:
        if not hwnd or not user32.IsWindowVisible(hwnd):
            return False
        if user32.GetWindowTextLengthW(hwnd) == 0:
            return False
        ex = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
        if ex & WS_EX_TOOLWINDOW or ex & WS_EX_NOACTIVATE:
            return False
        # Owned popups (dialogs etc.) are skipped unless they opt in.
        if user32.GetWindow(hwnd, GW_OWNER) and not ex & WS_EX_APPWINDOW:
            return False
        if _is_cloaked(hwnd) or is_own(hwnd) or _is_shell(hwnd):
            return False
        return True
    except Exception as e:
        log.debug("is_app_window(%s) failed: %s", hwnd, e)
        return False


def list_app_windows(include_minimized: bool = True) -> list[int]:
    """App windows in z-order, topmost first."""
    found: list[int] = []

    def cb(hwnd, _lparam):
        try:
            if is_app_window(hwnd) and (include_minimized or not user32.IsIconic(hwnd)):
                found.append(hwnd)
        except Exception:
            pass
        return True                          # keep enumerating

    try:
        user32.EnumWindows(WNDENUMPROC(cb), 0)
    except Exception as e:
        log.error("EnumWindows failed: %s", e)
    return found


# --- actions --------------------------------------------------------------------
def bring_to_front(hwnd) -> bool:
    """
    Focus a window. Windows refuses SetForegroundWindow from background apps;
    the standard workaround is a synthetic key tap first, which makes our
    process the source of the "last input event" and lifts the lock.
    The key is an unassigned one, NOT Alt: a lone Alt tap that lands in the
    new window moves Edge/Chrome focus to their "..." menu button, after
    which page shortcuts (YouTube's Shift+N) stop working.
    """
    try:
        if not user32.IsWindow(hwnd):
            return False
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        user32.keybd_event(VK_UNASSIGNED, 0, 0, 0)
        user32.keybd_event(VK_UNASSIGNED, 0, KEYEVENTF_KEYUP, 0)
        ok = bool(user32.SetForegroundWindow(hwnd))
        user32.BringWindowToTop(hwnd)
        if not ok:
            log.warning("SetForegroundWindow refused for %r", _title(hwnd))
        return ok
    except Exception as e:
        log.error("bring_to_front(%s) failed: %s", hwnd, e)
        return False


def minimize_active() -> str | None:
    """Minimize the foreground window and remember it for restore_last()."""
    try:
        hwnd = user32.GetForegroundWindow()
        if not hwnd or is_own(hwnd) or _is_shell(hwnd):
            log.info("minimize: foreground is ours / desktop / taskbar - skipped")
            return None
        title = _title(hwnd)
        user32.ShowWindow(hwnd, SW_MINIMIZE)
        with _stack_lock:
            if hwnd in _minimized_stack:
                _minimized_stack.remove(hwnd)
            _minimized_stack.append(hwnd)
        log.info("minimized %r", title)
        return title or "window"
    except Exception as e:
        log.error("minimize_active failed: %s", e)
        return None


def restore_last() -> str | None:
    """Restore the most recently minimized window (LIFO)."""
    try:
        while True:
            with _stack_lock:
                if not _minimized_stack:
                    break
                hwnd = _minimized_stack.pop()
            # Skip windows closed since then, or already restored some other way.
            if user32.IsWindow(hwnd) and user32.IsIconic(hwnd):
                title = _title(hwnd)
                user32.ShowWindow(hwnd, SW_RESTORE)
                bring_to_front(hwnd)
                log.info("restored %r (from stack)", title)
                return title or "window"

        # Stack empty: fall back to a minimized window found on screen.
        # Minimized windows sink to the bottom of the z-order, so the
        # last one in the list is the most recently minimized.
        minimized = [h for h in list_app_windows() if user32.IsIconic(h)]
        if minimized:
            hwnd = minimized[-1]
            title = _title(hwnd)
            user32.ShowWindow(hwnd, SW_RESTORE)
            bring_to_front(hwnd)
            log.info("restored %r (found by EnumWindows)", title)
            return title or "window"
        log.info("restore: nothing minimized")
        return None
    except Exception as e:
        log.error("restore_last failed: %s", e)
        return None


def _switch(pick_last: bool) -> str | None:
    # Minimized windows are left out on purpose: they belong to the
    # swipe-up / restore stack, so switching never un-minimizes them.
    wins = list_app_windows(include_minimized=False)
    if len(wins) < 2:
        log.info("switch: fewer than 2 app windows")
        return None
    hwnd = wins[-1] if pick_last else wins[1]
    title = _title(hwnd)
    if bring_to_front(hwnd):
        log.info("switched to %r", title)
        return title or "window"
    return None


def switch_next() -> str | None:
    """Like a quick Alt+Tab: bring the 2nd window in z-order to the front."""
    try:
        return _switch(pick_last=False)
    except Exception as e:
        log.error("switch_next failed: %s", e)
        return None


def switch_prev() -> str | None:
    """Bring the bottom-most app window to the front (cycles backwards)."""
    try:
        return _switch(pick_last=True)
    except Exception as e:
        log.error("switch_prev failed: %s", e)
        return None


def stack_size() -> int:
    with _stack_lock:
        return len(_minimized_stack)


# --- what is in front (for next / previous video) --------------------------------
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                                wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

from media_actions import BROWSERS  # noqa: E402  (one list, shared)

# UI Automation ids (UIAutomationClient.h)
UIA_ControlTypePropertyId = 30003
UIA_EditControlTypeId = 50004
UIA_ValueValuePropertyId = 30045
TreeScope_Descendants = 4

_uia_local = threading.local()           # one UIA object per thread (COM rules)


def _process_name(hwnd) -> str:
    """Lower-case exe name of the window's process, e.g. 'msedge.exe'."""
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, _pid(hwnd))
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(520)
        size = wintypes.DWORD(520)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value).lower()
        return ""
    finally:
        kernel32.CloseHandle(h)


def _uia():
    uia = getattr(_uia_local, "uia", None)
    if uia is None:
        import comtypes
        import comtypes.client
        try:
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        except OSError:
            pass                             # this thread already has COM set up
        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen.UIAutomationClient import CUIAutomation, IUIAutomation
        uia = comtypes.client.CreateObject(CUIAutomation, interface=IUIAutomation)
        _uia_local.uia = uia
    return uia


def browser_url(hwnd) -> str:
    """
    Text of the browser's address bar (the first edit box in the window),
    read locally with Windows UI Automation. '' if it can't be read.
    """
    try:
        uia = _uia()
        root = uia.ElementFromHandle(hwnd)
        cond = uia.CreatePropertyCondition(UIA_ControlTypePropertyId, UIA_EditControlTypeId)
        edit = root.FindFirst(TreeScope_Descendants, cond)
        if not edit:
            return ""
        return str(edit.GetCurrentPropertyValue(UIA_ValueValuePropertyId) or "")
    except Exception as e:
        log.debug("browser_url failed: %s", e)
        return ""


UIA_DocumentControlTypeId = 50030


def focus_web_page(hwnd) -> None:
    """
    In a browser, make sure keyboard focus is inside the web page, not on the
    address bar or a toolbar button, so page shortcuts reach the site.
    Leaves focus alone if it is already somewhere in the page.
    """
    try:
        uia = _uia()
        walker = uia.ControlViewWalker
        el = uia.GetFocusedElement()
        for _ in range(60):                  # walk up: is focus inside a page?
            if not el:
                break
            if el.CurrentControlType == UIA_DocumentControlTypeId:
                return
            el = walker.GetParentElement(el)
        root = uia.ElementFromHandle(hwnd)
        cond = uia.CreatePropertyCondition(UIA_ControlTypePropertyId, UIA_DocumentControlTypeId)
        doc = root.FindFirst(TreeScope_Descendants, cond)
        if doc:
            doc.SetFocus()
            time.sleep(0.15)                 # let the page take focus before keys arrive
            log.info("moved focus into the web page")
    except Exception as e:
        log.debug("focus_web_page failed: %s", e)


def foreground_info() -> tuple[int | None, str, str, str]:
    """(hwnd, process exe, window title, address-bar url) of the window the
    user is looking at: the foreground one, or the one behind our preview."""
    try:
        hwnd = user32.GetForegroundWindow()
        if hwnd and is_own(hwnd):
            # Our preview window has focus (e.g. it was clicked): the user
            # means the app window right behind it.
            behind = list_app_windows(include_minimized=False)
            hwnd = behind[0] if behind else None
        if not hwnd:
            return None, "", "", ""
        proc = _process_name(hwnd)
        url = browser_url(hwnd) if proc in BROWSERS else ""
        return hwnd, proc, _title(hwnd), url
    except Exception as e:
        log.error("foreground_info failed: %s", e)
        return None, "", "", ""


def ensure_foreground(hwnd) -> bool:
    """Make sure key presses will reach hwnd (focus it if it isn't in front)."""
    try:
        if user32.GetForegroundWindow() == hwnd:
            return True
        log.info("focusing %r before sending keys", _title(hwnd))
        ok = bring_to_front(hwnd)
        time.sleep(0.15)                     # let Windows move keyboard focus
        return ok and user32.GetForegroundWindow() == hwnd
    except Exception as e:
        log.error("ensure_foreground failed: %s", e)
        return False
