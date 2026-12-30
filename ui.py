from __future__ import annotations

import json
import math
import os
import platform
import random
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import psutil

from PyQt6.QtCore import (
    QEasingCurve, QMimeData, QObject, QPointF, QRectF, QSize, Qt,
    QTimer, QUrl, pyqtSignal,
)
from PyQt6.QtGui import (
    QBrush, QColor, QConicalGradient, QDragEnterEvent, QDropEvent, QFont,
    QFontDatabase, QKeySequence, QLinearGradient, QPainter, QPainterPath, QPen,
    QPixmap, QPolygonF, QRadialGradient, QShortcut,
)
try:
    from PyQt6 import sip
except Exception:                 # pragma: no cover
    sip = None
from PyQt6.QtWidgets import (
    QApplication, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QLineEdit, QMainWindow, QPushButton, QScrollArea, QSizePolicy, QTextEdit,
    QVBoxLayout, QWidget, QProgressBar,
)

# Optional: GPU-rendered HTML/WebGL reactor core (falls back to HudCanvas).
try:
    from PyQt6.QtWebEngineWidgets import QWebEngineView
    _HAS_WEBENGINE = True
except Exception:
    _HAS_WEBENGINE = False

# Optional: system-wide hotkey to summon Jarvis without the wake word.
# Needs `pynput` + (on macOS) Accessibility permission for the terminal/app.
try:
    from pynput import keyboard as _pynput_kb
    _HAS_PYNPUT = True
except Exception:
    _pynput_kb = None
    _HAS_PYNPUT = False

# Default summon hotkey: Control+Option+J (⌃⌥J) on macOS.
HOTKEY_COMBO = "<ctrl>+<alt>+j"

def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent

BASE_DIR   = _base_dir()
CONFIG_DIR = BASE_DIR / "config"
API_FILE   = CONFIG_DIR / "api_keys.json"
HISTORY_FILE = CONFIG_DIR / "ui_history.json"   # persisted conversation + activity log

# Single-screen TACTICAL HUD: everything fits at 1280x800 with zero scrolling.
_DEFAULT_W, _DEFAULT_H = 1280, 800
_MIN_W,     _MIN_H     = 1200, 760
_LEFT_W  = 396
_RIGHT_W = 400

_OS = platform.system()  # "Windows" | "Darwin" | "Linux"


class C:
    # Muted engineering-console palette (dark, dense, restrained — not neon).
    BG        = "#030b12"
    PANEL     = "#081923"
    PANEL2    = "#0a1d28"
    BORDER    = "#214653"
    BORDER_B  = "#32758a"
    BORDER_A  = "#19333f"
    PRI       = "#56c5dd"
    PRI_DIM   = "#32758a"
    PRI_GHO   = "#0c232c"
    ACC       = "#ef973e"
    ACC2      = "#ef973e"
    GREEN     = "#28c69a"
    GREEN_D   = "#1e8f70"
    RED       = "#ff315b"
    MUTED_C   = "#ff315b"
    CRIMSON   = "#ff315b"
    TEXT      = "#c4dde6"
    TEXT_DIM  = "#5f8290"
    TEXT_MED  = "#91aab7"
    WHITE     = "#dff2f8"
    DARK      = "#040f16"
    BAR_BG    = "#0a1b24"


def qcol(h: str, a: int = 255) -> QColor:
    c = QColor(h); c.setAlpha(a); return c

class _SysMetrics:
    def __init__(self):
        self.cpu  = 0.0
        self.mem  = 0.0
        self.net  = 0.0   
        self.gpu  = -1.0  
        self.tmp  = -1.0  
        self._lock = threading.Lock()
        self._last_net = psutil.net_io_counters()
        self._last_net_t = time.time()
        self._running = True
        t = threading.Thread(target=self._loop, daemon=True)
        t.start()

    def _loop(self):
        while self._running:
            try:
                self._update()
            except Exception:
                pass
            time.sleep(1.5)

    def _update(self):
        cpu = psutil.cpu_percent(interval=None)
        mem = psutil.virtual_memory().percent

        nc  = psutil.net_io_counters()
        now = time.time()
        dt  = now - self._last_net_t
        if dt > 0:
            sent = (nc.bytes_sent - self._last_net.bytes_sent) / dt
            recv = (nc.bytes_recv - self._last_net.bytes_recv) / dt
            net  = (sent + recv) / (1024 * 1024)
        else:
            net = 0.0
        self._last_net   = nc
        self._last_net_t = now

        gpu = self._get_gpu()

        tmp = self._get_temp()

        with self._lock:
            self.cpu = cpu
            self.mem = mem
            self.net = net
            self.gpu = gpu
            self.tmp = tmp

    def _get_gpu(self) -> float:
        # NVIDIA
        try:
            r = subprocess.run(
                ["nvidia-smi", "--query-gpu=utilization.gpu",
                 "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=2
            )
            if r.returncode == 0:
                vals = [float(v.strip()) for v in r.stdout.strip().split("\n") if v.strip()]
                if vals:
                    return sum(vals) / len(vals)
        except Exception:
            pass

        # AMD (Linux)
        if _OS == "Linux":
            try:
                r = subprocess.run(
                    ["rocm-smi", "--showuse", "--csv"],
                    capture_output=True, text=True, timeout=2
                )
                if r.returncode == 0:
                    for line in r.stdout.strip().split("\n"):
                        parts = line.split(",")
                        if len(parts) >= 2:
                            try:
                                return float(parts[1].strip().replace("%", ""))
                            except ValueError:
                                pass
            except Exception:
                pass

            # Intel GPU (Linux)
            try:
                r = subprocess.run(
                    ["intel_gpu_top", "-J", "-s", "500"],
                    capture_output=True, text=True, timeout=1
                )
                if r.returncode == 0 and "Render/3D" in r.stdout:
                    import re
                    m = re.search(r'"busy":\s*([\d.]+)', r.stdout)
                    if m:
                        return float(m.group(1))
            except Exception:
                pass

        # macOS — powermetrics (GPU Engine)
        if _OS == "Darwin":
            try:
                r = subprocess.run(
                    ["sudo", "-n", "powermetrics", "-n", "1", "-i", "500",
                     "--samplers", "gpu_power"],
                    capture_output=True, text=True, timeout=2
                )
                if r.returncode == 0 and "GPU" in r.stdout:
                    import re
                    m = re.search(r'GPU\s+Active:\s+([\d.]+)%', r.stdout)
                    if m:
                        return float(m.group(1))
            except Exception:
                pass

        return -1.0

    def _get_temp(self) -> float:
        try:
            temps = psutil.sensors_temperatures()
            candidates = ["coretemp", "k10temp", "cpu_thermal", "acpitz",
                          "cpu-thermal", "zenpower", "it8688"]
            for name in candidates:
                if name in temps:
                    entries = temps[name]
                    if entries:
                        return entries[0].current
            for entries in temps.values():
                if entries:
                    return entries[0].current
        except Exception:
            pass
        if _OS == "Darwin":
            try:
                r = subprocess.run(
                    ["osx-cpu-temp"], capture_output=True, text=True, timeout=2
                )
                if r.returncode == 0:
                    import re
                    m = re.search(r"([\d.]+)", r.stdout)
                    if m:
                        return float(m.group(1))
            except Exception:
                pass

        if _OS == "Windows":
            try:
                r = subprocess.run(
                    ["powershell", "-Command",
                     "(Get-WmiObject MSAcpi_ThermalZoneTemperature -Namespace root/wmi).CurrentTemperature"],
                    capture_output=True, text=True, timeout=3
                )
                if r.returncode == 0 and r.stdout.strip():
                    raw = float(r.stdout.strip().split("\n")[0])
                    return (raw / 10.0) - 273.15
            except Exception:
                pass

        return -1.0

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "cpu": self.cpu,
                "mem": self.mem,
                "net": self.net,
                "gpu": self.gpu,
                "tmp": self.tmp,
            }


_metrics = _SysMetrics()


class _NowPlayingWatcher:
    """Polls what's playing (Spotify, Apple Music, or a YouTube tab) every
    few seconds — title, artist, play state and artwork for the HUD card."""

    def __init__(self):
        self.title     = ""
        self.artist    = ""
        self.playing   = False
        self.art_bytes = b""
        self._art_key  = ""
        if _OS == "Darwin":
            threading.Thread(target=self._loop, daemon=True,
                             name="now-playing").start()

    def _loop(self):
        while True:
            try:
                self._update()
            except Exception:
                pass
            time.sleep(4)

    def _osa(self, script: str) -> str:
        try:
            r = subprocess.run(["osascript", "-e", script],
                               capture_output=True, text=True, timeout=6)
            return r.stdout.strip() if r.returncode == 0 else ""
        except Exception:
            return ""

    def _fetch_art(self, key: str, url: str):
        if key == self._art_key or not url:
            return
        try:
            from urllib.request import urlopen
            self.art_bytes = urlopen(url, timeout=8).read()
            self._art_key  = key
        except Exception:
            pass

    def _update(self):
        out = self._osa(
            'if application "Spotify" is running then\n'
            '  tell application "Spotify"\n'
            '    try\n'
            '      return (player state as text) & "|" & name of current track'
            ' & "|" & artist of current track & "|" & artwork url of current track\n'
            '    end try\n'
            '  end tell\n'
            'end if\nreturn ""'
        )
        if out.count("|") >= 3:
            state, title, artist, art = out.split("|", 3)
            self.title, self.artist = title.strip(), artist.strip()
            self.playing = state.strip() == "playing"
            self._fetch_art(title, art.strip())
            return

        out = self._osa(
            'if application "Music" is running then\n'
            '  tell application "Music"\n'
            '    try\n'
            '      return (player state as text) & "|" & name of current track'
            ' & "|" & artist of current track\n'
            '    end try\n'
            '  end tell\n'
            'end if\nreturn ""'
        )
        if out.count("|") >= 2:
            state, title, artist = out.split("|", 2)
            self.title, self.artist = title.strip(), artist.strip()
            self.playing = state.strip() == "playing"
            return

        for browser in ("Brave Browser", "Google Chrome", "Microsoft Edge"):
            out = self._osa(
                f'if application "{browser}" is running then\n'
                f'  tell application "{browser}"\n'
                f'    repeat with w in windows\n'
                f'      repeat with t in tabs of w\n'
                f'        if URL of t contains "youtube.com/watch" then\n'
                f'          return title of t & "|" & URL of t\n'
                f'        end if\n'
                f'      end repeat\n'
                f'    end repeat\n'
                f'  end tell\n'
                f'end if\nreturn ""'
            )
            if "|" in out:
                # rsplit: titles can contain '|' — the URL is always last
                title, url = out.rsplit("|", 1)
                title = re.sub(r"^\(\d+\)\s*", "", title)        # "(3) " unread badge
                title = title.removesuffix(" - YouTube").strip()
                if title:
                    self.title, self.artist = title, "YouTube"
                    self.playing = True
                    vid = re.search(r"[?&]v=([\w-]{6,})", url)
                    if vid:
                        self._fetch_art(
                            vid.group(1),
                            f"https://img.youtube.com/vi/{vid.group(1)}/mqdefault.jpg")
                        if vid.group(1) != getattr(self, "_logged_vid", ""):
                            self._logged_vid = vid.group(1)
                            try:
                                from memory import media_history
                                media_history.log_entry(title, url.strip())
                            except Exception:
                                pass
                    return

        self.title, self.artist, self.playing = "", "", False


_nowplaying = _NowPlayingWatcher()

class HudCanvas(QWidget):
    def __init__(self, face_path: str, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setMinimumSize(160, 160)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self.muted    = False
        self.speaking = False
        self.state    = "INITIALISING"
        self.level    = 0.0      # live audio level 0..1 (voice / song)
        self._lvl     = 0.0      # smoothed

        self._tick       = 0
        self._scale      = 1.0
        self._tgt_scale  = 1.0
        self._halo       = 55.0
        self._tgt_halo   = 55.0
        self._last_t     = time.time()
        self._scan       = 0.0
        self._scan2      = 180.0
        self._rings      = [0.0, 120.0, 240.0]
        self._pulses: list[float] = [0.0, 50.0, 100.0]
        self._blink      = True
        self._blink_tick = 0
        self._particles: list[list[float]] = []
        self._face_px: QPixmap | None = None
        self._load_face(face_path)

        self._tmr = QTimer(self)
        self._tmr.timeout.connect(self._step)
        self._tmr.start(16)

    def _load_face(self, path: str):
        try:
            from PIL import Image, ImageDraw
            import io
            img = Image.open(path).convert("RGBA")
            sz  = min(img.size)
            img = img.resize((sz, sz), Image.LANCZOS)
            mk  = Image.new("L", (sz, sz), 0)
            ImageDraw.Draw(mk).ellipse((2, 2, sz - 2, sz - 2), fill=255)
            img.putalpha(mk)
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            px = QPixmap(); px.loadFromData(buf.getvalue())
            self._face_px = px
        except Exception:
            self._face_px = None

    def set_level(self, v: float):
        """Live audio level 0..1 — the core pulses with the user's voice / song."""
        self.level = max(0.0, min(1.0, float(v)))

    def _step(self):
        self._tick += 1
        self._lvl += (max(0.0, min(1.0, self.level)) - self._lvl) * 0.3
        now = time.time()
        if now - self._last_t > (0.12 if self.speaking else 0.5):
            if self.speaking:
                self._tgt_scale = random.uniform(1.06, 1.14)
                self._tgt_halo  = random.uniform(145, 190)
            elif self.muted:
                self._tgt_scale = random.uniform(0.998, 1.002)
                self._tgt_halo  = random.uniform(15, 28)
            else:
                self._tgt_scale = random.uniform(1.001, 1.008)
                self._tgt_halo  = random.uniform(48, 68)
            self._last_t = now

        sp = 0.38 if self.speaking else 0.15
        # live audio level makes the core swell/brighten with voice or music
        self._scale += (self._tgt_scale + self._lvl * 0.14 - self._scale) * sp
        self._halo  += (self._tgt_halo  + self._lvl * 120  - self._halo)  * sp

        speeds = [1.3, -0.9, 2.0] if self.speaking else [0.55, -0.35, 0.9]
        for i, spd in enumerate(speeds):
            self._rings[i] = (self._rings[i] + spd) % 360

        self._scan  = (self._scan  + (3.0 if self.speaking else 1.3)) % 360
        self._scan2 = (self._scan2 + (-2.0 if self.speaking else -0.75)) % 360

        fw  = min(self.width(), self.height())
        lim = fw * 0.74
        spd = 4.2 if self.speaking else 2.0
        self._pulses = [r + spd for r in self._pulses if r + spd < lim]
        if len(self._pulses) < 3 and random.random() < (0.07 if self.speaking else 0.025):
            self._pulses.append(0.0)

        if self.speaking and random.random() < 0.28:
            cx, cy = self.width() / 2, self.height() / 2
            ang = random.uniform(0, 2 * math.pi)
            r_s = fw * 0.28
            self._particles.append([
                cx + math.cos(ang) * r_s, cy + math.sin(ang) * r_s,
                math.cos(ang) * random.uniform(0.9, 2.4),
                math.sin(ang) * random.uniform(0.9, 2.4) - 0.4, 1.0,
            ])
        self._particles = [
            [p[0]+p[2], p[1]+p[3], p[2]*0.97, p[3]*0.97, p[4]-0.028]
            for p in self._particles if p[4] > 0
        ]

        self._blink_tick += 1
        if self._blink_tick >= 38:
            self._blink = not self._blink
            self._blink_tick = 0
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), qcol(C.BG))

        W, H = self.width(), self.height()
        cx, cy = W / 2, H / 2
        fw = min(W, H) * 0.84          # smaller overall reactor (leave a margin)

        # grid dots
        p.setPen(QPen(qcol(C.PRI_GHO), 1))
        for x in range(0, W, 48):
            for y in range(0, H, 48):
                p.drawPoint(x, y)

        r_face = fw * 0.31

        # halo glow (tight bloom in the core zone; blue when mic open, red if muted)
        halo_rgb = (255, 49, 91) if self.muted else (31, 168, 255)
        for i in range(10):
            r   = r_face * (1.0 - i * 0.06)
            frc = 1.0 - i / 10
            a   = max(0, min(255, int(self._halo * 0.085 * frc)))
            p.setPen(QPen(QColor(*halo_rgb, a), 1.5)); p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QRectF(cx - r, cy - r, r * 2, r * 2))

        # pulse rings
        for pr in self._pulses:
            a   = max(0, int(230 * (1.0 - pr / (fw * 0.74))))
            col = qcol(C.PRI, a)            # cyan sonar pulse
            p.setPen(QPen(col, 1.5)); p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QRectF(cx - pr, cy - pr, pr * 2, pr * 2))

        # spinning arc rings — brighter & bolder (Stark reactor dials)
        for idx, (r_frac, w_r, arc_l, gap) in enumerate(
            [(0.50, 4, 150, 42), (0.42, 3, 96, 36), (0.33, 2, 64, 28)]
        ):
            ring_r = fw * r_frac
            base   = self._rings[idx]
            a_val  = max(80, min(255, int(self._halo * (2.1 - idx * 0.3))))
            col    = qcol(C.PRI, a_val)     # Stark cyan dials (always)
            p.setPen(QPen(col, w_r)); p.setBrush(Qt.BrushStyle.NoBrush)
            angle = base
            rect  = QRectF(cx - ring_r, cy - ring_r, ring_r * 2, ring_r * 2)
            while angle < base + 360:
                p.drawArc(rect, int(angle * 16), int(arc_l * 16))
                angle += arc_l + gap

        # bright sweeping highlight arcs — cyan bloom + crisp white core
        sw_a = min(255, int(self._halo * 2.6))
        for idx, (r_frac, span, sgn) in enumerate(
            [(0.42, 72, 1), (0.50, 40, -1), (0.33, 100, 1)]
        ):
            rr = fw * r_frac
            rc = QRectF(cx - rr, cy - rr, rr * 2, rr * 2)
            st = self._rings[idx] * sgn + idx * 90
            p.setPen(QPen(qcol(C.PRI, sw_a // 3), 6 if idx == 2 else 5))
            p.drawArc(rc, int(st * 16), int(span * 16))
            p.setPen(QPen(qcol(C.WHITE, sw_a), 2.4 if idx == 2 else 1.8))
            p.drawArc(rc, int(st * 16), int(span * 16))

        # rotating degree labels around a ring
        lab_r = fw * 0.455
        p.setFont(QFont("Courier New", 7))
        p.setPen(QPen(qcol(C.PRI, 160), 1))
        for k in range(12):
            deg = (self._rings[1] + k * 30) % 360
            rad = math.radians(deg)
            lx  = cx + lab_r * math.cos(rad)
            ly  = cy - lab_r * math.sin(rad)
            p.drawText(QRectF(lx - 15, ly - 8, 30, 16),
                       Qt.AlignmentFlag.AlignCenter, f"{(k * 30):03d}")

        # scanners
        sr = fw * 0.50
        sa = min(255, int(self._halo * 1.5))
        ex = 75 if self.speaking else 44
        p.setPen(QPen(qcol(C.PRI, sa), 2.5))
        p.setBrush(Qt.BrushStyle.NoBrush)
        srect = QRectF(cx - sr, cy - sr, sr * 2, sr * 2)
        p.drawArc(srect, int(self._scan * 16), int(ex * 16))
        p.setPen(QPen(qcol(C.ACC, sa // 2), 1.5))
        p.drawArc(srect, int(self._scan2 * 16), int(ex * 16))

        # tick marks
        t_out, t_in = fw * 0.497, fw * 0.474
        p.setPen(QPen(qcol(C.PRI, 140), 1))
        for deg in range(0, 360, 10):
            rad = math.radians(deg)
            inn = t_in if deg % 30 == 0 else t_in + 6
            p.drawLine(
                QPointF(cx + t_out * math.cos(rad), cy - t_out * math.sin(rad)),
                QPointF(cx + inn  * math.cos(rad), cy - inn  * math.sin(rad)),
            )

        # cardinal node dots on the outer ring
        nr = fw * 0.497
        for deg in (0, 90, 180, 270):
            rad = math.radians(deg)
            nx, ny = cx + nr * math.cos(rad), cy - nr * math.sin(rad)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(qcol(C.PRI, 55)));    p.drawEllipse(QPointF(nx, ny), 5, 5)
            p.setBrush(QBrush(qcol(C.WHITE, 230))); p.drawEllipse(QPointF(nx, ny), 2, 2)

        # crosshair
        ch_r, gap_h = fw * 0.51, fw * 0.16
        p.setPen(QPen(qcol(C.PRI, int(self._halo * 0.5)), 1))
        p.drawLine(QPointF(cx - ch_r, cy), QPointF(cx - gap_h, cy))
        p.drawLine(QPointF(cx + gap_h, cy), QPointF(cx + ch_r, cy))
        p.drawLine(QPointF(cx, cy - ch_r), QPointF(cx, cy - gap_h))
        p.drawLine(QPointF(cx, cy + gap_h), QPointF(cx, cy + ch_r))

        # corner brackets
        bl = 24
        bc = qcol(C.PRI, 210)
        hl, hr = cx - fw // 2, cx + fw // 2
        ht, hb = cy - fw // 2, cy + fw // 2
        p.setPen(QPen(bc, 2))
        for bx, by, dx, dy in [(hl,ht,1,1),(hr,ht,-1,1),(hl,hb,1,-1),(hr,hb,-1,-1)]:
            p.drawLine(QPointF(bx, by), QPointF(bx + dx * bl, by))
            p.drawLine(QPointF(bx, by), QPointF(bx, by + dy * bl))

        # ================= ARC-REACTOR CORE =================
        # Core is BLUE when the mic is open (listening/speaking), RED when muted —
        # matching the WebEngine reactor (reactor_core.html).
        sc     = self._scale
        R      = fw * 0.30 * sc
        glow_a = min(255, int(90 + self._halo * 1.3))

        if self.muted:                          # ---- muted → red core ----
            core_main = (255, 49, 91)
            c_bloom   = [(255, 60, 100), (165, 18, 48), (40, 4, 16)]
            c_disc    = [(44, 6, 18), (24, 3, 12), (9, 1, 5)]
            c_fil     = (255, 150, 178)
            c_grid    = (255, 210, 220)
            c_neb     = [(255,255,255),(255,220,230),(255,92,132),(206,32,78),(110,8,36)]
            c_nuc     = [(255,255,255),(255,212,226),(255,120,150)]
        else:                                   # ---- mic open → blue core ----
            core_main = (31, 168, 255)
            c_bloom   = [(80, 185, 255), (18, 92, 165), (6, 22, 44)]
            c_disc    = [(8, 26, 46), (4, 16, 30), (1, 6, 14)]
            c_fil     = (150, 205, 255)
            c_grid    = (200, 226, 255)
            c_neb     = [(255,255,255),(224,240,255),(96,178,255),(32,120,220),(8,46,120)]
            c_nuc     = [(255,255,255),(214,236,255),(120,185,255)]
        cmain = QColor(*core_main)

        # ambient bloom
        bloom = QRadialGradient(cx, cy, R * 1.55)
        bloom.setColorAt(0.0,  QColor(*c_bloom[0], int(glow_a * 0.7)))
        bloom.setColorAt(0.45, QColor(*c_bloom[1], 70))
        bloom.setColorAt(1.0,  QColor(*c_bloom[2], 0))
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QBrush(bloom))
        p.drawEllipse(QPointF(cx, cy), R * 1.55, R * 1.55)

        # dark machined housing disc
        disc = QRadialGradient(cx, cy, R)
        disc.setColorAt(0.0,  QColor(*c_disc[0], 238))
        disc.setColorAt(0.72, QColor(*c_disc[1], 234))
        disc.setColorAt(1.0,  QColor(*c_disc[2], 220))
        p.setBrush(QBrush(disc)); p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(cx, cy), R, R)

        # outer housing rim (bloom + crisp)
        for w_e, a_e in [(7, 45), (3, 130), (1.4, 240)]:
            rc = QColor(*core_main, a_e)
            p.setPen(QPen(rc, w_e)); p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(cx, cy), R, R)

        # segmented energy coils inside the rim
        n_coil, cr = 18, R * 0.82
        seg   = 360.0 / n_coil
        rot   = self._rings[2] * 0.4
        crect = QRectF(cx - cr, cy - cr, cr * 2, cr * 2)
        for k in range(n_coil):
            a0 = k * seg + rot
            p.setPen(QPen(QColor(*core_main, 55), 6)); p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawArc(crect, int(a0 * 16), int((seg - 7) * 16))
            p.setPen(QPen(QColor(*core_main, 215), 2))
            p.drawArc(crect, int(a0 * 16), int((seg - 7) * 16))

        # radial spokes from the coils toward the core
        p.setPen(QPen(QColor(*core_main, 90), 1))
        for k in range(n_coil):
            a = math.radians(k * seg + rot + seg / 2)
            p.drawLine(QPointF(cx + math.cos(a) * R * 0.74, cy + math.sin(a) * R * 0.74),
                       QPointF(cx + math.cos(a) * R * 0.52, cy + math.sin(a) * R * 0.52))

        # bright energy sweep rotating around the housing rim
        p.setPen(QPen(qcol(C.WHITE, min(255, int(80 + self._halo))), 2.5))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(QRectF(cx - R, cy - R, R * 2, R * 2),
                  int(-self._scan * 1.3 * 16), int(46 * 16))
        # bright caps at every 3rd coil end
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QBrush(qcol(C.WHITE, 210)))
        for k in range(0, n_coil, 3):
            a = math.radians(k * seg + rot)
            p.drawEllipse(QPointF(cx + math.cos(a) * cr, cy + math.sin(a) * cr), 2.2, 2.2)

        if self._face_px:
            # circular portrait set in the housing
            pr = R * 0.5
            for w_e, a_e in [(6, 50), (2.4, 220)]:
                p.setPen(QPen(QColor(*core_main, a_e), w_e)); p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawEllipse(QPointF(cx, cy), pr, pr)
            fsz    = int(pr * 1.9)
            scaled = self._face_px.scaled(
                fsz, fsz, Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation)
            p.drawPixmap(int(cx - fsz / 2), int(cy - fsz / 2), scaled)
        else:
            # ---- plasma core inside a wireframe globe ----
            s = R * 0.5

            # soft, cloud-like nebula bloom (fades out, no hard edge)
            neb = QRadialGradient(cx, cy, s * 1.38)
            neb.setColorAt(0.00, QColor(*c_neb[0], 255))
            neb.setColorAt(0.14, QColor(*c_neb[1], 255))
            neb.setColorAt(0.34, QColor(*c_neb[2], 225))
            neb.setColorAt(0.62, QColor(*c_neb[3], 150))
            neb.setColorAt(1.00, QColor(*c_neb[4], 0))
            p.setBrush(QBrush(neb)); p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QPointF(cx, cy), s * 1.38, s * 1.38)

            # organic plasma filament tendrils
            for k in range(22):
                a  = math.radians(k * (360 / 22) + self._tick * 0.35)
                fa = 40 + int(150 * (0.5 + 0.5 * math.sin(k * 1.7 + self._tick * 0.2)))
                r1 = s * 0.22
                r2 = s * (0.90 + 0.25 * math.sin(k * 2.3 + self._tick * 0.15))
                p.setPen(QPen(QColor(*c_fil, min(200, fa)), 1))
                p.drawLine(QPointF(cx + math.cos(a) * r1, cy + math.sin(a) * r1),
                           QPointF(cx + math.cos(a) * r2, cy + math.sin(a) * r2))

            # wireframe globe — parallels (latitudes) + meridians (longitudes)
            Rs  = s * 1.08
            rot = math.radians(self._tick * 0.5)
            grid = c_grid
            p.setBrush(Qt.BrushStyle.NoBrush)
            for f in (-0.75, -0.4, 0.0, 0.4, 0.75):
                yoff = Rs * f
                rw   = Rs * math.sqrt(max(0.0, 1 - f * f))
                ry   = rw * 0.26
                p.setPen(QPen(QColor(*grid, 120 if f == 0 else 85), 1))
                p.drawEllipse(QRectF(cx - rw, cy + yoff - ry, rw * 2, ry * 2))
            for m in range(6):
                ang = m / 6 * math.pi + rot
                rx  = abs(Rs * math.cos(ang))
                p.setPen(QPen(QColor(*grid, 70 + int(55 * abs(math.cos(ang)))), 1))
                p.drawEllipse(QRectF(cx - rx, cy - Rs, rx * 2, Rs * 2))
            p.setPen(QPen(QColor(*grid, 150), 1.2))
            p.drawEllipse(QPointF(cx, cy), Rs, Rs)

            # bright particle nodes sitting on the globe (white-cyan highlights)
            p.setPen(Qt.PenStyle.NoPen)
            for f in (-0.7, -0.35, 0.0, 0.35, 0.7):
                yoff = Rs * f
                rw   = Rs * math.sqrt(max(0.0, 1 - f * f))
                for mi in range(4):
                    ang = math.radians(mi * 90) + rot * 1.3
                    nx  = cx + rw * math.cos(ang)
                    ny  = cy + yoff + rw * math.sin(ang) * 0.26
                    depth = 0.5 + 0.5 * math.sin(ang)
                    a = int(80 + 150 * depth)
                    p.setBrush(QBrush(QColor(90, 170, 255, a)))
                    p.drawEllipse(QPointF(nx, ny), 2.3, 2.3)
                    p.setBrush(QBrush(QColor(205, 232, 255, int(a * 0.6))))
                    p.drawEllipse(QPointF(nx, ny), 1.0, 1.0)

            # pulsing white-hot nucleus
            pulse = 0.34 + 0.06 * math.sin(self._tick * 0.12)
            hp = QRadialGradient(cx, cy, s * pulse)
            hp.setColorAt(0.0, QColor(*c_nuc[0], 255))
            hp.setColorAt(0.5, QColor(*c_nuc[1], 200))
            hp.setColorAt(1.0, QColor(*c_nuc[2], 0))
            p.setBrush(QBrush(hp)); p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QPointF(cx, cy), s * pulse, s * pulse)

        # nameplate below the reactor
        p.setPen(QPen(qcol(C.WHITE, min(220, int(70 + self._halo * 1.6))), 1))
        p.setFont(QFont("Courier New", 10, QFont.Weight.Bold))
        p.drawText(QRectF(cx - 90, cy + R + 6, 180, 22),
                   Qt.AlignmentFlag.AlignCenter, "J.A.R.V.I.S")

        # particles
        for pt in self._particles:
            a = max(0, min(255, int(pt[4] * 255)))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(qcol(C.PRI, a)))
            p.drawEllipse(QPointF(pt[0], pt[1]), 2.5, 2.5)

        # status text
        sy = cy + fw * 0.40
        if self.muted:
            txt, col = "⊘  MUTED",     qcol(C.MUTED_C)
        elif self.speaking:
            txt, col = "●  SPEAKING",  qcol(C.ACC)
        elif self.state == "THINKING":
            sym = "◈" if self._blink else "◇"
            txt, col = f"{sym}  THINKING",   qcol(C.ACC2)
        elif self.state == "PROCESSING":
            sym = "▷" if self._blink else "▶"
            txt, col = f"{sym}  PROCESSING", qcol(C.ACC2)
        elif self.state == "LISTENING":
            sym = "●" if self._blink else "○"
            txt, col = f"{sym}  LISTENING",  qcol(C.GREEN)
        else:
            sym = "●" if self._blink else "○"
            txt, col = f"{sym}  {self.state}", qcol(C.PRI)

        p.setPen(QPen(col, 1))
        p.setFont(QFont("Courier New", 11, QFont.Weight.Bold))
        p.drawText(QRectF(0, sy, W, 26), Qt.AlignmentFlag.AlignCenter, txt)

        # waveform
        wy = sy + 30
        N, bw = 36, 8
        wx0 = (W - N * bw) / 2
        for i in range(N):
            if self.muted:
                hgt, cl = 2, qcol(C.MUTED_C)
            elif self.speaking:
                hgt = random.randint(3, 20)
                cl  = qcol(C.PRI) if hgt > 12 else qcol(C.PRI_DIM)
            else:
                hgt = int(3 + 2 * math.sin(self._tick * 0.09 + i * 0.6))
                cl  = qcol(C.BORDER_B)
            p.fillRect(QRectF(wx0 + i * bw, wy + 20 - hgt, bw - 1, hgt), cl)

class MetricBar(QWidget):

    def __init__(self, label: str, color: str = C.PRI, parent=None):
        super().__init__(parent)
        self._label = label
        self._color = color
        self._value = 0.0       # 0–100
        self._text  = "--"
        self.setFixedHeight(38)
        self.setMinimumWidth(80)

    def set_value(self, pct: float, text: str):
        self._value = max(0.0, min(100.0, pct))
        self._text  = text
        self.update()

        

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        W, H = self.width(), self.height()

        p.setBrush(QBrush(qcol(C.PANEL2)))
        p.setPen(QPen(qcol(C.BORDER_A), 1))
        p.drawRoundedRect(QRectF(1, 1, W - 2, H - 2), 4, 4)

        bar_h   = 4
        bar_y   = H - bar_h - 5
        bar_w   = W - 12
        bar_x   = 6
        fill_w  = int(bar_w * self._value / 100)

        p.setBrush(QBrush(qcol(C.BAR_BG)))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(bar_x, bar_y, bar_w, bar_h), 2, 2)

        if self._value > 85:
            bar_col = qcol(C.RED)
        elif self._value > 65:
            bar_col = qcol(C.ACC)
        else:
            bar_col = qcol(self._color)

        if fill_w > 0:
            p.setBrush(QBrush(bar_col))
            p.drawRoundedRect(QRectF(bar_x, bar_y, fill_w, bar_h), 2, 2)

        p.setFont(QFont("Courier New", 7, QFont.Weight.Bold))
        p.setPen(QPen(qcol(C.TEXT_DIM), 1))
        p.drawText(QRectF(8, 5, 50, 14), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._label)

        p.setFont(QFont("Courier New", 9, QFont.Weight.Bold))
        p.setPen(QPen(bar_col if self._text != "--" else qcol(C.TEXT_DIM), 1))
        p.drawText(QRectF(0, 4, W - 6, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, self._text)


class RingGauge(QWidget):
    """Framed dial card — thick gradient arc fills clockwise from 12 o'clock,
    label on top, big value in the middle, sublabel beneath. Same
    set_value(pct, text) interface as before."""

    def __init__(self, label: str, color: str = C.PRI, sub: str = "", parent=None):
        super().__init__(parent)
        self._label = label
        self._color = color
        self._sub   = sub
        self._value = 0.0       # 0–100
        self._text  = "--"
        self.setMinimumWidth(80)        # 4 gauges fit in a row in the left column
        self.setFixedHeight(74)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_value(self, pct: float, text: str):
        self._value = max(0.0, min(100.0, pct))
        self._text  = text
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        W, H = self.width(), self.height()
        na = (self._text == "N/A")
        if self._value > 85:   col = qcol(C.RED)
        elif self._value > 65: col = qcol(C.ACC)
        else:                  col = qcol(self._color)

        # framed card + corner accents
        p.setBrush(QBrush(qcol(C.PANEL2)))
        p.setPen(QPen(qcol(C.BORDER_A, 210), 1))
        p.drawRoundedRect(QRectF(1.5, 1.5, W - 3, H - 3), 9, 9)
        p.setPen(QPen(qcol(C.PRI, 150), 1.4))
        cl = 9
        for xx, yy, dx, dy in [(6, 6, 1, 1), (W - 6, 6, -1, 1),
                               (6, H - 6, 1, -1), (W - 6, H - 6, -1, -1)]:
            p.drawLine(QPointF(xx, yy), QPointF(xx + dx * cl, yy))
            p.drawLine(QPointF(xx, yy), QPointF(xx, yy + dy * cl))

        # dial
        cx, cy = W / 2, H / 2 + 1
        d = min(W - 18, H - 24)
        r = d / 2
        rect = QRectF(cx - r, cy - r, d, d)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(qcol(C.BAR_BG), 8));        p.drawEllipse(rect)
        p.setPen(QPen(qcol(C.BORDER_A, 130), 8)); p.drawEllipse(rect)
        ir = r - 9
        p.setPen(QPen(qcol(C.BORDER_B, 120), 1))
        p.drawEllipse(QRectF(cx - ir, cy - ir, ir * 2, ir * 2))

        # value arc — glow pass + conical-gradient crisp pass
        if not na and self._value > 0:
            span = -int(self._value / 100 * 360 * 16)
            gc = QColor(col); gc.setAlpha(70)
            gp = QPen(gc, 12); gp.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(gp); p.drawArc(rect, 90 * 16, span)
            cone = QConicalGradient(cx, cy, 90)
            c0 = QColor(col); c0.setAlpha(110)
            c1 = QColor(col); c1.setAlpha(255)
            cone.setColorAt(0.0, c1); cone.setColorAt(0.75, c0); cone.setColorAt(1.0, c1)
            vp = QPen(QBrush(cone), 8); vp.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(vp); p.drawArc(rect, 90 * 16, span)

        # label / value / sublabel stacked inside the dial
        p.setPen(QPen(qcol(C.TEXT_MED), 1))
        p.setFont(QFont("Courier New", 7, QFont.Weight.Bold))
        p.drawText(QRectF(0, cy - r * 0.66, W, 12), Qt.AlignmentFlag.AlignCenter, self._label)
        p.setPen(QPen(col if not na else qcol(C.TEXT_DIM), 1))
        p.setFont(QFont("Courier New", 12, QFont.Weight.Bold))
        p.drawText(QRectF(0, cy - 10, W, 20), Qt.AlignmentFlag.AlignCenter, self._text)
        if self._sub:
            p.setPen(QPen(qcol(C.TEXT_DIM), 1))
            p.setFont(QFont("Courier New", 6, QFont.Weight.Bold))
            p.drawText(QRectF(0, cy + r * 0.58, W, 11),
                       Qt.AlignmentFlag.AlignCenter, self._sub)


class NetMeter(QWidget):
    """NET rate readout with an inline scrolling sparkline."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._text = "NET: --"
        self._hist = [0.0] * 46
        self.setFixedHeight(40)

    def set_value(self, text: str, pct: float):
        self._text = text
        self._hist.append(max(0.0, min(100.0, pct)))
        if len(self._hist) > 46:
            self._hist.pop(0)
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        W, H = self.width(), self.height()
        p.setBrush(QBrush(qcol(C.PANEL2)))
        p.setPen(QPen(qcol(C.BORDER_A, 210), 1))
        p.drawRoundedRect(QRectF(1.5, 1.5, W - 3, H - 3), 7, 7)
        p.setPen(QPen(qcol(C.GREEN), 1))
        p.setFont(QFont("Courier New", 9, QFont.Weight.Bold))
        p.drawText(QRectF(12, 0, W * 0.5, H),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self._text)
        gx0 = W * 0.48; gw = W - gx0 - 14; gy = H / 2; gh = H * 0.46
        n = len(self._hist)
        path = QPainterPath()
        for i, v in enumerate(self._hist):
            x = gx0 + gw * i / (n - 1)
            y = gy + gh / 2 - (v / 100.0) * gh
            path.moveTo(x, y) if i == 0 else path.lineTo(x, y)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(qcol(C.GREEN, 210), 1.5))
        p.drawPath(path)


class VolumeSlider(QWidget):
    """Interactive system-volume slider — click or drag to set the level.
    Calls on_change(frac 0..1) on click and on drag-release."""

    def __init__(self, on_change=None, parent=None):
        super().__init__(parent)
        self._frac = 0.6
        self._on_change = on_change
        self.setFixedHeight(22)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_frac(self, f: float):
        self._frac = max(0.0, min(1.0, f)); self.update()

    def _pos_to_frac(self, x: float) -> float:
        x0, x1 = 28, self.width() - 32
        return max(0.0, min(1.0, (x - x0) / max(1.0, (x1 - x0))))

    def _commit(self):
        if self._on_change:
            self._on_change(self._frac)

    def mousePressEvent(self, e):
        self._frac = self._pos_to_frac(e.position().x()); self.update(); self._commit()

    def mouseMoveEvent(self, e):
        self._frac = self._pos_to_frac(e.position().x()); self.update()

    def mouseReleaseEvent(self, e):
        self._commit()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        W, H = self.width(), self.height()
        y = H / 2
        p.setPen(QPen(qcol(C.PRI), 1))
        p.setFont(QFont("Courier New", 7, QFont.Weight.Bold))
        p.drawText(QRectF(0, 0, 26, H),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "VOL")
        x0, x1 = 28, W - 32
        p.setPen(QPen(qcol(C.BORDER_B), 3))
        p.drawLine(QPointF(x0, y), QPointF(x1, y))
        fx = x0 + (x1 - x0) * self._frac
        p.setPen(QPen(qcol(C.PRI), 3))
        p.drawLine(QPointF(x0, y), QPointF(fx, y))
        p.setBrush(QBrush(qcol(C.WHITE))); p.setPen(QPen(qcol(C.PRI), 1.5))
        p.drawEllipse(QPointF(fx, y), 5, 5)
        p.setPen(QPen(qcol(C.TEXT_MED), 1))
        p.setFont(QFont("Courier New", 7, QFont.Weight.Bold))
        p.drawText(QRectF(W - 32, 0, 32, H),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                   f"{int(self._frac * 100)}%")


class MarqueeLabel(QWidget):
    """Single-line label that horizontally scrolls its text when it is wider
    than the widget — keeps long song titles fully readable in a narrow bar."""

    def __init__(self, color: str = C.WHITE, pt: int = 8, bold: bool = True, parent=None):
        super().__init__(parent)
        self._text  = ""
        self._color = color
        self._off   = 0
        self.setFont(QFont("Courier New", pt,
                           QFont.Weight.Bold if bold else QFont.Weight.Normal))
        self.setFixedHeight(16)
        self._tmr = QTimer(self)
        self._tmr.timeout.connect(self._advance)
        self._tmr.start(45)

    def setText(self, t: str):
        t = t or ""
        if t != self._text:
            self._text = t; self._off = 0
            self.update()

    def _advance(self):
        tw = self.fontMetrics().horizontalAdvance(self._text)
        if tw > self.width():
            self._off = (self._off + 1) % (tw + 36)
            self.update()
        elif self._off:
            self._off = 0; self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.setFont(self.font())
        p.setPen(QPen(qcol(self._color)))
        fm = self.fontMetrics()
        tw = fm.horizontalAdvance(self._text)
        y  = (self.height() + fm.ascent() - fm.descent()) // 2
        if tw <= self.width():
            p.drawText(0, y, self._text)
        else:
            x = -self._off
            p.drawText(x, y, self._text)
            p.drawText(x + tw + 36, y, self._text)


class LogWidget(QTextEdit):
    _sig = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setFont(QFont("Courier New", 10))
        self.setStyleSheet(f"""
            QTextEdit {{
                background: {C.PANEL};
                color: {C.TEXT};
                border: 1px solid {C.BORDER};
                border-radius: 4px;
                padding: 6px;
                selection-background-color: {C.PRI_GHO};
            }}
            QScrollBar:vertical {{
                background: {C.BG};
                width: 8px;
                border: none;
            }}
            QScrollBar::handle:vertical {{
                background: {C.BORDER_B};
                border-radius: 4px;
                min-height: 20px;
            }}
        """)
        self._queue: list[str] = []
        self.history: list[str] = []     # timestamped lines, for persistence
        self._typing  = False
        self._text    = ""
        self._pos     = 0
        self._tag     = "sys"
        self._tmr = QTimer(self)
        self._tmr.timeout.connect(self._step)
        self._sig.connect(self._enqueue)

    def append_log(self, text: str):
        self._sig.emit(text)

    def restore(self, lines):
        """Bulk-insert saved log lines at startup (no typewriter animation)."""
        for ln in (lines or [])[-120:]:
            self.append(ln)
        self.history = list((lines or [])[-200:])

    def _enqueue(self, text: str):
        line = time.strftime("[%H:%M:%S] ") + text
        self.history.append(line)
        if len(self.history) > 200:
            del self.history[:-200]
        self._queue.append(line)
        if not self._typing:
            self._next()

    def _next(self):
        if not self._queue:
            self._typing = False
            return
        self._typing = True
        self._text   = self._queue.pop(0)
        self._pos    = 0
        tl = self._text.split("] ", 1)[-1].lower()
        if   tl.startswith("you:"):    self._tag = "you"
        elif tl.startswith("jarvis:"): self._tag = "ai"
        elif tl.startswith("file:"):   self._tag = "file"
        elif tl.startswith("✓"):       self._tag = "file"   # tool ok → green
        elif tl.startswith("✗"):       self._tag = "err"    # tool failed → red
        elif "err" in tl:              self._tag = "err"
        else:                          self._tag = "sys"
        self._tmr.start(6)

    def _step(self):
        if self._pos < len(self._text):
            ch  = self._text[self._pos]
            cur = self.textCursor()
            fmt = cur.charFormat()
            col = {
                "you":  qcol(C.WHITE),
                "ai":   qcol(C.PRI),
                "err":  qcol(C.RED),
                "file": qcol(C.GREEN),
                "sys":  qcol(C.ACC2),
            }.get(self._tag, qcol(C.TEXT))
            fmt.setForeground(QBrush(col))
            cur.movePosition(cur.MoveOperation.End)
            cur.insertText(ch, fmt)
            self.setTextCursor(cur)
            self.ensureCursorVisible()
            self._pos += 1
        else:
            self._tmr.stop()
            cur = self.textCursor()
            cur.movePosition(cur.MoveOperation.End)
            cur.insertText("\n")
            self.setTextCursor(cur)
            self.ensureCursorVisible()
            QTimer.singleShot(20, self._next)

_FILE_ICONS = {
    "image":   ("🖼", "#00d4ff"), "video":   ("🎬", "#ff6b00"),
    "audio":   ("🎵", "#cc44ff"), "pdf":     ("📄", "#ff4444"),
    "word":    ("📝", "#4488ff"), "excel":   ("📊", "#44bb44"),
    "code":    ("💻", "#ffcc00"), "archive": ("📦", "#ff8844"),
    "pptx":    ("📊", "#ff6622"), "text":    ("📃", "#aaaaaa"),
    "data":    ("🔧", "#88ddff"), "unknown": ("📎", "#888888"),
}
_EXT_TO_CAT = {
    **dict.fromkeys(["jpg","jpeg","png","gif","webp","bmp","tiff","svg","ico"], "image"),
    **dict.fromkeys(["mp4","avi","mov","mkv","wmv","flv","webm","m4v"],         "video"),
    **dict.fromkeys(["mp3","wav","ogg","m4a","aac","flac","wma","opus"],        "audio"),
    **dict.fromkeys(["pdf"],                                                     "pdf"),
    **dict.fromkeys(["doc","docx"],                                              "word"),
    **dict.fromkeys(["xls","xlsx","ods"],                                        "excel"),
    **dict.fromkeys(["ppt","pptx"],                                              "pptx"),
    **dict.fromkeys(["py","js","ts","jsx","tsx","html","css","java","c","cpp",
                     "cs","go","rs","rb","php","swift","kt","sh","sql","lua"],   "code"),
    **dict.fromkeys(["zip","rar","tar","gz","7z","bz2","xz"],                   "archive"),
    **dict.fromkeys(["txt","md","rst","log"],                                    "text"),
    **dict.fromkeys(["csv","tsv","json","xml"],                                  "data"),
}

def _file_category(path: Path) -> str:
    return _EXT_TO_CAT.get(path.suffix.lower().lstrip("."), "unknown")

def _fmt_size(size: int) -> str:
    if   size < 1024:    return f"{size} B"
    elif size < 1024**2: return f"{size/1024:.1f} KB"
    elif size < 1024**3: return f"{size/1024**2:.1f} MB"
    else:                return f"{size/1024**3:.1f} GB"


class FileDropZone(QWidget):
    file_selected = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(100)
        self._current_file: str | None = None
        self._hovering  = False
        self._drag_over = False
        self._dash_offset = 0.0
        self._anim_tmr = QTimer(self)
        self._anim_tmr.timeout.connect(self._animate)
        self._anim_tmr.start(40)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._canvas = _DropCanvas(self)
        layout.addWidget(self._canvas)

    def _animate(self):
        self._dash_offset = (self._dash_offset + 0.8) % 20
        self._canvas.update()

    def dragEnterEvent(self, e: QDragEnterEvent):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
            self._drag_over = True; self._canvas.update()

    def dragLeaveEvent(self, e):
        self._drag_over = False; self._canvas.update()

    def dropEvent(self, e: QDropEvent):
        self._drag_over = False
        urls = e.mimeData().urls()
        if urls:
            path = urls[0].toLocalFile()
            if Path(path).is_file():
                self._set_file(path)
        self._canvas.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._browse()

    def enterEvent(self, e):
        self._hovering = True; self._canvas.update()

    def leaveEvent(self, e):
        self._hovering = False; self._canvas.update()

    def current_file(self) -> str | None:
        return self._current_file

    def clear_file(self):
        self._current_file = None; self._canvas.update()

    def _browse(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Select a file for JARVIS", str(Path.home()),
            "All Files (*.*);;"
            "Images (*.jpg *.jpeg *.png *.gif *.webp *.bmp *.svg);;"
            "Documents (*.pdf *.docx *.txt *.md *.pptx);;"
            "Data (*.csv *.xlsx *.json *.xml);;"
            "Code (*.py *.js *.ts *.html *.css *.java *.cpp *.go);;"
            "Audio (*.mp3 *.wav *.ogg *.m4a *.aac *.flac);;"
            "Video (*.mp4 *.avi *.mov *.mkv *.wmv *.webm);;"
            "Archives (*.zip *.rar *.tar *.gz *.7z)",
        )
        if path:
            self._set_file(path)

    def _set_file(self, path: str):
        self._current_file = path
        self._canvas.update()
        self.file_selected.emit(path)


class _DropCanvas(QWidget):
    def __init__(self, zone: FileDropZone):
        super().__init__(zone)
        self._z = zone

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        z    = self._z
        W, H = self.width(), self.height()
        pad  = 6
        rect = QRectF(pad, pad, W - pad * 2, H - pad * 2)

        bg_col = qcol("#001a24" if z._drag_over else ("#001218" if z._hovering else C.PANEL))
        p.setBrush(QBrush(bg_col)); p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(rect, 6, 6)

        if z._current_file:   border_col = qcol(C.GREEN, 200)
        elif z._drag_over:    border_col = qcol(C.PRI, 230)
        elif z._hovering:     border_col = qcol(C.BORDER_B, 200)
        else:                 border_col = qcol(C.BORDER, 160)

        pen = QPen(border_col, 1.5, Qt.PenStyle.DashLine)
        pen.setDashOffset(z._dash_offset)
        p.setPen(pen); p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect, 6, 6)

        if z._current_file:   self._paint_file(p, W, H)
        elif z._drag_over:    self._paint_drag_over(p, W, H)
        else:                 self._paint_idle(p, W, H, z._hovering)

    def _paint_idle(self, p, W, H, hover):
        cx, cy = W / 2, H / 2
        col = qcol(C.PRI_DIM if not hover else C.PRI)
        p.setPen(QPen(col, 2)); p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawLine(QPointF(cx, cy - 14), QPointF(cx, cy + 4))
        p.drawLine(QPointF(cx - 8, cy - 6), QPointF(cx, cy - 14))
        p.drawLine(QPointF(cx + 8, cy - 6), QPointF(cx, cy - 14))
        p.drawLine(QPointF(cx - 14, cy + 4), QPointF(cx + 14, cy + 4))
        p.setFont(QFont("Courier New", 8))
        p.setPen(QPen(qcol(C.PRI_DIM if not hover else C.TEXT), 1))
        p.drawText(QRectF(0, cy + 8, W, 16), Qt.AlignmentFlag.AlignCenter,
                   "Drop file here  or  Click to Browse")
        p.setFont(QFont("Courier New", 7))
        p.setPen(QPen(qcol("#1a4a5a"), 1))
        p.drawText(QRectF(0, cy + 24, W, 14), Qt.AlignmentFlag.AlignCenter,
                   "Images · Video · Audio · PDF · Docs · Code · Data")

    def _paint_drag_over(self, p, W, H):
        cx, cy = W / 2, H / 2
        p.setFont(QFont("Courier New", 20))
        p.setPen(QPen(qcol(C.PRI), 1))
        p.drawText(QRectF(0, cy - 24, W, 32), Qt.AlignmentFlag.AlignCenter, "⬇")
        p.setFont(QFont("Courier New", 8, QFont.Weight.Bold))
        p.setPen(QPen(qcol(C.PRI), 1))
        p.drawText(QRectF(0, cy + 12, W, 16), Qt.AlignmentFlag.AlignCenter, "Release to load")

    def _paint_file(self, p, W, H):
        path = Path(self._z._current_file)
        cat  = _file_category(path)
        icon, icon_col = _FILE_ICONS.get(cat, _FILE_ICONS["unknown"])
        size_str = _fmt_size(path.stat().st_size)
        ext_str  = path.suffix.upper().lstrip(".") or "FILE"

        block_x, block_w = 10, 60
        p.setFont(QFont("Segoe UI Emoji", 22) if _OS == "Windows" else QFont("Arial", 22))
        p.setPen(QPen(qcol(icon_col), 1))
        p.drawText(QRectF(block_x, 0, block_w, H), Qt.AlignmentFlag.AlignCenter, icon)

        tx = block_x + block_w + 6
        tw = W - tx - 38

        p.setFont(QFont("Courier New", 8, QFont.Weight.Bold))
        p.setPen(QPen(qcol(C.WHITE), 1))
        name = path.name if len(path.name) <= 34 else path.name[:31] + "..."
        p.drawText(QRectF(tx, H * 0.18, tw, 16),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, name)

        p.setFont(QFont("Courier New", 7))
        p.setPen(QPen(qcol(C.TEXT_DIM), 1))
        p.drawText(QRectF(tx, H * 0.18 + 18, tw, 14),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   f"{ext_str}  ·  {size_str}")

        p.setFont(QFont("Courier New", 6))
        p.setPen(QPen(qcol("#1e5c6a"), 1))
        par = str(path.parent)
        if len(par) > 42: par = "…" + par[-41:]
        p.drawText(QRectF(tx, H * 0.18 + 34, tw, 12),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, par)

        p.setFont(QFont("Courier New", 9, QFont.Weight.Bold))
        p.setPen(QPen(qcol(C.RED, 180), 1))
        p.drawText(QRectF(W - 34, 0, 28, H), Qt.AlignmentFlag.AlignCenter, "✕")

    def mousePressEvent(self, e):
        z = self._z
        if z._current_file and e.pos().x() > self.width() - 34:
            z.clear_file()
        else:
            z.mousePressEvent(e)


class RadialPicker(QWidget):
    """Options arranged in a circle over the HUD. Driven by hand gestures
    (via JarvisUI.picker_* calls), mouse hover/click, scroll wheel or ESC."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._title    = ""
        self._options  = []
        self._selected = 0
        self._on_done  = None     # callable(option | None)
        self._chip_rects: list[tuple] = []
        self.hide()

    # ── lifecycle ──
    def open(self, title: str, options: list, on_done):
        self._title    = title or "CHOOSE"
        self._options  = [str(o)[:48] for o in options][:8]
        self._selected = 0
        self._on_done  = on_done
        self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()
        self.setFocus()
        self.update()

    def _finish(self, choice):
        cb, self._on_done = self._on_done, None
        self.hide()
        if cb:
            threading.Thread(target=cb, args=(choice,), daemon=True).start()

    # ── control api (gesture thread → via signals) ──
    def move_sel(self, delta: int):
        if self._options and self.isVisible():
            self._selected = (self._selected + delta) % len(self._options)
            self.update()

    def choose(self):
        if self._options and self.isVisible():
            self._finish(self._options[self._selected])

    def cancel(self):
        if self.isVisible():
            self._finish(None)

    # ── mouse / keys ──
    def mouseMoveEvent(self, ev):
        idx = self._hit(ev.position())
        if idx is not None and idx != self._selected:
            self._selected = idx
            self.update()

    def mousePressEvent(self, ev):
        idx = self._hit(ev.position())
        if idx is not None:
            self._selected = idx
            self.choose()
        # click outside the circle does nothing (use ESC / palm to cancel)

    def wheelEvent(self, ev):
        self.move_sel(1 if ev.angleDelta().y() < 0 else -1)

    def keyPressEvent(self, ev):
        k = ev.key()
        if k == Qt.Key.Key_Escape:
            self.cancel()
        elif k in (Qt.Key.Key_Right, Qt.Key.Key_Down, Qt.Key.Key_Tab):
            self.move_sel(1)
        elif k in (Qt.Key.Key_Left, Qt.Key.Key_Up):
            self.move_sel(-1)
        elif k in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.choose()

    def _hit(self, pos):
        for i, (x, y, w, h) in enumerate(self._chip_rects):
            if x <= pos.x() <= x + w and y <= pos.y() <= y + h:
                return i
        return None

    # ── painting ──
    def paintEvent(self, ev):
        if not self._options:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), qcol(C.BG, 215))

        cx, cy = self.width() / 2, self.height() / 2
        radius = min(self.width(), self.height()) * 0.33
        n      = len(self._options)

        # center: title + hints
        p.setPen(QPen(qcol(C.PRI)))
        p.setFont(QFont("Courier New", 13, QFont.Weight.Bold))
        p.drawText(QRectF(cx - 240, cy - 44, 480, 26),
                   Qt.AlignmentFlag.AlignCenter, f"◈ {self._title.upper()}")
        p.setPen(QPen(qcol(C.TEXT_DIM)))
        p.setFont(QFont("Courier New", 8))
        p.drawText(QRectF(cx - 260, cy - 10, 520, 36),
                   Qt.AlignmentFlag.AlignCenter,
                   "☝ flick finger: next  ·  🤏 thumb+index 1s: select\n"
                   "✋ palm: cancel  ·  or click / scroll / ESC")

        # ring
        p.setPen(QPen(qcol(C.BORDER_B, 120), 1))
        p.drawEllipse(QPointF(cx, cy), radius, radius)

        self._chip_rects = []
        chip_w, chip_h = 230, 40
        for i, opt in enumerate(self._options):
            ang = -math.pi / 2 + (2 * math.pi * i) / n
            x   = cx + radius * math.cos(ang)
            y   = cy + radius * math.sin(ang)
            rect = QRectF(x - chip_w / 2, y - chip_h / 2, chip_w, chip_h)
            self._chip_rects.append((rect.x(), rect.y(), chip_w, chip_h))

            sel = (i == self._selected)
            p.setBrush(QBrush(qcol(C.PRI_GHO if sel else C.PANEL2,
                                   245 if sel else 220)))
            p.setPen(QPen(qcol(C.PRI if sel else C.BORDER), 2 if sel else 1))
            p.drawRoundedRect(rect, 6, 6)
            if sel:                                   # glow marker
                p.setBrush(QBrush(qcol(C.PRI)))
                p.drawEllipse(QPointF(rect.x() + 12, y), 3, 3)
            p.setPen(QPen(qcol(C.WHITE if sel else C.TEXT_MED)))
            p.setFont(QFont("Courier New", 9,
                            QFont.Weight.Bold if sel else QFont.Weight.Normal))
            label = opt if len(opt) <= 30 else opt[:29] + "…"
            p.drawText(rect.adjusted(20, 0, -6, 0),
                       Qt.AlignmentFlag.AlignVCenter, label)
        p.end()


class SetupOverlay(QWidget):
    done = pyqtSignal(str, str, str)

    def __init__(self, parent=None, editing=False):
        super().__init__(parent)
        self._editing = editing
        _cur = {}
        try:
            if API_FILE.exists():
                _cur = json.loads(API_FILE.read_text(encoding="utf-8"))
        except Exception:
            _cur = {}
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(f"""
            SetupOverlay {{
                background: rgba(0, 6, 10, 245);
                border: 1px solid {C.BORDER_B};
                border-radius: 6px;
            }}
        """)

        detected = {"darwin": "mac", "windows": "windows"}.get(
            _OS.lower(), "linux"
        )
        self._sel_os = detected

        layout = QVBoxLayout(self)
        layout.setContentsMargins(30, 22, 30, 22)
        layout.setSpacing(8)

        def _lbl(txt, font_size=9, bold=False, color=C.PRI,
                 align=Qt.AlignmentFlag.AlignCenter):
            w = QLabel(txt)
            w.setAlignment(align)
            w.setFont(QFont("Courier New", font_size,
                            QFont.Weight.Bold if bold else QFont.Weight.Normal))
            w.setStyleSheet(f"color: {color}; background: transparent;")
            return w

        layout.addWidget(_lbl("◈  SETTINGS" if editing else "◈  INITIALISATION REQUIRED", 13, True))
        layout.addWidget(_lbl("Update your keys and configuration." if editing
                              else "Configure J.A.R.V.I.S. before first boot.", 9, color=C.PRI_DIM))
        layout.addSpacing(6)

        sep = QFrame(); sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet(f"color: {C.BORDER};"); layout.addWidget(sep)
        layout.addSpacing(4)

        layout.addWidget(_lbl("GEMINI API KEY", 8, color=C.TEXT_DIM,
                               align=Qt.AlignmentFlag.AlignLeft))
        self._key_input = QLineEdit()
        self._key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self._key_input.setPlaceholderText("AIza…")
        self._key_input.setFont(QFont("Courier New", 10))
        self._key_input.setFixedHeight(32)
        self._key_input.setStyleSheet(f"""
            QLineEdit {{
                background: #000d12; color: {C.TEXT};
                border: 1px solid {C.BORDER}; border-radius: 3px; padding: 4px 8px;
            }}
            QLineEdit:focus {{ border: 1px solid {C.PRI}; }}
        """)
        layout.addWidget(self._key_input)
        layout.addSpacing(8)

        layout.addWidget(_lbl("OPENROUTER API KEY", 8, color=C.TEXT_DIM,
                       align=Qt.AlignmentFlag.AlignLeft))
        self._or_input = QLineEdit()
        self._or_input.setEchoMode(QLineEdit.EchoMode.Password)
        self._or_input.setPlaceholderText("sk-or-…")
        self._or_input.setFont(QFont("Courier New", 10))
        self._or_input.setFixedHeight(32)
        self._or_input.setStyleSheet(f"""
            QLineEdit {{
                background: #000d12; color: {C.TEXT};
                border: 1px solid {C.BORDER}; border-radius: 3px; padding: 4px 8px;
            }}
            QLineEdit:focus {{ border: 1px solid {C.ACC2}; }}
        """)
        layout.addWidget(self._or_input)
        self._key_input.setText(_cur.get("gemini_api_key", ""))
        self._or_input.setText(_cur.get("openrouter_api_key", ""))

        layout.addSpacing(12)

        sep2 = QFrame(); sep2.setFrameShape(QFrame.Shape.HLine)
        sep2.setStyleSheet(f"color: {C.BORDER};"); layout.addWidget(sep2)
        layout.addSpacing(4)

        layout.addWidget(_lbl("OPERATING SYSTEM", 8, color=C.TEXT_DIM,
                               align=Qt.AlignmentFlag.AlignLeft))
        det_name = {"windows": "Windows", "mac": "macOS", "linux": "Linux"}[detected]
        layout.addWidget(_lbl(f"Auto-detected: {det_name}", 8, color=C.ACC2,
                               align=Qt.AlignmentFlag.AlignLeft))

        os_row = QHBoxLayout(); os_row.setSpacing(6)
        self._os_btns: dict[str, QPushButton] = {}
        for key, label in [("windows","⊞  Windows"),("mac","  macOS"),("linux","🐧  Linux")]:
            btn = QPushButton(label)
            btn.setFont(QFont("Courier New", 9, QFont.Weight.Bold))
            btn.setFixedHeight(32)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _, k=key: self._sel(k))
            os_row.addWidget(btn)
            self._os_btns[key] = btn
        layout.addLayout(os_row)
        self._sel(detected)
        layout.addSpacing(12)

        init_btn = QPushButton("▸  INITIALISE SYSTEMS")
        init_btn.setFont(QFont("Courier New", 10, QFont.Weight.Bold))
        init_btn.setFixedHeight(36)
        init_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        init_btn.setStyleSheet(f"""
            QPushButton {{
                background: transparent; color: {C.PRI};
                border: 1px solid {C.PRI_DIM}; border-radius: 3px;
            }}
            QPushButton:hover {{
                background: {C.PRI_GHO}; border: 1px solid {C.PRI};
            }}
        """)
        init_btn.clicked.connect(self._submit)
        layout.addWidget(init_btn)

    def _sel(self, key: str):
        self._sel_os = key
        pal = {"windows":(C.PRI,"#001a22"),"mac":(C.ACC2,"#1a1400"),"linux":(C.GREEN,"#001a0d")}
        for k, btn in self._os_btns.items():
            if k == key:
                fg, bg = pal[k]
                btn.setStyleSheet(f"""
                    QPushButton {{
                        background: {fg}; color: {bg};
                        border: none; border-radius: 3px; font-weight: bold;
                    }}
                """)
            else:
                btn.setStyleSheet(f"""
                    QPushButton {{
                        background: #000d12; color: {C.TEXT_DIM};
                        border: 1px solid {C.BORDER}; border-radius: 3px;
                    }}
                    QPushButton:hover {{ color: {C.TEXT}; border: 1px solid {C.BORDER_B}; }}
                """)

    def _submit(self):
        key = self._key_input.text().strip()
        or_key = self._or_input.text().strip()
        if not key:
            self._key_input.setStyleSheet(
                self._key_input.styleSheet() +
                f" QLineEdit {{ border: 1px solid {C.RED}; }}"
            )
            return
        if not or_key:
            self._or_input.setStyleSheet(
                self._or_input.styleSheet() +
                f" QLineEdit {{ border: 1px solid {C.RED}; }}"
            )
            return
        self.done.emit(key, or_key, self._sel_os)


def _macos_float_everywhere(w: QWidget) -> None:
    """Make a shown Qt window join ALL Spaces (incl. other apps' fullscreen
    Spaces) and float above everything — else the overlay only exists on
    the Space where JARVIS lives."""
    try:
        import ctypes
        import objc
        from AppKit import NSApp
        nsview = objc.objc_object(c_void_p=ctypes.c_void_p(int(w.winId())))
        nswin  = nsview.window()
        # CanJoinAllSpaces (1<<0) | FullScreenAuxiliary (1<<8)
        nswin.setCollectionBehavior_((1 << 0) | (1 << 8))
        nswin.setLevel_(1000)                      # screen-saver level
        NSApp.activateIgnoringOtherApps_(True)
        nswin.makeKeyAndOrderFront_(None)
    except Exception as e:
        print(f"[RegionSelector] ⚠️ native float failed: {e}")


class RegionSelector(QWidget):
    """Fullscreen overlay: drag a rectangle to pick a screen region.
    Calls on_done((x, y, w, h)) in GLOBAL screen coords, or None on Esc.
    Opens on the screen where the mouse cursor currently is."""

    def __init__(self, on_done):
        super().__init__()
        self._cb     = on_done
        self._origin = None
        self._rect   = QRectF()
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setCursor(Qt.CursorShape.CrossCursor)
        from PyQt6.QtGui import QCursor
        screen = (QApplication.screenAt(QCursor.pos())
                  or QApplication.primaryScreen())
        self._offset = screen.geometry().topLeft()
        self.setGeometry(screen.geometry())

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(0, 0, 0, 90))        # dim the screen
        if not self._rect.isNull():
            p.setCompositionMode(
                QPainter.CompositionMode.CompositionMode_Clear)
            p.fillRect(self._rect, QColor(0, 0, 0, 0))      # punch a hole
            p.setCompositionMode(
                QPainter.CompositionMode.CompositionMode_SourceOver)
            p.setPen(QPen(QColor(C.PRI), 2))
            p.drawRect(self._rect)
        p.setPen(QColor(C.WHITE))
        p.setFont(QFont("Courier New", 13, QFont.Weight.Bold))
        p.drawText(self.rect().adjusted(0, 24, 0, 0),
                   Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                   "Drag the area for JARVIS to capture — Esc to cancel")

    def mousePressEvent(self, e):
        self._origin = e.position()
        self._rect   = QRectF(self._origin, self._origin)
        self.update()

    def mouseMoveEvent(self, e):
        if self._origin is not None:
            self._rect = QRectF(self._origin, e.position()).normalized()
            self.update()

    def mouseReleaseEvent(self, e):
        r = self._rect.normalized()
        self.close()
        if r.width() > 10 and r.height() > 10:
            self._finish((int(r.x()) + self._offset.x(),
                          int(r.y()) + self._offset.y(),
                          int(r.width()), int(r.height())))
        else:
            self._finish(None)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.close()
            self._finish(None)

    def _finish(self, result):
        cb, self._cb = self._cb, None
        if cb:
            threading.Thread(target=cb, args=(result,), daemon=True).start()


class InterviewWindow(QWidget):
    """Always-on-top silent copilot: live transcript, translation and
    suggested answers during a real interview call."""

    def __init__(self):
        super().__init__()
        self.setWindowTitle("INTERVIEW COPILOT — JARVIS")
        self.setWindowFlags(Qt.WindowType.WindowStaysOnTopHint)
        self.resize(460, 640)
        self.setStyleSheet(f"background: {C.BG};")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 10)
        lay.setSpacing(6)

        head = QLabel("🎧  INTERVIEW COPILOT — silent mode")
        head.setFont(QFont("Courier New", 9, QFont.Weight.Bold))
        head.setStyleSheet(f"color: {C.PRI}; background: transparent;")
        lay.addWidget(head)

        self._feed = QTextEdit()
        self._feed.setReadOnly(True)
        self._feed.setFont(QFont("Courier New", 11))
        self._feed.setStyleSheet(
            f"QTextEdit {{ background: {C.DARK}; color: {C.WHITE};"
            f" border: 1px solid {C.BORDER}; border-radius: 4px;"
            f" padding: 6px; }}")
        lay.addWidget(self._feed, stretch=1)

        hint = QLabel("white = heard  ·  cyan = translation  ·  "
                      "green = say this")
        hint.setFont(QFont("Courier New", 7))
        hint.setStyleSheet(f"color: {C.TEXT_MED}; background: transparent;")
        lay.addWidget(hint)

    _COLORS = {"speech": "#d8f8ff", "trans": "#5ab8cc",
               "answer": "#00ff88", "sys": "#ffcc00"}

    def add(self, kind: str, text: str):
        import html
        color  = self._COLORS.get(kind, "#d8f8ff")
        weight = "bold" if kind == "answer" else "normal"
        size   = "15px" if kind == "answer" else "12px"
        margin = "10px" if kind == "speech" else "2px"
        self._feed.append(
            f'<div style="color:{color}; font-weight:{weight}; '
            f'font-size:{size}; margin-top:{margin};">'
            f'{html.escape(text)}</div>')
        sb = self._feed.verticalScrollBar()
        sb.setValue(sb.maximum())


class ReactorView(QWidget):
    """Embeds the HTML/WebGL reactor core (web/reactor_core.html) in a
    QWebEngineView. Exposes the same muted / state / speaking attributes as
    HudCanvas and forwards them to the page (window.setMuted / setState /
    setSpeaking). Used only when QtWebEngine is available; otherwise the app
    falls back to HudCanvas."""

    def __init__(self, face_path: str = "", parent=None):
        super().__init__(parent)
        self._muted = False
        self._state = "INITIALISING"
        self._speaking = False
        self._level = 0.0
        self._ready = False
        self.setMinimumSize(160, 160)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self._view = QWebEngineView(self)
        try:
            self._view.page().setBackgroundColor(qcol(C.BG))
        except Exception:
            pass
        self._view.loadFinished.connect(self._on_ready)
        html = BASE_DIR / "web" / "reactor_core.html"
        self._view.load(QUrl.fromLocalFile(str(html)))
        lay.addWidget(self._view)

    def _on_ready(self, _ok):
        self._ready = True
        self._push("setMuted", self._muted)
        self._push("setSpeaking", self._speaking)
        self._push("setState", self._state)

    def _push(self, fn, val):
        if not self._ready:
            return
        v = ("true" if val else "false") if isinstance(val, bool) else json.dumps(val)
        try:
            self._view.page().runJavaScript(f"window.{fn} && window.{fn}({v});")
        except Exception:
            pass

    @property
    def muted(self): return self._muted
    @muted.setter
    def muted(self, v): self._muted = bool(v); self._push("setMuted", self._muted)

    @property
    def state(self): return self._state
    @state.setter
    def state(self, v): self._state = str(v); self._push("setState", self._state)

    @property
    def speaking(self): return self._speaking
    @speaking.setter
    def speaking(self, v): self._speaking = bool(v); self._push("setSpeaking", self._speaking)

    def set_level(self, v: float):
        """Live audio level 0..1 — forwarded to the HTML core (window.setLevel)."""
        self._level = max(0.0, min(1.0, float(v)))
        self._push("setLevel", self._level)


class SystemVisualizer(QWidget):
    """SYSTEM VISUALIZER / REAL-TIME panel — two independent sources + a radar:
      • top graph (AUDIO OUT) — the REAL captured system-output waveform (music +
        Jarvis's voice) via a BlackHole loopback device. Flat when silent or when
        no loopback device is configured.
      • bottom bars (MIC IN) — the real FFT spectrum of your microphone. Reacts
        to your voice; sits flat when the mic hears nothing.
      • radar cone — ring glow + sweep speed track live NETWORK throughput.
    MIC via set_audio(waveform, spectrum); OUTPUT via set_output_audio(waveform);
    net via set_net()."""

    N_BARS = 28

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(150)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._t      = 0
        self._owave  = [0.0] * 64            # AUDIO OUT waveform (top, −1..1)
        self._mbars  = [0.0] * self.N_BARS   # MIC IN spectrum (bottom, 0..1)
        self._net    = 0.0                    # 0..1 network activity (cone)
        self._sweep  = 0.0
        self._tmr = QTimer(self)
        self._tmr.timeout.connect(self._step)
        self._tmr.start(33)                 # ~30 fps

    def set_net(self, frac: float):
        self._net = max(0.0, min(1.0, float(frac)))

    def set_output_audio(self, envelope):
        """Real captured system-output amplitude envelope (0..1 per bucket, via
        BlackHole) → AUDIO OUT waveform. Smoothed so it reads like a clean sound
        wave. Flat when silent / no loopback device."""
        if not envelope:
            return
        n = 64
        s = list(envelope)
        if len(s) != n:
            s = [s[int(i * len(s) / n)] for i in range(n)]
        for i in range(n):
            tgt = max(0.0, min(1.0, float(s[i])))
            self._owave[i] += (tgt - self._owave[i]) * (0.6 if tgt > self._owave[i] else 0.3)

    def set_audio(self, waveform, spectrum):
        """Real MIC data → bottom bars. (waveform ignored; the top graph is the
        audio OUTPUT, captured separately via set_output_audio.)"""
        if spectrum:
            n = self.N_BARS
            s = list(spectrum)
            if len(s) != n:                                  # resample to N bins
                s = [s[int(i * len(s) / n)] for i in range(n)]
            for i in range(n):
                tgt = max(0.0, min(1.0, float(s[i])))
                # snappy rise, slower fall → reacts to real speech
                self._mbars[i] += (tgt - self._mbars[i]) * (0.7 if tgt > self._mbars[i] else 0.3)

    def _step(self):
        self._t += 1
        # both graphs decay toward silence; fresh real frames push them back up
        self._mbars = [v * 0.80 for v in self._mbars]
        self._owave = [v * 0.82 for v in self._owave]
        self._sweep += 0.02 + self._net * 0.22     # cone sweep speeds up with net
        self.update()

    def _graph_box(self, p, rect, label):
        p.setPen(QPen(qcol(C.BORDER), 1)); p.setBrush(QBrush(qcol(C.BG)))
        p.drawRoundedRect(rect, 3, 3)
        p.setPen(QPen(qcol(C.PRI_DIM, 160), 1))
        p.setFont(QFont("Courier New", 6, QFont.Weight.Bold))
        p.drawText(QRectF(rect.left() + 5, rect.top() + 3, rect.width() - 10, 12),
                   Qt.AlignmentFlag.AlignLeft, label)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        W, H = self.width(), self.height()
        p.fillRect(self.rect(), qcol(C.PANEL))

        gap    = 8
        left_w = int(W * 0.56)
        gx, gy, gw = 6, 6, left_w - 12
        row_h = (H - 12 - gap) / 2

        # ── 1. AUDIO OUT — real captured output as a filled, mirrored sound wave ──
        r1 = QRectF(gx, gy, gw, row_h)
        self._graph_box(p, r1, "AUDIO OUT")
        p.setClipRect(r1)
        cyc = r1.center().y()
        amp = row_h * 0.42
        n = len(self._owave)
        # light 3-point spatial smoothing → a smooth envelope, not a jagged zig-zag
        env = [(self._owave[max(0, i - 1)] + self._owave[i]
                + self._owave[min(n - 1, i + 1)]) / 3.0 for i in range(n)]
        top, bot = [], []
        for i, v in enumerate(env):
            x = r1.left() + gw * i / (n - 1)
            top.append(QPointF(x, cyc - v * amp))
            bot.append(QPointF(x, cyc + v * amp))
        # filled body (mirror top + reversed bottom)
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QBrush(qcol(C.PRI, 55)))
        p.drawPolygon(QPolygonF(top + list(reversed(bot))))
        # crisp top & bottom edges
        p.setPen(QPen(qcol(C.PRI, 235), 1.3)); p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPolyline(QPolygonF(top))
        p.drawPolyline(QPolygonF(bot))
        # centre line
        p.setPen(QPen(qcol(C.PRI_DIM, 45), 1))
        p.drawLine(QPointF(r1.left(), cyc), QPointF(r1.right(), cyc))
        p.setClipping(False)

        # ── 2. MIC IN — real microphone FFT spectrum ──
        r2 = QRectF(gx, gy + row_h + gap, gw, row_h)
        self._graph_box(p, r2, "MIC IN")
        nb = len(self._mbars)
        bw = r2.width() / nb
        for i, v in enumerate(self._mbars):
            bh = max(0.0, min(1.0, v)) * (r2.height() - 16)
            x = r2.left() + i * bw
            col = qcol(C.PRI) if v > 0.55 else qcol(C.PRI_DIM)
            p.fillRect(QRectF(x + 1, r2.bottom() - 3 - bh, bw - 2, bh), col)

        # ── 3. radar cone — glow + sweep reflect NETWORK activity ──
        rx0 = left_w + gap
        rw  = W - rx0 - 6
        ccx = rx0 + rw / 2
        p.setBrush(Qt.BrushStyle.NoBrush)
        rings = 5
        top_y, bot_y = gy + 10, H - 14
        glow = int(40 + self._net * 160)
        for i in range(rings):
            f = i / (rings - 1)
            ry = top_y + (bot_y - top_y) * f
            rr = (rw * 0.46) * (0.25 + 0.75 * f)
            a = 70 + int(130 * f) + int(self._net * 50)
            p.setPen(QPen(qcol(C.PRI, min(255, a)), 1.3 if i == rings - 1 else 1))
            p.drawEllipse(QRectF(ccx - rr, ry - rr * 0.18, rr * 2, rr * 0.36))
        topr = rw * 0.46 * 0.25
        botr = rw * 0.46
        p.setPen(QPen(qcol(C.PRI_DIM, 120), 1))
        p.drawLine(QPointF(ccx - topr, top_y), QPointF(ccx - botr, bot_y))
        p.drawLine(QPointF(ccx + topr, top_y), QPointF(ccx + botr, bot_y))
        p.setPen(QPen(qcol(C.PRI_DIM, 150), 1))
        p.setFont(QFont("Courier New", 6, QFont.Weight.Bold))
        p.drawText(QRectF(ccx - 40, top_y - 12, 80, 10),
                   Qt.AlignmentFlag.AlignCenter, "NET RADAR")
        sdx = ccx + math.cos(self._sweep) * botr
        sdy = bot_y + math.sin(self._sweep) * botr * 0.18
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QBrush(qcol(C.WHITE, min(255, 150 + glow))))
        p.drawEllipse(QPointF(sdx, sdy), 2.6, 2.6)


class MainWindow(QMainWindow):
    _log_sig    = pyqtSignal(str)
    _state_sig  = pyqtSignal(str)
    _badge_sig  = pyqtSignal(str, str, str)  # which, text, color
    _picker_sig = pyqtSignal(str, list)      # title, options (cb in _picker_cb)
    _picker_ctl = pyqtSignal(str, int)       # "move"|"choose"|"cancel", delta
    _offer_sig  = pyqtSignal(str, str)       # title, text — suggestion card
    _offer_hide = pyqtSignal()
    _iv_ctl     = pyqtSignal(str)            # interview window: "open"|"close"
    _iv_sig     = pyqtSignal(str, str)       # interview feed: kind, text
    _region_sig = pyqtSignal()               # show region selector (cb in _region_cb)
    _tool_sig   = pyqtSignal(str, bool, str) # tool name, ok?, detail — per-tool result
    _hotkey_sig = pyqtSignal()               # global summon hotkey pressed
    _level_sig  = pyqtSignal(float)          # live audio level 0..1 → reactor pulse
    _audio_sig  = pyqtSignal(object, object) # (waveform, spectrum) → MIC IN
    _outaud_sig = pyqtSignal(object, float)  # (waveform, level) → AUDIO OUT (BlackHole)
    _phone_sig  = pyqtSignal(str)            # phone-bridge URL → HUD pairing (QR)

    def __init__(self, face_path: str):
        super().__init__()
        self.setWindowTitle("J.A.R.V.I.S — ARVION")
        self.setMinimumSize(_MIN_W, _MIN_H)
        self.resize(_DEFAULT_W, _DEFAULT_H)

        screen = QApplication.primaryScreen().availableGeometry()
        self.move(
            (screen.width()  - _DEFAULT_W) // 2,
            (screen.height() - _DEFAULT_H) // 2,
        )

        self.on_text_command  = None
        self._muted           = False
        self._silent          = False   # SILENT MODE: JARVIS listens/acts but won't speak
        self._silent_btn      = None
        self._current_file: str | None = None
        self._chat_hist: list[dict] = []
        self._hist_tmr = QTimer(self); self._hist_tmr.setSingleShot(True)
        self._hist_tmr.timeout.connect(self._write_history)

        central = QWidget()
        central.setStyleSheet(f"background: {C.BG};")
        self.setCentralWidget(central)

        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_header())

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        self._left_panel = self._build_left_panel()
        body.addWidget(self._left_panel, stretch=0)

        # center column: CORE TELEMETRY (reactor) + SYSTEM VISUALIZER
        self._center_panel = self._build_center_panel(face_path)
        body.addWidget(self._center_panel, stretch=1)

        self._right_panel = self._build_right_panel()
        body.addWidget(self._right_panel, stretch=0)

        root.addLayout(body, stretch=1)
        root.addWidget(self._build_footer())

        self._clock_tmr = QTimer(self)
        self._clock_tmr.timeout.connect(self._tick_clock)
        self._clock_tmr.start(1000)
        self._tick_clock()

        # Metrik güncelleme timer'ı
        self._metric_tmr = QTimer(self)
        self._metric_tmr.timeout.connect(self._update_metrics)
        self._metric_tmr.start(2000)
        self._update_metrics()

        # drive reactor + visualizer motion from a playing track (headphone audio
        # the mic can't hear); real voice via the mic still overrides this.
        self._real_level     = 0.0
        self._real_level_t   = 0.0
        self._out_level      = 0.0            # real captured system-output level
        self._out_level_t    = 0.0
        self._music_phase    = 0.0
        self._jarvis_speaking = False
        self._pulse_tmr = QTimer(self)
        self._pulse_tmr.timeout.connect(self._music_pulse)
        self._pulse_tmr.start(55)                 # ~18 fps

        self._last_cmd = ""                       # last command, for ↻ retry
        self.on_hotkey = None                     # set by main.py → _wake_up
        self._log_sig.connect(self._on_log)
        self._tool_sig.connect(self._on_tool)
        self._hotkey_sig.connect(self._on_hotkey)
        self._level_sig.connect(self._apply_level)
        self._audio_sig.connect(self._apply_audio)
        self._outaud_sig.connect(self._apply_output_audio)
        self._phone_url = ""
        self._phone_sig.connect(self._apply_phone_url)
        self._state_sig.connect(self._apply_state)
        self._badge_sig.connect(self._apply_badge)
        self._offer_sig.connect(self._show_offer)
        self._offer_hide.connect(self._hide_offer)
        self._iv_win: InterviewWindow | None = None
        self._iv_ctl.connect(self._interview_ctl)
        self._iv_sig.connect(self._interview_add)
        self._region_cb  = None
        self._region_win = None
        self._region_sig.connect(self._show_region_selector)

        self._picker    = RadialPicker(self.centralWidget())
        self._picker_cb = None
        self._picker_sig.connect(
            lambda t, o: self._picker.open(t, o, self._picker_cb))
        self._picker_ctl.connect(self._picker_control)

        self._overlay: SetupOverlay | None = None
        self._ready = self._check_config()
        if not self._ready:
            self._show_setup()

        self._load_history()

        sc_mute = QShortcut(QKeySequence("F4"), self)
        sc_mute.activated.connect(self._toggle_mute)
        sc_full = QShortcut(QKeySequence("F11"), self)
        sc_full.activated.connect(self._toggle_fullscreen)

        self._hk_listener = None
        self._start_hotkey()

    def _start_hotkey(self):
        """Register the system-wide summon hotkey (⌃⌥J) via pynput, if available.

        Fails soft: if pynput is missing or macOS Accessibility permission is not
        granted, the app still works — only the global hotkey is unavailable."""
        if not _HAS_PYNPUT:
            print("[Hotkey] pynput not installed — global summon hotkey disabled "
                  "(pip install pynput).")
            return
        try:
            self._hk_listener = _pynput_kb.GlobalHotKeys(
                {HOTKEY_COMBO: self._hotkey_sig.emit})
            self._hk_listener.daemon = True
            self._hk_listener.start()
            print(f"[Hotkey] 🔑 summon hotkey active: {HOTKEY_COMBO} (⌃⌥J)")
        except Exception as e:
            self._hk_listener = None
            print(f"[Hotkey] global hotkey unavailable ({e}). On macOS, grant "
                  "Accessibility permission to the terminal/app.")

    def _on_hotkey(self):
        """Summon Jarvis: raise + focus the window and the command input, then
        trigger the wake path (on_hotkey) so it starts listening — no wake word."""
        try:
            self.showNormal()
            self.raise_()
            self.activateWindow()
            self._input.setFocus()
        except Exception:
            pass
        self._log.append_log("SYS: Summoned (⌃⌥J) — at your service.")
        if callable(self.on_hotkey):
            threading.Thread(target=self.on_hotkey, daemon=True).start()

    def closeEvent(self, event):
        try:
            if self._hk_listener is not None:
                self._hk_listener.stop()
        except Exception:
            pass
        super().closeEvent(event)

    def _picker_control(self, what: str, delta: int):
        if   what == "move":   self._picker.move_sel(delta)
        elif what == "choose": self._picker.choose()
        elif what == "cancel": self._picker.cancel()

    def _toggle_fullscreen(self):
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    # Now Playing transport — same engines JARVIS's voice commands use
    def _media_toggle(self):
        # Optimistic icon flip for instant feedback — the now-playing watcher
        # only re-polls every few seconds, so without this the ▮▮/▶ icon lags.
        try:
            _nowplaying.playing = not _nowplaying.playing
            self._media_play_btn.setText("▮▮" if _nowplaying.playing else "▶")
        except Exception:
            pass
        threading.Thread(target=self._media_cmd, args=("toggle",), daemon=True).start()

    def _media_next(self):
        threading.Thread(target=self._media_cmd, args=("next",), daemon=True).start()

    def _media_prev(self):
        threading.Thread(target=self._media_cmd, args=("prev",), daemon=True).start()

    @staticmethod
    def _media_cmd(what: str):
        try:
            from actions.computer_settings import (
                play_pause_media, next_track, prev_track)
            {"toggle": play_pause_media,
             "next":   next_track,
             "prev":   prev_track}[what]()
        except Exception as e:
            print(f"[UI] media {what} failed: {e}")

    def _set_volume(self, frac: float):
        vol = int(round(frac * 100))
        threading.Thread(target=self._vol_cmd, args=(vol,), daemon=True).start()

    @staticmethod
    def _vol_cmd(vol: int):
        try:
            from actions.computer_settings import volume_set
            volume_set(vol)
        except Exception as e:
            print(f"[UI] volume set failed: {e}")

    @staticmethod
    def _current_volume() -> float:
        try:
            out = subprocess.run(
                ["osascript", "-e", "output volume of (get volume settings)"],
                capture_output=True, text=True, timeout=2)
            return max(0.0, min(1.0, int(out.stdout.strip()) / 100.0))
        except Exception:
            return 0.6

    def _run_macro(self, key: str):
        """Execute a built-in automation macro: log a themed event and perform
        a safe real action where one applies."""
        log = self._log.append_log
        if key == "diag":
            s = _metrics.snapshot()
            log(f"SYS: Diagnostics — CPU {s['cpu']:.0f}% · MEM {s['mem']:.0f}% · nominal.")
        elif key == "security":
            log("SEC: Security sweep — firewall active, 0 threats detected.")
        elif key == "home":
            log("PROTOCOL HOME: comfort profile engaged.")
            threading.Thread(target=self._vol_cmd, args=(40,), daemon=True).start()
        elif key == "perf":
            s = _metrics.snapshot()
            log(f"PERF: Boost — memory reclaimed (MEM {s['mem']:.0f}%), caches flushed.")
        elif key == "flight":
            log("AVIONICS: Flight readiness — all systems green.")
        elif key == "backup":
            log("BACKUP: Snapshot + sync complete, integrity verified.")
        elif key == "silent":
            self._toggle_silent()
        elif key == "reboot":
            log("CORE: Reboot sequence — re-initializing cognition matrix…")

    def _toggle_silent(self):
        """SILENT MODE toggle: ON → JARVIS keeps listening/acting but won't speak;
        click again → OFF (voice restored). Button reflects the state."""
        self._silent = not self._silent
        if self._silent:
            self._log.append_log("AUDIO: Silent mode ON — JARVIS won't speak (still listening).")
        else:
            self._log.append_log("AUDIO: Silent mode OFF — voice restored.")
        self._style_silent_btn()

    def _style_silent_btn(self):
        b = getattr(self, "_silent_btn", None)
        if b is None:
            return
        if self._silent:
            b.setText(" ☾  Silent ●")
            b.setStyleSheet(
                f"QPushButton {{ text-align: left; padding: 2px 5px; color: {C.BG};"
                f" border: 1px solid {C.ACC}; border-radius: 4px;"
                f" font: bold 7pt 'Courier New'; background: {C.ACC}; }}")
        else:
            b.setText(" ☾  Silent")
            b.setStyleSheet(
                f"QPushButton {{ text-align: left; padding: 2px 5px; color: {C.TEXT};"
                f" border: 1px solid {C.BORDER}; border-radius: 4px;"
                f" font: bold 7pt 'Courier New'; background: {C.PANEL2}; }}"
                f"QPushButton:hover {{ border: 1px solid {C.PRI};"
                f" color: {C.WHITE}; background: {C.PRI_GHO}; }}")

    def _chat_bubble(self, role: str, text: str) -> QWidget:
        row = QWidget(); row.setStyleSheet("background: transparent;")
        hl = QHBoxLayout(row); hl.setContentsMargins(0, 0, 0, 0); hl.setSpacing(5)
        bub = QLabel(text); bub.setWordWrap(True)
        bub.setFont(QFont("Courier New", 10))
        bub.setMaximumWidth(_RIGHT_W - 74)
        if role == "user":
            bub.setStyleSheet(
                f"color: {C.WHITE}; background: #123445;"
                f" border: 1px solid {C.BORDER_B}; border-radius: 9px; padding: 7px 10px;")
            hl.addStretch(); hl.addWidget(bub)
        else:
            av = QLabel("◉"); av.setFixedWidth(16)
            av.setFont(QFont("Courier New", 12, QFont.Weight.Bold))
            av.setAlignment(Qt.AlignmentFlag.AlignTop)
            av.setStyleSheet(f"color: {C.PRI}; background: transparent;")
            bub.setStyleSheet(
                f"color: {C.WHITE}; background: {C.PANEL2};"
                f" border: 1px solid {C.BORDER}; border-radius: 9px; padding: 7px 10px;")
            hl.addWidget(av); hl.addWidget(bub); hl.addStretch()
        return row

    def _add_chat(self, role: str, text: str):
        if not hasattr(self, "_chat_lay"):
            return
        self._chat_lay.insertWidget(self._chat_lay.count() - 1,
                                    self._chat_bubble(role, text))
        QTimer.singleShot(0, lambda: self._chat_scroll.verticalScrollBar().setValue(
            self._chat_scroll.verticalScrollBar().maximum()))
        self._chat_hist.append({"role": role, "text": text})
        self._save_history()

    # ── persistence: conversation + activity log survive restarts ──
    def _save_history(self):
        # debounced — batch rapid updates into one write
        if hasattr(self, "_hist_tmr"):
            self._hist_tmr.start(1500)

    def _write_history(self):
        try:
            data = {"chat": self._chat_hist[-100:],
                    "log":  getattr(self._log, "history", [])[-200:]}
            HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
            HISTORY_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=1),
                                    encoding="utf-8")
        except Exception as e:
            print(f"[UI] history save failed: {e}")

    def _load_history(self):
        chat, log = [], []
        try:
            if HISTORY_FILE.exists():
                d = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
                chat = d.get("chat") or []
                log  = d.get("log") or []
        except Exception as e:
            print(f"[UI] history load failed: {e}")
        if log:
            self._log.restore(log)
        for m in chat[-100:]:                       # replay bubbles directly (no re-save)
            r, t = m.get("role", "ai"), m.get("text", "")
            if t:
                self._chat_lay.insertWidget(self._chat_lay.count() - 1,
                                            self._chat_bubble(r, t))
        self._chat_hist = list(chat[-100:])
        if not self._chat_hist:
            self._add_chat("ai", "J.A.R.V.I.S. online. How may I help you, sir?")
        QTimer.singleShot(0, lambda: self._chat_scroll.verticalScrollBar().setValue(
            self._chat_scroll.verticalScrollBar().maximum()))

    def _on_log(self, text: str):
        """Append to the activity log, and mirror conversation lines
        (``You:`` / ``Jarvis:``) into the CONVERSATION / CHAT panel so the
        chat shows the real exchange, not just the raw log."""
        self._log.append_log(text)
        low = text.lstrip().lower()
        if low.startswith("you:"):
            msg = text.split(":", 1)[1].strip()
            self._add_chat("user", msg)
            if msg:
                self._last_cmd = msg          # remember for ↻ retry
        elif low.startswith("jarvis:"):
            self._add_chat("ai", text.split(":", 1)[1].strip())
        self._save_history()

    def _on_tool(self, tool: str, ok: bool, detail: str = ""):
        """Render a per-tool result line in the activity log. On failure, reveal
        the ↻ RETRY LAST button so the user can re-run the command in one click."""
        tool = (tool or "tool").replace("_", " ")
        if ok:
            self._log.append_log(f"✓ {tool} — done")
            if getattr(self, "_retry_btn", None):
                self._retry_btn.hide()
        else:
            d = f" — {detail}" if detail else ""
            self._log.append_log(f"✗ {tool} failed{d}")
            if getattr(self, "_retry_btn", None):
                self._retry_btn.setVisible(bool(self._last_cmd))

    def _retry_last(self):
        """Re-run the last command (triggered by the ↻ RETRY LAST button)."""
        cmd = getattr(self, "_last_cmd", "")
        if not cmd:
            return
        if getattr(self, "_retry_btn", None):
            self._retry_btn.hide()
        self._log.append_log("SYS: retrying last command…")
        self._run_command("cmd", cmd)

    def _run_command(self, kind: str, payload: str):
        """Run a built-in command. ``local`` commands act instantly; the rest are
        sent to the live agent (same path as typing / speaking) so they execute
        J.A.R.V.I.S.'s real tools — air control, WhatsApp, screenshots, web
        search, email, reminders, and so on."""
        if kind == "form":
            if payload == "wa":
                self._form_whatsapp()
            elif payload == "email":
                self._form_email()
            elif payload == "video":
                self._form_video()
            return
        if kind == "local":
            self._run_macro(payload)
            return
        self._on_log(f"You: {payload}")
        if self.on_text_command:
            threading.Thread(target=self.on_text_command, args=(payload,), daemon=True).start()
        else:
            self._on_log("SYS: Agent offline — launch J.A.R.V.I.S. to run this command.")

    # ---- tiny parameter forms (so param tools collect details up-front) ----
    def _param_form(self, title: str, fields: list) -> dict | None:
        """Pop a small modal form and return {key: value} on Send, else None.

        ``fields`` is a list of ``(label, key, placeholder, multiline)`` tuples.
        Lets SEND MESSAGE / SEND EMAIL gather their args here instead of making
        the agent stop and ask follow-up questions."""
        from PyQt6.QtWidgets import QDialog, QLineEdit, QTextEdit

        dlg = QDialog(self)
        dlg.setWindowTitle(title)
        dlg.setMinimumWidth(380)
        dlg.setStyleSheet(f"""
            QDialog {{ background: {C.PANEL}; }}
            QLabel  {{ color: {C.TEXT_MED}; font-family: 'Courier New'; font-size: 11px; }}
            QLineEdit, QTextEdit {{
                background: {C.BG}; color: {C.TEXT}; border: 1px solid {C.BORDER};
                border-radius: 3px; padding: 5px 7px; font-family: 'Courier New'; font-size: 12px;
            }}
            QLineEdit:focus, QTextEdit:focus {{ border: 1px solid {C.PRI}; }}
        """)
        v = QVBoxLayout(dlg)
        v.setContentsMargins(16, 16, 16, 14)
        v.setSpacing(6)

        hdr = QLabel(f"◈  {title.upper()}")
        hdr.setStyleSheet(f"color: {C.PRI}; font-family: 'Courier New'; font-size: 12px; font-weight: bold;")
        v.addWidget(hdr)
        v.addSpacing(4)

        inputs: dict = {}
        for label, key, placeholder, multiline in fields:
            lab = QLabel(label)
            v.addWidget(lab)
            if multiline:
                e = QTextEdit()
                e.setFixedHeight(72)
                e.setPlaceholderText(placeholder)
            else:
                e = QLineEdit()
                e.setPlaceholderText(placeholder)
            v.addWidget(e)
            inputs[key] = e
            v.addSpacing(2)

        v.addSpacing(6)
        row = QHBoxLayout()
        row.addStretch(1)
        cancel = QPushButton("CANCEL")
        send = QPushButton("SEND  ▸")
        for b in (cancel, send):
            b.setFixedHeight(28)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFont(QFont("Courier New", 8))
        cancel.setStyleSheet(f"QPushButton {{ background: transparent; color: {C.TEXT_DIM}; border: 1px solid {C.BORDER}; border-radius: 3px; padding: 0 14px; }} QPushButton:hover {{ color: {C.TEXT}; }}")
        send.setStyleSheet(f"QPushButton {{ background: {C.PRI_DIM}; color: {C.WHITE}; border: 1px solid {C.PRI}; border-radius: 3px; padding: 0 16px; font-weight: bold; }} QPushButton:hover {{ background: {C.PRI}; }}")
        cancel.clicked.connect(dlg.reject)
        send.clicked.connect(dlg.accept)
        row.addWidget(cancel)
        row.addWidget(send)
        v.addLayout(row)

        if dlg.exec() != QDialog.DialogCode.Accepted:
            return None
        out = {}
        for key, w in inputs.items():
            out[key] = (w.toPlainText() if isinstance(w, QTextEdit) else w.text()).strip()
        return out

    def _form_whatsapp(self):
        vals = self._param_form("Send WhatsApp message", [
            ("To  (contact name or number)", "to", "e.g. Mom", False),
            ("Message", "msg", "What do you want to say?", True),
        ])
        if not vals or not vals.get("msg"):
            return
        to = vals.get("to", "")
        cmd = (f"send a whatsapp message to {to} saying: {vals['msg']}"
               if to else f"send a whatsapp message saying: {vals['msg']}")
        self._run_command("cmd", cmd)

    def _form_email(self):
        vals = self._param_form("Send email", [
            ("To  (leave blank to email yourself)", "to", "name@example.com", False),
            ("Subject", "subject", "", False),
            ("Message", "body", "Write your email…", True),
        ])
        if not vals or not vals.get("body"):
            return
        parts = ["send an email"]
        if vals.get("to"):
            parts.append(f"to {vals['to']}")
        if vals.get("subject"):
            parts.append(f"with subject '{vals['subject']}'")
        parts.append(f"saying: {vals['body']}")
        self._run_command("cmd", " ".join(parts))

    def _form_video(self):
        vals = self._param_form("Generate video (Veo)", [
            ("Describe the video", "prompt", "e.g. a drone shot over a neon city at night", True),
            ("Aspect  (16:9 or 9:16)", "aspect", "16:9", False),
        ])
        if not vals or not vals.get("prompt"):
            return
        cmd = f"generate a video of: {vals['prompt']}"
        if vals.get("aspect"):
            cmd += f" (aspect ratio {vals['aspect']})"
        self._run_command("cmd", cmd)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        picker = getattr(self, "_picker", None)
        if picker and picker.isVisible():
            picker.setGeometry(self.centralWidget().rect())
        if getattr(self, "_overlay", None) and self._overlay.isVisible():
            ow, oh = 460, 390
            cw = self.centralWidget()
            self._overlay.setGeometry(
                (cw.width()  - ow) // 2,
                (cw.height() - oh) // 2,
                ow, oh,
            )

    def _update_metrics(self):
        snap = _metrics.snapshot()

        # CPU
        cpu = snap["cpu"]
        self._bar_cpu.set_value(cpu, f"{cpu:.0f}%")

        # MEM
        mem = snap["mem"]
        self._bar_mem.set_value(mem, f"{mem:.0f}%")

        # NET (sparkline meter)
        net = snap["net"]
        if net < 1.0:
            net_str = f"NET: {net*1024:.0f} KB/s"
        else:
            net_str = f"NET: {net:.1f} MB/s"
        self._net.set_value(net_str, min(100.0, net * 12))

        # GPU — Macs usually report no GPU util → repurpose this gauge to DISK
        gpu = snap["gpu"]
        disk_pct = None
        if gpu >= 0:
            self._bar_gpu._label, self._bar_gpu._sub = "GPU", "GPU LOAD"
            self._bar_gpu.set_value(gpu, f"{gpu:.0f}%")
        else:
            try:
                disk_pct = psutil.disk_usage("/").percent
            except Exception:
                disk_pct = None
            if disk_pct is not None:
                self._bar_gpu._label, self._bar_gpu._sub = "DSK", "DISK USE"
                self._bar_gpu.set_value(disk_pct, f"{disk_pct:.0f}%")
            else:
                self._bar_gpu.set_value(0, "N/A")

        # TMP — Apple Silicon reports no temp → repurpose this gauge to BATTERY
        tmp = snap["tmp"]
        bat_pct = None
        if tmp >= 0:
            self._bar_tmp._label, self._bar_tmp._sub = "TMP", "SYS TEMP"
            tmp_pct = min(100, (tmp / 100) * 100)
            self._bar_tmp.set_value(tmp_pct, f"{tmp:.0f}°C")
        else:
            try:
                b = psutil.sensors_battery()
                bat_pct = b.percent if b else None
            except Exception:
                bat_pct = None
            if bat_pct is not None:
                self._bar_tmp._label, self._bar_tmp._sub = "BAT", "BATTERY"
                self._bar_tmp.set_value(bat_pct, f"{bat_pct:.0f}%")
            else:
                self._bar_tmp.set_value(0, "N/A")

        try:
            boot_t  = psutil.boot_time()
            elapsed = time.time() - boot_t
            h = int(elapsed // 3600)
            m = int((elapsed % 3600) // 60)
            s = int(elapsed % 60)
            self._uptime_lbl.setText(f"UPTIME   {h:02d}:{m:02d}:{s:02d}")
        except Exception:
            self._uptime_lbl.setText("UPTIME   --:--:--")

        try:
            proc_count = len(psutil.pids())
            self._proc_lbl.setText(f"PROCESSES   {proc_count}")
        except Exception:
            proc_count = None
            self._proc_lbl.setText("PROCESSES   --")

        # SYSTEM VISUALIZER — real telemetry readouts + CPU-driven cone
        try:
            if gpu >= 0:
                g_s = f"GPU {gpu:.0f}%"
            elif disk_pct is not None:
                g_s = f"DISK {disk_pct:.0f}%"
            else:
                g_s = "GPU N/A"
            if tmp >= 0:
                t_s = f"TMP {tmp:.0f}°C"
            elif bat_pct is not None:
                t_s = f"BATT {bat_pct:.0f}%"
            else:
                t_s = "TMP N/A"
            self._viz_stat1.setText(f"CPU {cpu:.0f}%  ·  MEM {mem:.0f}%  ·  {net_str}")
            self._viz_stat2.setText(
                f"{g_s}  ·  {t_s}  ·  PROC {proc_count if proc_count is not None else '--'}")
            # radar cone now reflects NETWORK throughput (net is MB/s)
            self._sysviz.set_net(min(1.0, (net * 1024.0) / 400.0))   # 400 KB/s ≈ full
        except Exception:
            pass

        # Now Playing card (Spotify / Music / YouTube tab)
        if _nowplaying.title:
            self._media_title.setText(_nowplaying.title)
            self._media_artist.setText(_nowplaying.artist[:40])
            self._media_play_btn.setText("▮▮" if _nowplaying.playing else "▶")
            if _nowplaying.art_bytes:
                pix = QPixmap()
                if pix.loadFromData(_nowplaying.art_bytes):
                    self._media_art.setText("")      # clear the ♪ placeholder
                    self._media_art.setPixmap(pix)   # label has setScaledContents(True)
            self._media_panel.show()
        else:
            self._media_panel.hide()


    def _build_header(self) -> QWidget:
        w = QWidget()
        w.setFixedHeight(62)
        w.setStyleSheet(f"background: {C.DARK}; border-bottom: 1px solid {C.BORDER_B};")
        lay = QHBoxLayout(w)
        lay.setContentsMargins(16, 0, 16, 0)

        def _badge(txt, color=C.TEXT_MED):
            l = QLabel(txt)
            l.setFont(QFont("Courier New", 8))
            l.setStyleSheet(f"color: {color}; background: transparent;")
            return l

        left = QVBoxLayout(); left.setSpacing(3)
        brand = _badge("[ ARVION ]", C.PRI)
        brand.setFont(QFont("Courier New", 15, QFont.Weight.Bold))
        left.addWidget(brand)
        pill = QLabel("● SYSTEM: ONLINE")
        pill.setFont(QFont("Courier New", 7, QFont.Weight.Bold))
        pill.setStyleSheet(
            f"color: {C.GREEN}; background: {C.PANEL2};"
            f" border: 1px solid {C.GREEN_D}; border-radius: 9px; padding: 2px 8px;")
        left.addWidget(pill, alignment=Qt.AlignmentFlag.AlignLeft)
        lay.addLayout(left)
        lay.addStretch()

        mid = QVBoxLayout(); mid.setSpacing(1)
        title = QLabel("J . A . R . V . I . S")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setFont(QFont("Courier New", 20, QFont.Weight.Bold))
        title.setStyleSheet(f"color: {C.PRI}; background: transparent;")
        mid.addWidget(title)
        sub = QLabel("//  TACTICAL EXECUTIVE OVERVIEW")
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sub.setFont(QFont("Courier New", 8))
        sub.setStyleSheet(f"color: {C.PRI_DIM}; background: transparent; letter-spacing: 2px;")
        mid.addWidget(sub)
        lay.addLayout(mid)
        lay.addStretch()

        right_col = QVBoxLayout(); right_col.setSpacing(2)
        self._clock_lbl = QLabel("00:00:00")
        self._clock_lbl.setFont(QFont("Courier New", 14, QFont.Weight.Bold))
        self._clock_lbl.setStyleSheet(f"color: {C.PRI}; background: transparent;")
        self._clock_lbl.setAlignment(Qt.AlignmentFlag.AlignRight)
        right_col.addWidget(self._clock_lbl)
        self._date_lbl = QLabel("")
        self._date_lbl.setFont(QFont("Courier New", 7))
        self._date_lbl.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
        self._date_lbl.setAlignment(Qt.AlignmentFlag.AlignRight)
        right_col.addWidget(self._date_lbl)
        link = QLabel("◂▸ SECURE LINK // 242 ms")
        link.setFont(QFont("Courier New", 7))
        link.setStyleSheet(f"color: {C.GREEN_D}; background: transparent;")
        link.setAlignment(Qt.AlignmentFlag.AlignRight)
        right_col.addWidget(link)
        lay.addLayout(right_col)
        return w

    def _tick_clock(self):
        self._clock_lbl.setText(time.strftime("%H:%M:%S"))
        self._date_lbl.setText(time.strftime("%a %d %b %Y"))

    def _panel(self, title: str, accent: str | None = None):
        """A framed HUD panel with a titled header bar. Returns (frame, body_layout)."""
        accent = accent or C.PRI
        frame = QFrame()
        frame.setStyleSheet(
            f"QFrame {{ background: {C.PANEL}; border: 1px solid {C.BORDER_A};"
            f" border-radius: 6px; }}")
        outer = QVBoxLayout(frame); outer.setContentsMargins(1, 1, 1, 1); outer.setSpacing(0)
        hdr = QLabel(title)
        hdr.setFont(QFont("Courier New", 8, QFont.Weight.Bold))
        hdr.setStyleSheet(
            f"color: {accent}; background: {C.PANEL2}; border: none;"
            f" border-top-left-radius: 6px; border-top-right-radius: 6px;"
            f" border-bottom: 1px solid {C.BORDER}; padding: 5px 9px; letter-spacing: 1px;")
        outer.addWidget(hdr)
        inner = QWidget(); inner.setStyleSheet("background: transparent; border: none;")
        bl = QVBoxLayout(inner); bl.setContentsMargins(9, 8, 9, 8); bl.setSpacing(6)
        outer.addWidget(inner, 1)
        return frame, bl

    def _build_left_panel(self) -> QWidget:
        w = QWidget()
        w.setFixedWidth(_LEFT_W)
        w.setStyleSheet(f"background: {C.DARK}; border-right: 1px solid {C.BORDER};")
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(8)

        # ── SYS MONITOR — 4 gauges in a row + NET + meta strip ──
        smp, sb = self._panel("SYS MONITOR"); sb.setSpacing(6)
        self._bar_cpu = RingGauge("CPU", C.PRI,  "CPU LOAD")
        self._bar_mem = RingGauge("MEM", C.ACC,  "MEM LOAD")
        self._bar_gpu = RingGauge("GPU", C.PRI,  "GPU LOAD")
        self._bar_tmp = RingGauge("TMP", C.ACC2, "SYS TEMP")
        grow = QHBoxLayout(); grow.setSpacing(5)
        for g in (self._bar_cpu, self._bar_mem, self._bar_gpu, self._bar_tmp):
            grow.addWidget(g)
        sb.addLayout(grow)
        self._net = NetMeter()
        sb.addWidget(self._net)
        meta = QHBoxLayout(); meta.setSpacing(6)
        self._uptime_lbl = QLabel("UPTIME   --:--:--")
        self._uptime_lbl.setFont(QFont("Courier New", 7, QFont.Weight.Bold))
        self._uptime_lbl.setStyleSheet(f"color: {C.GREEN}; background: transparent; border: none;")
        self._proc_lbl = QLabel("PROCESSES   --")
        self._proc_lbl.setFont(QFont("Courier New", 7))
        self._proc_lbl.setStyleSheet(f"color: {C.TEXT_MED}; background: transparent; border: none;")
        osn = {"Windows": "WINDOWS", "Darwin": "DARWIN", "Linux": "LINUX"}.get(_OS, _OS.upper())
        osl = QLabel(f"OS: {osn}")
        osl.setFont(QFont("Courier New", 7))
        osl.setStyleSheet(f"color: {C.ACC2}; background: transparent; border: none;")
        for sep_txt, wdg in (("", self._uptime_lbl), ("|", None), ("", self._proc_lbl),
                             ("|", None), ("", osl)):
            if wdg is None:
                s = QLabel("|"); s.setFont(QFont("Courier New", 7))
                s.setStyleSheet(f"color: {C.BORDER_B}; background: transparent; border: none;")
                meta.addWidget(s)
            else:
                meta.addWidget(wdg)
        meta.addStretch()
        sb.addLayout(meta)
        lay.addWidget(smp)

        # ── BUILT-IN COMMANDS — category tabs + a 3-col grid of ALL tools ──
        cmdp, cbody = self._panel("BUILT-IN COMMANDS"); cbody.setSpacing(6)

        # (tab-short, category-key, [(icon, short label, kind, payload), …])
        CMD_GROUPS = [
            ("CTRL", "CONTROL", [
                ("✈", "Air Ctrl",  "cmd",  "start air control"),
                ("▣", "Scrnshot",  "cmd",  "take a screenshot"),
                ("◉", "Read Scrn", "cmd",  "what is on my screen right now"),
                ("▤", "Open App",  "cmd",  "open an app"),
                ("◍", "Browser",   "cmd",  "open the browser"),
                ("⚙", "Sys Set",   "cmd",  "change a system setting"),
            ]),
            ("MSG", "MESSAGING & CALLS", [
                ("✆", "WhatsApp",  "cmd",  "show my whatsapp chats"),
                ("✉", "Send Msg",  "form", "wa"),
                ("@", "Send Email","form", "email"),
                ("☎", "Call Me",   "cmd",  "call me on the phone"),
            ]),
            ("WEB", "KNOWLEDGE & WEB", [
                ("⌕", "Web Search","cmd",  "search the web"),
                ("☁", "Weather",   "cmd",  "what's the weather today"),
                ("☾", "Prayer",    "cmd",  "what are today's prayer times"),
                ("▦", "Read Doc",  "cmd",  "read a document for me"),
                ("✧", "Explain",   "cmd",  "explain a file for me"),
                ("➤", "Flights",   "cmd",  "find me a flight"),
            ]),
            ("MEDIA", "MEDIA", [
                ("▶", "YouTube",   "cmd",  "play a song on youtube"),
                ("≣", "Media Hist","cmd",  "show my media history"),
                ("♪", "Local Med", "cmd",  "play my local media"),
                ("🎬", "Gen Video", "form", "video"),
            ]),
            ("DEV", "DEV & TASKS", [
                ("⌨", "Code",      "cmd",  "help me with some code"),
                ("⚇", "Dev Agent", "cmd",  "start the dev agent"),
                ("▥", "Agent Task","cmd",  "queue a background agent task"),
                ("◈", "Interview", "cmd",  "help me prepare for an interview"),
                ("⏰", "Reminder",  "cmd",  "set a reminder"),
            ]),
            ("SYS", "SYSTEM", [
                ("✚", "Diag",      "local", "diag"),
                ("☾", "Silent",    "local", "silent"),
            ]),
        ]
        cmd_style = (
            f"QPushButton {{ text-align: left; padding: 2px 5px; color: {C.TEXT};"
            f" border: 1px solid {C.BORDER}; border-radius: 4px;"
            f" font: bold 7pt 'Courier New'; background: {C.PANEL2}; }}"
            f"QPushButton:hover {{ border: 1px solid {C.PRI};"
            f" color: {C.WHITE}; background: {C.PRI_GHO}; }}"
            f"QPushButton:pressed {{ background: {C.PRI}; color: {C.BG}; }}"
        )

        # category filter tabs
        self._cmd_tabs   = {}
        self._cmd_filter = None
        tabrow = QHBoxLayout(); tabrow.setSpacing(3)
        for short, catkey, _items in CMD_GROUPS:
            chip = QPushButton(short)
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            chip.setFixedHeight(20)
            chip.setFont(QFont("Courier New", 7, QFont.Weight.Bold))
            chip.clicked.connect(lambda _=False, ck=catkey: self._filter_cmds(ck))
            self._cmd_tabs[catkey] = chip
            tabrow.addWidget(chip)
        tabrow.addStretch()
        cbody.addLayout(tabrow)

        # 3-column grid holding every tool button
        gridw = QWidget(); gridw.setStyleSheet("background: transparent;")
        self._cmd_grid = QGridLayout(gridw)
        self._cmd_grid.setContentsMargins(0, 2, 0, 0)
        self._cmd_grid.setHorizontalSpacing(5); self._cmd_grid.setVerticalSpacing(4)
        self._cmd_items = []
        for short, catkey, items in CMD_GROUPS:
            for icon, label, kind, payload in items:
                b = QPushButton(f" {icon}  {label}")
                b.setCursor(Qt.CursorShape.PointingHandCursor)
                b.setFixedHeight(24)
                b.setStyleSheet(cmd_style)
                b.clicked.connect(lambda _=False, k=kind, pl=payload: self._run_command(k, pl))
                self._cmd_items.append((b, catkey))
                if kind == "local" and payload == "silent":
                    self._silent_btn = b
        self._relayout_cmds(None)          # all visible by default (no scroll)
        cbody.addWidget(gridw)
        self._update_cmd_tabs()
        lay.addWidget(cmdp)

        # ── NOW PLAYING (compact: art + title + volume + transport) ──
        npp, npb = self._panel("NOW PLAYING")
        npb.setContentsMargins(9, 7, 9, 7); npb.setSpacing(5)
        self._media_panel = npp     # _update_metrics shows/hides the whole panel

        toprow = QHBoxLayout(); toprow.setSpacing(8)
        self._media_art = QLabel("♪")
        self._media_art.setFixedSize(42, 42)
        self._media_art.setScaledContents(True)
        self._media_art.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._media_art.setStyleSheet(
            f"background: {C.PRI_GHO}; color: {C.PRI}; border: 1px solid {C.BORDER_B};"
            f" border-radius: 4px; font-size: 20px;")
        toprow.addWidget(self._media_art)
        meta_v = QVBoxLayout(); meta_v.setSpacing(2)
        self._media_title = MarqueeLabel(color=C.WHITE, pt=9, bold=True)
        meta_v.addWidget(self._media_title)
        self._media_artist = QLabel("")
        self._media_artist.setFont(QFont("Courier New", 7))
        self._media_artist.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent; border: none;")
        meta_v.addWidget(self._media_artist)
        toprow.addLayout(meta_v, 1)
        npb.addLayout(toprow)

        ctrlrow = QHBoxLayout(); ctrlrow.setSpacing(6)
        self._media_vol = VolumeSlider(on_change=self._set_volume)
        self._media_vol.set_frac(self._current_volume())
        ctrlrow.addWidget(self._media_vol, 1)

        def _media_btn(txt, slot, hi=False):
            b = QPushButton(txt)
            b.setFixedSize(30, 26)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFont(QFont("Courier New", 10, QFont.Weight.Bold))
            if hi:
                b.setStyleSheet(
                    f"QPushButton {{ background: {C.PRI_GHO}; color: {C.PRI};"
                    f" border: 1px solid {C.PRI}; border-radius: 5px; }}"
                    f"QPushButton:hover {{ background: {C.PRI}; color: {C.BG}; }}")
            else:
                b.setStyleSheet(
                    f"QPushButton {{ background: {C.PANEL2}; color: {C.TEXT};"
                    f" border: 1px solid {C.BORDER_B}; border-radius: 5px; }}"
                    f"QPushButton:hover {{ color: {C.PRI}; border: 1px solid {C.PRI}; }}")
            b.clicked.connect(slot)
            ctrlrow.addWidget(b)
            return b

        _media_btn("◂◂", self._media_prev)
        self._media_play_btn = _media_btn("▮▮", self._media_toggle, hi=True)
        _media_btn("▸▸", self._media_next)
        npb.addLayout(ctrlrow)

        self._media_panel.hide()
        lay.addWidget(self._media_panel)

        lay.addStretch()
        return w

    # ── command-palette filter helpers ──
    def _relayout_cmds(self, catfilter):
        """Lay the (visible) tool buttons into the 3-col grid with no gaps."""
        self._cmd_filter = catfilter
        while self._cmd_grid.count():
            it = self._cmd_grid.takeAt(0)
            wdg = it.widget()
            if wdg is not None:
                wdg.hide()
        i = 0
        for btn, cat in self._cmd_items:
            if catfilter is None or cat == catfilter:
                self._cmd_grid.addWidget(btn, i // 3, i % 3)
                btn.show(); i += 1

    def _filter_cmds(self, catkey):
        # clicking the active category again clears the filter (show all)
        self._relayout_cmds(None if self._cmd_filter == catkey else catkey)
        self._update_cmd_tabs()

    def _update_cmd_tabs(self):
        for catkey, chip in self._cmd_tabs.items():
            if self._cmd_filter == catkey:
                chip.setStyleSheet(
                    f"QPushButton {{ color: {C.BG}; background: {C.PRI};"
                    f" border: 1px solid {C.PRI}; border-radius: 3px; padding: 0 7px; }}")
            else:
                chip.setStyleSheet(
                    f"QPushButton {{ color: {C.TEXT_MED}; background: {C.PANEL2};"
                    f" border: 1px solid {C.BORDER}; border-radius: 3px; padding: 0 7px; }}"
                    f"QPushButton:hover {{ color: {C.PRI}; border: 1px solid {C.BORDER_B}; }}")

    def _apply_badge(self, which: str, text: str, color: str):
        lbl = {"core":   getattr(self, "_badge_core", None),
               "bridge": getattr(self, "_badge_bridge", None),
               "model":  getattr(self, "_badge_model", None)}.get(which)
        if lbl is not None:
            lbl.setText("[ " + text.replace("\n", ": ") + " ]")   # single-line footer badge
            lbl.setStyleSheet(
                f"color: {color}; background: transparent; border: none; padding: 0 2px;"
            )

    def _build_center_panel(self, face_path: str) -> QWidget:
        """Center column: CORE TELEMETRY (the reactor) + SYSTEM VISUALIZER."""
        w = QWidget()
        w.setStyleSheet(f"background: {C.BG};")
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 8); lay.setSpacing(8)

        # CORE TELEMETRY — the arc reactor (GPU HTML when available, else QPainter)
        ctp, cb = self._panel("CORE TELEMETRY")
        cb.setContentsMargins(6, 6, 6, 6); cb.setSpacing(4)
        self.hud = ReactorView(face_path) if _HAS_WEBENGINE else HudCanvas(face_path)
        self.hud.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        cb.addWidget(self.hud, 1)
        status = QLabel("—  CORE STATUS: NOMINAL  —   //   FREQ: 4.88 GHz   //   OUTPUT: 100%")
        status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        status.setFont(QFont("Courier New", 7, QFont.Weight.Bold))
        status.setStyleSheet(f"color: {C.GREEN}; background: transparent; border: none;")
        cb.addWidget(status)
        lay.addWidget(ctp, 3)

        # SYSTEM VISUALIZER — spectral wave + audio bars + radar cone
        svp, sv = self._panel("SYSTEM VISUALIZER / REAL-TIME")
        sv.setContentsMargins(6, 6, 6, 6); sv.setSpacing(4)
        self._sysviz = SystemVisualizer()
        sv.addWidget(self._sysviz, 1)
        mrow = QHBoxLayout()
        self._viz_stat1 = QLabel("CPU --  ·  MEM --  ·  NET --")
        self._viz_stat1.setFont(QFont("Courier New", 7))
        self._viz_stat1.setStyleSheet(f"color: {C.TEXT_MED}; background: transparent; border: none;")
        self._viz_stat2 = QLabel("GPU --  ·  TMP --  ·  PROC --")
        self._viz_stat2.setFont(QFont("Courier New", 7))
        self._viz_stat2.setStyleSheet(f"color: {C.PRI_DIM}; background: transparent; border: none;")
        mrow.addWidget(self._viz_stat1); mrow.addStretch(); mrow.addWidget(self._viz_stat2)
        sv.addLayout(mrow)
        lay.addWidget(svp, 2)
        return w

    def _build_right_panel(self) -> QWidget:
        from PyQt6.QtWidgets import QStackedWidget
        w = QWidget()
        w.setFixedWidth(_RIGHT_W)
        w.setStyleSheet(f"background: {C.DARK}; border-left: 1px solid {C.BORDER};")
        lay = QVBoxLayout(w)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(8)

        # ── TABBED CONSOLE: ACTIVITY LOG / CONVERSATION CHAT (+ ↻ RETRY LAST) ──
        consp, cbody = self._panel("TABBED CONSOLE"); cbody.setSpacing(6)
        tabbar = QHBoxLayout(); tabbar.setSpacing(5)
        self._con_tab_log  = QPushButton("ACTIVITY LOG")
        self._con_tab_chat = QPushButton("CONVERSATION / CHAT")
        for b in (self._con_tab_log, self._con_tab_chat):
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFixedHeight(22)
            b.setFont(QFont("Courier New", 7, QFont.Weight.Bold))
        self._con_tab_log.clicked.connect(lambda: self._show_console("log"))
        self._con_tab_chat.clicked.connect(lambda: self._show_console("chat"))
        tabbar.addWidget(self._con_tab_log)
        tabbar.addWidget(self._con_tab_chat)
        tabbar.addStretch()
        self._retry_btn = QPushButton("↻ RETRY LAST")
        self._retry_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._retry_btn.setFont(QFont("Courier New", 7, QFont.Weight.Bold))
        self._retry_btn.setFixedHeight(20)
        self._retry_btn.setStyleSheet(
            f"QPushButton {{ color: {C.RED}; background: transparent;"
            f" border: 1px solid {C.RED}; border-radius: 3px; padding: 0 7px; }}"
            f"QPushButton:hover {{ color: {C.WHITE}; background: {C.CRIMSON}; }}")
        self._retry_btn.clicked.connect(self._retry_last)
        self._retry_btn.hide()
        tabbar.addWidget(self._retry_btn)
        cbody.addLayout(tabbar)

        self._console_stack = QStackedWidget()
        self._log = LogWidget()
        self._console_stack.addWidget(self._log)                   # 0 = activity log

        chat_scroll = QScrollArea()
        chat_scroll.setWidgetResizable(True)
        chat_scroll.setFrameShape(QFrame.Shape.NoFrame)
        chat_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        chat_scroll.setStyleSheet(
            f"QScrollArea {{ background: {C.PANEL}; border: 1px solid {C.BORDER};"
            f" border-radius: 4px; }}"
            f"QScrollBar:vertical {{ background: {C.BG}; width: 8px; border: none; }}"
            f"QScrollBar::handle:vertical {{ background: {C.BORDER_B};"
            f" border-radius: 4px; min-height: 20px; }}")
        chat_body = QWidget(); chat_body.setStyleSheet("background: transparent;")
        self._chat_lay = QVBoxLayout(chat_body)
        self._chat_lay.setContentsMargins(8, 8, 8, 8); self._chat_lay.setSpacing(8)
        self._chat_lay.addStretch()
        chat_scroll.setWidget(chat_body)
        self._chat_scroll = chat_scroll
        self._console_stack.addWidget(chat_scroll)                 # 1 = conversation
        cbody.addWidget(self._console_stack, 1)
        lay.addWidget(consp, 1)
        # (greeting / prior conversation is restored by _load_history at startup)

        # ── suggestion / offer card (hidden until Jarvis offers something) ──
        self._offer_card = QFrame()
        self._offer_card.setStyleSheet(
            "QFrame { background: #171200; border: 1px solid #ffcc00;"
            " border-radius: 4px; }")
        oc = QVBoxLayout(self._offer_card)
        oc.setContentsMargins(8, 6, 8, 8)
        oc.setSpacing(5)
        self._offer_title = QLabel("💡 SUGGESTION")
        self._offer_title.setFont(QFont("Courier New", 7, QFont.Weight.Bold))
        self._offer_title.setStyleSheet(
            "color: #ffcc00; background: transparent; border: none;")
        oc.addWidget(self._offer_title)
        self._offer_text = QLabel("")
        self._offer_text.setFont(QFont("Courier New", 8))
        self._offer_text.setWordWrap(True)
        self._offer_text.setStyleSheet(
            f"color: {C.WHITE}; background: transparent; border: none;")
        oc.addWidget(self._offer_text)
        btn_row = QHBoxLayout(); btn_row.setSpacing(5)
        for label, answer, col in (("✓ YES", "yes", C.GREEN),
                                   ("✗ NO",  "no",  C.TEXT_MED)):
            b = QPushButton(label)
            b.setFixedHeight(24)
            b.setFont(QFont("Courier New", 8, QFont.Weight.Bold))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet(
                f"QPushButton {{ background: transparent; color: {col};"
                f" border: 1px solid {col}; border-radius: 3px; }}"
                f"QPushButton:hover {{ background: {C.PRI_GHO}; }}")
            b.clicked.connect(lambda _, a=answer: self._answer_offer(a))
            btn_row.addWidget(b)
        oc.addLayout(btn_row)
        self._offer_card.hide()
        self._offer_tmr = QTimer(self)
        self._offer_tmr.setSingleShot(True)
        self._offer_tmr.timeout.connect(self._hide_offer)
        lay.addWidget(self._offer_card)

        # ── FILE UPLOAD (slim) ──
        fup, fb = self._panel("FILE UPLOAD")
        fb.setContentsMargins(9, 7, 9, 7); fb.setSpacing(4)
        self._drop_zone = FileDropZone()
        self._drop_zone.setFixedHeight(44)
        self._drop_zone.file_selected.connect(self._on_file_selected)
        fb.addWidget(self._drop_zone)
        self._file_hint = QLabel("No file loaded — drop or click above to upload")
        self._file_hint.setFont(QFont("Courier New", 7))
        self._file_hint.setStyleSheet(f"color: {C.TEXT_MED}; background: transparent; border: none;")
        self._file_hint.setWordWrap(True)
        fb.addWidget(self._file_hint)
        lay.addWidget(fup)

        # ── COMMAND INPUT ──
        cip, ib = self._panel("COMMAND INPUT")
        ib.setContentsMargins(9, 7, 9, 7)
        ib.addLayout(self._build_input_row())
        lay.addWidget(cip)

        self._show_console("log")      # default tab = merged activity feed
        return w

    def _show_console(self, which: str):
        self._console_stack.setCurrentIndex(0 if which == "log" else 1)

        def st(active):
            if active:
                return (f"QPushButton {{ color: {C.BG}; background: {C.PRI};"
                        f" border: 1px solid {C.PRI}; border-radius: 3px; padding: 0 9px; }}")
            return (f"QPushButton {{ color: {C.TEXT_MED}; background: {C.PANEL2};"
                    f" border: 1px solid {C.BORDER}; border-radius: 3px; padding: 0 9px; }}"
                    f"QPushButton:hover {{ color: {C.PRI}; border: 1px solid {C.BORDER_B}; }}")
        self._con_tab_log.setStyleSheet(st(which == "log"))
        self._con_tab_chat.setStyleSheet(st(which == "chat"))

    def _build_input_row(self) -> QHBoxLayout:
        row = QHBoxLayout(); row.setSpacing(5)
        self._input = QLineEdit()
        self._input.setPlaceholderText("Type a command or question…")
        self._input.setFont(QFont("Courier New", 9))
        self._input.setFixedHeight(30)
        self._input.setStyleSheet(f"""
            QLineEdit {{
                background: #000d14; color: {C.WHITE};
                border: 1px solid {C.BORDER}; border-radius: 3px; padding: 3px 7px;
            }}
            QLineEdit:focus {{ border: 1px solid {C.PRI}; }}
        """)
        self._input.returnPressed.connect(self._send)
        row.addWidget(self._input)

        send = QPushButton("▸")
        send.setFixedSize(30, 30)
        send.setFont(QFont("Courier New", 11, QFont.Weight.Bold))
        send.setCursor(Qt.CursorShape.PointingHandCursor)
        send.setStyleSheet(f"""
            QPushButton {{
                background: {C.PANEL}; color: {C.PRI};
                border: 1px solid {C.PRI_DIM}; border-radius: 3px;
            }}
            QPushButton:hover {{ background: {C.PRI_GHO}; border: 1px solid {C.PRI}; }}
        """)
        send.clicked.connect(self._send)
        row.addWidget(send)
        return row

    def _build_footer(self) -> QWidget:
        w = QWidget()
        w.setFixedHeight(30)
        w.setStyleSheet(f"background: {C.DARK}; border-top: 1px solid {C.BORDER};")
        lay = QHBoxLayout(w); lay.setContentsMargins(12, 0, 12, 0); lay.setSpacing(7)

        # left: live status badges (updated via set_badge)
        self._badge_core   = QLabel("[ AI CORE: ACTIVE ]")
        self._badge_bridge = QLabel("[ SYS: READY ]")
        self._badge_model  = QLabel("[ MODEL: v4.2 ]")
        for b, col in ((self._badge_core, C.GREEN), (self._badge_bridge, C.GREEN),
                       (self._badge_model, C.PRI)):
            b.setFont(QFont("Courier New", 7, QFont.Weight.Bold))
            b.setStyleSheet(f"color: {col}; background: transparent; border: none; padding: 0 2px;")
            lay.addWidget(b)
        lay.addStretch()

        ver = QLabel("SYS: VERIFIED  //  0x7F8000FF  //  RUNNING")
        ver.setFont(QFont("Courier New", 7))
        ver.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
        lay.addWidget(ver)
        lay.addStretch()

        # right: mic toggle, fullscreen, settings
        self._mute_btn = QPushButton("🎙  MICROPHONE ACTIVE")
        self._mute_btn.setFixedHeight(22)
        self._mute_btn.setFont(QFont("Courier New", 7, QFont.Weight.Bold))
        self._mute_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._mute_btn.clicked.connect(self._toggle_mute)
        self._style_mute_btn()
        lay.addWidget(self._mute_btn)

        def _util(txt, slot):
            b = QPushButton(txt); b.setFixedHeight(22)
            b.setFont(QFont("Courier New", 7)); b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet(
                f"QPushButton {{ background: transparent; color: {C.TEXT_MED};"
                f" border: 1px solid {C.BORDER}; border-radius: 3px; padding: 0 8px; }}"
                f"QPushButton:hover {{ color: {C.PRI}; border: 1px solid {C.BORDER_B}; }}")
            b.clicked.connect(slot); lay.addWidget(b); return b
        _util("📱 PHONE", self._show_phone_dialog)
        _util("⛶ FULLSCREEN", self._toggle_fullscreen)
        _util("⚙ SETTINGS · API KEYS", lambda: self._show_setup(editing=True))
        return w

    def _on_file_selected(self, path: str):
        self._current_file = path
        p    = Path(path)
        cat  = _file_category(p)
        icon, _ = _FILE_ICONS.get(cat, _FILE_ICONS["unknown"])
        size = _fmt_size(p.stat().st_size)
        self._file_hint.setText(f"{icon}  {p.name}  ·  {size}  ·  Tell JARVIS what to do with it")
        self._log.append_log(f"FILE: {p.name} ({size}) loaded")
        if self.on_text_command:
            msg = (
                f"[FILE_UPLOADED] path={path} | name={p.name} | "
                f"type={p.suffix.lstrip('.')} | size={size} | "
                f"Briefly tell the user you can see the file '{p.name}' "
                f"({size}) has been uploaded and ask what they'd like to do with it."
            )
            threading.Thread(target=self.on_text_command, args=(msg,), daemon=True).start()

    def _toggle_mute(self):
        self._muted = not self._muted
        self.hud.muted = self._muted
        self._style_mute_btn()
        if self._muted:
            self._apply_state("MUTED")
            self._log.append_log("SYS: Microphone muted.")
        else:
            self._apply_state("LISTENING")
            self._log.append_log("SYS: Microphone active.")

    def _style_mute_btn(self):
        if self._muted:
            self._mute_btn.setText("🔇  MICROPHONE MUTED")
            self._mute_btn.setStyleSheet(f"""
                QPushButton {{
                    background: #140006; color: {C.MUTED_C};
                    border: 1px solid {C.MUTED_C}; border-radius: 3px;
                }}
            """)
        else:
            self._mute_btn.setText("🎙  MICROPHONE ACTIVE")
            self._mute_btn.setStyleSheet(f"""
                QPushButton {{
                    background: #00140a; color: {C.GREEN};
                    border: 1px solid {C.GREEN}; border-radius: 3px;
                }}
                QPushButton:hover {{ background: #001f10; }}
            """)

    def _send(self):
        txt = self._input.text().strip()
        if not txt: return
        self._input.clear()
        self._on_log(f"You: {txt}")
        if self.on_text_command:
            threading.Thread(target=self.on_text_command, args=(txt,), daemon=True).start()

    # ── suggestion / offer card ──

    def _show_offer(self, title: str, text: str):
        self._offer_title.setText(f"💡 {title}")
        self._offer_text.setText(text)
        self._offer_card.show()
        self._offer_tmr.start(180_000)       # auto-hide after 3 minutes

    def _hide_offer(self):
        self._offer_tmr.stop()
        self._offer_card.hide()

    def _answer_offer(self, answer: str):
        self._hide_offer()
        self._on_log(f"You: {answer}")
        if self.on_text_command:
            threading.Thread(target=self.on_text_command, args=(answer,),
                             daemon=True).start()

    # ── interview copilot window ──

    def _interview_ctl(self, cmd: str):
        if cmd == "open":
            if self._iv_win is None:
                self._iv_win = InterviewWindow()
            self._iv_win.show()
            self._iv_win.raise_()
        elif cmd == "close" and self._iv_win is not None:
            self._iv_win.hide()

    def _interview_add(self, kind: str, text: str):
        if self._iv_win is not None:
            self._iv_win.add(kind, text)

    def _show_region_selector(self):
        cb, self._region_cb = self._region_cb, None
        self._region_win = RegionSelector(cb or (lambda r: None))
        self._region_win.show()
        self._region_win.raise_()
        self._region_win.activateWindow()
        _macos_float_everywhere(self._region_win)   # visible on every Space

    def _apply_state(self, state: str):
        self.hud.state    = state
        self.hud.speaking = (state == "SPEAKING")
        self._jarvis_speaking = (state == "SPEAKING")

    def _apply_level(self, level: float):
        self._real_level   = level
        self._real_level_t = time.monotonic()
        try:
            self.hud.set_level(level)
        except Exception:
            pass

    def _music_pulse(self):
        """Drive the reactor "ball". Priority: real captured OUTPUT (music or
        Jarvis's voice via BlackHole) → your mic voice → Jarvis-speaking fallback
        bob (only when there's no loopback capture) → settle to calm."""
        now = time.monotonic()

        # real captured output (music + Jarvis's own voice) drives it directly
        if (now - self._out_level_t < 0.3) and self._out_level > 0.02:
            try:
                self.hud.set_level(min(1.0, self._out_level))
            except Exception:
                pass
            return

        # your real voice (mic) drives it if heard very recently
        if (now - self._real_level_t < 0.4) and self._real_level > 0.05:
            return

        # fallback (no BlackHole capture): bob while Jarvis is speaking
        if getattr(self, "_jarvis_speaking", False):
            self._music_phase += 0.5
            p = self._music_phase
            lvl = (0.35 + 0.40 * abs(math.sin(p))) * (0.55 + 0.45 * abs(math.sin(p * 2.9)))
            lvl += random.uniform(-0.05, 0.08)
            try:
                self.hud.set_level(max(0.1, min(1.0, lvl)))
            except Exception:
                pass
            return

        # idle → let the core settle down
        try:
            self.hud.set_level(0.0)
        except Exception:
            pass

    def _apply_audio(self, waveform, spectrum):
        try:
            self._sysviz.set_audio(waveform, spectrum)
        except Exception:
            pass

    def _apply_output_audio(self, waveform, level):
        """Real captured system-output audio (BlackHole) → AUDIO OUT graph +
        reactor ball (so music and Jarvis's own voice drive the core for real)."""
        self._out_level   = max(0.0, min(1.0, float(level)))
        self._out_level_t = time.monotonic()
        try:
            self._sysviz.set_output_audio(waveform)
        except Exception:
            pass

    def _apply_phone_url(self, url: str):
        self._phone_url = url or ""

    def _show_phone_dialog(self):
        """Show the phone pairing QR + URL (scan to talk to Jarvis from your phone)."""
        from PyQt6.QtWidgets import QDialog
        url = getattr(self, "_phone_url", "")
        if not url:                      # ask the bridge directly if not pushed yet
            try:
                from actions.phone_bridge import phone_url as _pu
                url = _pu()
            except Exception:
                url = ""
        dlg = QDialog(self)
        dlg.setWindowTitle("Phone link")
        dlg.setStyleSheet(f"QDialog {{ background: {C.PANEL}; }} QLabel {{ color: {C.TEXT}; }}")
        v = QVBoxLayout(dlg); v.setContentsMargins(18, 16, 18, 16); v.setSpacing(10)

        hdr = QLabel("📱  TALK TO JARVIS FROM YOUR PHONE")
        hdr.setFont(QFont("Courier New", 10, QFont.Weight.Bold))
        hdr.setStyleSheet(f"color: {C.PRI}; background: transparent;")
        v.addWidget(hdr)

        if not url:
            msg = QLabel("Phone link isn't ready yet — start the full app (not offscreen),\n"
                         "connect your phone to the same Wi-Fi, and reopen this.")
            msg.setFont(QFont("Courier New", 9))
            msg.setStyleSheet(f"color: {C.TEXT_MED}; background: transparent;")
            v.addWidget(msg)
        else:
            # QR (segno → PNG → QPixmap); falls back to URL text if segno is missing.
            # Plain BLACK-on-WHITE with a proper quiet zone — colored/inverted QRs
            # fail on most phone cameras.
            qr_shown = False
            try:
                import io, segno
                buf = io.BytesIO()
                segno.make(url, error="m").save(buf, kind="png", scale=10, border=4,
                                                dark="#000000", light="#ffffff")
                pix = QPixmap()
                if pix.loadFromData(buf.getvalue()):
                    lbl = QLabel(); lbl.setPixmap(pix)
                    lbl.setFixedSize(pix.width(), pix.height())
                    lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                    lbl.setStyleSheet("background: #ffffff; padding: 0;")
                    v.addWidget(lbl, alignment=Qt.AlignmentFlag.AlignCenter)
                    qr_shown = True
            except Exception as e:
                print(f"[UI] QR render failed: {e}")
            tip = QLabel("Scan with your phone camera (same Wi-Fi)," if qr_shown
                         else "Open this on your phone (same Wi-Fi):")
            tip.setFont(QFont("Courier New", 8))
            tip.setStyleSheet(f"color: {C.TEXT_MED}; background: transparent;")
            tip.setAlignment(Qt.AlignmentFlag.AlignCenter)
            v.addWidget(tip)
            link = QLabel(url)
            link.setFont(QFont("Courier New", 8))
            link.setStyleSheet(f"color: {C.PRI_DIM}; background: {C.BG};"
                               f" border: 1px solid {C.BORDER}; border-radius: 4px; padding: 6px;")
            link.setWordWrap(True)
            link.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            v.addWidget(link)
            warn = QLabel("Anyone with this link on your network can control this Mac — "
                          "keep it private.")
            warn.setFont(QFont("Courier New", 7)); warn.setWordWrap(True)
            warn.setStyleSheet(f"color: {C.ACC}; background: transparent;")
            v.addWidget(warn)

        close = QPushButton("CLOSE")
        close.setFixedHeight(28); close.setFont(QFont("Courier New", 8))
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.setStyleSheet(
            f"QPushButton {{ background: {C.PRI_DIM}; color: {C.WHITE}; border: 1px solid {C.PRI};"
            f" border-radius: 4px; padding: 0 16px; }} QPushButton:hover {{ background: {C.PRI}; }}")
        close.clicked.connect(dlg.accept)
        v.addWidget(close, alignment=Qt.AlignmentFlag.AlignRight)
        dlg.exec()

    def _check_config(self) -> bool:
        if not API_FILE.exists(): return False
        try:
            d = json.loads(API_FILE.read_text(encoding="utf-8"))
            return (bool(d.get("gemini_api_key")) and
                    bool(d.get("openrouter_api_key")) and
                    bool(d.get("os_system")))
        except Exception:
            return False

    def _show_setup(self, editing: bool = False):
        ov = SetupOverlay(self.centralWidget(), editing=editing)
        cw = self.centralWidget()
        ow, oh = 460, 430
        ov.setGeometry(
            (cw.width()  - ow) // 2,
            (cw.height() - oh) // 2,
            ow, oh,
        )
        ov.done.connect(self._on_setup_done)
        ov.show()
        self._overlay = ov

    # Change signature:
    def _on_setup_done(self, key: str, or_key: str, os_name: str):
        os.makedirs(CONFIG_DIR, exist_ok=True)
        data = {}
        if API_FILE.exists():
            try:
                data = json.loads(API_FILE.read_text(encoding="utf-8"))
            except Exception:
                data = {}
        if key:
            data["gemini_api_key"] = key          # keep existing if field left blank
        if or_key:
            data["openrouter_api_key"] = or_key
        data["os_system"] = os_name
        API_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")
        self._ready = True
        if self._overlay:
            self._overlay.hide()
            self._overlay = None
        self._apply_state("LISTENING")
        self._log.append_log(f"SYS: Initialised. OS={os_name.upper()}. JARVIS online.")

class _RootShim:
    def __init__(self, app: QApplication):
        self._app = app
    def mainloop(self):
        self._app.exec()
    def protocol(self, *_):
        pass


class JarvisUI:
    def __init__(self, face_path: str, size=None):
        # Required for the embedded WebEngine reactor to share GL context —
        # must be set before QApplication is constructed.
        if _HAS_WEBENGINE and QApplication.instance() is None:
            try:
                QApplication.setAttribute(
                    Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True)
            except Exception:
                pass
        self._app = QApplication.instance() or QApplication(sys.argv)
        self._app.setStyle("Fusion")
        self._win = MainWindow(face_path)
        self._win.show()
        self.root = _RootShim(self._app)

    @property
    def muted(self) -> bool:
        if not self._alive():
            return False
        try:
            return self._win._muted
        except RuntimeError:
            return False

    @muted.setter
    def muted(self, v: bool):
        if not self._alive():
            return
        try:
            if v != self._win._muted:
                self._win._toggle_mute()
        except RuntimeError:
            pass

    @property
    def silent(self) -> bool:
        """SILENT MODE — when True the live session suppresses JARVIS's voice."""
        if not self._alive():
            return False
        try:
            return bool(self._win._silent)
        except RuntimeError:
            return False

    @property
    def current_file(self) -> str | None:
        if not self._alive():
            return None
        try:
            return self._win._drop_zone.current_file()
        except RuntimeError:
            return None

    @property
    def on_text_command(self):
        return self._win.on_text_command

    @on_text_command.setter
    def on_text_command(self, cb):
        self._win.on_text_command = cb

    @property
    def on_hotkey(self):
        return self._win.on_hotkey

    @on_hotkey.setter
    def on_hotkey(self, cb):
        """Callback fired when the global summon hotkey (⌃⌥J) is pressed."""
        self._win.on_hotkey = cb

    def _alive(self) -> bool:
        """False once the Qt window is destroyed (e.g. Jarvis is closing)."""
        win = getattr(self, "_win", None)
        if win is None:
            return False
        if sip is not None:
            try:
                return not sip.isdeleted(win)
            except Exception:
                return False
        return True

    def _emit(self, signame: str, *args):
        """Emit a MainWindow signal safely. No-op if the window is gone, so the
        background async loop can't crash with 'wrapped C/C++ object of type
        MainWindow has been deleted' while Jarvis is shutting down."""
        if not self._alive():
            return
        try:
            getattr(self._win, signame).emit(*args)
        except RuntimeError:
            pass   # window torn down mid-call during shutdown

    def set_state(self, state: str):
        self._emit("_state_sig", state)

    def set_level(self, level: float):
        """Thread-safe: live audio level 0..1 → reactor core pulses with it."""
        self._emit("_level_sig", float(level))

    def set_audio(self, waveform, spectrum):
        """Thread-safe: real mic waveform + FFT spectrum → MIC IN graph."""
        self._emit("_audio_sig", waveform, spectrum)

    def set_phone_url(self, url: str):
        """Thread-safe: phone-bridge URL → HUD (shown as a QR in the 📱 PHONE dialog)."""
        self._emit("_phone_sig", str(url))

    def set_output_audio(self, waveform, level):
        """Thread-safe: real captured system-OUTPUT waveform + level (BlackHole)
        → AUDIO OUT graph + reactor core."""
        self._emit("_outaud_sig", waveform, float(level))

    def write_log(self, text: str):
        self._emit("_log_sig", text)

    def log_tool(self, tool: str, ok: bool, detail: str = ""):
        """Thread-safe: record a per-tool result (✓/✗) in the activity log and,
        on failure, surface the ↻ RETRY LAST button."""
        self._emit("_tool_sig", str(tool), bool(ok), str(detail)[:80])

    def set_badge(self, which: str, text: str, color: str = "#00ff88"):
        """Thread-safe badge update: which in {'core', 'bridge', 'model'}."""
        self._emit("_badge_sig", which, text, color)

    def show_offer(self, title: str, text: str):
        """Thread-safe: show a suggestion card with YES/NO in the right panel."""
        self._emit("_offer_sig", title, text)

    def hide_offer(self):
        self._emit("_offer_hide")

    # ── interview copilot window (thread-safe) ──

    def interview_open(self):
        self._emit("_iv_ctl", "open")

    def interview_close(self):
        self._emit("_iv_ctl", "close")

    def interview_add(self, kind: str, text: str):
        """kind: speech | trans | answer | sys"""
        self._emit("_iv_sig", kind, text)

    def select_region(self, on_done):
        """Thread-safe: fullscreen drag-select. on_done((x,y,w,h) | None)
        is called off the UI thread."""
        if not self._alive():
            return
        self._win._region_cb = on_done
        self._emit("_region_sig")

    # ── radial option picker (gesture / mouse driven) ──
    def show_option_picker(self, title: str, options: list, on_done):
        """on_done(choice | None) is called off the UI thread."""
        if not self._alive():
            return
        self._win._picker_cb = on_done
        self._emit("_picker_sig", title, list(options))

    def picker_visible(self) -> bool:
        if not self._alive():
            return False
        try:
            return self._win._picker.isVisible()
        except RuntimeError:
            return False

    def picker_move(self, delta: int = 1):
        self._win._picker_ctl.emit("move", delta)

    def picker_select(self):
        self._win._picker_ctl.emit("choose", 0)

    def picker_cancel(self):
        self._win._picker_ctl.emit("cancel", 0)

    def wait_for_api_key(self):
        while not self._win._ready:
            time.sleep(0.1)

    def start_speaking(self):
        self.set_state("SPEAKING")

    def stop_speaking(self):
        if not self.muted:
            self.set_state("LISTENING")