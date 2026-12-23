# actions/audio_devices.py
# JARVIS ARVION — pick the right audio devices on macOS
#
# Two Bluetooth / speaker problems this solves:
#
# 1) HI-FI MUSIC vs OPEN MIC: on macOS, opening the microphone on a
#    Bluetooth headset forces it into HFP (call) mode — mono, ~8-16 kHz,
#    music becomes muddy / unlistenable. If instead we capture from the
#    BUILT-IN mic, the Bluetooth device is only ever an OUTPUT, so it stays
#    in A2DP (hi-fi) and music stays crisp. built_in_mic() finds that mic.
#
# 2) SPEAKER ECHO: when output goes to the built-in speakers (not
#    headphones), JARVIS's own voice leaks back into the mic and the model
#    mistakes it for the user talking, stuttering his speech. output_is_speakers()
#    lets the caller fully gate the mic during playback only in that case.

import sounddevice as sd

_BUILTIN_MIC_HINTS = ("built-in", "macbook", "internal", "imac", "mac mini",
                      "mac studio")
_SPEAKER_HINTS     = ("macbook pro speakers", "macbook air speakers",
                      "built-in", "imac speakers", "internal speakers",
                      "mac studio speakers", "mac mini speakers")


def _devices():
    try:
        return list(sd.query_devices())
    except Exception:
        return []


def built_in_mic():
    """Device INDEX of the built-in microphone, or None if not found.
    Capturing from this keeps Bluetooth output in hi-fi A2DP."""
    for i, d in enumerate(_devices()):
        if d.get("max_input_channels", 0) > 0 \
                and any(h in d["name"].lower() for h in _BUILTIN_MIC_HINTS):
            return i
    return None


def resolve_input_device(preference: str = "builtin"):
    """Input device index to open, from config preference:
       'builtin' → the built-in mic (hi-fi Bluetooth music, default)
       'default' / '' → system default (may be the Bluetooth mic → HFP)
       '<name>' → first input device whose name contains this text
    Returns an index, or None to mean 'use the system default'."""
    pref = (preference or "builtin").strip().lower()
    if pref in ("default", "system", ""):
        return None
    if pref in ("builtin", "built-in", "internal"):
        return built_in_mic()
    for i, d in enumerate(_devices()):
        if d.get("max_input_channels", 0) > 0 and pref in d["name"].lower():
            return i
    return built_in_mic()


def current_output_name() -> str:
    try:
        out = sd.default.device[1]
        if out is None:
            return ""
        return sd.query_devices(out)["name"]
    except Exception:
        return ""


def output_is_speakers() -> bool:
    """True when sound is going to the machine's BUILT-IN speakers — the only
    case where JARVIS's voice echoes back into the mic. Headphones / AirPods /
    external DACs don't leak, so barge-in is safe there."""
    name = current_output_name().lower()
    if not name:
        return True                      # unknown → assume echo risk (safer)
    return any(h in name for h in _SPEAKER_HINTS)
