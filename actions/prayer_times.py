# actions/prayer_times.py
# JARVIS ARVION — Islamic prayer times (free Aladhan API, no key)
#
# "what time is maghrib", "prayer times today", "when is the next prayer",
# "how long until asr" → accurate times for the user's city.
# City defaults to config "prayer_city"/"prayer_country" (set once), else
# Tunis, Tunisia. Calculation method defaults to 5 (Egyptian) — override
# with "prayer_method" in config.

import json
from datetime import datetime
from pathlib import Path

import requests

CONFIG = Path(__file__).resolve().parent.parent / "config" / "api_keys.json"
API    = "https://api.aladhan.com/v1/timingsByCity"

ORDER  = ["Fajr", "Sunrise", "Dhuhr", "Asr", "Maghrib", "Isha"]
_AR = {"Fajr": "الفجر", "Sunrise": "الشروق", "Dhuhr": "الظهر",
       "Asr": "العصر", "Maghrib": "المغرب", "Isha": "العشاء"}
_ALIASES = {
    "fajr": "Fajr", "fajer": "Fajr", "subh": "Fajr", "sobh": "Fajr",
    "الفجر": "Fajr", "صبح": "Fajr",
    "sunrise": "Sunrise", "shuruk": "Sunrise", "shurooq": "Sunrise",
    "الشروق": "Sunrise",
    "dhuhr": "Dhuhr", "duhr": "Dhuhr", "zuhr": "Dhuhr", "dohr": "Dhuhr",
    "الظهر": "Dhuhr", "noon": "Dhuhr",
    "asr": "Asr", "aser": "Asr", "العصر": "Asr",
    "maghrib": "Maghrib", "maghreb": "Maghrib", "المغرب": "Maghrib",
    "sunset": "Maghrib",
    "isha": "Isha", "aisha": "Isha", "ichaa": "Isha", "العشاء": "Isha",
}


def _cfg() -> dict:
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _fetch(city: str, country: str, method: int) -> dict | None:
    try:
        r = requests.get(API, params={"city": city, "country": country,
                                      "method": method}, timeout=15)
        if r.status_code != 200:
            return None
        return r.json().get("data")
    except Exception as e:
        print(f"[Prayer] ⚠️ {e}")
        return None


def _to_minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")[:2]
    return int(h) * 60 + int(m)


def prayer_times(parameters=None, response=None, player=None,
                 session_memory=None) -> str:
    p       = parameters or {}
    cfg     = _cfg()
    city    = (p.get("city") or cfg.get("prayer_city") or "Tunis").strip()
    country = (p.get("country") or cfg.get("prayer_country")
               or "Tunisia").strip()
    try:
        method = int(p.get("method") or cfg.get("prayer_method") or 5)
    except (TypeError, ValueError):
        method = 5
    which   = (p.get("prayer") or "").strip().lower()

    data = _fetch(city, country, method)
    if not isinstance(data, dict) or "timings" not in data:
        return (f"I couldn't fetch prayer times for {city}, sir — check the "
                f"city name or the connection.")
    t   = data["timings"]
    hij = data.get("date", {}).get("hijri", {})
    hij_str = f"{hij.get('day','')} {hij.get('month',{}).get('en','')} " \
              f"{hij.get('year','')}".strip()

    if player:
        player.write_log(f"[Prayer] {city} — times fetched")

    now_min = datetime.now().hour * 60 + datetime.now().minute

    # specific prayer asked ("when is maghrib", "how long until asr")
    if which:
        key = _ALIASES.get(which)
        if key is None:
            for a, k in _ALIASES.items():
                if a in which:
                    key = k
                    break
        if key:
            tm = t[key][:5]
            delta = _to_minutes(tm) - now_min
            when = ""
            if delta > 0:
                h, m = divmod(delta, 60)
                when = f" (in {h}h {m}m)" if h else f" (in {m} min)"
            elif -120 < delta <= 0:
                when = " (already passed today)"
            return (f"{key} ({_AR.get(key,'')}) in {city} is at {tm}{when}, "
                    f"sir.")

    # next prayer
    upcoming = [(k, _to_minutes(t[k][:5])) for k in ORDER if k != "Sunrise"]
    nxt = next(((k, mn) for k, mn in upcoming if mn > now_min), None)
    if nxt:
        k, mn = nxt
        h, m = divmod(mn - now_min, 60)
        gap = f"{h}h {m}m" if h else f"{m} min"
        next_line = f"Next: {k} ({_AR.get(k,'')}) at {t[k][:5]} — in {gap}."
    else:
        next_line = f"Next: Fajr ({_AR['Fajr']}) at {t['Fajr'][:5]} tomorrow."

    lines = [f"{k:8} {_AR.get(k,''):8} {t[k][:5]}" for k in ORDER]
    return (f"PRAYER TIMES — {city}, {datetime.now():%A %d %b}"
            + (f" / {hij_str} AH" if hij_str else "") + ":\n"
            + "\n".join(lines) + f"\n\n{next_line}\n\n"
            "(Report the times the user asked for, in their language, "
            "concisely — don't read the whole table unless they want it.)")
