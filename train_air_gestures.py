# train_air_gestures.py — record YOUR OWN hand postures for Air Control.
#
#   venv/bin/python train_air_gestures.py
#
# A camera window walks you through every command ONE AT A TIME. For each:
#   • hold your chosen hand posture in view, press SPACE to record it
#   • press N to skip (leave it unset) and move to the next
#   • press B to go back,  R to re-do the current one,  Q to quit
#
# Only SPACE and letter keys are used (no number row) so it works on any
# keyboard layout, including AZERTY. Each recording is saved immediately.

import collections
import time

import cv2
from cvzone.HandTrackingModule import HandDetector

from actions.air_gestures import (
    COMMANDS, feature, load_gestures, save_gesture, delete_gesture,
    _distance, MIN_SEPARATION)

ITEMS = list(COMMANDS.items())             # [(cmd, (label, kind)), …]


def main():
    cap = cv2.VideoCapture(0)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 960)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
    if not cap.isOpened():
        print("Camera unavailable (busy or no permission).")
        return
    detector = HandDetector(maxHands=1, detectionCon=0.8, minTrackCon=0.6)

    saved = load_gestures()
    idx   = 0
    buf   = collections.deque(maxlen=10)
    flash, flash_t = "", 0.0

    print("Gesture trainer — hold a posture and press SPACE to record it.")
    print("  SPACE = record · N = skip/next · B = back · R = redo · Q = quit")

    while True:
        ok, frame = cap.read()
        if not ok:
            continue
        frame = cv2.flip(frame, 1)
        hands, frame = detector.findHands(frame, draw=True, flipType=False)
        if hands:
            buf.append(feature(hands[0]["lmList"]))
        else:
            buf.clear()

        cmd, (label, kind) = ITEMS[idx]
        done = cmd in saved
        H, W = frame.shape[:2]

        # big current-command banner
        cv2.rectangle(frame, (0, 0), (W, 70), (20, 20, 20), -1)
        cv2.putText(frame, f"{idx + 1}/{len(ITEMS)}  {label}", (14, 34),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 220, 255), 2)
        status = "RECORDED - SPACE to overwrite" if done else "hold posture, press SPACE"
        cv2.putText(frame, status, (14, 58),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6,
                    (0, 255, 136) if done else (255, 255, 0), 2)

        hand_ok = len(buf) >= 5
        cv2.putText(frame, "hand detected" if hand_ok else "show your hand",
                    (14, H - 58), cv2.FONT_HERSHEY_SIMPLEX, 0.6,
                    (0, 255, 136) if hand_ok else (0, 120, 255), 2)
        cv2.putText(frame, "SPACE record  N next  B back  R redo  Q quit",
                    (14, H - 30), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (200, 200, 200), 1)
        done_n = len(saved)
        cv2.putText(frame, f"{done_n} trained", (W - 150, H - 30),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 255, 136), 1)
        if flash and time.time() - flash_t < 2.5:
            cv2.putText(frame, flash, (14, H - 86),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.65, (0, 255, 136), 2)

        cv2.imshow("Air Control — gesture trainer", frame)
        key = cv2.waitKey(1) & 0xFF
        ch = chr(key) if 32 <= key < 128 else ""

        if ch in ("q", "Q"):
            break
        elif ch in ("n", "N"):
            idx = (idx + 1) % len(ITEMS)
        elif ch in ("b", "B"):
            idx = (idx - 1) % len(ITEMS)
        elif ch in ("r", "R"):
            if cmd in saved:
                delete_gesture(cmd); saved.pop(cmd, None)
                flash, flash_t = f"cleared {label} — record again", time.time()
                print(f"[trainer] cleared {label}")
        elif key == 32:                    # SPACE = record
            if not hand_ok:
                flash, flash_t = "no hand detected — show your hand", time.time()
            else:
                avg = [sum(c) / len(buf) for c in zip(*buf)]
                clash = next((c for c, g in saved.items()
                              if c != cmd and _distance(avg, g["vec"]) < MIN_SEPARATION),
                             None)
                if clash:
                    flash = f"too similar to '{COMMANDS[clash][0]}' - try another posture"
                    flash_t = time.time()
                    print(f"[trainer] REJECTED {label}: too similar to {COMMANDS[clash][0]}")
                else:
                    save_gesture(cmd, avg)
                    saved[cmd] = {"vec": avg}
                    flash, flash_t = f"recorded {label}  (OK)", time.time()
                    print(f"[trainer] saved {label}  ({len(saved)} total)")
                    idx = (idx + 1) % len(ITEMS)       # auto-advance

    cap.release()
    cv2.destroyAllWindows()
    print(f"\nDone — {len(saved)} gestures saved to config/air_gestures.json:")
    for cmd in saved:
        print(f"  - {COMMANDS[cmd][0]}")


if __name__ == "__main__":
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    main()
