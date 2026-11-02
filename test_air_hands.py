# test_air_hands.py — check how YOUR camera labels left vs right hand.
#
#   venv/bin/python test_air_hands.py
#
# Hold up ONLY your RIGHT hand. Watch the label on the video / terminal:
#   • says "Right"  → labeling is correct, do nothing.
#   • says "Left"   → set  "air_swap_hands": true  in config/api_keys.json
#
# Press q to quit.

import json
from pathlib import Path

import cv2
from cvzone.HandTrackingModule import HandDetector

CFG = Path(__file__).resolve().parent / "config" / "api_keys.json"


def _swap() -> bool:
    try:
        return bool(json.loads(CFG.read_text()).get("air_swap_hands", False))
    except Exception:
        return False


def main():
    swap = _swap()
    cap = cv2.VideoCapture(0)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
    if not cap.isOpened():
        print("Camera unavailable (busy or no permission).")
        return
    detector = HandDetector(maxHands=2, detectionCon=0.8, minTrackCon=0.6)

    print("=" * 60)
    print(" AIR CONTROL — handedness check")
    print(f" air_swap_hands is currently: {swap}")
    print(" Hold up ONLY your RIGHT hand.")
    print("   label 'Right' → correct, leave config as is")
    print("   label 'Left'  → set \"air_swap_hands\": true in config")
    print(" Press q to quit.")
    print("=" * 60)

    last = ""
    while True:
        ok, frame = cap.read()
        if not ok:
            continue
        frame = cv2.flip(frame, 1)                    # same mirror as air_control
        hands, frame = detector.findHands(frame, draw=True, flipType=False)

        labels = []
        for h in hands:
            raw = h.get("type", "?")
            shown = {"Right": "Left", "Left": "Right"}.get(raw, raw) if swap else raw
            role = "MOUSE" if shown == "Right" else "COMMANDS"
            labels.append(f"{shown} → {role}")
            cx, cy = h["center"]
            cv2.putText(frame, f"{shown} ({role})", (cx - 60, cy),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 136), 2)

        summary = " | ".join(labels) if labels else "(no hand)"
        if summary != last:
            print("detected:", summary)
            last = summary

        cv2.imshow("Air Control — handedness check (q to quit)", frame)
        if cv2.waitKey(1) & 0xFF == ord("q"):
            break

    cap.release()
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
