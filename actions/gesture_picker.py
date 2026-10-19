# actions/gesture_picker.py
# JARVIS ARVION — hand-gesture control for the radial option picker
#
# THREE poses — hard to confuse (the thumb is IGNORED everywhere: it's the
# least reliable finger):
#   ☝  ONE finger UP then DOWN       → one step to the next option
#                                      (each up-down = exactly one move)
#   ✌  TWO fingers (index+middle)    → hold ~1 s → SELECT
#   ✋  OPEN PALM (four fingers)      → hold ~1 s → QUIT / cancel
#
# A pose only counts after being seen in 3 consecutive frames (kills
# misreads), and select/cancel need a steady 1-second hold. Going straight
# from ☝ to ✌ does NOT step — so adding a finger to select never moves
# you off your choice.
# Camera is released the moment the picker closes.

import json
import time
from pathlib import Path

STABLE_FRAMES = 3      # pose must persist this many frames to register
HOLD_S        = 1.0    # select / cancel hold time
START_GRACE_S = 1.0    # ignore select/cancel right after camera opens
MAX_SESSION_S = 90     # safety: stop the camera regardless


def _camera_index() -> int:
    try:
        cfg = json.loads((Path(__file__).resolve().parent.parent /
                          "config" / "api_keys.json").read_text())
        return int(cfg.get("camera_index", 0))
    except Exception:
        return 0


def _pose(fingers: list) -> str:
    """Classify the hand pose from fingersUp(), ignoring the thumb."""
    f = fingers[1:]                    # index, middle, ring, pinky
    if f == [1, 0, 0, 0]:
        return "move"
    if f == [1, 1, 0, 0]:
        return "select"
    if f == [1, 1, 1, 1]:
        return "cancel"
    return ""


def run(ui) -> None:
    """Blocking gesture loop — call in a daemon thread while picker shows."""
    try:
        import cv2
        from cvzone.HandTrackingModule import HandDetector
    except Exception as e:
        print(f"[Gestures] ⚠️ unavailable ({e}) — mouse/keys still work")
        return

    cap = cv2.VideoCapture(_camera_index())
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
    if not cap.isOpened():
        print("[Gestures] ⚠️ camera busy/denied — mouse/keys still work")
        return
    try:
        detector = HandDetector(maxHands=1, detectionCon=0.75, minTrackCon=0.6)
    except Exception as e:
        cap.release()
        print(f"[Gestures] ⚠️ detector failed: {e}")
        return

    print("[Gestures] 👋 ☝ finger up+down: next · ✌ two fingers 1s: select · "
          "✋ palm 1s: quit")
    started    = time.time()
    raw_prev   = ""     # pose seen in the previous frame
    raw_count  = 0      # how many consecutive frames it was seen
    pose       = ""     # the current CONFIRMED pose
    pose_since = 0.0

    try:
        while ui.picker_visible() and time.time() - started < MAX_SESSION_S:
            ok, frame = cap.read()
            if not ok:
                time.sleep(0.1)
                continue
            frame = cv2.flip(frame, 1)
            hands, _ = detector.findHands(frame, draw=False, flipType=False)
            now = time.time()

            raw = _pose(detector.fingersUp(hands[0])) if hands else ""

            # debounce: a pose becomes current only after STABLE_FRAMES
            if raw == raw_prev:
                raw_count += 1
            else:
                raw_prev, raw_count = raw, 1
            if raw_count >= STABLE_FRAMES and raw != pose:
                prev = pose
                pose, pose_since = raw, now
                # ☝ ended (finger came DOWN, no other pose) → one step.
                # ☝ → ✌ transitions don't step: adding a finger to select
                # must never move the selection.
                if prev == "move" and pose == "":
                    ui.picker_move(1)
                    print("[Gestures] ☝ next (up-down)")

            if pose == "select" and now - pose_since >= HOLD_S \
                    and now - started > START_GRACE_S:
                print("[Gestures] ✌ select")
                ui.picker_select()
                break

            elif pose == "cancel" and now - pose_since >= HOLD_S \
                    and now - started > START_GRACE_S:
                print("[Gestures] ✋ quit")
                ui.picker_cancel()
                break
    except Exception as e:
        print(f"[Gestures] ⚠️ loop error: {e}")
    finally:
        cap.release()
        print("[Gestures] 📷 Camera released")
