"""
Manual check of window_actions.py on the real desktop (not a pytest file).

Opens its own Notepad, then: focus -> minimize -> restore (stack) ->
restore (EnumWindows fallback) -> skip a dead handle -> switch next/prev ->
closes Notepad again.

Run:  .venv\\Scripts\\python tests\\try_window_actions.py
"""

import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import window_actions as wa  # noqa: E402

WM_CLOSE = 0x0010
results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(f"  [{'PASS' if ok else 'FAIL'}] {name} {detail}")


def fg():
    return wa.user32.GetForegroundWindow()


def find_new_notepad(before):
    for _ in range(50):
        for h in wa.list_app_windows():
            if h not in before and "Notepad" in wa._title(h):
                return h
        time.sleep(0.2)
    return None


before = set(wa.list_app_windows())
subprocess.Popen(["notepad.exe"])
np_ = find_new_notepad(before)
if not np_:
    sys.exit("Could not find the new Notepad window")
print(f"Notepad hwnd={np_:#x} title={wa._title(np_)!r}")
time.sleep(0.5)

try:
    check("bring_to_front", wa.bring_to_front(np_) and fg() == np_)
    time.sleep(0.3)

    t = wa.minimize_active()
    time.sleep(0.3)
    check("minimize_active", bool(wa.user32.IsIconic(np_)), f"-> {t!r}, stack={wa.stack_size()}")

    t = wa.restore_last()
    time.sleep(0.3)
    check("restore_last (stack)", not wa.user32.IsIconic(np_) and fg() == np_, f"-> {t!r}")

    # Fallback: minimize, then empty the stack so EnumWindows must find it.
    wa.minimize_active(); time.sleep(0.3)
    wa._minimized_stack.clear()
    t = wa.restore_last(); time.sleep(0.3)
    check("restore_last (EnumWindows fallback)", not wa.user32.IsIconic(np_), f"-> {t!r}")

    # Dead handle on top of the stack must be skipped.
    wa.bring_to_front(np_); time.sleep(0.2)
    wa.minimize_active(); time.sleep(0.3)
    wa._minimized_stack.append(0x7FFF0001)   # not a real window
    t = wa.restore_last(); time.sleep(0.3)
    check("restore_last skips closed window", not wa.user32.IsIconic(np_), f"-> {t!r}")

    # A window restored by hand must be skipped (not "restored" again).
    wa.bring_to_front(np_); time.sleep(0.2)
    wa.minimize_active(); time.sleep(0.3)
    wa.user32.ShowWindow(np_, wa.SW_RESTORE); time.sleep(0.3)   # user restores it
    real_list = wa.list_app_windows
    wa.list_app_windows = lambda *a, **k: []     # no fallback: don't touch your windows
    try:
        t = wa.restore_last()
    finally:
        wa.list_app_windows = real_list
    check("restore_last skips already-restored window", t is None and wa.stack_size() == 0,
          f"-> {t!r}")

    # Switching: next twice returns to where we started (like Alt+Tab).
    wa.bring_to_front(np_); time.sleep(0.3)
    wins = wa.list_app_windows(include_minimized=False)
    print("  app windows (z-order):", [wa._title(h)[:30] for h in wins[:6]])
    t1 = wa.switch_next(); time.sleep(0.4)
    check("switch_next changes focus", fg() != np_ and t1 is not None, f"-> {t1!r}")
    t2 = wa.switch_next(); time.sleep(0.4)
    check("switch_next again returns", fg() == np_, f"-> {t2!r}")
    t3 = wa.switch_prev(); time.sleep(0.4)
    check("switch_prev changes focus", fg() != np_ and t3 is not None, f"-> {t3!r}")
    wa.bring_to_front(np_); time.sleep(0.3)

    # Our own process / no foreground: never crash.
    check("garbage handle is safe", wa.bring_to_front(0x7FFF0001) is False)
finally:
    wa.user32.PostMessageW(np_, WM_CLOSE, 0, 0)

print(f"\n{sum(results)}/{len(results)} checks passed")
sys.exit(0 if all(results) else 1)
