# actions/air_control.py
# JARVIS ARVION — AIR CONTROL: drive the Mac with your hands (webcam)
#
# Say "air control" → the camera turns on and your hand becomes the mouse.
# No pinching — only simple, logical shapes:
#
#   ✋  OPEN HAND                  → move the cursor (your hand IS the mouse)
#   ☝  index pointing UP          → scroll UP   (keeps scrolling while held)
#   👇  index pointing DOWN        → scroll DOWN (keeps scrolling while held)
#   ✌  TWO fingers (index+middle) → left CLICK  (one click per show)
#   🤟  THREE fingers              → RIGHT click (one click per show)
#   ✊  fist                       → rest (nothing happens)
#   ✋✋ BOTH open hands held ~2 s  → exit  (or say "stop control")
#
# Finger states are computed from landmark geometry (works even with the
# finger pointing down), every pose is debounced over 3 frames, and clicks
# fire once per pose appearance — show ✌ twice for a double click.

import threading
import time

STABLE_FRAMES = 3       # pose must persist this many frames to register
ALPHA         = 0.35    # cursor smoothing (higher = snappier)
ACTIVE_X      = (0.12, 0.88)    # camera region mapped to the full screen
ACTIVE_Y      = (0.15, 0.78)
SCROLL_STEP   = 2       # scroll clicks per tick while ☝/👇 is held
SCROLL_EVERY  = 0.06    # seconds between scroll ticks
DIR_MARGIN    = 0.25    # how decisively the finger must point up/down
EXIT_HOLD_S   = 2.0     # both palms held this long → exit
MAX_SESSION_S = 600     # safety stop after 10 minutes

_session = {"stop": None, "thread": None}


def _dist(a, b) -> float:
    return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5


def _pose(lm) -> str:
    """Pose from raw landmarks — direction-independent (unlike fingersUp).
    A finger is extended when its tip is far from its own knuckle — true
    whether it points up, down or sideways."""
    span = max(_dist(lm[0], lm[9]), 1.0)          # wrist → middle knuckle

    def extended(tip, mcp):
        return _dist(lm[tip], lm[mcp]) > 0.55 * span

    idx, mid  = extended(8, 5),  extended(12, 9)
    ring, pky = extended(16, 13), extended(20, 17)

    if idx and mid and ring and pky:
        return "palm"
    if idx and mid and ring:
        return "three"
    if idx and mid:
        return "two"
    if idx:
        # index direction decides: up = scroll up, down = scroll down
        dy = lm[8][1] - lm[5][1]                  # tip vs knuckle (y grows ↓)
        if dy < -DIR_MARGIN * span:
            return "scroll_up"
        if dy > DIR_MARGIN * span:
            return "scroll_down"
        return "point_flat"                       # sideways — ignored
    return "fist"


def _loop(ui, stop_evt: threading.Event) -> None:
    try:
        import cv2
        import pyautogui
        from cvzone.HandTrackingModule import HandDetector
    except Exception as e:
        print(f"[AirControl] ⚠️ unavailable: {e}")
        return

    cap = cv2.VideoCapture(0)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
    if not cap.isOpened():
        print("[AirControl] ⚠️ camera busy/denied")
        if ui:
            ui.write_log("[AirControl] camera unavailable")
        return
    try:
        detector = HandDetector(maxHands=2, detectionCon=0.75, minTrackCon=0.6)
    except Exception as e:
        cap.release()
        print(f"[AirControl] ⚠️ detector failed: {e}")
        return

    screen_w, screen_h = pyautogui.size()
    print("[AirControl] 🖐 ACTIVE — ✋ move · ☝ scroll up · 👇 scroll down · "
          "✌ click · 🤟 right click · ✋✋ exit")
    if ui:
        ui.write_log("[AirControl] ON — ✋ move · ☝/👇 scroll · ✌ click · "
                     "🤟 right click · ✋✋ exit")

    cx, cy      = screen_w / 2, screen_h / 2     # smoothed cursor
    raw_prev    = ""
    raw_count   = 0
    pose        = ""                             # confirmed pose
    last_scroll = 0.0
    palms_since = 0.0
    started     = time.time()

    try:
        while not stop_evt.is_set() and time.time() - started < MAX_SESSION_S:
            ok, frame = cap.read()
            if not ok:
                time.sleep(0.05)
                continue
            frame = cv2.flip(frame, 1)                    # mirror = natural
            hands, _ = detector.findHands(frame, draw=False, flipType=False)
            now = time.time()
            fh, fw = frame.shape[:2]

            if not hands:
                raw_prev, raw_count, pose = "", 0, ""
                palms_since = 0.0
                continue

            # controlling hand = right-most on the (mirrored) screen
            hands.sort(key=lambda h: h["center"][0])
            lm  = hands[-1]["lmList"]
            raw = _pose(lm)

            # ✋✋ both open hands → exit
            if len(hands) > 1 and raw == "palm" \
                    and _pose(hands[0]["lmList"]) == "palm":
                if palms_since == 0.0:
                    palms_since = now
                elif now - palms_since >= EXIT_HOLD_S:
                    print("[AirControl] ✋✋ exit")
                    break
            else:
                palms_since = 0.0

            # debounce: a pose becomes current after STABLE_FRAMES
            if raw == raw_prev:
                raw_count += 1
            else:
                raw_prev, raw_count = raw, 1
            if raw_count >= STABLE_FRAMES and raw != pose:
                pose = raw
                if pose == "two":                 # one click per appearance
                    pyautogui.click(_pause=False)
                    print("[AirControl] 🖱 click")
                elif pose == "three":
                    pyautogui.click(button="right", _pause=False)
                    print("[AirControl] 🖱 right click")

            # ✋ cursor — your hand is the mouse
            if pose == "palm":
                px, py = lm[9][0], lm[9][1]
                nx = (px / fw - ACTIVE_X[0]) / (ACTIVE_X[1] - ACTIVE_X[0])
                ny = (py / fh - ACTIVE_Y[0]) / (ACTIVE_Y[1] - ACTIVE_Y[0])
                tx = min(max(nx, 0.0), 1.0) * (screen_w - 2) + 1
                ty = min(max(ny, 0.0), 1.0) * (screen_h - 2) + 1
                cx += (tx - cx) * ALPHA
                cy += (ty - cy) * ALPHA
                try:
                    pyautogui.moveTo(cx, cy, _pause=False)
                except Exception:
                    pass

            # ☝ / 👇 continuous scroll while held
            elif pose in ("scroll_up", "scroll_down") \
                    and now - last_scroll >= SCROLL_EVERY:
                step = SCROLL_STEP if pose == "scroll_up" else -SCROLL_STEP
                try:
                    pyautogui.scroll(step, _pause=False)
                except Exception:
                    pass
                last_scroll = now

    except Exception as e:
        print(f"[AirControl] ⚠️ loop error: {e}")
    finally:
        cap.release()
        print("[AirControl] 📷 OFF — camera released")
        if ui:
            ui.write_log("[AirControl] OFF")


def air_control(parameters=None, response=None, player=None,
                session_memory=None) -> str:
    p      = parameters or {}
    action = (p.get("action") or "start").lower().strip()

    if action == "start":
        t = _session.get("thread")
        if t is not None and t.is_alive():
            return "Air Control is already active, sir."
        stop_evt = threading.Event()
        thread   = threading.Thread(target=_loop, args=(player, stop_evt),
                                    daemon=True, name="AirControl")
        _session.update({"stop": stop_evt, "thread": thread})
        thread.start()
        return ("AIR CONTROL ON, sir. Open hand moves the cursor, index up "
                "scrolls up, index down scrolls down, two fingers click, "
                "three fingers right-click. Both hands open — or 'stop "
                "control' — to exit.")

    if action == "stop":
        evt = _session.get("stop")
        t   = _session.get("thread")
        if evt is None or t is None or not t.is_alive():
            return "Air Control is not running, sir."
        evt.set()
        t.join(timeout=3)
        return "Air Control off, sir."

    return "Unknown action. Use: start | stop"
