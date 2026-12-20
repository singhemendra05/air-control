# AirControl

**Control your Windows laptop with simple hand signs in front of the webcam, with no touching and no cloud.**

AirControl turns the webcam you already have into a touch-free remote. Minimize and restore windows, switch apps, play and pause media, skip songs or videos and change the volume, all with hand signs. Everything runs locally on your PC.

![Python](https://img.shields.io/badge/Python-3.10%2B-blue) ![Windows](https://img.shields.io/badge/Windows-10%20%7C%2011-0078D6) ![MediaPipe](https://img.shields.io/badge/MediaPipe-Hand%20Landmarker-orange) ![Tests](https://img.shields.io/badge/tests-74%20passing-brightgreen)

## Features

- ☝️ **Minimize** the active window, and ✌️ **restore** minimized windows in last-in, first-out order
- 🖐️ **Switch apps** with a fast open-hand swipe left or right
- ✊ **Play / Pause** any media app (Spotify, YouTube, VLC, browsers…)
- 👍 👎 **Volume up / down**, repeating while you hold the sign
- 👉 👈 **Next / previous song or video**, aware of the app in front (YouTube, Shorts, Instagram Reels, VLC, Media Player)
- 3️⃣ **ON / OFF with 3 fingers**: index + middle + ring up, thumb and pinky folded
- **One shape per action**: no sign does two things, and an in-between thumb is deliberately ignored, so signs are not misread
- **Feedback popup** in the corner for every action, plus a **tray icon** (green = ON, gray = OFF)
- **Live preview window** showing the hand skeleton, detected sign, hold progress bar, swipe trail and hints ("Fold your thumb")
- **Power saving**: drops to 5 fps when no hand has been seen for 5 seconds
- **100% local and private**: frames are processed in memory and never saved or uploaded
- **Configurable** through `config.json`, with **74 unit tests** that need no camera

## Table of contents

- [The problem it solves](#the-problem-it-solves)
- [Gestures](#gestures)
- [How it works](#how-it-works)
- [Key algorithms](#key-algorithms)
- [Install](#install)
- [Run](#run)
- [Testing](#testing)
- [Configuration](#configuration-configjson)
- [Tips](#tips)
- [Privacy and safety](#privacy-and-safety)
- [Known limits](#known-limits)
- [Project structure](#project-structure)
- [Uninstall](#uninstall)
- [Credits](#credits)

## The problem it solves

Sometimes you can't, or don't want to, touch your laptop. Your hands may be messy while you eat or cook, or you may be across the room or away from the keyboard. AirControl lets you control windows and media from where you are, using only the webcam that is already built in.

## Gestures

Every action has its **own** hand shape; no shape does two things.

| Hand sign | Action |
|---|---|
| ☝️ 1 finger (index only) | Minimize the active window (and remember it) |
| ✌️ 2 fingers (index + middle) | Restore the most recently minimized window (last-in, first-out) |
| 3️⃣ 3 fingers (index + middle + ring up, thumb and pinky folded), held 1 s | Turn AirControl ON / OFF |
| ✊ Fist, thumb tucked in | Play / Pause |
| 👍 Thumb up | Volume up (repeats while held) |
| 👎 Thumb down | Volume down (repeats while held) |
| 👉 Thumb pointing right | Next song / video |
| 👈 Thumb pointing left | Previous song / video |
| 🖐️ Open hand, swiped fast left / right | Switch to the previous / next app window |

How it behaves:

- **Signs fire once.** Hold ☝️ ✌️ 👉 👈 for half a second (✊ for 0.8 s, 3️⃣ for 1 s) and the action happens once; keep holding and nothing else happens. To repeat it, show a different sign or take your hand away for a moment (0.3 s).
- **Volume repeats** every 0.25 s while you hold the thumb up or down, and stops as soon as you change the sign.
- **The open hand only swipes.** Holding an open hand still does nothing. Swipes must be fast (20% of the frame within 0.4 s) and horizontal; bringing your hand back after a swipe is ignored for 1.2 s, so it doesn't undo the switch.
- **Every sign must be stable for 3 frames** before it counts, and after any action there is a 0.6 s pause before the next one, so passing through one shape on the way to another doesn't trigger it.
- **While OFF**, only 3️⃣ 3 fingers works (to turn it back ON). After an ON/OFF toggle there is an extra 1.5 s cooldown.
- **👉 👈 know which app is in front.** In a video app they skip the video with that app's own shortcut; everywhere else they send the next / previous song media key:

  | Window in front | 👉 Next video | 👈 Previous video |
  |---|---|---|
  | YouTube video in Edge / Chrome / Firefox / Brave / Opera / Vivaldi | Shift+N | Shift+P in a playlist, otherwise browser Back (Alt+←) |
  | YouTube Shorts, Instagram Reels | ↓ | ↑ |
  | VLC | N | P |
  | Media Player / Windows Media Player | Ctrl+F | Ctrl+B |
  | Anything else (Spotify, YouTube Music, …) | Next song | Previous song |

  To tell a normal YouTube video from Shorts, AirControl reads the browser's address bar locally with Windows UI Automation (nothing is sent anywhere). If it can't be read, it goes by the window title.

A small popup in the bottom-right corner confirms each action ("☝ Minimized", "✊ Play/Pause", "⏭ Next song", "⏭ Next video", "3️⃣ AirControl ON", …). Volume changes show the normal Windows volume popup.

## How it works

```
 ┌──────────┐   frame    ┌──────────────────┐  21 landmarks  ┌────────────────┐
 │  Webcam  │ ─────────► │ MediaPipe Hand   │ ─────────────► │ gestures.py    │
 │ camera.py│  640x480   │ Landmarker       │   (x, y) each  │ classify shape │
 │ mirrored │  ≤20 fps   │ hand_tracker.py  │                │ + state machine│
 └──────────┘            └──────────────────┘                └───────┬────────┘
                                                                     │ event
                    ┌────────────────────────────────────────────────┤
                    ▼                        ▼                       ▼
          ┌──────────────────┐   ┌──────────────────────┐   ┌─────────────────┐
          │ window_actions.py│   │ media_actions.py     │   │ ON / OFF toggle │
          │ Win32 (ctypes):  │   │ media keys, volume,  │   │ tray icon state │
          │ minimize/restore │   │ per-app video keys   │   │                 │
          │ switch windows   │   │                      │   │                 │
          └────────┬─────────┘   └──────────┬───────────┘   └────────┬────────┘
                   └────────────────────────┼────────────────────────┘
                                            ▼
                               ui_queue ──► overlay.py (feedback popup)
```

AirControl runs three threads:

| Thread | Job |
|---|---|
| **Main thread** | tkinter: the feedback overlay; polls a `queue.Queue` for messages |
| **Camera thread** | webcam → MediaPipe → gesture engine → Windows / media actions, plus the optional OpenCV preview window |
| **Tray thread** | pystray icon with *Enabled*, *Show preview* and *Quit* |

The camera and tray threads never touch tkinter directly; they post messages to the queue and the main thread handles them. Only one copy of AirControl can run at a time (a named Windows mutex).

## Key algorithms

**1. Finger detection.** Each of the four fingers counts as *extended* when its tip is farther from the wrist than its middle (PIP) joint. This works at any hand angle and distance.

**2. Scale-free thumb test.** Every distance is divided by the *hand size*, the wrist-to-middle-finger-base distance, so it works whether your hand is near the camera or far away. The thumb ratio is `distance(thumb tip, index base) / hand size`:

| Thumb ratio | Meaning |
|---|---|
| `< 0.45` (`thumb_tucked`) | Thumb **tucked** (needed for ✊ fist and 3️⃣ three) |
| `> 0.6` (`thumb_out`) | Thumb **out** (needed for 👍 👎 👉 👈) |
| in between | **Unclear**, so it gives NONE on purpose. This gap keeps the fist and the thumb signs apart and stops 3 fingers from being misread |

**3. Thumb direction.** For the thumb signs, the vector from the thumb base to the tip must point clearly along one axis (the bigger axis must be ≥ 1.3× the smaller one). Diagonal thumbs give NONE.

**4. Shape confirmation and one-shot firing.** A shape counts only after 3 identical frames in a row. One-shot signs fire once after their hold time and are then *used* until you show a different shape or remove your hand for 0.3 s. A global 0.6 s cooldown follows every action.

**5. Swipe detection.** While the hand is open, the palm centre (the average of the wrist and the four finger bases) is tracked over a 0.4 s window. A swipe fires when the hand moves more than 20% of the frame horizontally and at least 1.5× more horizontally than vertically. The opposite stroke is ignored for 1.2 s, so bringing your hand back doesn't undo the switch.

**6. Restore stack.** Windows minimized with ☝️ are pushed onto a stack, and ✌️ pops the most recent one that still exists and is still minimized. If the stack is empty, AirControl falls back to the most recently minimized window it can find on screen.

## Install

Requires Windows 10/11 and Python 3.10+ (developed on Python 3.14).

```powershell
git clone https://github.com/singhemendra05/air-control.git
cd air-control
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

Download the MediaPipe hand model into `models/` (it's not committed to the repo):

```powershell
mkdir models -Force
Invoke-WebRequest https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/latest/hand_landmarker.task -OutFile models\hand_landmarker.task
```

## Run

```powershell
.venv\Scripts\python main.py        # with a console (logs visible)
.venv\Scripts\pythonw main.py       # no console window
```

- A tray icon appears: **green = ON**, **gray = OFF**. Right-click it for *Enabled*, *Show preview* and *Quit*.
- The preview window shows your hand skeleton, the detected sign (OPEN / ONE / TWO / THREE / FIST / THUMB_UP / THUMB_DOWN / THUMB_LEFT / THUMB_RIGHT / NONE), a progress bar while a sign is held, the palm motion trail while your hand is open, and ON/OFF. Press **Q** in it to quit.
- Turning AirControl OFF from the tray **releases the webcam**. Turning it OFF with 3️⃣ keeps the camera on so 3️⃣ can turn it back ON. If you hold up 3 fingers but your thumb isn't tucked, the preview shows "Fold your thumb".
- Every recognised gesture is written to `air_control.log` (rotated at 1 MB).

## Testing

The gesture logic is pure Python with no camera, Win32 calls or threads, so it is fully unit-tested with fake hand landmarks:

```powershell
.venv\Scripts\python -m pytest -q
```

- `tests/test_gestures.py`: every shape, hold times, fire-once behaviour, re-arming, cooldowns, ON/OFF (including "3 fingers with the thumb out or half out never toggles"), volume repeat, swipes, return-stroke blocking and config overrides
- `tests/test_video_keys.py`: which key is sent to which app for next / previous video

Manual hardware checks: `tests/try_window_actions.py`, `tests/try_media_actions.py`, `tests/try_camera_tracker.py`, `tests/try_overlay.py`.

## Configuration (`config.json`)

| Key | Default | Meaning |
|---|---|---|
| `camera_index` | 0 | Which webcam to use |
| `frame_width` / `frame_height` | 640 / 480 | Capture size |
| `target_fps` | 20 | Max frames processed per second |
| `min_detection_confidence` | 0.6 | MediaPipe hand detection confidence |
| `shape_confirm_frames` | 3 | Frames a sign must be stable before it counts |
| `thumb_out` | 0.6 | Thumb–index-base distance (in hand sizes) above which the thumb is "out" (thumb signs) |
| `thumb_tucked` | 0.45 | …below which it is "tucked" (fist, three). In between = unclear |
| `sign_hold_seconds` | 0.5 | Hold time for ☝️ ✌️ 👉 👈 |
| `fist_hold_seconds` | 0.8 | Hold time for ✊ play/pause |
| `toggle_hold_seconds` | 1.0 | Hold time for 3️⃣ ON/OFF |
| `toggle_cooldown_seconds` | 1.5 | Pause after an ON/OFF toggle |
| `rearm_seconds` | 0.3 | No hand / no clear sign for this long re-arms a used sign |
| `action_cooldown_seconds` | 0.6 | Pause after any action (volume repeats themselves aren't slowed) |
| `volume_first_delay` | 0.3 | Delay before the first volume step |
| `volume_repeat_seconds` | 0.25 | Volume step interval while held |
| `swipe_distance` | 0.20 | How far (fraction of the frame) a swipe must travel |
| `swipe_window_seconds` | 0.4 | …within this time |
| `direction_ratio` | 1.5 | Horizontal movement must be this many times the vertical |
| `return_block_seconds` | 1.2 | Ignore the opposite swipe for this long |
| `show_preview` | true | Show the camera preview window at startup |

Optional extra keys: `idle_fps` (default 5) and `idle_after_seconds` (default 5) control power saving when no hand is seen; `model_path` (default `models/hand_landmarker.task`). Missing keys fall back to the defaults; a broken file is logged and ignored.

## Tips

- Use normal room lighting; in dim light webcams slow down and blur.
- Keep your hand about **0.5–2 m** from the camera.
- **3 fingers** = index + middle + ring up, thumb and pinky folded. A thumb that sticks out (even halfway) means it doesn't count as 3 fingers, so it is never misread.
- **Fist** = thumb **tucked in** against your fingers. **Thumb signs** = thumb **clearly sticking out**. A thumb halfway between counts as neither, on purpose, so the two never get mixed up.
- Make signs clearly: fingers fully straight or fully folded. If something isn't recognised, look at the sign name in the preview.

## Privacy and safety

- **Everything runs locally.** Frames are processed in memory and immediately discarded: **no image is ever saved or uploaded**. The app makes no network connections.
- The log file (`air_control.log`) records gestures, actions and errors only, never images.
- Reading the browser address bar (to tell YouTube videos from Shorts) uses Windows UI Automation on your own PC; the URL is used only to pick the right key and is never stored or sent.
- AirControl only sends the same keys and window commands you could press yourself; it needs no administrator rights, and it never acts on its own windows, the desktop or the taskbar.
- Every action function catches its own errors, so a closed or misbehaving window can't crash the app.
- **Honest limits:** hand-sign recognition is not perfect. Bad lighting, motion blur or a half-made sign can be missed (by design it fails toward *doing nothing*, not toward the wrong action). Use the 3-finger OFF sign or the tray menu whenever you want it to stop watching.

## Known limits

- Some fullscreen games and windows running as administrator ignore window commands from a normal-user app (Windows security, by design).
- ☝️ does nothing when the desktop, taskbar or an AirControl window is in front. After a minimize, Windows often puts the desktop in front, so click the next window before minimizing it too.
- Next / previous app skips minimized windows; use ✌️ to bring those back.
- Windows only (uses Win32 APIs via ctypes).

## Project structure

```
air-control/
├── main.py            # entry point: camera thread, tray icon, overlay, preview
├── camera.py          # webcam capture (640x480), mirrored frames
├── hand_tracker.py    # MediaPipe HandLandmarker (Tasks API, VIDEO mode) wrapper
├── gestures.py        # hand shape detection + gesture rules (pure, unit-tested)
├── window_actions.py  # minimize / restore / switch windows via Win32 ctypes
├── media_actions.py   # volume, play/pause, next/previous track via media keys, per-app video keys
├── overlay.py         # transparent, click-through, no-focus feedback popup
├── config.json        # thresholds and settings
├── models/            # hand_landmarker.task (download it, see Install)
├── tests/
│   ├── test_gestures.py        # pytest unit tests with fake landmarks
│   ├── test_video_keys.py      # pytest: which key goes to which app
│   ├── try_window_actions.py   # manual Win32 check with Notepad
│   ├── try_media_actions.py    # manual media-key check
│   ├── try_camera_tracker.py   # manual webcam + tracker check
│   └── try_overlay.py          # manual overlay check
├── requirements.txt
├── .gitignore
└── README.md
```

## Uninstall

AirControl installs nothing system-wide: no services, no registry entries, no startup items. To remove it, quit it from the tray menu and delete the `air-control` folder (including `.venv` and `models/`).

## Credits

- [MediaPipe Hand Landmarker](https://ai.google.dev/edge/mediapipe/solutions/vision/hand_landmarker) by Google: hand tracking
- [OpenCV](https://opencv.org/): webcam capture and the preview window
- [pystray](https://github.com/moses-palmer/pystray) and [Pillow](https://python-pillow.org/): tray icon
- [comtypes](https://github.com/enthought/comtypes): Windows UI Automation
- Built with [Claude Code](https://claude.com/claude-code)
