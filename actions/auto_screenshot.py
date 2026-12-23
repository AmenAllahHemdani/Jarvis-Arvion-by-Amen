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


_BROWSER_URL_SCRIPTS = {
    "Brave Browser":  'tell application "Brave Browser" to get URL of active tab of front window',
    "Google Chrome":  'tell application "Google Chrome" to get URL of active tab of front window',
    "Microsoft Edge": 'tell application "Microsoft Edge" to get URL of active tab of front window',
    "Vivaldi":        'tell application "Vivaldi" to get URL of active tab of front window',
    "Opera":          'tell application "Opera" to get URL of active tab of front window',
    "Arc":            'tell application "Arc" to get URL of active tab of front window',
    "Safari":         'tell application "Safari" to get URL of front document',
}


def _window_owner_under_cursor() -> str | None:
    """App name owning the window under the cursor (to pick the right browser)."""
    if platform.system() != "Darwin":
        return None
    try:
        import os
        import Quartz
        cx, cy = _cursor_pos()
        mypid  = os.getpid()
        opts   = (Quartz.kCGWindowListOptionOnScreenOnly
                  | Quartz.kCGWindowListExcludeDesktopElements)
        for w in Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID) or []:
            if w.get("kCGWindowLayer", 99) != 0 or w.get("kCGWindowOwnerPID") == mypid:
                continue
            b = w.get("kCGWindowBounds", {})
            x, y = b.get("X", 0), b.get("Y", 0)
            wd, ht = b.get("Width", 0), b.get("Height", 0)
            if wd < 200 or ht < 150:
                continue
            if x <= cx <= x + wd and y <= cy <= y + ht:
                return w.get("kCGWindowOwnerName")
    except Exception:
        pass
    return None


def _front_browser_url() -> str | None:
    """URL of the active browser tab — robust to the browser NOT being
    frontmost (Jarvis/Terminal is usually frontmost when the tool runs).
    Prefers the browser under the cursor, then frontmost, then any running
    browser."""
    if platform.system() != "Darwin":
        return None
    try:
        from AppKit import NSWorkspace
        running = {a.localizedName()
                   for a in NSWorkspace.sharedWorkspace().runningApplications()
                   if a.localizedName()}
    except Exception:
        running = set(_BROWSER_URL_SCRIPTS)
    try:
        front = subprocess.run(
            ["osascript", "-e",
             'tell application "System Events" to get name of first '
             'application process whose frontmost is true'],
            capture_output=True, text=True, timeout=5).stdout.strip()
    except Exception:
        front = ""

    order = []
    for n in (_window_owner_under_cursor(), front):
        if n and n not in order:
            order.append(n)
    for n in _BROWSER_URL_SCRIPTS:          # then any running browser
        if n not in order:
            order.append(n)

    for name in order:
        if name not in running or name not in _BROWSER_URL_SCRIPTS:
            continue
        try:
            url = subprocess.run(
                ["osascript", "-e", _BROWSER_URL_SCRIPTS[name]],
                capture_output=True, text=True, timeout=6).stdout.strip()
            if url.startswith(("http://", "https://")):
                return url
        except Exception:
            continue
    return None


def _fullpage_from_url(url: str, out: Path) -> bool:
    """Perfect full-page screenshot of a URL via Playwright (headless) —
    the whole page in one shot, no scrolling/stitching."""
    import asyncio
    from playwright.async_api import async_playwright, TimeoutError as PWTimeout

    if not url.startswith(("http://", "https://")):
        url = "https://" + url

    async def go():
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            page = await browser.new_page(
                viewport={"width": 1440, "height": 900},
                user_agent=("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                            "AppleWebKit/537.36 (KHTML, like Gecko) "
                            "Chrome/120.0 Safari/537.36"))
            try:
                await page.goto(url, wait_until="networkidle", timeout=45000)
            except PWTimeout:
                try:
                    await page.goto(url, wait_until="load", timeout=30000)
                except Exception:
                    pass
            await page.wait_for_timeout(1200)          # let lazy content settle
            await page.screenshot(path=str(out), full_page=True)
            await browser.close()

    try:
        asyncio.run(go())
        return out.exists()
    except Exception as e:
        print(f"[Screenshot] ⚠️ url full-page failed: {e}")
        return False


def _save_tall_image(img, base_name: str, slice_h: int = 1800,
                     max_single: int = 2800, overlap: int = 60):
    """Save a (possibly very tall) image. If it's taller than max_single it
    is cut into several readable parts (with a little overlap so nothing is
    lost at the seams), into a folder. Returns (path, parts_count)."""
    import cv2
    H = img.shape[0]
    if H <= max_single:
        out = SHOTS_DIR / f"{base_name}.png"
        cv2.imwrite(str(out), img)
        return out, 1
    folder = SHOTS_DIR / base_name
    folder.mkdir(parents=True, exist_ok=True)
    parts, y = 0, 0
    while y < H:
        part = img[max(0, y - (overlap if y else 0)):y + slice_h]
        parts += 1
        cv2.imwrite(str(folder / f"part_{parts:03d}.png"), part)
        y += slice_h
    return folder, parts


def _cursor_pos() -> tuple:
    """Current cursor position in global coords (matches window bounds / Quartz)."""
    import Quartz
    p = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
    return (p.x, p.y)


def _warp_cursor(x: float, y: float) -> None:
    """Move the cursor to any display (pyautogui can't reach secondary screens)."""
    try:
        import Quartz
        Quartz.CGWarpMouseCursorPosition((x, y))
    except Exception:
        pass


def _cg_click(x: float, y: float) -> None:
    import Quartz
    for et in (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp):
        ev = Quartz.CGEventCreateMouseEvent(None, et, (x, y),
                                            Quartz.kCGMouseButtonLeft)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        time.sleep(0.02)


def _cg_scroll(pixels: int) -> None:
    """Scroll by an exact number of PIXELS at the cursor (negative = down).
    Pixel units are far more reliable than line units across apps/browsers."""
    import Quartz
    ev = Quartz.CGEventCreateScrollWheelEvent(
        None, Quartz.kCGScrollEventUnitPixel, 1, int(pixels))
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)


def _cg_key(keycode: int) -> None:
    """Press and release a key (e.g. Page Down = 121) as a scroll fallback."""
    import Quartz
    for down in (True, False):
        ev = Quartz.CGEventCreateKeyboardEvent(None, keycode, down)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        time.sleep(0.02)


def _window_under_cursor() -> tuple | None:
    """Bounds of the window the cursor is over — on ANY screen — excluding
    Jarvis's own windows, so it never grabs the HUD."""
    if platform.system() != "Darwin":
        return None
    try:
        import os
        import Quartz
        cx, cy = _cursor_pos()
        mypid  = os.getpid()
        opts   = (Quartz.kCGWindowListOptionOnScreenOnly
                  | Quartz.kCGWindowListExcludeDesktopElements)
        for w in Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID) or []:
            if w.get("kCGWindowLayer", 99) != 0:
                continue
            if w.get("kCGWindowOwnerPID") == mypid:        # skip Jarvis itself
                continue
            b = w.get("kCGWindowBounds", {})
            x, y = b.get("X", 0), b.get("Y", 0)
            wd, ht = b.get("Width", 0), b.get("Height", 0)
            if wd < 200 or ht < 150:
                continue
            if x <= cx <= x + wd and y <= cy <= y + ht:     # topmost hit wins
                return (int(x), int(y), int(wd), int(ht))
    except Exception as e:
        print(f"[Screenshot] ⚠️ window-under-cursor failed: {e}")
    return None


def _front_window_bounds() -> tuple | None:
    """(x, y, w, h) of the frontmost app's main window (excluding Jarvis), in
    global coords that match Quartz capture."""
    if platform.system() != "Darwin":
        return None
    try:
        import os
        import Quartz
        from AppKit import NSWorkspace
        mypid = os.getpid()
        front = NSWorkspace.sharedWorkspace().frontmostApplication()
        name  = front.localizedName() if front else ""
        opts  = (Quartz.kCGWindowListOptionOnScreenOnly
                 | Quartz.kCGWindowListExcludeDesktopElements)
        wins  = Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID)
        best, best_area = None, 0
        for w in wins or []:
            if w.get("kCGWindowLayer", 99) != 0:
                continue
            if w.get("kCGWindowOwnerPID") == mypid:        # never the HUD
                continue
            if name and w.get("kCGWindowOwnerName", "") != name:
                continue
            b = w.get("kCGWindowBounds", {})
            wd, ht = int(b.get("Width", 0)), int(b.get("Height", 0))
            if wd < 200 or ht < 150:
                continue
            area = wd * ht
            if area > best_area:
                best_area = area
                best = (int(b["X"]), int(b["Y"]), wd, ht)
        return best
    except Exception as e:
        print(f"[Screenshot] ⚠️ front-window bounds failed: {e}")
        return None


def _full_screen_bounds() -> tuple:
    try:
        import Quartz
        b = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())
        return (int(b.origin.x), int(b.origin.y),
                int(b.size.width), int(b.size.height))
    except Exception:
        import pyautogui
        w, h = pyautogui.size()
        return (0, 0, w, h)


def _grab_np(region, tmp: Path):
    """Capture a region and return it as a BGR numpy image (or None)."""
    import cv2
    if not _shoot(tmp, region):
        return None
    img = cv2.imread(str(tmp))
    return img


def _append_scroll(acc, cur):
    """Stitch a new scrolled capture below the accumulated image by finding
    their vertical overlap (the content is the same where they overlap).
    Returns (stitched_image, pixels_of_new_content)."""
    import cv2
    import numpy as np
    if acc is None:
        return cur, (cur.shape[0] if cur is not None else 0)
    if cur is None or cur.shape[1] != acc.shape[1]:
        return acc, 0
    strip_h = int(min(140, acc.shape[0] // 2, cur.shape[0] // 2))
    if strip_h < 10:
        return np.vstack([acc, cur]), cur.shape[0]
    template = acc[-strip_h:, :]                      # bottom of what we have
    res = cv2.matchTemplate(cur, template, cv2.TM_CCOEFF_NORMED)
    _, maxval, _, maxloc = cv2.minMaxLoc(res)
    if maxval < 0.5:                                  # no reliable overlap
        return np.vstack([acc, cur]), cur.shape[0]
    overlap_end = maxloc[1] + strip_h                 # where overlap ends in cur
    new_part = cur[overlap_end:, :]
    if new_part.shape[0] < 6:                         # nothing new → at bottom
        return acc, 0
    return np.vstack([acc, new_part]), new_part.shape[0]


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

    # ── full-page web capture: scroll + stitch into one tall image ──
    if action in ("fullpage", "webpage", "web", "long", "scroll"):
        # Prefer a URL + Playwright (perfect, reliable full-page shot). If no
        # URL was given, read the frontmost browser's active tab — unless the
        # user explicitly wants the on-screen scroll capture (onscreen=true,
        # e.g. for a logged-in page the headless browser can't see).
        url = (p.get("url") or "").strip()
        onscreen = str(p.get("onscreen", "")).lower() in ("true", "1", "yes")
        if not url and not onscreen:
            url = _front_browser_url() or ""
        try:
            slice_h = max(600, int(p.get("slice_height") or 1800))
        except (TypeError, ValueError):
            slice_h = 1800
        base = f"{name}_fullpage_{datetime.now():%Y-%m-%d_%H%M%S}"

        if url:
            import cv2
            SHOTS_DIR.mkdir(parents=True, exist_ok=True)
            tmp = SHOTS_DIR / "._fp_url_tmp.png"
            if not _fullpage_from_url(url, tmp):
                return (f"I couldn't capture {url}, sir — the page may be "
                        f"unreachable or need a login.")
            img = cv2.imread(str(tmp))
            try:
                tmp.unlink()
            except Exception:
                pass
            if img is None:
                return f"The capture of {url} couldn't be read back, sir."
            path, parts = _save_tall_image(img, base, slice_h=slice_h)
            _open(path)
            H = img.shape[0]
            if parts > 1:
                return (f"Captured the full page of {url} ({img.shape[1]}×{H}px) "
                        f"and split it into {parts} images in "
                        f"Desktop/Screenshots/{path.name}/, sir.")
            return (f"Captured the full page of {url} ({img.shape[1]}×{H}px) to "
                    f"Desktop/Screenshots/{path.name}, sir.")

        try:
            import cv2  # noqa: F401
            import numpy as np
        except Exception:
            return ("Full-page capture needs opencv + numpy, sir — they "
                    "aren't installed.")
        if platform.system() != "Darwin":
            return "Full-page capture is macOS-only for now, sir."

        SHOTS_DIR.mkdir(parents=True, exist_ok=True)
        tmp = SHOTS_DIR / "._fp_tmp.png"

        # Target the window the cursor is OVER (on whatever screen) — never
        # the Jarvis HUD. Falls back to the frontmost window, then the
        # cursor's display. area=true lets the user drag a sub-region.
        want_area = str(p.get("area", "")).lower() in ("true", "1", "yes")
        if not region:
            if want_area:
                ok, rect = _interactive_shot(tmp)
                region = rect if ok else None
            else:
                region = _window_under_cursor() or _front_window_bounds()
        if not region:
            region = _full_screen_bounds()
        if not region:
            return ("I couldn't work out what to capture, sir — move the "
                    "cursor over the web page and try again.")

        x, y, w, h = region
        ccx, ccy = x + w // 2, y + h // 2
        # focus the target window IN PLACE (Quartz works on every display;
        # pyautogui would snap the cursor back to the main screen)
        _warp_cursor(ccx, ccy)
        time.sleep(0.2)
        _cg_click(ccx, ccy)
        time.sleep(0.4)

        acc = _grab_np(region, tmp)
        if acc is None:
            return ("The first capture failed, sir — check Screen Recording "
                    "permission.")

        MAX_STEPS = 80
        # scroll ~75% of the window height each step → real movement + overlap
        scroll_px = int(p.get("scroll_px") or max(200, int(h * 0.75)))
        PAGE_DOWN = 121
        stalled   = 0
        no_move   = 0          # consecutive steps where scrolling did nothing
        use_key   = False      # fall back to Page Down if wheel-scroll is ignored
        steps     = 1
        for _ in range(MAX_STEPS):
            _warp_cursor(ccx, ccy)        # keep the cursor over the page
            if use_key:
                _cg_key(PAGE_DOWN)
            else:
                _cg_scroll(-abs(scroll_px))
            time.sleep(0.55)                             # let it settle / lazy-load
            cur = _grab_np(region, tmp)
            if cur is None:
                break
            acc, new_px = _append_scroll(acc, cur)
            steps += 1
            print(f"[Screenshot] 📜 step {steps}: +{new_px}px "
                  f"({'key' if use_key else 'wheel'}, total {acc.shape[0]}px)")
            if new_px < 12:
                no_move += 1
                # wheel-scroll produced nothing twice → the page ignores the
                # wheel here; switch to Page Down before giving up
                if no_move == 2 and not use_key:
                    use_key = True
                    no_move = 0
                    print("[Screenshot] ↪ switching to Page Down")
                    continue
                stalled += 1
                if stalled >= 3:                         # really at the bottom
                    break
            else:
                no_move = 0
                stalled = 0

        try:
            tmp.unlink()
        except Exception:
            pass

        path, parts = _save_tall_image(acc, base, slice_h=slice_h)
        _open(path)
        H = acc.shape[0]
        if parts > 1:
            return (f"Captured the full page ({acc.shape[1]}×{H}px, {steps} "
                    f"scrolls) and split it into {parts} images in "
                    f"Desktop/Screenshots/{path.name}/, sir.")
        return (f"Captured the full page ({acc.shape[1]}×{H}px, {steps} "
                f"scrolls stitched) to Desktop/Screenshots/{path.name}, sir.")

    return "Unknown action. Use: capture | document | fullpage"
