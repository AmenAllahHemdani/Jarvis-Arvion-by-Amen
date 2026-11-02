# actions/air_gestures.py
# JARVIS ARVION — custom hand-gesture engine for Air Control
#
# The user records their OWN posture for each command (train_air_gestures.py).
# A gesture is stored as a normalized landmark "signature" (translation- and
# scale-invariant), and recognized live by nearest-neighbour matching.

import json
import platform
import subprocess
import threading
from pathlib import Path

GESTURES_PATH = Path(__file__).resolve().parent.parent / "config" / "air_gestures.json"

# command → (human label, behaviour kind)
#   move  : while the posture is held, this hand moves the cursor
#   drag  : while held, mouse button is down (click-and-drag); released on let-go
#   hold  : repeats the action while the posture is held (scroll, volume)
#   once  : fires once each time you make the posture (click, app switch, …)
COMMANDS = {
    "move_cursor":     ("Move the mouse cursor",        "move"),
    "left_click":      ("Left click",                   "once"),
    "double_click":    ("Double click",                 "once"),
    "right_click":     ("Right click",                  "once"),
    "drag":            ("Click and drag (hold)",        "drag"),
    "scroll_up":       ("Scroll up",                    "hold"),
    "scroll_down":     ("Scroll down",                  "hold"),
    "volume_up":       ("Volume up",                    "hold"),
    "volume_down":     ("Volume down",                  "hold"),
    "mute":            ("Mute / unmute",                "once"),
    "switch_app":      ("Switch app (Cmd+Tab)",         "once"),
    "mission_control": ("Mission Control",              "once"),
    "next_space":      ("Next desktop / space",         "once"),
    "prev_space":      ("Previous desktop / space",     "once"),
    "play_pause":      ("Play / pause media",           "once"),
    "exit_control":    ("Exit Air Control",             "once"),
}

MATCH_THRESHOLD = 0.32    # max avg per-landmark distance (span units) to match
MARGIN          = 0.04    # best match must beat 2nd best by this much
MIN_SEPARATION  = 0.13    # trainer rejects a new gesture closer than this to an existing one


# ───────────── signature / matching ─────────────

_FINGERTIPS = (4, 8, 12, 16, 20)       # thumb, index, middle, ring, pinky tips
_TIP_WEIGHT = 3                        # fingertips carry the posture → weigh them

def feature(lm) -> list:
    """Translation+scale-invariant signature of a hand posture.
    Landmarks 1..20 relative to the wrist, divided by the hand span. The
    fingertips are repeated so single-finger differences (e.g. two vs three
    fingers) aren't washed out by the many shared knuckle landmarks."""
    wx, wy = lm[0][0], lm[0][1]
    span = ((lm[9][0] - wx) ** 2 + (lm[9][1] - wy) ** 2) ** 0.5 or 1.0
    vec = []
    for i in range(1, 21):
        reps = _TIP_WEIGHT if i in _FINGERTIPS else 1
        for _ in range(reps):
            vec.append((lm[i][0] - wx) / span)
            vec.append((lm[i][1] - wy) / span)
    return vec


def _distance(a: list, b: list) -> float:
    """Average per-landmark Euclidean distance between two signatures."""
    if len(a) != len(b):
        return 9e9
    s = 0.0
    for i in range(0, len(a), 2):
        dx, dy = a[i] - b[i], a[i + 1] - b[i + 1]
        s += (dx * dx + dy * dy) ** 0.5
    return s / (len(a) / 2)


def match(vec: list, gestures: dict) -> str | None:
    """Best command for a live signature, or None if nothing matches cleanly."""
    ranked = sorted(
        ((cmd, _distance(vec, g["vec"])) for cmd, g in gestures.items()),
        key=lambda kv: kv[1])
    if not ranked or ranked[0][1] > MATCH_THRESHOLD:
        return None
    if len(ranked) > 1 and ranked[1][1] - ranked[0][1] < MARGIN:
        return None                     # too ambiguous between two gestures
    return ranked[0][0]


# ───────────── persistence ─────────────

def load_gestures() -> dict:
    try:
        data = json.loads(GESTURES_PATH.read_text(encoding="utf-8"))
        return {k: v for k, v in data.items()
                if k in COMMANDS and isinstance(v, dict) and v.get("vec")}
    except Exception:
        return {}


def save_gesture(command: str, vec: list) -> None:
    data = {}
    try:
        data = json.loads(GESTURES_PATH.read_text(encoding="utf-8"))
    except Exception:
        pass
    data[command] = {"vec": vec}
    GESTURES_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")


def delete_gesture(command: str) -> None:
    try:
        data = json.loads(GESTURES_PATH.read_text(encoding="utf-8"))
        data.pop(command, None)
        GESTURES_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception:
        pass


# ───────────── command execution ─────────────

def _run(fn):
    threading.Thread(target=fn, daemon=True).start()


def _volume(delta: int):
    def go():
        try:
            if platform.system() == "Darwin":
                sign = "+" if delta >= 0 else "-"
                subprocess.run(
                    ["osascript", "-e",
                     f"set volume output volume (output volume of "
                     f"(get volume settings) {sign} {abs(delta)})"],
                    capture_output=True, timeout=5)
            else:
                import pyautogui
                pyautogui.press("volumeup" if delta >= 0 else "volumedown")
        except Exception:
            pass
    _run(go)


def _hotkey(*keys):
    def go():
        try:
            import pyautogui
            pyautogui.hotkey(*keys, _pause=False)
        except Exception:
            pass
    _run(go)


def _mute():
    def go():
        try:
            if platform.system() == "Darwin":
                subprocess.run(
                    ["osascript", "-e",
                     "set volume output muted (not output muted of "
                     "(get volume settings))"],
                    capture_output=True, timeout=5)
            else:
                import pyautogui
                pyautogui.press("volumemute")
        except Exception:
            pass
    _run(go)


def do_command(cmd: str, pyautogui) -> None:
    """Perform a discrete ('once') or repeating ('hold') command."""
    if cmd == "left_click":
        pyautogui.click(_pause=False)
    elif cmd == "double_click":
        pyautogui.doubleClick(_pause=False)
    elif cmd == "right_click":
        pyautogui.click(button="right", _pause=False)
    elif cmd == "scroll_up":
        pyautogui.scroll(2, _pause=False)
    elif cmd == "scroll_down":
        pyautogui.scroll(-2, _pause=False)
    elif cmd == "volume_up":
        _volume(+8)
    elif cmd == "volume_down":
        _volume(-8)
    elif cmd == "mute":
        _mute()
    elif cmd == "switch_app":
        _hotkey("command", "tab")
    elif cmd == "mission_control":
        _hotkey("ctrl", "up")
    elif cmd == "next_space":
        _hotkey("ctrl", "right")
    elif cmd == "prev_space":
        _hotkey("ctrl", "left")
    elif cmd == "play_pause":
        try:
            pyautogui.press("playpause")
        except Exception:
            pass
