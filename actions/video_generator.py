"""video_generator — text-to-video with Google Veo (via the google-genai SDK).

Uses the user's Google key ("veo_api_key", or "gemini_api_key" as a fallback) in
config/api_keys.json. Veo is a long-running operation (~1-3 min), so this polls
until done, saves the mp4 to ~/Downloads, and opens it. Model is overridable via
config "veo_model" or the tool's "model" param.
"""
import json
import platform
import subprocess
import time
from pathlib import Path

_BASE = Path(__file__).resolve().parent.parent
_CFG  = _BASE / "config" / "api_keys.json"
_OS   = platform.system()

_DEFAULT_MODEL = "veo-3.0-fast-generate-preview"   # fast + has audio; override in config


def _cfg() -> dict:
    try:
        return json.loads(_CFG.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _open_file(path: Path):
    try:
        if _OS == "Darwin":
            subprocess.run(["open", str(path)], check=False)
        elif _OS == "Windows":
            subprocess.run(["cmd", "/c", "start", "", str(path)], check=False)
        else:
            subprocess.run(["xdg-open", str(path)], check=False)
    except Exception:
        pass


def generate_video(parameters: dict = None, response=None, player=None,
                   session_memory=None) -> str:
    p = parameters or {}
    prompt = (p.get("prompt") or p.get("description") or "").strip()
    if not prompt:
        return "No video description given — tell me what the video should show."

    cfg = _cfg()
    api_key = (cfg.get("veo_api_key") or cfg.get("gemini_api_key") or "").strip()
    if not api_key:
        return ("No Google API key for Veo. Add 'veo_api_key' (or 'gemini_api_key') "
                "to config/api_keys.json.")

    model  = (p.get("model") or cfg.get("veo_model") or _DEFAULT_MODEL).strip()
    aspect = (p.get("aspect_ratio") or "16:9").strip()

    try:
        from google import genai
        from google.genai import types
    except Exception as e:
        return f"google-genai is not installed: {e}"

    def log(msg: str):
        print(f"[Veo] {msg}")
        if player:
            try:
                player.write_log(f"SYS: {msg}")
            except Exception:
                pass

    try:
        client = genai.Client(api_key=api_key)

        cfg_kw = {"aspect_ratio": aspect, "number_of_videos": 1}
        dur = p.get("duration_seconds") or p.get("duration")
        if dur:
            try:
                cfg_kw["duration_seconds"] = int(dur)
            except Exception:
                pass
        if p.get("negative_prompt"):
            cfg_kw["negative_prompt"] = str(p["negative_prompt"])
        vcfg = types.GenerateVideosConfig(**cfg_kw)

        log(f"Generating video with {model} — this takes a minute or two…")
        op = client.models.generate_videos(model=model, prompt=prompt, config=vcfg)

        # Veo is a long-running operation — poll until done (cap ~8 min).
        waited = 0
        while not op.done:
            if waited > 480:
                return "Veo is taking too long (>8 min). Try again later."
            time.sleep(10)
            waited += 10
            op = client.operations.get(op)

        if getattr(op, "error", None):
            return f"Veo failed: {op.error}"

        vids = getattr(getattr(op, "response", None), "generated_videos", None) or []
        if not vids:
            return ("Veo returned no video — your key may not have Veo access, or the "
                    "prompt was blocked by safety filters.")

        out_dir = Path.home() / "Downloads"
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        saved = []
        for i, gv in enumerate(vids):
            try:
                client.files.download(file=gv.video)
                path = out_dir / f"jarvis_veo_{stamp}_{i}.mp4"
                gv.video.save(str(path))
                saved.append(path)
            except Exception as e:
                log(f"could not save clip {i}: {e}")

        if not saved:
            return "Veo generated a video but saving it to disk failed."

        _open_file(saved[0])
        n = f" ({len(saved)} clips)" if len(saved) > 1 else ""
        return (f"Done — generated the video{n} and opened it: {saved[0].name} "
                f"(saved in Downloads).")

    except Exception as e:
        msg = str(e)
        low = msg.lower()
        if any(k in low for k in ("not found", "404")):
            avail = _list_video_models(api_key)
            hint = (f" Video models on your key: {avail}." if avail
                    else " No video models are available on this key.")
            return (f"Model '{model}' isn't available on your Google key.{hint} "
                    f"Set 'veo_model' in config/api_keys.json to a model you have, "
                    f"or use a key with Veo enabled.")
        if any(k in low for k in ("quota", "billing", "permission", "403", "unauthor")):
            return (f"Veo rejected the request: {msg[:180]}. Your key may not have "
                    f"Veo access / billing enabled.")
        return f"Video generation failed: {msg[:220]}"


def _list_video_models(api_key: str) -> str:
    """Names of models on this key whose description mentions video (for hints)."""
    try:
        from google import genai
        client = genai.Client(api_key=api_key)
        out = []
        for m in client.models.list():
            desc = (getattr(m, "description", "") or "").lower()
            name = getattr(m, "name", "")
            if "video" in desc or "veo" in name.lower() or "genie" in name.lower():
                out.append(name.replace("models/", ""))
        return ", ".join(out)
    except Exception:
        return ""
