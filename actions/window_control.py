"""window_control — switch focus between ALREADY-OPEN apps and windows.

This never launches anything (that's open_app's job). It just moves focus:
  • switch_to     — bring an already-open app to the front
  • next_window   — flip to the app's OTHER window ("no, the other account")
  • raise_window  — jump to a specific window by a word in its title
  • list_windows  — show open windows and their titles

macOS only (uses System Events / AppleScript); other OSes return a clear note.
"""
import platform
import subprocess

_OS = platform.system()


def _run_osa(script: str, timeout: int = 10):
    try:
        r = subprocess.run(["osascript", "-e", script],
                           capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout.strip(), r.stderr.strip()
    except Exception as e:
        return 1, "", str(e)


def _open_app_names() -> list:
    try:
        from actions.computer_settings import list_open_apps
    except ImportError:
        from computer_settings import list_open_apps
    try:
        return list_open_apps()
    except Exception:
        return []


def _match_app(requested: str, apps: list):
    try:
        from actions.computer_settings import _match_open_app
    except ImportError:
        from computer_settings import _match_open_app
    try:
        return _match_open_app(requested, apps)
    except Exception:
        return None


def list_windows(app_name: str = "") -> str:
    """List open windows as 'App :: window title', optionally filtered to one app."""
    if _OS != "Darwin":
        return "Window listing is only implemented on macOS."
    script = (
        'tell application "System Events"\n'
        '  set out to ""\n'
        '  repeat with p in (every process whose background only is false)\n'
        '    set pname to name of p\n'
        '    try\n'
        '      repeat with w in (windows of p)\n'
        '        set wn to name of w\n'
        '        if wn is missing value then set wn to "(untitled)"\n'
        '        set out to out & pname & " :: " & wn & linefeed\n'
        '      end repeat\n'
        '    end try\n'
        '  end repeat\n'
        '  return out\n'
        'end tell'
    )
    rc, out, err = _run_osa(script)
    if rc != 0:
        return f"Could not list windows: {err or 'unknown error'}"
    lines = [l for l in out.splitlines() if l.strip()]
    if app_name:
        target = _match_app(app_name, _open_app_names()) or app_name
        lines = [l for l in lines
                 if target.lower() in l.lower() or app_name.lower() in l.lower()]
        if not lines:
            return f"{app_name} has no open windows (or isn't open)."
    if not lines:
        return "No open windows detected."
    return "OPEN WINDOWS:\n" + "\n".join(f"  {l}" for l in lines)


def switch_to_app(app_name: str) -> str:
    """Bring an ALREADY-OPEN app to the front. Never launches it."""
    app_name = (app_name or "").strip()
    if not app_name:
        return "No app name given."
    if _OS != "Darwin":
        return "Window switching is only implemented on macOS."
    apps = _open_app_names()
    target = _match_app(app_name, apps)
    if not target:
        running = ", ".join(apps) if apps else "none detected"
        return (f"{app_name} isn't open, so there's nothing to switch to "
                f"(open apps: {running}). To launch it, use open_app instead.")
    safe = target.replace('"', '\\"')
    rc, out, err = _run_osa(
        f'tell application "System Events" to set frontmost of '
        f'(first process whose name is "{safe}") to true')
    if rc != 0:
        # fallback: activate via bundle id (process name may differ from app name)
        _run_osa(
            f'tell application "System Events" to set bid to bundle identifier '
            f'of (first process whose name is "{safe}")\n'
            f'tell application id bid to activate')
    return f"Switched to {target}."


def cycle_window(app_name: str = "") -> str:
    """Flip to the app's OTHER window (e.g. the other Brave account). Activates
    the app first when named, then cycles windows with Cmd+` ."""
    if _OS != "Darwin":
        return "Window cycling is only implemented on macOS."
    label = ""
    if app_name:
        res = switch_to_app(app_name)
        if "isn't open" in res:
            return res
        label = f" of {app_name}"
    rc, out, err = _run_osa(
        'tell application "System Events" to keystroke "`" using command down')
    if rc != 0:
        return f"Could not switch window: {err or 'unknown error'}"
    return f"Switched to the other window{label}."


def raise_window(app_name: str, target: str = "") -> str:
    """Raise a specific window of app_name whose title contains `target` (e.g. a
    profile / account name) and bring the app to the front."""
    if _OS != "Darwin":
        return "Window raising is only implemented on macOS."
    apps = _open_app_names()
    app = _match_app(app_name, apps) or app_name
    if not app:
        return f"{app_name} isn't open."
    safe = app.replace('"', '\\"')
    t = (target or "").replace('"', '\\"')
    script = (
        'tell application "System Events"\n'
        f'  set p to first process whose name is "{safe}"\n'
        '  set hit to missing value\n'
        '  repeat with w in (windows of p)\n'
        '    try\n'
        f'      if (name of w) contains "{t}" then\n'
        '        set hit to w\n'
        '        exit repeat\n'
        '      end if\n'
        '    end try\n'
        '  end repeat\n'
        '  if hit is missing value then return "NOWIN"\n'
        '  perform action "AXRaise" of hit\n'
        '  set frontmost of p to true\n'
        '  return (name of hit)\n'
        'end tell'
    )
    rc, out, err = _run_osa(script)
    if rc != 0:
        return f"Could not raise window: {err or 'unknown error'}"
    if out == "NOWIN":
        return (f"No {app} window with '{target}' in its title. "
                f"Use window_control list_windows to see the exact titles.")
    return f"Raised {app} window: {out}."


def window_control(parameters: dict = None, response=None, player=None,
                   session_memory=None) -> str:
    p = parameters or {}
    action = (p.get("action") or "").lower().strip().replace("-", "_").replace(" ", "_")
    app = (p.get("app_name") or "").strip()
    target = (p.get("target") or "").strip()
    if player:
        try:
            player.write_log(f"[Window] {action} {app} {target}".strip())
        except Exception:
            pass

    if action in ("switch_to", "switch", "activate", "focus", "go_to", "move_to", "show"):
        return switch_to_app(app)
    if action in ("list_windows", "list", "windows"):
        return list_windows(app)
    if action in ("next_window", "other_window", "cycle", "cycle_window",
                  "other_account", "other"):
        return cycle_window(app)
    if action in ("raise_window", "raise", "open_window"):
        return raise_window(app, target)
    if app:                      # bare app name → just switch to it
        return switch_to_app(app)
    return ("Specify an action: switch_to | next_window | raise_window | "
            "list_windows.")
