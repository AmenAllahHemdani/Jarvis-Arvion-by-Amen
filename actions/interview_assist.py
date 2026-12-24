# actions/interview_assist.py
# JARVIS ARVION — interview assistant
#
# Two modes:
#   PRACTICE (interview_prep) — voice mock-interview driven by the live
#     model: Jarvis asks questions, the user answers, the model polishes the
#     answer (the user's English/French is being trained) and logs
#     Q / raw answer / improved answer into interviews/practice_*.md.
#
#   MEET COPILOT (interview_meet) — the user is in a REAL interview call.
#     Jarvis goes silent, takes over the mic, transcribes the meeting audio,
#     translates it, and drafts short answers based on the CV + job + what
#     was already asked — all TEXT ONLY in a dedicated always-on-top window,
#     everything logged to interviews/meet_*.md.

import io
import json
import re
import threading
import time
import wave
from datetime import datetime
from pathlib import Path

BASE_DIR       = Path(__file__).resolve().parent.parent
PROFILE_PATH   = BASE_DIR / "memory" / "interview_profile.json"
INTERVIEWS_DIR = BASE_DIR / "interviews"

SAMPLE_RATE  = 16000
CHUNK_SECS   = 6          # audio window sent per analysis
RMS_GATE     = 180.0      # int16 RMS below this = silence, skip the chunk
GEMINI_MODEL = "gemini-2.5-flash"


# ───────────────────── shared helpers ─────────────────────

def _api_key() -> str:
    cfg = json.loads((BASE_DIR / "config" / "api_keys.json")
                     .read_text(encoding="utf-8"))
    return cfg["gemini_api_key"]


def _load_profile() -> dict:
    try:
        return json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_profile(d: dict) -> None:
    PROFILE_PATH.write_text(json.dumps(d, indent=2, ensure_ascii=False),
                            encoding="utf-8")


def _read_cv(cv_file: str) -> str:
    """Extract the CV text (reuses the document reader incl. OCR)."""
    try:
        from actions.read_document import _read_file, _find_candidates
    except ImportError:
        from read_document import _read_file, _find_candidates
    p = Path(cv_file).expanduser()
    if not p.is_file():
        matches = _find_candidates(cv_file)
        if not matches:
            return ""
        p = matches[0]
    text = _read_file(p)
    return "" if text.startswith("[error]") else text[:6000]


def _open_file(path: Path) -> None:
    import subprocess, platform
    try:
        if platform.system() == "Darwin":
            subprocess.Popen(["open", str(path)])
        elif platform.system() == "Windows":
            subprocess.Popen(["notepad.exe", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
    except Exception:
        pass


# ───────────────────── mode 1: practice ─────────────────────

_practice: dict = {"file": None}


def interview_prep(parameters=None, response=None, player=None,
                   session_memory=None) -> str:
    p      = parameters or {}
    action = (p.get("action") or "").lower().strip()

    if action == "start":
        cv_file  = (p.get("cv_file") or "").strip()
        job      = (p.get("job") or "").strip()
        language = (p.get("language") or "English").strip()

        profile = _load_profile()
        if cv_file:
            cv_text = _read_cv(cv_file)
            if not cv_text:
                return (f"I couldn't read the CV '{cv_file}', sir. "
                        f"Check the file name.")
            profile["cv_text"] = cv_text
        if job:
            profile["job_text"] = job
        profile["language"] = language
        _save_profile(profile)

        if not profile.get("cv_text"):
            return ("I need the CV first, sir — say the file name or drop "
                    "it into the HUD, then start again.")

        INTERVIEWS_DIR.mkdir(exist_ok=True)
        f = INTERVIEWS_DIR / f"practice_{datetime.now():%Y-%m-%d_%H%M}.md"
        f.write_text(
            f"# Interview practice — {datetime.now():%Y-%m-%d %H:%M}\n\n"
            f"**Language:** {language}\n\n"
            f"**Job:**\n{profile.get('job_text', '(not given)')}\n\n---\n",
            encoding="utf-8")
        _practice["file"] = f

        return (
            "PRACTICE SESSION READY. CV SUMMARY (for your questions):\n"
            + profile["cv_text"][:2500] +
            f"\n\nJOB: {profile.get('job_text', '(none)')[:500]}\n\n"
            f"INSTRUCTIONS: You are now the interviewer, in {language}. "
            f"Ask ONE question at a time (start easy: 'tell me about "
            f"yourself'), react briefly like a real interviewer, and after "
            f"EACH user answer call interview_prep action='log' with: "
            f"question, user_answer (verbatim, keep their mistakes), "
            f"improved_answer (rewrite it in correct natural {language}, "
            f"same ideas, first person, interview-ready). Then briefly tell "
            f"the user the corrected phrasing aloud and ask the next "
            f"question. When the user wants to stop → action='finish'.")

    if action == "log":
        f = _practice.get("file")
        if f is None:
            return "No practice session running — start one first."
        q  = (p.get("question") or "").strip()
        ua = (p.get("user_answer") or "").strip()
        ia = (p.get("improved_answer") or "").strip()
        with f.open("a", encoding="utf-8") as fh:
            fh.write(f"\n## Q: {q}\n\n"
                     f"**Your answer:**\n> {ua}\n\n"
                     f"**Improved answer:**\n{ia}\n\n---\n")
        return "Logged. Continue with the next question."

    if action == "finish":
        f = _practice.pop("file", None)
        _practice["file"] = None
        if f is None:
            return "No practice session was running, sir."
        with f.open("a", encoding="utf-8") as fh:
            fh.write(f"\n*Session ended {datetime.now():%H:%M}*\n")
        _open_file(f)
        return (f"Practice saved to {f.name} and opened, sir. "
                f"Review the improved answers before the real interview.")

    return "Unknown action. Use: start | log | finish"


# ───────────────────── mode 2: live meet copilot ─────────────────────

class _SystemAudioTap:
    """Captures what the Mac is PLAYING (the meeting audio) via
    ScreenCaptureKit — works even when the sound goes to headphones.
    Needs the Screen Recording permission (same as screen vision)."""

    def __init__(self):
        self._buf: list[bytes] = []
        self._lock   = threading.Lock()
        self._stream = None

    def start(self) -> bool:
        try:
            import CoreMedia
            from ScreenCaptureKit import (
                SCStream, SCStreamConfiguration, SCContentFilter,
                SCShareableContent, SCStreamOutputTypeAudio,
            )
            from Foundation import NSObject
        except ImportError:
            print("[Interview] ⚠️ ScreenCaptureKit not installed")
            return False
        try:
            ev, res = threading.Event(), {}
            def _got(c, e):
                res.update(c=c, e=e); ev.set()
            SCShareableContent.getShareableContentWithCompletionHandler_(_got)
            ev.wait(10)
            if res.get("c") is None:
                print(f"[Interview] ⚠️ no shareable content: {res.get('e')}")
                return False
            display = res["c"].displays()[0]
            flt = SCContentFilter.alloc().initWithDisplay_excludingWindows_(
                display, [])
            cfg = SCStreamConfiguration.alloc().init()
            cfg.setCapturesAudio_(True)
            cfg.setExcludesCurrentProcessAudio_(True)
            cfg.setSampleRate_(SAMPLE_RATE)
            cfg.setChannelCount_(1)
            cfg.setWidth_(2); cfg.setHeight_(2)
            cfg.setMinimumFrameInterval_(CoreMedia.CMTimeMake(1, 1))

            outer = self

            class _Tap(NSObject):
                def stream_didOutputSampleBuffer_ofType_(self, s, sbuf, otype):
                    if otype != SCStreamOutputTypeAudio:
                        return
                    try:
                        bb = CoreMedia.CMSampleBufferGetDataBuffer(sbuf)
                        if bb is None:
                            return
                        n = CoreMedia.CMBlockBufferGetDataLength(bb)
                        err, data = CoreMedia.CMBlockBufferCopyDataBytes(
                            bb, 0, n, None)
                        if err == 0 and data:
                            with outer._lock:
                                outer._buf.append(bytes(data))
                    except Exception:
                        pass

            self._tap = _Tap.alloc().init()       # keep refs alive
            self._stream = SCStream.alloc().initWithFilter_configuration_delegate_(
                flt, cfg, None)
            self._stream.addStreamOutput_type_sampleHandlerQueue_error_(
                self._tap, SCStreamOutputTypeAudio, None, None)
            ev2, r2 = threading.Event(), {}
            def _started(e):
                r2.update(e=e); ev2.set()
            self._stream.startCaptureWithCompletionHandler_(_started)
            ev2.wait(10)
            if r2.get("e") is not None:
                print(f"[Interview] ⚠️ capture start failed: {r2['e']}")
                return False
            return True
        except Exception as e:
            print(f"[Interview] ⚠️ system-audio tap failed: {e}")
            return False

    def drain(self):
        """float32 mono samples captured since the last call."""
        import numpy as np
        with self._lock:
            raw = b"".join(self._buf)
            self._buf.clear()
        return np.frombuffer(raw, dtype=np.float32) if raw else np.zeros(0, "float32")

    def stop(self):
        try:
            if self._stream is not None:
                ev = threading.Event()
                def _stopped(e):
                    ev.set()
                self._stream.stopCaptureWithCompletionHandler_(_stopped)
                ev.wait(5)
        except Exception:
            pass

class _MeetCopilot(threading.Thread):

    def __init__(self, ui, profile: dict, translate_to: str):
        super().__init__(daemon=True, name="MeetCopilot")
        self.ui           = ui
        self.profile      = profile
        self.translate_to = translate_to
        self.stop_flag    = threading.Event()
        self.history: list[str] = []
        INTERVIEWS_DIR.mkdir(exist_ok=True)
        self.file = INTERVIEWS_DIR / f"meet_{datetime.now():%Y-%m-%d_%H%M}.md"
        self.file.write_text(
            f"# Interview meeting — {datetime.now():%Y-%m-%d %H:%M}\n\n",
            encoding="utf-8")

    # ── audio → wav bytes ──
    @staticmethod
    def _wav(pcm: bytes) -> bytes:
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SAMPLE_RATE)
            w.writeframes(pcm)
        return buf.getvalue()

    def _analyze(self, wav: bytes) -> dict | None:
        from google import genai
        from google.genai import types
        client = genai.Client(api_key=_api_key())
        ctx = "\n".join(self.history[-14:])
        prompt = (
            "Audio captured during a live JOB INTERVIEW call. The candidate "
            "is assisted silently.\n"
            f"CANDIDATE CV (summary): {self.profile.get('cv_text', '')[:2500]}\n"
            f"JOB: {self.profile.get('job_text', '')[:500]}\n"
            f"DIALOG SO FAR:\n{ctx}\n\n"
            "TASK — return STRICT JSON only:\n"
            '{"speech": "<what was said, in its ORIGINAL language, verbatim; '
            'empty if silence/noise/music>",\n'
            f'"translation": "<speech translated to {self.translate_to}>",\n'
            '"is_question": <true if the interviewer asked the candidate '
            'something that needs an answer>,\n'
            '"answer": "<ONLY if is_question: a short, natural first-person '
            "answer the candidate can READ ALOUD, in the language the "
            "question was asked in, simple words, grounded in the CV and "
            'dialog; else empty>"}\n'
            "If the audio is the CANDIDATE speaking (matches the CV person / "
            "answers), still transcribe it but set is_question=false."
        )
        try:
            r = client.models.generate_content(
                model=GEMINI_MODEL,
                contents=[types.Part.from_bytes(data=wav,
                                                mime_type="audio/wav"),
                          prompt],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    http_options=types.HttpOptions(timeout=30000)),  # 30s — never hang the copilot
            )
            return json.loads(r.text)
        except Exception as e:
            print(f"[Interview] ⚠️ analysis failed: {e}")
            return None

    def _emit(self, kind: str, text: str) -> None:
        try:
            self.ui.interview_add(kind, text)
        except Exception:
            pass

    def _log(self, line: str) -> None:
        with self.file.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")

    def run(self):
        import numpy as np
        import sounddevice as sd

        # meeting audio = what the Mac PLAYS (works with headphones)
        tap = _SystemAudioTap()
        tap_ok = tap.start()

        # + the user's own mic, mixed in, so their answers are logged too
        mic_buf: list = []
        mic_lock = threading.Lock()

        def _mic_cb(indata, frames, t, status):
            with mic_lock:
                mic_buf.append(indata.copy())

        mic_stream = None
        try:
            mic_stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1,
                                        dtype="int16", callback=_mic_cb)
            mic_stream.start()
        except Exception as e:
            print(f"[Interview] ⚠️ mic unavailable: {e}")

        if tap_ok:
            self._emit("sys", "Listening to the meeting (system audio + mic) "
                              "— Jarvis is silent. When it ends, TYPE "
                              "'meeting over' in the HUD input (voice is off).")
        else:
            self._emit("sys", "⚠️ System-audio capture unavailable — using "
                              "the microphone only (use speakers, not "
                              "headphones, so I can hear the interviewer). "
                              "TYPE 'meeting over' in the HUD when done.")

        try:
            while not self.stop_flag.is_set():
                for _ in range(CHUNK_SECS * 4):       # sleep in small steps
                    if self.stop_flag.is_set():
                        break
                    time.sleep(0.25)
                if self.stop_flag.is_set():
                    break

                sys_f32 = tap.drain() if tap_ok else np.zeros(0, "float32")
                with mic_lock:
                    mic_i16 = (np.concatenate(mic_buf)[:, 0]
                               if mic_buf else np.zeros(0, "int16"))
                    mic_buf.clear()

                sys_i16 = (np.clip(sys_f32, -1, 1) * 32767).astype("int16")
                n = max(len(sys_i16), len(mic_i16))
                if n == 0:
                    continue
                mixed = np.zeros(n, dtype="float32")
                if len(sys_i16):
                    mixed[:len(sys_i16)] += sys_i16.astype("float32")
                if len(mic_i16):
                    mixed[:len(mic_i16)] += mic_i16.astype("float32") * 0.8
                buf = np.clip(mixed, -32767, 32767).astype("int16")

                rms = float((buf.astype("float32") ** 2).mean()) ** 0.5
                if rms < RMS_GATE:
                    continue                      # silence — skip
                res = self._analyze(self._wav(buf.tobytes()))
                if not res or not (res.get("speech") or "").strip():
                    continue
                speech = res["speech"].strip()
                trans  = (res.get("translation") or "").strip()
                ts     = datetime.now().strftime("%H:%M")

                self.history.append(f"- {speech}")
                self._emit("speech", f"[{ts}] {speech}")
                self._log(f"**[{ts}]** {speech}")
                if trans and trans.casefold() != speech.casefold():
                    self._emit("trans", trans)
                    self._log(f"> {trans}")
                if res.get("is_question") and (res.get("answer") or "").strip():
                    answer = res["answer"].strip()
                    self.history.append(f"  (suggested answer: {answer})")
                    self._emit("answer", f"💡 {answer}")
                    self._log(f"\n**SUGGESTED ANSWER:** {answer}\n")
        except Exception as e:
            print(f"[Interview] ❌ copilot died: {e}")
            self._emit("sys", f"Copilot error: {e}")
        finally:
            tap.stop()
            if mic_stream is not None:
                try:
                    mic_stream.stop(); mic_stream.close()
                except Exception:
                    pass
        self._log(f"\n*Meeting ended {datetime.now():%H:%M}*")
        print(f"[Interview] 📄 saved: {self.file}")


_copilot: dict = {"t": None}


def interview_meet(parameters=None, response=None, player=None,
                   session_memory=None) -> str:
    p      = parameters or {}
    action = (p.get("action") or "").lower().strip()

    if action == "start":
        if _copilot["t"] is not None and _copilot["t"].is_alive():
            return "Meeting copilot is already running, sir."
        profile = _load_profile()
        cv_file = (p.get("cv_file") or "").strip()
        if cv_file:
            cv = _read_cv(cv_file)
            if cv:
                profile["cv_text"] = cv
                _save_profile(profile)
        if not profile.get("cv_text"):
            return ("I don't have your CV yet, sir — give me the file once "
                    "(interview_prep action='start') and I'll remember it.")
        if p.get("job"):
            profile["job_text"] = p["job"]
            _save_profile(profile)

        translate_to = (p.get("translate_to") or "Arabic").strip()
        if player:
            try:
                player.interview_open()
            except Exception:
                pass
        t = _MeetCopilot(player, profile, translate_to)
        _copilot["t"] = t
        t.start()
        return ("MEETING MODE ON — the copilot window is open: live "
                "transcript, translation and suggested answers, all silent. "
                "Say ONE short confirmation now and then STAY COMPLETELY "
                "SILENT until the user says the meeting is over.")

    if action == "stop":
        t = _copilot.get("t")
        if t is None or not t.is_alive():
            return "No meeting copilot is running, sir."
        t.stop_flag.set()
        t.join(timeout=CHUNK_SECS + 10)
        _copilot["t"] = None
        if player:
            try:
                player.interview_close()
            except Exception:
                pass
        _open_file(t.file)
        return (f"Meeting mode off. Everything was saved to {t.file.name} "
                f"and opened, sir.")

    return "Unknown action. Use: start | stop"
