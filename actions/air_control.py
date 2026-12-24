# actions/air_control.py
# JARVIS ARVION — AIR CONTROL: drive the Mac with BOTH hands (webcam)
#
# Say "air control" → the camera turns on. Your RIGHT hand is the mouse,
# your LEFT hand issues system commands. No pinching.
#
#   RIGHT hand (mouse):
#     ✋  open hand            → move the cursor (your hand IS the mouse)
#     ✊  close to a FIST      → left CLICK (grab); keep closed = DRAG; open = drop
#     ☝  index UP             → scroll up   (while held)
#     👇  index DOWN           → scroll down (while held)
#
#   LEFT hand (commands — one action each time you make the shape):
#     ☝  index UP             → volume up
#     👇  index DOWN           → volume down
#     ✌  two fingers          → next app / Space  (⌃→)
#     🤟  three fingers        → Mission Control   (⌃↑)
#     ✊  fist                 → right click
#
#   ✋✋ BOTH open hands held ~2 s → exit  (or say "stop control")
#
# Stability: click is FIST vs PALM (opposite extremes — impossible to confuse
# with a half-open transition), every pose is debounced over several frames,
# clicks need the hand to be still, and each action has a cooldown.

import platform
import subprocess
import threading
import time

STABLE_FRAMES = 4       # pose must persist this many frames to register
ALPHA         = 0.4     # cursor smoothing (higher = snappier)
# Camera region mapped to the FULL screen. A smaller, CENTERED box means you
# reach every screen edge while your hand stays in the well-tracked middle of
# the frame (near the frame edges MediaPipe loses the hand and the cursor
# would freeze). Override per-user with "air_region":[x0,x1,y0,y1] in config.
ACTIVE_X      = (0.28, 0.72)
ACTIVE_Y      = (0.28, 0.72)


def _active_region():
    """(x0, x1, y0, y1) camera→screen mapping box, from config or default."""
    try:
        import json
        from pathlib import Path
        cfg = json.loads((Path(__file__).resolve().parent.parent /
                          "config" / "api_keys.json").read_text())
        r = cfg.get("air_region")
        if (isinstance(r, list) and len(r) == 4
                and r[1] > r[0] and r[3] > r[2]):
            return (r[0], r[1]), (r[2], r[3])
    except Exception:
        pass
    return ACTIVE_X, ACTIVE_Y


def _open_camera(cv2):
    """Open the webcam with a 1-frame buffer so we always read the FRESHEST
    frame. Without this, OpenCV queues frames and we process stale ones —
    the cursor lags further and further behind the hand (the 'unresponsive /
    unstable' feel)."""
    cap = cv2.VideoCapture(0)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
    try:
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)      # latest frame only
    except Exception:
        pass
    return cap


def _move_cursor(x, y):
    """Move the cursor via Quartz — works on EVERY display (pyautogui.moveTo
    snaps the cursor back to the main screen on multi-monitor setups, a major
    cause of 'mouse instability'). Falls back to pyautogui off macOS."""
    try:
        import Quartz
        Quartz.CGWarpMouseCursorPosition((float(x), float(y)))
        # re-associate so the next hardware move isn't offset
        Quartz.CGAssociateMouseAndMouseCursorPosition(True)
        return
    except Exception:
        pass
    try:
        import pyautogui
        pyautogui.moveTo(x, y, _pause=False)
    except Exception:
        pass
SCROLL_STEP   = 2       # scroll clicks per tick while ☝/👇 is held
SCROLL_EVERY  = 0.06    # seconds between scroll ticks
DIR_MARGIN    = 0.25    # how decisively the index must point up/down
DRAG_HOLD_S   = 0.40    # fist held longer than this = drag, not click
CLICK_COOLDOWN= 0.45    # min seconds between left clicks
CMD_COOLDOWN  = 0.80    # min seconds between one-shot left-hand commands
VOL_EVERY     = 0.45    # volume step cadence while ☝/👇 held on the left hand
STILL_PX      = 55      # cursor hand must move less than this (px/frame) to click
EXIT_HOLD_S   = 2.0     # both palms held this long → exit
MAX_SESSION_S = 600     # safety stop after 10 minutes

_session = {"stop": None, "thread": None}


def _dist(a, b) -> float:
    return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5


def _pose(lm) -> str:
    """Pose from raw landmarks — direction-independent (a finger counts as
    extended whenever its tip is far from its own knuckle, up OR down)."""
    span = max(_dist(lm[0], lm[9]), 1.0)          # wrist → middle knuckle

    def ext(tip, mcp):
        return _dist(lm[tip], lm[mcp]) > 0.55 * span

    idx, mid  = ext(8, 5),  ext(12, 9)
    ring, pky = ext(16, 13), ext(20, 17)

    if idx and mid and ring and pky:
        return "palm"
    if idx and mid and ring:
        return "three"
    if idx and mid:
        return "two"
    if idx:
        dy = lm[8][1] - lm[5][1]                   # tip vs knuckle (y grows ↓)
        if dy < -DIR_MARGIN * span:
            return "up"
        if dy > DIR_MARGIN * span:
            return "down"
        return "flat"
    return "fist"


# ── system command helpers (run off the loop so they don't drop frames) ──

def _run_cmd(fn):
    threading.Thread(target=fn, daemon=True).start()


def _volume(delta: int):
    def go():
        try:
            if platform.system() == "Darwin":
                subprocess.run(
                    ["osascript", "-e",
                     f"set volume output volume (output volume of "
                     f"(get volume settings) {'+' if delta >= 0 else '-'} "
                     f"{abs(delta)})"],
                    capture_output=True, timeout=5)
            else:
                import pyautogui
                key = "volumeup" if delta >= 0 else "volumedown"
                pyautogui.press(key, presses=max(1, abs(delta) // 6))
        except Exception as e:
            print(f"[AirControl] volume failed: {e}")
    _run_cmd(go)


def _hotkey(*keys):
    def go():
        try:
            import pyautogui
            pyautogui.hotkey(*keys, _pause=False)
        except Exception as e:
            print(f"[AirControl] hotkey {keys} failed: {e}")
    _run_cmd(go)


def _loop(ui, stop_evt: threading.Event) -> None:
    try:
        import cv2
        import pyautogui
        from cvzone.HandTrackingModule import HandDetector
    except Exception as e:
        print(f"[AirControl] ⚠️ unavailable: {e}")
        return

    cap = _open_camera(cv2)
    if not cap.isOpened():
        print("[AirControl] ⚠️ camera busy/denied")
        if ui:
            ui.write_log("[AirControl] camera unavailable")
        return
    try:
        detector = HandDetector(maxHands=2, detectionCon=0.8, minTrackCon=0.6)
    except Exception as e:
        cap.release()
        print(f"[AirControl] ⚠️ detector failed: {e}")
        return

    # some cameras/drivers mislabel handedness — a one-line config flip fixes it
    swap_hands = False
    try:
        import json as _json
        from pathlib import Path as _Path
        cfg = _json.loads((_Path(__file__).resolve().parent.parent /
                           "config" / "api_keys.json").read_text())
        swap_hands = bool(cfg.get("air_swap_hands", False))
    except Exception:
        pass

    screen_w, screen_h = pyautogui.size()
    (ax0, ax1), (ay0, ay1) = _active_region()
    print("[AirControl] 🖐 ACTIVE — ✋ move · ✊ click/drag · ☝/👇 scroll | "
          "LEFT: ☝/👇 volume · ✌ app · 🤟 mission control · ✊ right-click | "
          "✋✋ exit")
    if ui:
        ui.write_log("[AirControl] ON — right: ✋move ✊click ☝/👇scroll | "
                     "left: ☝/👇vol ✌app 🤟exposé ✊right · ✋✋exit")

    cx, cy        = screen_w / 2, screen_h / 2
    last_hand_pt  = None
    # right (mouse) hand state
    r_prev, r_cnt, r_pose = "", 0, ""
    fist_since    = 0.0
    dragging      = False
    last_click    = 0.0
    last_scroll   = 0.0
    # left (command) hand state
    l_prev, l_cnt, l_pose = "", 0, ""
    l_miss        = 0          # consecutive frames the command hand was missing
    last_cmd      = 0.0
    last_vol      = 0.0
    palms_since   = 0.0
    started       = time.time()

    def confirm(raw, prev, cnt, cur):
        if raw == prev:
            cnt += 1
        else:
            prev, cnt = raw, 1
        changed = cnt >= STABLE_FRAMES and raw != cur
        return prev, cnt, (raw if changed else cur), changed

    try:
        while not stop_evt.is_set() and time.time() - started < MAX_SESSION_S:
            ok, frame = cap.read()
            if not ok:
                time.sleep(0.05)
                continue
            frame = cv2.flip(frame, 1)                    # mirror = natural
            # frame is already mirrored (selfie view) → flipType=False keeps
            # MediaPipe's handedness correct (physical right hand = "Right").
            # If a camera mislabels, set "air_swap_hands": true in config.
            hands, _ = detector.findHands(frame, draw=False, flipType=False)
            now = time.time()
            fh, fw = frame.shape[:2]

            if not hands:
                r_prev, r_cnt, r_pose = "", 0, ""
                l_prev, l_cnt, l_pose = "", 0, ""
                palms_since  = 0.0
                last_hand_pt = None
                fist_since   = 0.0
                if dragging:
                    pyautogui.mouseUp(_pause=False); dragging = False
                continue

            # Roles: RIGHT hand = mouse, LEFT hand = commands — by actual
            # handedness so a LONE left hand still issues commands (not the
            # mouse). Falls back to screen position if labels are missing.
            rights = [h for h in hands if h.get("type") == "Right"]
            lefts  = [h for h in hands if h.get("type") == "Left"]
            if swap_hands:
                rights, lefts = lefts, rights
            if rights and lefts:
                mouse_h, cmd_h = rights[0], lefts[0]
            elif rights and not lefts:
                mouse_h, cmd_h = rights[0], (rights[1] if len(rights) > 1 else None)
            elif lefts and not rights:
                mouse_h, cmd_h = None, lefts[0]   # lone left hand = commands only (no phantom mouse)
            else:
                hands.sort(key=lambda h: h["center"][0])
                mouse_h = hands[-1]
                cmd_h   = hands[0] if len(hands) > 1 else None

            r_raw = _pose(mouse_h["lmList"]) if mouse_h else ""
            l_raw = _pose(cmd_h["lmList"]) if cmd_h else ""

            # ✋✋ both palms → exit
            if mouse_h is not None and cmd_h is not None \
                    and r_raw == "palm" and l_raw == "palm":
                if palms_since == 0.0:
                    palms_since = now
                elif now - palms_since >= EXIT_HOLD_S:
                    print("[AirControl] ✋✋ exit")
                    break
            else:
                palms_since = 0.0

            # ── RIGHT hand: mouse (skipped if only a command hand is up) ──
            if mouse_h is None:
                r_prev, r_cnt, r_pose = "", 0, ""
                last_hand_pt = None
                if dragging:
                    pyautogui.mouseUp(_pause=False); dragging = False
                fist_since = 0.0
            else:
                r_prev, r_cnt, r_pose, _ = confirm(r_raw, r_prev, r_cnt, r_pose)
                lm = mouse_h["lmList"]
                hx, hy = lm[9][0], lm[9][1]          # knuckle anchor

                moved = _dist((hx, hy), last_hand_pt) if last_hand_pt else 0.0
                last_hand_pt = (hx, hy)

                # move cursor in palm or fist (position, then grab)
                if r_pose in ("palm", "fist"):
                    nx = (hx / fw - ax0) / (ax1 - ax0)
                    ny = (hy / fh - ay0) / (ay1 - ay0)
                    tx = min(max(nx, 0.0), 1.0) * (screen_w - 2) + 1
                    ty = min(max(ny, 0.0), 1.0) * (screen_h - 2) + 1
                    cx += (tx - cx) * ALPHA
                    cy += (ty - cy) * ALPHA
                    try:
                        _move_cursor(cx, cy)
                    except Exception:
                        pass

                # fist = click / drag
                if r_pose == "fist":
                    if fist_since == 0.0:
                        fist_since = now
                    elif not dragging and now - fist_since >= DRAG_HOLD_S:
                        pyautogui.mouseDown(_pause=False)
                        dragging = True
                        print("[AirControl] ✊ drag")
                else:
                    if fist_since > 0.0:
                        if dragging:
                            pyautogui.mouseUp(_pause=False)
                            dragging = False
                            print("[AirControl] ✊ drop")
                        elif (now - fist_since < DRAG_HOLD_S
                              and now - last_click > CLICK_COOLDOWN
                              and moved < STILL_PX):
                            pyautogui.click(_pause=False)
                            last_click = now
                            print("[AirControl] 🖱 click")
                    fist_since = 0.0

                # scroll (index up/down), only while not grabbing
                if r_pose in ("up", "down") and not dragging \
                        and now - last_scroll >= SCROLL_EVERY:
                    step = SCROLL_STEP if r_pose == "up" else -SCROLL_STEP
                    try:
                        pyautogui.scroll(step, _pause=False)
                    except Exception:
                        pass
                    last_scroll = now

            # ── LEFT hand: system commands ──
            if cmd_h is not None:
                l_miss = 0
                l_prev, l_cnt, l_pose, l_changed = confirm(
                    l_raw, l_prev, l_cnt, l_pose)
                # volume = continuous while ☝/👇 held (like holding the key)
                if l_pose in ("up", "down") and now - last_vol >= VOL_EVERY:
                    if l_pose == "up":
                        _volume(+8);  print("[AirControl] 🔊 volume up")
                    else:
                        _volume(-8);  print("[AirControl] 🔉 volume down")
                    last_vol = now
                # app / mission-control / right-click = one-shot per pose
                elif l_changed and now - last_cmd > CMD_COOLDOWN \
                        and l_pose in ("two", "three", "fist"):
                    if l_pose == "two":
                        _hotkey("command", "tab"); print("[AirControl] ➡ switch app")
                    elif l_pose == "three":
                        _hotkey("ctrl", "up");     print("[AirControl] 🗂 mission control")
                    elif l_pose == "fist":
                        pyautogui.click(button="right", _pause=False)
                        print("[AirControl] 🖱 right click")
                    last_cmd = now
            else:
                # Only reset after a SUSTAINED loss — a single-frame tracking
                # dropout must not re-arm a held gesture (caused double-fires).
                l_miss += 1
                if l_miss >= 8:
                    l_prev, l_cnt, l_pose = "", 0, ""

    except Exception as e:
        print(f"[AirControl] ⚠️ loop error: {e}")
    finally:
        try:
            if dragging:
                pyautogui.mouseUp(_pause=False)
        except Exception:
            pass
        cap.release()
        print("[AirControl] 📷 OFF — camera released")
        if ui:
            ui.write_log("[AirControl] OFF")


def _loop_custom(ui, stop_evt: threading.Event, gestures: dict) -> None:
    """Recognize the user's OWN trained postures (config/air_gestures.json)
    and run the mapped command for each."""
    try:
        import cv2
        import pyautogui
        from cvzone.HandTrackingModule import HandDetector
        from actions.air_gestures import feature, match, do_command, COMMANDS
    except Exception as e:
        print(f"[AirControl] ⚠️ unavailable: {e}")
        return

    cap = _open_camera(cv2)
    if not cap.isOpened():
        print("[AirControl] ⚠️ camera busy/denied")
        if ui:
            ui.write_log("[AirControl] camera unavailable")
        return
    detector = HandDetector(maxHands=2, detectionCon=0.8, minTrackCon=0.6)

    screen_w, screen_h = pyautogui.size()
    (ax0, ax1), (ay0, ay1) = _active_region()
    names = ", ".join(COMMANDS[c][0] for c in gestures)
    print(f"[AirControl] 🖐 ACTIVE (custom gestures) — {names}")
    if ui:
        ui.write_log(f"[AirControl] ON — your gestures: {names}")

    cx, cy      = screen_w / 2, screen_h / 2
    prev_once   = set()            # commands matched last frame (edge detect)
    last_fire   = {}               # command → last time fired
    last_hold   = {}
    streak      = {}               # command → consecutive frames matched
    dragging    = False
    started     = time.time()
    HOLD_EVERY  = 0.4
    ONCE_CD     = 0.6
    STABLE      = 3                # frames a gesture must hold before it acts

    try:
        while not stop_evt.is_set() and time.time() - started < MAX_SESSION_S:
            ok, frame = cap.read()
            if not ok:
                time.sleep(0.05); continue
            frame = cv2.flip(frame, 1)
            hands, _ = detector.findHands(frame, draw=False, flipType=False)
            now = time.time()
            fh, fw = frame.shape[:2]

            raw = {}               # command → hand, this frame (pre-stability)
            for h in hands:
                cmd = match(feature(h["lmList"]), gestures)
                if cmd:
                    raw[cmd] = h
            # debounce: a command counts only after STABLE consecutive frames
            for cmd in list(streak):
                if cmd not in raw:
                    streak.pop(cmd, None)
            for cmd in raw:
                streak[cmd] = streak.get(cmd, 0) + 1
            matched = {c: h for c, h in raw.items()
                       if streak.get(c, 0) >= STABLE}

            # move / drag — follow the matching hand
            move_h = matched.get("move_cursor") or matched.get("drag")
            if move_h is not None:
                hx, hy = move_h["lmList"][9][0], move_h["lmList"][9][1]
                nx = (hx / fw - ax0) / (ax1 - ax0)
                ny = (hy / fh - ay0) / (ay1 - ay0)
                tx = min(max(nx, 0.0), 1.0) * (screen_w - 2) + 1
                ty = min(max(ny, 0.0), 1.0) * (screen_h - 2) + 1
                cx += (tx - cx) * ALPHA
                cy += (ty - cy) * ALPHA
                try:
                    _move_cursor(cx, cy)
                except Exception:
                    pass

            if "drag" in matched and not dragging:
                pyautogui.mouseDown(_pause=False); dragging = True
            elif "drag" not in matched and dragging:
                pyautogui.mouseUp(_pause=False); dragging = False

            if "exit_control" in matched:
                print("[AirControl] ✋ exit gesture"); break

            for cmd in matched:
                kind = COMMANDS[cmd][1]
                if kind == "hold" and now - last_hold.get(cmd, 0) >= HOLD_EVERY:
                    do_command(cmd, pyautogui); last_hold[cmd] = now
                elif kind == "once" and cmd not in prev_once \
                        and now - last_fire.get(cmd, 0) >= ONCE_CD:
                    do_command(cmd, pyautogui); last_fire[cmd] = now
                    print(f"[AirControl] • {cmd}")
            prev_once = {c for c in matched if COMMANDS[c][1] == "once"}

    except Exception as e:
        print(f"[AirControl] ⚠️ loop error: {e}")
    finally:
        try:
            if dragging:
                pyautogui.mouseUp(_pause=False)
        except Exception:
            pass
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

        # use the user's trained gestures if any exist, else the defaults
        try:
            from actions.air_gestures import load_gestures, COMMANDS
            custom = load_gestures()
        except Exception:
            custom = {}

        stop_evt = threading.Event()
        if custom:
            target = lambda: _loop_custom(player, stop_evt, custom)
            names  = ", ".join(COMMANDS[c][0] for c in custom)
            missing = [COMMANDS[c][0] for c in ("move_cursor", "left_click")
                       if c not in custom]
            if missing:
                msg = (f"AIR CONTROL ON, sir — but you've only trained: "
                       f"{names}. You haven't set a gesture for "
                       f"{' and '.join(missing)}, so the cursor won't "
                       f"respond to those yet. Say 'train air control' to "
                       f"add them.")
            else:
                msg = (f"AIR CONTROL ON with your own gestures, sir: {names}. "
                       f"Say 'stop control' to exit.")
        else:
            target = lambda: _loop(player, stop_evt)
            msg    = ("AIR CONTROL ON, sir. Right hand: open palm moves the "
                      "cursor, close to a fist to click (hold to drag), index "
                      "up or down scrolls. Left hand: index up/down for "
                      "volume, two fingers to switch app, three fingers for "
                      "Mission Control, fist to right-click. Both palms — or "
                      "'stop control' — to exit. (Tip: run "
                      "train_air_gestures.py to set your own gestures.)")
        thread = threading.Thread(target=target, daemon=True, name="AirControl")
        _session.update({"stop": stop_evt, "thread": thread})
        thread.start()
        return msg

    if action == "stop":
        evt = _session.get("stop")
        t   = _session.get("thread")
        if evt is None or t is None or not t.is_alive():
            return "Air Control is not running, sir."
        evt.set()
        t.join(timeout=3)
        return "Air Control off, sir."

    if action in ("train", "setup", "gestures"):
        import subprocess, sys
        from pathlib import Path
        script = Path(__file__).resolve().parent.parent / "train_air_gestures.py"
        try:
            subprocess.Popen([sys.executable, str(script)])
        except Exception as e:
            return f"I couldn't open the gesture trainer, sir: {e}"
        from actions.air_gestures import COMMANDS
        cmds = ", ".join(lbl for lbl, _ in COMMANDS.values())
        return ("Opened the gesture trainer, sir. The commands you can map "
                f"are: {cmds}. For each one, press its key, hold your chosen "
                "hand posture, and press SPACE to record it. Press S to save "
                "and Q to quit. Then just say 'air control' to use them.")

    return "Unknown action. Use: start | stop | train"
