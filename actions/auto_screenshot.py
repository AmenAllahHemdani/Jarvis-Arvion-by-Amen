# actions/auto_screenshot.py
# JARVIS ARVION — screenshots & automated multi-page capture
#
# "screenshot all pages of this PDF" → the user drag-selects the document
# area ONCE (fullscreen overlay), then Jarvis shoots page 1, presses the
# next-page key, shoots page 2, … saving page_001.png, page_002.png, …
# into ~/Desktop/Screenshots/<name>/ and opening the folder at the end.
#
# Also: single full-screen or area screenshots. The selected area is
# remembered for the session ("same area again").

import platform
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

SHOTS_DIR     = Path.home() / "Desktop" / "Screenshots"
PAGE_DELAY_S  = 0.8          # wait after flipping a page before shooting
SELECT_WAIT_S = 90           # how long to wait for the user to drag an area

_state = {"region": None}    # (x, y, w, h) remembered for the session


class _DragRecorder(threading.Thread):
    """Session-level Quartz event tap that records the mouse down→up of the
    user's drag — in GLOBAL CG coords, the exact space Quartz capture uses,
    and visible on EVERY Space. This is how we learn the selected rectangle
    reliably (macOS's stored `last-selection` is often stale / wrong-screen)."""

    def __init__(self):
        super().__init__(daemon=True, name="DragRecorder")
        self.down = None
        self.up   = None
        self._runloop = None

    def run(self):
        try:
            import Quartz as Q
            from Quartz import (
                CGEventTapCreate, kCGSessionEventTap, kCGHeadInsertEventTap,
                kCGEventLeftMouseDown, kCGEventLeftMouseUp, CGEventGetLocation,
                CGEventMaskBit, CFMachPortCreateRunLoopSource, CFRunLoopAddSource,
                CFRunLoopGetCurrent, kCFRunLoopCommonModes, CGEventTapEnable,
                CFRunLoopRun)
        except Exception as e:
            print(f"[Screenshot] ⚠️ event tap unavailable: {e}")
            return

        def cb(proxy, etype, event, refcon):
            loc = CGEventGetLocation(event)
            if etype == kCGEventLeftMouseDown:
                self.down = (loc.x, loc.y)
            elif etype == kCGEventLeftMouseUp:
                self.up = (loc.x, loc.y)
            return event

        mask = (CGEventMaskBit(kCGEventLeftMouseDown)
                | CGEventMaskBit(kCGEventLeftMouseUp))
        tap = CGEventTapCreate(kCGSessionEventTap, kCGHeadInsertEventTap,
                               0, mask, cb, None)
        if tap is None:
            print("[Screenshot] ⚠️ could not create event tap "
                  "(Accessibility permission?)")
            return
        src = CFMachPortCreateRunLoopSource(None, tap, 0)
        self._runloop = CFRunLoopGetCurrent()
        CFRunLoopAddSource(self._runloop, src, kCFRunLoopCommonModes)
        CGEventTapEnable(tap, True)
        CFRunLoopRun()

    def stop(self):
        if self._runloop is not None:
            from Quartz import CFRunLoopStop
            CFRunLoopStop(self._runloop)

    def rect(self) -> tuple | None:
        if not self.down or not self.up:
            return None
        x0, y0 = self.down
        x1, y1 = self.up
        x, y = min(x0, x1), min(y0, y1)
        w, h = abs(x1 - x0), abs(y1 - y0)
        return (int(x), int(y), int(w), int(h)) if w > 8 and h > 8 else None


def _interactive_shot(path: Path) -> tuple:
    """macOS native crosshair (same as ⌘⇧4) for the visual selection — works
    on EVERY Space — while an event tap records the real drag rectangle.
    Returns (ok, rect|None)."""
    rec = _DragRecorder()
    rec.start()
    time.sleep(0.2)                    # let the tap come up first
    try:
        subprocess.run(["screencapture", "-i", "-x", str(path)],
                       timeout=SELECT_WAIT_S)
    except subprocess.TimeoutExpired:
        rec.stop()
        return (False, None)
    except Exception as e:
        print(f"[Screenshot] ⚠️ interactive capture failed: {e}")
        rec.stop()
        return (False, None)
    time.sleep(0.1)
    rec.stop()
    rec.join(timeout=2)
    return (path.exists(), rec.rect())


def _quartz_region(path: Path, region) -> bool:
    """Capture a global-coord rect via Quartz — works on every Space and
    survives Retina/multi-monitor, unlike `screencapture -R` which is buggy
    on mixed-scale setups."""
    try:
        import Quartz.CoreGraphics as CG
        import Quartz.ImageIO as IIO
        from Foundation import NSURL
        x, y, w, h = region
        img = CG.CGWindowListCreateImage(
            CG.CGRectMake(x, y, w, h),
            CG.kCGWindowListOptionOnScreenOnly,
            CG.kCGNullWindowID, CG.kCGWindowImageDefault)
        if img is None:
            return False
        url  = NSURL.fileURLWithPath_(str(path))
        dest = IIO.CGImageDestinationCreateWithURL(url, "public.png", 1, None)
        IIO.CGImageDestinationAddImage(dest, img, None)
        return bool(IIO.CGImageDestinationFinalize(dest)) and path.exists()
    except Exception as e:
        print(f"[Screenshot] ⚠️ Quartz capture failed: {e}")
        return False


def _shoot(path: Path, region=None) -> bool:
    """One screenshot → path. region=(x,y,w,h) global coords, or None=full."""
    if platform.system() != "Darwin":
        try:
            import pyautogui
            img = pyautogui.screenshot(region=region)
            img.save(str(path))
            return path.exists()
        except Exception as e:
            print(f"[Screenshot] ⚠️ {e}")
            return False
    if region:
        return _quartz_region(path, region)
    try:
        subprocess.run(["screencapture", "-x", str(path)],
                       capture_output=True, timeout=15)
        return path.exists()
    except Exception as e:
        print(f"[Screenshot] ⚠️ {e}")
        return False


def _ask_region(player) -> tuple | None:
    """Show the drag-select overlay and wait for the user's rectangle."""
    if player is None or not hasattr(player, "select_region"):
        return None
    done   = threading.Event()
    result = {"r": None}

    def _got(r):
        result["r"] = r
        done.set()

    player.select_region(_got)
    done.wait(SELECT_WAIT_S)
    return result["r"]


def _open(path: Path) -> None:
    try:
        if platform.system() == "Darwin":
            subprocess.Popen(["open", str(path)])
        elif platform.system() == "Windows":
            subprocess.Popen(["explorer", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
    except Exception:
        pass


def auto_screenshot(parameters=None, response=None, player=None,
                    session_memory=None) -> str:
    p      = parameters or {}
    action = (p.get("action") or "capture").lower().strip()
    name   = (p.get("name") or "").strip() or "capture"
    name   = "".join(c if c.isalnum() or c in "-_ " else "_" for c in name)[:40]

    use_area = str(p.get("area", "")).lower() in ("true", "1", "yes", "select")
    region   = None
    if p.get("region"):
        try:
            x, y, w, h = [int(v) for v in str(p["region"]).split(",")]
            region = (x, y, w, h)
        except Exception:
            pass

    if player:
        player.write_log(f"[Screenshot] {action}")

    # ── single screenshot (full screen, saved area, or new selection) ──
    if action in ("capture", "screenshot", "shot"):
        SHOTS_DIR.mkdir(parents=True, exist_ok=True)
        f = SHOTS_DIR / f"{name}_{datetime.now():%Y-%m-%d_%H%M%S}.png"
        if use_area and region is None and platform.system() == "Darwin":
            # the user drags the native crosshair over ANY app/Space
            ok, rect = _interactive_shot(f)
            if not ok:
                return ("No area was selected (Esc pressed?), sir. Say the "
                        "word and I'll bring the crosshair back.")
            _state["region"] = rect
        else:
            if use_area and region is None:
                region = _ask_region(player)
                if region is None:
                    return ("No area was selected, sir. Say the word and "
                            "I'll show the selector again.")
                _state["region"] = region
            if not _shoot(f, region):
                return ("The screenshot failed, sir — check Screen "
                        "Recording permission.")
        _open(f)
        return f"Screenshot saved to Desktop/Screenshots/{f.name}, sir."

    # ── automated multi-page capture ──
    if action in ("document", "pages", "pdf"):
        try:
            pages = int(p.get("pages") or 0)
        except (TypeError, ValueError):
            pages = 0
        if pages < 1:
            return ("How many pages should I capture, sir? Ask the user, "
                    "then call again with 'pages'.")
        if pages > 200:
            pages = 200

        advance = (p.get("advance_key") or "right").lower().strip()
        if advance not in ("right", "down", "pagedown", "space", "left", "up"):
            advance = "right"

        folder = SHOTS_DIR / f"{name}_{datetime.now():%Y-%m-%d_%H%M}"
        folder.mkdir(parents=True, exist_ok=True)

        taken = 0
        region = region or _state.get("region")

        if region is None and platform.system() == "Darwin":
            # Page 1 via the native crosshair — the user drags it over the
            # document in ANY app/Space (exactly like ⌘⇧4). An event tap
            # records the EXACT drag rectangle (global coords) so the SAME
            # area is re-shot for the remaining pages — on the right screen.
            first = folder / "page_001.png"
            ok, rect = _interactive_shot(first)
            if not ok:
                folder.rmdir()
                return ("I couldn't get the capture area, sir (Esc or "
                        "timeout). Put the document on screen, try again, "
                        "and drag the crosshair over it.")
            taken  = 1
            region = rect
            if region is None and pages > 1:
                return ("Captured page 1, sir, but I couldn't read the drag "
                        "rectangle — I need the Accessibility permission to "
                        "repeat it for the other pages. Enable Terminal in "
                        "System Settings → Privacy & Security → "
                        "Accessibility, then try again.")
            print(f"[Screenshot] 📸 page 1/{pages} (user-selected {region})")
        elif region is None:
            region = _ask_region(player)
            if region is None:
                return ("I couldn't get the capture area, sir. Ask the user "
                        "to put the document on screen and try again.")
            # focus the app under the region so page keys reach it
            try:
                import pyautogui
                x, y, w, h = region
                pyautogui.click(x + w // 2, y + h // 2)
                time.sleep(0.4)
            except Exception:
                pass

        _state["region"] = region

        for i in range(taken + 1, pages + 1):
            try:
                from actions.typing_utils import smart_press
                smart_press(advance)
            except Exception:
                pass
            time.sleep(PAGE_DELAY_S)
            f = folder / f"page_{i:03d}.png"
            if _shoot(f, region):
                taken += 1
                print(f"[Screenshot] 📸 page {i}/{pages}")

        if taken == 0:
            return ("No pages were captured, sir — check the Screen "
                    "Recording permission.")
        _open(folder)
        return (f"Captured {taken} pages into Desktop/Screenshots/"
                f"{folder.name} and opened the folder, sir.")

    return "Unknown action. Use: capture | document"
