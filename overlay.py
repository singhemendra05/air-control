"""
overlay.py - small "toast" popup in the bottom-right corner.

A rounded, dark, semi-transparent box that shows e.g. "⬇ Minimized" for one
second. It is always on top, click-through, and NEVER takes focus (taking
focus would break the window actions it is reporting on).

tkinter must run on the main thread: create Overlay(root) there and call
overlay.show(text) from the main thread only (main.py relays messages from
the camera thread through a queue.Queue).
"""

from __future__ import annotations

import ctypes
import logging
import tkinter as tk
import tkinter.font as tkfont
from ctypes import wintypes

log = logging.getLogger("aircontrol.overlay")

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.GetAncestor.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, wintypes.UINT]

GA_ROOT = 2
GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020      # mouse clicks pass through
WS_EX_TOOLWINDOW = 0x00000080       # no taskbar button, not in Alt+Tab
WS_EX_NOACTIVATE = 0x08000000       # never becomes the foreground window
WS_EX_TOPMOST = 0x00000008
SW_HIDE = 0
SW_SHOWNOACTIVATE = 4
HWND_TOPMOST = wintypes.HWND(-1)
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE, SWP_SHOWWINDOW = 0x1, 0x2, 0x10, 0x40

SPI_GETWORKAREA = 0x0030


def enable_dpi_awareness() -> None:
    """Call before creating Tk: crisp text and real pixel coordinates on scaled displays."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)      # per-monitor aware
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _work_area() -> tuple[int, int, int, int] | None:
    """Screen area not covered by the taskbar: (left, top, right, bottom)."""
    try:
        r = wintypes.RECT()
        if ctypes.windll.user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(r), 0):
            return r.left, r.top, r.right, r.bottom
    except Exception:
        pass
    return None


WARM_UP_TEXT = "☝✌3️⃣⏸✊🔊🔉⏭⏮⬅➡⚠"     # every icon the toasts use
KEY_COLOR = "#010203"             # painted pixels of this colour are fully transparent
BG = "#1e1f24"
FG = "#ffffff"


class Overlay:
    def __init__(self, root: tk.Tk, duration_ms: int = 1000, margin: int = 24):
        self.root = root
        self.duration_ms = duration_ms
        self.margin = margin
        self._hide_job = None

        win = self.win = tk.Toplevel(root)
        win.withdraw()
        win.overrideredirect(True)                    # no title bar / border
        win.attributes("-topmost", True)
        win.attributes("-alpha", 0.88)
        win.attributes("-transparentcolor", KEY_COLOR)
        win.configure(bg=KEY_COLOR)

        self.font = tkfont.Font(family="Segoe UI Semibold", size=14)
        self.canvas = tk.Canvas(win, bg=KEY_COLOR, highlightthickness=0, bd=0)
        self.canvas.pack()

        # Map once (invisible) so the real HWND exists, then make it
        # click-through + no-activate. From now on we show/hide it with
        # ShowWindow(SW_SHOWNOACTIVATE / SW_HIDE) instead of deiconify(),
        # which could activate it.
        win.geometry("1x1+-100+-100")
        win.deiconify()
        win.update_idletasks()
        self.hwnd = user32.GetAncestor(win.winfo_id(), GA_ROOT)
        self._apply_styles()
        user32.ShowWindow(self.hwnd, SW_HIDE)
        self._warm_up_fonts()

    def _warm_up_fonts(self) -> None:
        """
        The first time an emoji is drawn, Windows loads a fallback font
        (~0.5 s). Do that once now, while hidden, so toasts appear instantly.
        """
        try:
            item = self.canvas.create_text(0, 0, text=WARM_UP_TEXT, font=self.font)
            self.font.measure(WARM_UP_TEXT)
            self.win.update_idletasks()
            self.canvas.delete(item)
        except Exception as e:
            log.debug("font warm-up failed: %s", e)

    def _apply_styles(self) -> None:
        try:
            ex = user32.GetWindowLongPtrW(self.hwnd, GWL_EXSTYLE)
            ex |= (WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW
                   | WS_EX_NOACTIVATE | WS_EX_TOPMOST)
            user32.SetWindowLongPtrW(self.hwnd, GWL_EXSTYLE, ex)
        except Exception as e:
            log.error("overlay style failed: %s", e)

    def _rounded_rect(self, w: int, h: int, r: int) -> None:
        c = self.canvas
        c.delete("all")
        # Four corner circles + two rectangles = rounded box.
        for x, y in ((0, 0), (w - 2 * r, 0), (0, h - 2 * r), (w - 2 * r, h - 2 * r)):
            c.create_oval(x, y, x + 2 * r, y + 2 * r, fill=BG, outline=BG)
        c.create_rectangle(r, 0, w - r, h, fill=BG, outline=BG)
        c.create_rectangle(0, r, w, h - r, fill=BG, outline=BG)

    def show(self, text: str) -> None:
        """Show `text` for `duration_ms`. Call from the tkinter (main) thread."""
        try:
            pad_x, pad_y = 22, 12
            w = self.font.measure(text) + 2 * pad_x
            h = self.font.metrics("linespace") + 2 * pad_y
            self.canvas.config(width=w, height=h)
            self._rounded_rect(w, h, 14)
            self.canvas.create_text(w // 2, h // 2, text=text, fill=FG, font=self.font)

            # Bottom-right of the work area (above the taskbar).
            area = _work_area()
            if area:
                right, bottom = area[2], area[3]
            else:
                right, bottom = self.root.winfo_screenwidth(), self.root.winfo_screenheight() - 48
            x = right - w - self.margin
            y = bottom - h - self.margin
            self.win.geometry(f"{w}x{h}+{x}+{y}")
            self.win.update_idletasks()
            self._apply_styles()
            user32.SetWindowPos(self.hwnd, HWND_TOPMOST, x, y, w, h,
                                SWP_NOACTIVATE | SWP_SHOWWINDOW)
            user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)

            if self._hide_job:
                self.root.after_cancel(self._hide_job)
            self._hide_job = self.root.after(self.duration_ms, self.hide)
        except Exception as e:
            log.error("overlay show failed: %s", e)

    def hide(self) -> None:
        self._hide_job = None
        try:
            user32.ShowWindow(self.hwnd, SW_HIDE)
        except Exception:
            pass


if __name__ == "__main__":
    # Quick visual check: cycles through every message without stealing focus.
    enable_dpi_awareness()
    root = tk.Tk()
    root.withdraw()
    ov = Overlay(root)
    msgs = ["☝ Minimized", "✌ Restored", "🔊 Volume up", "🔉 Volume down",
            "⏭ Next song", "⏮ Previous song", "✊ Play/Pause", "⬅ Previous app",
            "➡ Next app", "3️⃣ AirControl ON", "⏸ AirControl OFF"]
    for i, m in enumerate(msgs):
        root.after(200 + i * 1200, ov.show, m)
    root.after(200 + len(msgs) * 1200, root.destroy)
    root.mainloop()
