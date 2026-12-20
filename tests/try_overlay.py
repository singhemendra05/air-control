"""
Manual check of overlay.py: shows a toast and verifies it is visible,
click-through, no-activate, and that the foreground window did NOT change.

Run:  .venv\\Scripts\\python tests\\try_overlay.py [screenshot.png] [text]
"""

import os
import sys
import tkinter as tk

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import overlay as ov_mod  # noqa: E402

u = ov_mod.user32
u.GetForegroundWindow.restype = ov_mod.wintypes.HWND
u.IsWindowVisible.argtypes = [ov_mod.wintypes.HWND]
results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(f"  [{'PASS' if ok else 'FAIL'}] {name} {detail}")


ov_mod.enable_dpi_awareness()
root = tk.Tk()
root.withdraw()
fg_before = u.GetForegroundWindow()
ov = ov_mod.Overlay(root)


def during():
    check("overlay visible", bool(u.IsWindowVisible(ov.hwnd)))
    check("focus unchanged", u.GetForegroundWindow() == fg_before)
    ex = u.GetWindowLongPtrW(ov.hwnd, ov_mod.GWL_EXSTYLE)
    check("click-through + no-activate + topmost",
          all(ex & f for f in (ov_mod.WS_EX_TRANSPARENT, ov_mod.WS_EX_NOACTIVATE,
                               ov_mod.WS_EX_TOOLWINDOW, ov_mod.WS_EX_TOPMOST)))
    if len(sys.argv) > 1:
        from PIL import ImageGrab
        x, y = ov.win.winfo_rootx(), ov.win.winfo_rooty()
        w, h = ov.win.winfo_width(), ov.win.winfo_height()
        ImageGrab.grab((x - 10, y - 10, x + w + 10, y + h + 10), include_layered_windows=True).save(sys.argv[1])


def after():
    check("hidden after 1 s", not u.IsWindowVisible(ov.hwnd))
    check("focus still unchanged", u.GetForegroundWindow() == fg_before)
    root.destroy()


root.after(100, ov.show, sys.argv[2] if len(sys.argv) > 2 else "⬇ Minimized")
root.after(500, during)
root.after(1500, after)
root.mainloop()
print(f"\n{sum(results)}/{len(results)} checks passed")
sys.exit(0 if all(results) else 1)
