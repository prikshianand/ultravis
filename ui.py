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

if platform.system() == "Windows":
    _WIN_HIDE: dict = {"creationflags": subprocess.CREATE_NO_WINDOW}
else:
    _WIN_HIDE: dict = {}

# Silence Qt's verbose ffmpeg stream banner (which includes signed stream URLs).
os.environ.setdefault("QT_LOGGING_RULES", "qt.multimedia.*=false")

from PyQt6.QtCore import (
    QEasingCurve, QLineF, QMimeData, QObject, QParallelAnimationGroup, QPoint,
    QPointF, QPropertyAnimation, QRect, QRectF, QSize, QSizeF, Qt, QTimer,
    QUrl, pyqtSignal,
)
from PyQt6.QtGui import (
    QBrush, QColor, QConicalGradient, QDragEnterEvent, QDropEvent, QFont,
    QFontDatabase, QKeySequence, QLinearGradient, QPainter, QPainterPath,
    QPen, QPixmap, QRadialGradient, QShortcut,
)
# Mark LV: Video playback for the HUD (part of PyQt6, graceful if plugins absent).
try:
    from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer
    from PyQt6.QtMultimediaWidgets import QGraphicsVideoItem
    HAVE_VIDEO = True
except Exception as _e:            # noqa: BLE001 - reported, never fatal
    QAudioOutput = QMediaPlayer = QGraphicsVideoItem = None
    HAVE_VIDEO = False
    print(f"[Video] playback unavailable ({_e}) — the HUD will not show video.")

from PyQt6.QtWidgets import (
    QApplication, QComboBox, QDialog, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QMainWindow, QPushButton, QScrollArea, QScrollBar, QSizePolicy, QSplitter,
    QGraphicsScene, QGraphicsView,
    QStackedWidget, QTextEdit, QVBoxLayout, QWidget, QProgressBar, QSlider,
)

try:
    from core.avatar import HoloAvatar
except Exception:      # pragma: no cover — HUD must never die over cosmetics
    HoloAvatar = None

try:
    from core.gesture_tracker import GestureTracker
except Exception:
    GestureTracker = None

try:
    from core.gesture_hud import GestureHUDWindow
except Exception:
    GestureHUDWindow = None

try:
    from core.voice_box import VoiceRecognitionBox
    from core.speaker_verify import is_enrolled_for_this_pc as _voice_enrolled_this_pc
except Exception:
    VoiceRecognitionBox = None
    _voice_enrolled_this_pc = lambda: True

try:
    from core.emergency_access import (
        emergency_manager as _emergency_manager,
        is_gmail_configured as _emergency_gmail_configured,
        is_password_configured as _emergency_pw_configured,
    )
    from core.emergency_dialogs import (
        ChangeGmailDialog,
        ChangePasswordDialog,
        ChangePhoneDialog,
        EmergencyAccessDialog,
        EmergencySetupDialog,
        GmailSetupDialog,
    )
except Exception:
    _emergency_manager = None
    _emergency_gmail_configured = lambda: True
    _emergency_pw_configured = lambda: True
    ChangeGmailDialog = None
    ChangePasswordDialog = None
    ChangePhoneDialog = None
    EmergencyAccessDialog = None
    EmergencySetupDialog = None
    GmailSetupDialog = None


def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent

BASE_DIR   = _base_dir()
CONFIG_DIR = BASE_DIR / "config"
API_FILE   = CONFIG_DIR / "api_keys.json"


def _read_full_config() -> dict:
    """Read api_keys.json config dict. Returns {} on any error."""
    try:
        return json.loads(API_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _read_build_meta() -> dict:
    """Read build-meta.json bundled alongside the executable or repo root."""
    candidates = [BASE_DIR / "build-meta.json"]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "build-meta.json")
    for p in candidates:
        try:
            if p.exists():
                return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


# Single source of truth for the release name — the window title, the header
# badge and the readme must never disagree again.
# ULTRAVIS is the product identity shown in the desktop HUD. The name remains
# editable in Settings, while new installations use ULTRAVIS by default.
APP_VERSION  = "ULTRAVIS"
APP_PROTOCOL = "UV-01"

_DEFAULT_W, _DEFAULT_H = 1360, 820
_MIN_W,     _MIN_H     = 1040, 680
_LEFT_W  = 268
_RIGHT_W = 336

_OS = platform.system()  # "Windows" | "Darwin" | "Linux"


class C:
    # Deep slate-navy, electric cyan, emerald mint & crimson coral tactical HUD palette
    BG        = "#081018"
    PANEL     = "#0a1622"
    PANEL2    = "#0c1824"
    BORDER    = "#16384A"
    BORDER_B  = "#00b8cc"
    BORDER_A  = "#1c4a62"
    PRI       = "#00F0FF"
    PRI_DIM   = "#0099aa"
    PRI_GHO   = "#082936"
    ACC       = "#00E699"
    ACC2      = "#f59e0b"
    GREEN     = "#00E699"
    GREEN_D   = "#009966"
    RED       = "#FF3B5C"
    MUTED_C   = "#FF3B5C"
    TEXT      = "#dcf4fa"
    TEXT_DIM  = "#5a7f94"
    TEXT_MED  = "#8FB8CC"
    WHITE     = "#f0fbff"
    DARK      = "#060d14"
    BAR_BG    = "#0d2230"


def _display_font(size: int, bold: bool = True, spacing: float = 1.2) -> QFont:
    """Sharp geometric display font for ULTRAVIS header and module titles."""
    family = "Bahnschrift" if _OS == "Windows" else "Segoe UI"
    f = QFont(family, size, QFont.Weight.Bold if bold else QFont.Weight.DemiBold)
    f.setStyleHint(QFont.StyleHint.SansSerif)
    if spacing:
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing)
    return f


def _mono_font(size: int, bold: bool = False) -> QFont:
    """Tabular monospace font so live telemetry, clocks, and logs never jitter."""
    family = "Consolas" if _OS == "Windows" else "Courier New"
    f = QFont(family, size, QFont.Weight.Bold if bold else QFont.Weight.Normal)
    f.setStyleHint(QFont.StyleHint.Monospace)
    f.setFixedPitch(True)
    return f


# Rounded corners for every painted module frame (matches translucent tactical card look).
PANEL_RADIUS = 10.0


def _draw_panel_frame(p: QPainter, r: QRectF, fill: QColor | None = None,
                      border: QColor | None = None, radius: float = PANEL_RADIUS) -> None:
    """Fill and stroke a translucent dark navy card frame with 10px rounded corners."""
    fill = fill if fill is not None else QColor(12, 24, 36, 217)
    border = border if border is not None else qcol(C.BORDER)
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(fill))
    p.drawRoundedRect(r, radius, radius)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(border, 1))
    p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
    p.restore()


def _draw_corner_brackets(p: QPainter, r: QRectF, color: QColor, size: float = 5.0, width: float = 1.2) -> None:
    """Draw crisp 1px-aligned tactical corner brackets around a module frame."""
    p.save()
    p.setPen(QPen(color, width))
    p.drawLine(QPointF(r.left(), r.top() + size), QPointF(r.left(), r.top()))
    p.drawLine(QPointF(r.left(), r.top()), QPointF(r.left() + size, r.top()))
    p.drawLine(QPointF(r.right() - size, r.top()), QPointF(r.right(), r.top()))
    p.drawLine(QPointF(r.right(), r.top()), QPointF(r.right(), r.top() + size))
    p.drawLine(QPointF(r.left(), r.bottom() - size), QPointF(r.left(), r.bottom()))
    p.drawLine(QPointF(r.left(), r.bottom()), QPointF(r.left() + size, r.bottom()))
    p.drawLine(QPointF(r.right() - size, r.bottom()), QPointF(r.right(), r.bottom()))
    p.drawLine(QPointF(r.right(), r.bottom()), QPointF(r.right(), r.bottom() - size))
    p.restore()


# Keys tied to the accent colour — status colours (ACC, GREEN, RED…) stay fixed
_HUE_LINKED = (
    "BG", "PANEL", "PANEL2", "BORDER", "BORDER_B", "BORDER_A",
    "PRI", "PRI_DIM", "PRI_GHO", "TEXT", "TEXT_DIM", "TEXT_MED",
    "WHITE", "DARK", "BAR_BG",
)
_PALETTE_DEFAULTS: dict[str, str] = {k: getattr(C, k) for k in _HUE_LINKED}

DEFAULT_UI_COLOR = _PALETTE_DEFAULTS["PRI"]

# Dedicated electric neon-red palette for Spider Mode (distinct hex per key for lossless round-trip)
_SPIDER_PALETTE: dict[str, str] = {
    "BG":       "#050102",
    "PANEL":    "#0c0204",
    "PANEL2":   "#140307",
    "BORDER":   "#4a0614",
    "BORDER_B": "#ff1a47",
    "BORDER_A": "#9e0423",
    "PRI":      "#ff073a",
    "PRI_DIM":  "#a80024",
    "PRI_GHO":  "#2b040c",
    "ACC":      "#ff2452",
    "ACC2":     "#ff453a",
    "GREEN":    "#ff0038",
    "GREEN_D":  "#b30028",
    "RED":      "#ff1744",
    "MUTED_C":  "#ff6b81",
    "TEXT":     "#ffd6de",
    "TEXT_DIM": "#a64458",
    "TEXT_MED": "#e37289",
    "WHITE":    "#fff0f3",
    "DARK":     "#040102",
    "BAR_BG":   "#1f0409",
}
_ALL_COLOR_KEYS = tuple(_SPIDER_PALETTE.keys())


def snapshot_full_palette() -> dict[str, str]:
    """Snapshot every colour attribute on class C."""
    return {k: getattr(C, k) for k in _ALL_COLOR_KEYS}


def apply_full_palette(palette: dict[str, str]) -> None:
    """Apply an explicit colour dict directly onto class C."""
    for k, v in palette.items():
        if hasattr(C, k):
            setattr(C, k, v)


def apply_ui_accent(accent_hex: str) -> bool:
    """
    Re-derives the whole teal-family palette from the chosen accent colour
    (hue shift — brightness/saturation ratios are preserved, design stays intact).
    Painted elements (HUD, waveform, metrics) pick up the new colour on the next
    frame; stylesheet-based panels pick it up when they are rebuilt.
    """
    import colorsys

    accent_hex = (accent_hex or "").strip().lower()
    if not (accent_hex.startswith("#") and len(accent_hex) == 7):
        return False
    try:
        int(accent_hex[1:], 16)
    except ValueError:
        return False

    def _hsv(h: str) -> tuple[float, float, float]:
        r = int(h[1:3], 16) / 255
        g = int(h[3:5], 16) / 255
        b = int(h[5:7], 16) / 255
        return colorsys.rgb_to_hsv(r, g, b)

    base_h            = _hsv(_PALETTE_DEFAULTS["PRI"])[0]
    acc_h, acc_s, _av = _hsv(accent_hex)
    dh   = acc_h - base_h
    grey = acc_s < 0.08   # near-grey accent → the whole theme is desaturated

    for key, hex0 in _PALETTE_DEFAULTS.items():
        h, s, v = _hsv(hex0)
        if grey:
            s *= 0.15
        r, g, b = colorsys.hsv_to_rgb((h + dh) % 1.0, s, v)
        setattr(C, key, "#{:02x}{:02x}{:02x}".format(
            int(r * 255 + 0.5), int(g * 255 + 0.5), int(b * 255 + 0.5)))
    return True


def current_palette() -> dict[str, str]:
    """A snapshot of the accent-linked colours currently on class C."""
    return {k: getattr(C, k) for k in _HUE_LINKED}


def retheme_all_widgets(old: dict[str, str], new: dict[str, str]) -> None:
    """
    LIVE full theme change. Replaces the old palette colours with the new ones
    in EVERY widget's stylesheet across the app and repaints them. This way the
    colour change applies INSTANTLY across the whole interface — panels, buttons,
    borders included — not just the painted elements. No restart needed.
    """
    mapping = {old[k].lower(): new[k].lower()
               for k in old if old[k].lower() != new.get(k, old[k]).lower()}
    if not mapping:
        return
    # Also swap hardcoded dark-green / teal hover & background hexes so no
    # stray green button/hover tints survive in Spider Mode (and restore cleanly).
    is_entering_red = new.get("PRI", "").lower() == _SPIDER_PALETTE["PRI"].lower()
    extra_pairs = (
        ("#001a08", "#1c0207"),
        ("#001a0d", "#1c0207"),
        ("#002010", "#29040b"),
        ("#081d16", "#240309"),
        ("#0a2e20", "#3d0611"),
        ("#0c3525", "#3d0611"),
    )
    if is_entering_red:
        for g_hex, r_hex in extra_pairs:
            mapping.setdefault(g_hex, r_hex)
    else:
        for g_hex, r_hex in extra_pairs:
            mapping.setdefault(r_hex, g_hex)
    # Build case-insensitive regex for single-pass safe replacement (prevents cascading)
    pat = re.compile("|".join(re.escape(k) for k in mapping), re.IGNORECASE)
    app = QApplication.instance()
    if app is None:
        return
    for w in app.allWidgets():
        try:
            ss = w.styleSheet()
            if ss:
                s2 = pat.sub(lambda m: mapping[m.group(0).lower()], ss)
                if s2 != ss:
                    w.setStyleSheet(s2)
            w.update()
        except Exception:
            pass


def qcol(h: str, a: int = 255) -> QColor:
    c = QColor(h); c.setAlpha(a); return c


def _play_jarvis_hologram_sound():
    """Synthesize and play an instant JARVIS holographic sci-fi opening sweep."""
    def _synth():
        try:
            if _OS == "Windows":
                import winsound
                import struct
                import math
                sr = 22050
                duration = 0.22
                n_samples = int(sr * duration)
                data = bytearray()
                for i in range(n_samples):
                    t = i / sr
                    f1 = 520 + 820 * (t / duration) ** 1.5
                    f2 = 1040 + 1300 * (t / duration) ** 1.2
                    env = (1.0 - (t / duration) ** 1.8) * min(1.0, t / 0.012)
                    val = 0.55 * math.sin(2 * math.pi * f1 * t) + 0.45 * math.sin(2 * math.pi * f2 * t)
                    sample = int(max(-32767, min(32767, val * env * 22000)))
                    data.extend(struct.pack('<h', sample))
                header = struct.pack(
                    '<4sI4s4sIHHIIHH4sI',
                    b'RIFF', 36 + len(data), b'WAVE',
                    b'fmt ', 16, 1, 1, sr, sr * 2, 2, 16,
                    b'data', len(data)
                )
                winsound.PlaySound(header + bytes(data), winsound.SND_MEMORY | winsound.SND_ASYNC)
        except Exception:
            pass
    threading.Thread(target=_synth, daemon=True, name="jarvis-holo-sound").start()


def _play_jarvis_transition_sound():
    """Synthesize and play an epic JARVIS holographic fullscreen transition sweep & chime."""
    def _synth():
        try:
            if _OS == "Windows":
                import winsound
                import struct
                import math
                sr = 22050
                duration = 0.36
                n_samples = int(sr * duration)
                data = bytearray()
                for i in range(n_samples):
                    t = i / sr
                    # Ascending sci-fi power chord transition
                    f1 = 440 + 880 * math.sqrt(t / duration)
                    f2 = 880 + 1320 * (t / duration) ** 1.3
                    f3 = 1760 + 440 * math.sin(t * 30.0)
                    env = (1.0 - (t / duration) ** 1.4) * min(1.0, t / 0.008)
                    val = 0.40 * math.sin(2 * math.pi * f1 * t) + 0.35 * math.sin(2 * math.pi * f2 * t) + 0.25 * math.sin(2 * math.pi * f3 * t)
                    sample = int(max(-32767, min(32767, val * env * 24000)))
                    data.extend(struct.pack('<h', sample))
                header = struct.pack(
                    '<4sI4s4sIHHIIHH4sI',
                    b'RIFF', 36 + len(data), b'WAVE',
                    b'fmt ', 16, 1, 1, sr, sr * 2, 2, 16,
                    b'data', len(data)
                )
                winsound.PlaySound(header + bytes(data), winsound.SND_MEMORY | winsound.SND_ASYNC)
        except Exception:
            pass
    threading.Thread(target=_synth, daemon=True, name="jarvis-trans-sound").start()



# ── Windows GPU via NVML DLL (no subprocess, no console window) ──────────────
_nvml_lib: object = None   # cached ctypes DLL
_nvml_ok:  object = None   # None=untested, True=works, False=unavailable


def _nvml_gpu_windows() -> float:
    """Return NVIDIA GPU utilisation % using nvml.dll directly — zero subprocess."""
    global _nvml_lib, _nvml_ok
    if _nvml_ok is False:
        return -1.0
    try:
        import ctypes

        class _Util(ctypes.Structure):
            _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]

        if _nvml_lib is None:
            for dll_name in ("nvml", r"C:\Windows\System32\nvml.dll"):
                try:
                    lib = ctypes.WinDLL(dll_name)
                    lib.nvmlInit_v2()
                    _nvml_lib = lib
                    break
                except Exception:
                    continue

        if _nvml_lib is None:
            import pynvml  # type: ignore
            pynvml.nvmlInit()
            h = pynvml.nvmlDeviceGetHandleByIndex(0)
            _nvml_ok = True
            return float(pynvml.nvmlDeviceGetUtilizationRates(h).gpu)

        dev = ctypes.c_void_p()
        _nvml_lib.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(dev))
        util = _Util()
        _nvml_lib.nvmlDeviceGetUtilizationRates(dev, ctypes.byref(util))
        _nvml_ok = True
        return float(util.gpu)
    except Exception:
        _nvml_ok = False
        return -1.0


def _nvml_temp_windows() -> float:
    """Return NVIDIA GPU core temperature (°C) via nvml.dll — zero subprocess."""
    global _nvml_lib, _nvml_ok
    if _nvml_ok is False:
        return -1.0
    try:
        import ctypes
        if _nvml_lib is None:
            for dll_name in ("nvml", r"C:\Windows\System32\nvml.dll"):
                try:
                    lib = ctypes.WinDLL(dll_name)
                    lib.nvmlInit_v2()
                    _nvml_lib = lib
                    break
                except Exception:
                    continue
        if _nvml_lib is None:
            import pynvml  # type: ignore
            pynvml.nvmlInit()
            h = pynvml.nvmlDeviceGetHandleByIndex(0)
            _nvml_ok = True
            return float(pynvml.nvmlDeviceGetTemperature(h, 0))
        dev = ctypes.c_void_p()
        _nvml_lib.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(dev))
        temp = ctypes.c_uint()
        if _nvml_lib.nvmlDeviceGetTemperature(dev, 0, ctypes.byref(temp)) == 0:
            _nvml_ok = True
            val = float(temp.value)
            return val if 5.0 <= val <= 125.0 else -1.0
    except Exception:
        pass
    return -1.0


class _SysMetrics:
    """OS telemetry adapter used by the HUD.

    This is intentionally the only place that reads psutil/NVML/WMI.  Widgets
    consume immutable snapshots, which keeps painting independent of the OS
    probes and makes it straightforward to replace this adapter with a remote
    backend feed later.
    """
    def __init__(self):
        self.cpu  = 0.0
        self.mem  = 0.0
        self.net  = 0.0   
        self.gpu  = -1.0  
        self.tmp  = -1.0  
        self.connections = -1
        self.interfaces = -1
        self.link_percent = -1.0
        self.peers: tuple[str, ...] = ()
        self._lock = threading.Lock()
        self._last_net = psutil.net_io_counters()
        self._last_net_t = time.time()
        self._running = True
        # Probe caches — GPU (NVML) and temperature (WMI) are the expensive
        # queries; initialise their handles once and reuse them instead of
        # rebuilding a connection on every poll.
        self._slow_tick = 0
        self._pynvml    = None         # cached pynvml module + device handle
        self._pynvml_h  = None
        self._pynvml_ok = None         # None=untested, False=unavailable here
        self._nv_unix   = None         # cached (lib, dev) for Linux/macOS NVML
        self._wmi_conn      = None     # cached root/wmi connection
        self._wmi_ok        = None
        self._wmi_cimv2     = None     # cached root/cimv2 connection (no admin needed)
        self._wmi_cimv2_ok  = None
        self._wmi_hwm       = None     # cached LibreHardwareMonitor/OpenHardwareMonitor
        self._wmi_hwm_ok    = None
        t = threading.Thread(target=self._loop, daemon=True)
        t.start()

    def _loop(self):
        if _OS == "Windows":
            try:
                import pythoncom  # type: ignore
                pythoncom.CoInitialize()
            except Exception:
                pass
        while self._running:
            try:
                self._update()
            except Exception:
                pass
            # Fast values drive the HUD at 2 Hz.  The expensive probes below
            # remain deliberately slower, so telemetry never competes with
            # speech recognition or tool execution.
            time.sleep(0.5)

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

        # GPU & temperature refresh every ~2 s (4 ticks); socket table every ~6 s.
        self._slow_tick = (self._slow_tick + 1) % 12
        if self._slow_tick in (1, 5, 9):
            gpu = self._get_gpu()
            tmp = self._get_temp()
        else:
            gpu = self.gpu
            tmp = self.tmp

        if self._slow_tick == 1:
            connections, interfaces, link_percent, peers = self._get_network_status()
        else:
            connections = self.connections
            interfaces = self.interfaces
            link_percent = self.link_percent
            peers = self.peers

        with self._lock:
            self.cpu = cpu
            self.mem = mem
            self.net = net
            self.gpu = gpu
            self.tmp = tmp
            self.connections = connections
            self.interfaces = interfaces
            self.link_percent = link_percent
            self.peers = peers

    @staticmethod
    def _get_network_status() -> tuple[int, int, float, tuple[str, ...]]:
        """Return actual TCP sessions, interfaces, and anonymised peer labels.

        A platform may deny socket-table inspection; that is represented as
        -1 rather than invented data and the HUD labels it as unavailable.
        """
        try:
            stats = psutil.net_if_stats()
            physical = [s for name, s in stats.items()
                        if not name.lower().startswith(("lo", "loopback"))]
            up = sum(1 for s in physical if s.isup)
            total = len(physical)
            link = (100.0 * up / total) if total else -1.0
        except Exception:
            up, link = -1, -1.0
        try:
            live = [c for c in psutil.net_connections(kind="tcp")
                    if c.status == psutil.CONN_ESTABLISHED and c.raddr]
            active = len(live)
            # Peer labels are derived from sockets, not decorative map nodes.
            # Keep only a small unique sample so the UI never exposes ports.
            peers = tuple(dict.fromkeys(str(c.raddr.ip) for c in live))[:6]
        except Exception:
            active = -1
            peers = ()
        return active, up, link, peers

    def _get_gpu(self) -> float:
        # pynvml — subprocess-free; initialise once and reuse the handle.
        # Re-initialising NVML on every poll is slow, so cache it and stop
        # retrying pynvml entirely once it proves unavailable here.
        if self._pynvml_ok is not False:
            try:
                if self._pynvml_h is None:
                    import pynvml  # type: ignore
                    pynvml.nvmlInit()
                    self._pynvml    = pynvml
                    self._pynvml_h  = pynvml.nvmlDeviceGetHandleByIndex(0)
                    self._pynvml_ok = True
                return float(self._pynvml.nvmlDeviceGetUtilizationRates(self._pynvml_h).gpu)
            except Exception:
                self._pynvml_ok = False

        # Windows: nvml.dll via ctypes (already cached in _nvml_gpu_windows)
        if _OS == "Windows":
            return _nvml_gpu_windows()

        # Linux / macOS: libnvidia-ml shared lib via ctypes — init once, reuse
        try:
            import ctypes

            class _Util(ctypes.Structure):
                _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]

            if self._nv_unix is None:
                _lib = "libnvidia-ml.so.1" if _OS == "Linux" else "libnvidia-ml.dylib"
                nv = ctypes.CDLL(_lib)
                nv.nvmlInit_v2()
                dev = ctypes.c_void_p()
                nv.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(dev))
                self._nv_unix = (nv, dev)

            nv, dev = self._nv_unix
            u = _Util()
            nv.nvmlDeviceGetUtilizationRates(dev, ctypes.byref(u))
            return float(u.gpu)
        except Exception:
            pass

        return -1.0   # N/A — zero subprocess on all platforms

    def _get_temp(self) -> float:
        # 1. psutil — works on Linux / macOS / BSD
        try:
            temps = psutil.sensors_temperatures()
            for name in ["coretemp", "k10temp", "cpu_thermal", "acpitz",
                         "cpu-thermal", "zenpower", "it8688"]:
                if name in temps and temps[name]:
                    val = float(temps[name][0].current)
                    if 5.0 <= val <= 125.0:
                        return val
            for entries in temps.values():
                if entries:
                    val = float(entries[0].current)
                    if 5.0 <= val <= 125.0:
                        return val
        except Exception:
            pass

        if _OS == "Windows":
            # 2. LibreHardwareMonitor / OpenHardwareMonitor (if running — true CPU Package/Core)
            if self._wmi_hwm_ok is not False:
                try:
                    if self._wmi_hwm is None:
                        import wmi  # type: ignore
                        for ns in ("root/LibreHardwareMonitor", "root/OpenHardwareMonitor"):
                            try:
                                conn = wmi.WMI(namespace=ns)
                                sensors = conn.Sensor()
                                if sensors is not None:
                                    self._wmi_hwm = conn
                                    self._wmi_hwm_ok = True
                                    break
                            except Exception:
                                continue
                        if self._wmi_hwm is None:
                            self._wmi_hwm_ok = False
                    if self._wmi_hwm is not None:
                        cpu_vals, other_vals = [], []
                        for s in self._wmi_hwm.Sensor():
                            if getattr(s, "SensorType", "") == "Temperature" and getattr(s, "Value", None) is not None:
                                v = float(s.Value)
                                if 10.0 <= v <= 125.0:
                                    sname = str(getattr(s, "Name", "")).lower()
                                    if "cpu" in sname or "package" in sname or "core" in sname:
                                        cpu_vals.append(v)
                                    else:
                                        other_vals.append(v)
                        if cpu_vals:
                            return max(cpu_vals)
                        if other_vals:
                            return max(other_vals)
                except Exception:
                    self._wmi_hwm_ok = False
                    self._wmi_hwm = None

            # 3. MSAcpi_ThermalZoneTemperature (accurate when elevated / supported)
            if self._wmi_ok is not False:
                try:
                    if self._wmi_conn is None:
                        import wmi  # type: ignore
                        self._wmi_conn = wmi.WMI(namespace="root/wmi")
                    tz = self._wmi_conn.MSAcpi_ThermalZoneTemperature()
                    vals = [
                        (float(r.CurrentTemperature) / 10.0) - 273.15
                        for r in (tz or ())
                        if getattr(r, "CurrentTemperature", None)
                    ]
                    plausible = [v for v in vals if 20.0 < v <= 125.0]
                    if plausible:
                        self._wmi_ok = True
                        return max(plausible)
                except Exception:
                    self._wmi_ok = False
                    self._wmi_conn = None

            # 4. NVIDIA NVML GPU core temperature (works without admin rights, real-time)
            if self._pynvml_ok and self._pynvml is not None and self._pynvml_h is not None:
                try:
                    v = float(self._pynvml.nvmlDeviceGetTemperature(self._pynvml_h, 0))
                    if 5.0 <= v <= 125.0:
                        return v
                except Exception:
                    pass
            nv_t = _nvml_temp_windows()
            if nv_t > 0:
                return nv_t

            # 5. Win32_PerfFormattedData_Counters_ThermalZoneInformation (no admin required)
            if self._wmi_cimv2_ok is not False:
                try:
                    if self._wmi_cimv2 is None:
                        import wmi  # type: ignore
                        self._wmi_cimv2 = wmi.WMI(namespace="root/cimv2")
                    rows = self._wmi_cimv2.Win32_PerfFormattedData_Counters_ThermalZoneInformation()
                    vals = []
                    for r in (rows or ()):
                        hp = getattr(r, "HighPrecisionTemperature", None)
                        tp = getattr(r, "Temperature", None)
                        if hp and float(hp) > 2000:
                            c = (float(hp) / 10.0) - 273.15
                        elif tp and float(tp) > 200:
                            c = float(tp) - 273.15
                        else:
                            continue
                        if 20.0 < c <= 125.0:
                            vals.append(c)
                    if vals:
                        self._wmi_cimv2_ok = True
                        return max(vals)
                except Exception:
                    self._wmi_cimv2_ok = False
                    self._wmi_cimv2 = None

        # Cross-platform NVML GPU temperature fallback (Linux/macOS if sensors_temperatures absent)
        if self._pynvml_ok and self._pynvml is not None and self._pynvml_h is not None:
            try:
                v = float(self._pynvml.nvmlDeviceGetTemperature(self._pynvml_h, 0))
                if 5.0 <= v <= 125.0:
                    return v
            except Exception:
                pass

        return -1.0   # N/A — zero subprocess on all platforms

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "cpu": self.cpu,
                "mem": self.mem,
                "net": self.net,
                "gpu": self.gpu,
                "tmp": self.tmp,
                "connections": self.connections,
                "interfaces": self.interfaces,
                "link_percent": self.link_percent,
                "peers": self.peers,
            }


_metrics = _SysMetrics()

class HudCanvas(QWidget):
    def __init__(self, face_path: str, assistant_name: str = "J.A.R.V.I.S", parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setMinimumSize(300, 300)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self.muted    = False
        self.speaking = False
        self.state    = "INITIALISING"
        self._assistant_name = assistant_name
        self._spider_mode = False
        self._uploaded_image: QPixmap | None = None
        self._uploaded_image_name = ""
        # Load the persistent "Chief" bottom-right brand logo (shown in all modes & states)
        # Checks source dir, PyInstaller _MEIPASS bundle, and _internal/ so it renders on every PC.
        self._chief_logo: QPixmap | None = None
        _chief_candidates = [BASE_DIR / "core" / "chief_logo.png"]
        _mp = getattr(sys, "_MEIPASS", None)
        if _mp:
            _chief_candidates.insert(0, Path(_mp) / "core" / "chief_logo.png")
        _chief_candidates.append(BASE_DIR / "_internal" / "core" / "chief_logo.png")
        _chief_candidates.append(Path(__file__).resolve().parent / "core" / "chief_logo.png")
        for _cp in _chief_candidates:
            if _cp.is_file():
                _pm = QPixmap(str(_cp))
                if not _pm.isNull():
                    self._chief_logo = _pm
                    break

        # The holographic head that fills the HUD. If it could not be imported
        # we fall back to the old glowing core so the panel is never empty.
        self._avatar = None
        if HoloAvatar is not None:
            try:
                self._avatar = HoloAvatar()
            except Exception:
                self._avatar = None

        # Which centrepiece to draw. Read once here and changed live by the
        # settings toggle; the avatar object is kept either way so switching
        # back is instant and costs no reload.
        try:
            from memory.config_manager import get_hud_style
            self.hud_style = get_hud_style()
        except Exception:
            self.hud_style = "core"
        self._core_phase = 0.0
        self._ring_rate = 1.1
        self._title_break = 0.0  # 0.0 = intact, 1.0 = shattered & gone
        self._breath_phase = 0.0
        self._interrupt_until = 0.0

        self._tick       = 0
        self._scale      = 1.0
        self._tgt_scale  = 1.0
        self._halo       = 55.0
        self._tgt_halo   = 55.0
        self._last_t     = time.time()
        self._step_t     = time.time()
        self._blink      = True
        self._blink_tick = 0

        # Rescaled-face cache: the smooth rescale is expensive, so we keep the
        # last result and only rebuild it when the (quantised) size changes.

        # Static grid-dot layer, pre-rendered once per size/theme into a pixmap
        # so paintEvent blits it in one call instead of thousands of drawPoint()s.
        self._grid_cache: QPixmap | None = None
        self._grid_key = None
        # Repaint throttle counter (idle frames drop to ~20 Hz — see _step()).
        self._paint_tick = 0

        # Live audio reactivity: _live_amp is written from the audio threads
        # (0.0–1.0), _amp_disp is the smoothed value the paint code reads.
        self._live_amp  = 0.0
        self._amp_disp  = 0.0
        # (frames, start_time, hop) posted by the playback thread — see
        # push_visemes(). None means "no schedule; use the plain level".
        self._visemes = None
        self._vis_i = None        # first schedule frame not yet handed to the mouth
        self._base_scale = 1.0    # slow "breathing" target; amp is added per-frame
        self._base_halo  = 55.0

        # Hand Gesture Tracking State
        self.gesture_scale = 1.0
        self.gesture_banner_text = ""
        self.gesture_banner_alpha = 0.0

        # Finger Pointer Tracking State
        self._finger_pos: tuple[float, float] | None = None
        self._finger_action: str | None = None

        # Floating Holographic News & Intel Cards
        self.floating_news: list[dict] = []
        self._drag_card: dict | None = None
        self._drag_offset: tuple[float, float] = (0.0, 0.0)
        self._drag_start_pos: tuple[float, float] | None = None
        self._target_drag_x: float = 0.0
        self._target_drag_y: float = 0.0
        self._over_open: bool = False
        self._over_trash: bool = False
        self.on_card_click = None
        self.on_card_open_fullscreen = None

        self._tmr = QTimer(self)
        self._tmr.timeout.connect(self._step)
        self._tmr.start(16)

    def set_floating_news(self, items: list[dict]) -> None:
        """Position holographic floating news boxes on left and right of HUD."""
        self.floating_news = []
        W, H = max(400, self.width()), max(300, self.height())
        card_w, card_h = 165.0, 72.0
        for i, it in enumerate(items[:6]):
            side = "left" if i % 2 == 0 else "right"
            row = i // 2
            if side == "left":
                x = 16.0
                y = 55.0 + row * 82.0
            else:
                x = max(16.0, float(W - card_w - 16.0))
                y = 55.0 + row * 82.0
            title = it.get("title", f"News #{i+1}")
            body = it.get("body", "")
            self.floating_news.append({
                "id": i,
                "title": title,
                "body": body,
                "x": x,
                "y": y,
                "w": card_w,
                "h": card_h,
                "side": side,
            })
        _play_jarvis_hologram_sound()
        self.show_gesture_feedback(f"◈ {len(self.floating_news)} NEWS WIDGETS SPAWNED")
        self.update()

    def mousePressEvent(self, event):
        pos = event.position() if hasattr(event, 'position') else event.pos()
        px, py = pos.x(), pos.y()
        if (self._uploaded_image is not None and not self._uploaded_image.isNull()
                and self.width() - 42 <= px <= self.width() - 10 and 8 <= py <= 38):
            self.clear_uploaded_image()
            self.show_gesture_feedback("◈ PHOTO CLOSED ✕")
            return
        for card in reversed(self.floating_news):
            rx, ry, rw, rh = card['x'], card['y'], card['w'], card['h']
            if rx <= px <= rx + rw and ry <= py <= ry + rh:
                if px >= rx + rw - 22 and py <= ry + 22:
                    self.floating_news.remove(card)
                    _play_jarvis_hologram_sound()
                    self.show_gesture_feedback("◈ NEWS CARD CLOSED ✕")
                    self.update()
                    return
                self._drag_card = card
                self._drag_start_pos = (px, py)
                self._drag_offset = (px - rx, py - ry)
                self._target_drag_x = card['x']
                self._target_drag_y = card['y']
                self._over_open = False
                self._over_trash = False
                self.update()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        pos = event.position() if hasattr(event, 'position') else event.pos()
        px, py = pos.x(), pos.y()
        if self._drag_card:
            W, H = self.width(), self.height()
            self._target_drag_x = max(4.0, min(W - self._drag_card['w'] - 4.0, px - self._drag_offset[0]))
            self._target_drag_y = max(4.0, min(H - self._drag_card['h'] - 4.0, py - self._drag_offset[1]))
            self._over_open = (px <= 165 and py >= H - 65)
            self._over_trash = (px >= W - 145 and py >= H - 65)
            self.update()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        pos = event.position() if hasattr(event, 'position') else event.pos()
        px, py = pos.x(), pos.y()
        if self._drag_card:
            card = self._drag_card
            self._drag_card = None
            W, H = self.width(), self.height()
            if px <= 165 and py >= H - 65:
                _play_jarvis_transition_sound()
                self.show_gesture_feedback("◈ EXPANDED FULLSCREEN 📂")
                if callable(getattr(self, 'on_card_open_fullscreen', None)):
                    self.on_card_open_fullscreen(card)
                self._over_open = False
                self._over_trash = False
                self.update()
                return
            elif px >= W - 145 and py >= H - 65:
                if card in self.floating_news:
                    self.floating_news.remove(card)
                _play_jarvis_hologram_sound()
                self.show_gesture_feedback("◈ DISPOSED IN TRASH 🗑️")
                self._over_open = False
                self._over_trash = False
                self.update()
                return
            self._over_open = False
            self._over_trash = False
            if self._drag_start_pos:
                dist = math.hypot(px - self._drag_start_pos[0], py - self._drag_start_pos[1])
                if dist < 6.0:
                    _play_jarvis_hologram_sound()
                    if callable(getattr(self, 'on_card_click', None)):
                        self.on_card_click(card)
            self.update()
            return
        super().mouseReleaseEvent(event)

    def on_camera_finger_pointer(self, norm_x: float, norm_y: float, action: str) -> None:
        """
        Handle camera fingertip pointer events:
        - 'pick' (Index + Thumb Pinch 🤏): Smoothly grab & drag floating news cards.
        - 'release': Drops dragged card; expands if over OPEN ZONE, deletes if in TRASH ZONE.
        """
        W, H = max(400, self.width()), max(300, self.height())
        px = max(0.0, min(float(W), float(norm_x * W)))
        py = max(0.0, min(float(H), float(norm_y * H)))

        if action == "release":
            if self._drag_card:
                card = self._drag_card
                self._drag_card = None
                if px <= 165 and py >= H - 65:
                    _play_jarvis_transition_sound()
                    self.show_gesture_feedback("◈ EXPANDED FULLSCREEN 📂")
                    if callable(getattr(self, 'on_card_open_fullscreen', None)):
                        self.on_card_open_fullscreen(card)
                elif px >= W - 145 and py >= H - 65:
                    if card in self.floating_news:
                        self.floating_news.remove(card)
                    _play_jarvis_hologram_sound()
                    self.show_gesture_feedback("◈ DISPOSED IN TRASH 🗑️")
                self._over_open = False
                self._over_trash = False
            self._finger_pos = None
            self._finger_action = None
            self.update()
            return

        self._finger_pos = (px, py)
        self._finger_action = action

        if action == "pick":
            # Index + Thumb Pinch Pick (Smooth LERP Target)
            if not self._drag_card:
                for card in reversed(self.floating_news):
                    rx, ry, rw, rh = card['x'], card['y'], card['w'], card['h']
                    if rx - 20 <= px <= rx + rw + 20 and ry - 20 <= py <= ry + rh + 20:
                        self._drag_card = card
                        self._drag_offset = (px - rx, py - ry)
                        self._target_drag_x = card['x']
                        self._target_drag_y = card['y']
                        self._over_open = False
                        self._over_trash = False
                        break
            if self._drag_card:
                self._target_drag_x = max(4.0, min(W - self._drag_card['w'] - 4.0, px - self._drag_offset[0]))
                self._target_drag_y = max(4.0, min(H - self._drag_card['h'] - 4.0, py - self._drag_offset[1]))
                self._over_open = (px <= 165 and py >= H - 65)
                self._over_trash = (px >= W - 145 and py >= H - 65)

        self.update()

    def set_gesture_scale(self, scale: float) -> None:
        """Dynamically zoom the 3D Hologram / Arc Reactor with 2-hand gesture."""
        self.gesture_scale = max(0.45, min(2.8, float(scale)))
        self.update()

    def show_gesture_feedback(self, text: str) -> None:
        """Display glowing HUD holographic feedback on gesture action."""
        self.gesture_banner_text = text
        self.gesture_banner_alpha = 1.0
        self.update()

    def glance(self, dx: float, dy: float, hold: float = 1.1) -> None:
        """Ask the avatar to look somewhere for a moment (see HoloAvatar.glance)."""
        try:
            if self._avatar is not None:
                self._avatar.glance(dx, dy, hold)
        except Exception:
            pass

    def push_visemes(self, frames, hop: float, at: float) -> None:
        """Thread-safe: hand over a schedule of (level, openness, width) frames.

        The playback thread writes up to 200 ms of audio in one go, so a single
        averaged level would only move the mouth five times a second — enough to
        flap, nowhere near enough to articulate. It instead posts the whole
        slice's worth of 20 ms frames here and `_step()` plays them out against
        the wall clock, in step with the audio going to the speakers.

        `at` is the wall-clock time this batch will *begin to sound*, which the
        caller tracks as a playback cursor. It is not the time of the call, and
        the difference is the whole point: `stream.write` returns once the buffer
        accepts the samples, so consecutive batches are handed over far faster
        than they play. Anchoring each one to "now" made every batch start while
        its predecessor was still sounding, so each schedule replaced the last
        after a couple of frames and the mouth only ever played the opening
        instant of every 200 ms — the reason it did not match the words.

        Successive batches are therefore *appended* into one continuous
        timeline, not swapped in. A paragraph is one schedule; the mouth stops
        falling into a gap at every chunk boundary and having to climb back out.
        """
        try:
            if not frames:
                return
            hop = max(1e-3, float(hop))
            at = float(at)
            new = list(frames)
            cur = self._visemes
            if cur is not None:
                old, t0, ohop = cur
                if abs(ohop - hop) < 1e-6:
                    # Where in the existing timeline does this batch land?
                    i = int(round((at - t0) / hop))
                    if 0 <= i <= len(old) + 1:
                        # Continues (or slightly overlaps) what is already
                        # queued: extend rather than restart. Drop whatever has
                        # already been played so the list cannot grow without
                        # bound over a long reply.
                        merged = old[:i] + new
                        played = int((time.time() - t0) / hop) - 2
                        if played > 60:
                            merged = merged[played:]
                            t0 += played * hop
                            if self._vis_i is not None:
                                self._vis_i = max(0, self._vis_i - played)
                        self._visemes = (merged, t0, hop)
                        return
            self._visemes = (new, at, hop)
            self._vis_i = None
        except Exception:
            pass

    def set_audio_level(self, level: float) -> None:
        """Thread-safe entry point for the audio threads. Stores the louder of
        the incoming level and the current value so brief gaps between chunks
        don't make the waveform stutter; _step() decays it back down."""
        try:
            lv = float(level)
        except (TypeError, ValueError):
            return
        if lv < 0.0:
            lv = 0.0
        elif lv > 1.0:
            lv = 1.0
        if lv > self._live_amp:
            self._live_amp = lv

    def trigger_interrupt_flash(self, duration: float = 1.2) -> None:
        """Briefly shift the core into crisp crimson/amber INTERRUPT feedback."""
        self._interrupt_until = time.time() + max(0.3, float(duration))
        self.update()

    def _make_grid(self, W: int, H: int) -> QPixmap:
        """Pre-render faint cyan coordinate grid (#0E1F2D) and subtle depth vignette."""
        pm = QPixmap(max(1, W), max(1, H))
        pm.fill(Qt.GlobalColor.transparent)
        gp = QPainter(pm)

        # Deep slate-navy radial vignette
        vg = QRadialGradient(W * 0.5, H * 0.48, max(W, H) * 0.68)
        vg.setColorAt(0.0, qcol(C.PRI_GHO, 48))
        vg.setColorAt(0.60, qcol(C.BG, 0))
        vg.setColorAt(1.0, qcol("#03070b", 120))
        gp.fillRect(0, 0, W, H, QBrush(vg))

        # Coordinate grid lines (#0E1F2D)
        grid_pen = QPen(qcol("#0E1F2D", 210), 1)
        gp.setPen(grid_pen)
        step = 36
        for x in range(0, W, step):
            gp.drawLine(x, 0, x, H)
        for y in range(0, H, step):
            gp.drawLine(0, y, W, y)

        # Subtle crosshair ticks at intersections
        gp.setPen(QPen(qcol(C.PRI_DIM, 48), 1))
        for x in range(0, W, step * 2):
            for y in range(0, H, step * 2):
                gp.drawLine(x - 2, y, x + 2, y)
                gp.drawLine(x, y - 2, x, y + 2)
        gp.end()
        return pm

    def _step(self):
        self._tick += 1
        now = time.time()

        # ── Live audio reactivity ────────────────────────────────────────────
        # A viseme schedule, if one is playing, gives both the level and the
        # mouth shape for this exact instant; otherwise fall back to the peak
        # level the audio threads pushed in.
        v_open = v_wide = v_level = None
        v_seq = None
        sched = self._visemes
        if sched is not None:
            frames, t0, hop = sched
            i = int((now - t0) / hop)
            if 0 <= i < len(frames):
                # Hand over *every* frame since the last tick, not just the one
                # under the cursor. This timer runs at 60 Hz but the paint is
                # throttled and the machine may be busy, so a tick can span two
                # or three 20 ms frames — and a consonant closure is only two
                # frames long. Sampling one and discarding the rest is how the
                # closures between words went missing.
                j = self._vis_i if self._vis_i is not None else i
                v_seq = frames[max(0, j):i + 1]
                self._vis_i = max(j, i + 1)
                v_level, v_open, v_wide = frames[i]
                if v_seq:
                    peak = max(f[0] for f in v_seq)
                    if peak > self._live_amp:
                        self._live_amp = peak
            elif i >= len(frames):
                self._visemes = None        # schedule spent
                self._vis_i = None

        # Audio threads push peaks into _live_amp; decay it toward silence so
        # gaps between chunks fade out instead of freezing, then smooth it.
        self._live_amp *= 0.86
        self._amp_disp += (self._live_amp - self._amp_disp) * 0.45
        amp = self._amp_disp

        # The avatar animates off the very same smoothed level the waveform
        # uses — one audio source, so the mouth can never drift out of sync.
        dt = now - self._step_t
        self._step_t = now
        self._breath_phase = (self._breath_phase + min(0.10, max(0.0, dt)) * 1.45) % (math.pi * 2.0)

        # Smooth LERP interpolation for dragged news card
        if self._drag_card:
            self._drag_card['x'] += (self._target_drag_x - self._drag_card['x']) * 0.40
            self._drag_card['y'] += (self._target_drag_y - self._drag_card['y']) * 0.40
        # Smoothly decelerate the rings to a complete stop in STANDBY/SLEEPING,
        # and smoothly spin them back up when active (zero jump/snap on transition).
        dt_c = min(0.10, max(0.0, dt))
        is_intr_now = time.time() < self._interrupt_until
        is_proc_now = self.state in ("THINKING", "PROCESSING")
        in_standby = (self.state in ("STANDBY", "SLEEPING") or self.muted) and not is_intr_now
        if in_standby:
            target_rate = 0.0
            self._ring_rate += (target_rate - self._ring_rate) * min(1.0, dt_c * 1.15)
            if self._ring_rate < 0.004:
                self._ring_rate = 0.0
        else:
            target_rate = 2.9 if (is_intr_now or is_proc_now) else (1.7 if self.speaking else 1.1)
            self._ring_rate += (target_rate - self._ring_rate) * min(1.0, dt_c * 2.8)
        self._core_phase += dt_c * self._ring_rate

        # Smoothly shatter/dissolve the center title in standby, reassemble when active.
        if self.state in ("STANDBY", "SLEEPING"):
            if self._title_break < 1.0:
                self._title_break = min(1.0, self._title_break + dt_c * 0.85)
        else:
            if self._title_break > 0.0:
                self._title_break = max(0.0, self._title_break - dt_c * 2.2)
        if self.gesture_banner_alpha > 0.0:
            self.gesture_banner_alpha = max(0.0, self.gesture_banner_alpha - dt * 0.55)


        if self._avatar is not None and self.hud_style == "face":
            self._avatar.step(dt, amp, speaking=self.speaking,
                              muted=self.muted, state=self.state,
                              v_open=v_open, v_wide=v_wide or 0.0,
                              v_level=v_level, v_seq=v_seq,
                              v_hop=(sched[2] if sched is not None else 0.02))
        else:
            # Fallback core: slow "breathing" base target, lifted by the level.
            if now - self._last_t > (0.12 if self.speaking else 0.5):
                if self.speaking:
                    self._base_scale = 1.03
                    self._base_halo  = 122.0
                elif self.muted:
                    self._base_scale = random.uniform(0.998, 1.002)
                    self._base_halo  = random.uniform(15, 28)
                else:
                    self._base_scale = random.uniform(1.001, 1.008)
                    self._base_halo  = random.uniform(48, 68)
                self._last_t = now

            if self.muted:
                self._tgt_scale, self._tgt_halo = self._base_scale, self._base_halo
            elif self.speaking:
                self._tgt_scale = self._base_scale + amp * 0.13
                self._tgt_halo  = self._base_halo  + amp * 95.0
            else:
                self._tgt_scale = self._base_scale + amp * 0.06
                self._tgt_halo  = self._base_halo  + amp * 75.0

            sp = 0.38 if self.speaking else (0.30 if amp > 0.02 else 0.15)
            self._scale += (self._tgt_scale - self._scale) * sp
            self._halo  += (self._tgt_halo  - self._halo)  * sp

        self._blink_tick += 1
        if self._blink_tick >= 38:
            self._blink = not self._blink
            self._blink_tick = 0
            _blinked = True
        else:
            _blinked = False

        # Repaint throttling — advancing the animation state above is cheap at
        # 60 Hz, but the paint is heavy. Active (speaking, audio, thinking) runs
        # at ~30 Hz, which is the frame rate animation has used for talking
        # characters forever and is indistinguishable here; idle drops to ~20 Hz
        # so a sleeping HUD stops pinning a CPU core. The visuals stay smooth
        # either way because the animation state keeps stepping at 60 Hz.
        self._paint_tick = (self._paint_tick + 1) % 6
        active = (self.speaking or amp > 0.02
                  or self.state in ("THINKING", "PROCESSING")
                  or self._ring_rate > 0.01
                  or (0.0 < self._title_break < 1.0))
        if _blinked or (self._paint_tick % 2 == 0 if active
                        else self._paint_tick % 3 == 0):
            # Nothing is on screen when the window is hidden or minimised, so
            # rendering the avatar into it is pure waste — and this app is meant
            # to sit running all day. The animation state above keeps stepping,
            # so it picks up mid-motion instead of snapping when you come back.
            if self._on_screen():
                self.update()

    def _on_screen(self) -> bool:
        """True only when this canvas can actually be seen by the user."""
        try:
            if not self.isVisible():
                return False
            win = self.window()
            return not (win.isMinimized() or win.isHidden())
        except Exception:
            return True      # never let a visibility check stop the HUD drawing

    # ── reactor core ─────────────────────────────────────────────────────────
    # The centrepiece for anyone who did not want a face looking back at them.
    # Built from the same budget as the head — software QPainter, no GPU — and
    # from the same principle: everything on it means something. The rings turn
    # at a rate the state sets, the spectrum ring is the real audio level, and
    # the core brightens with the voice. Nothing here is decoration that moves
    # for its own sake, which is what made the old glowing orb feel dead.

    def _is_interrupt_flash(self) -> bool:
        return time.time() < self._interrupt_until

    def _core_colours(self):
        if self._is_interrupt_flash():
            return qcol(C.RED), qcol(C.ACC2)
        if self.muted:
            return qcol(C.PRI_DIM), qcol(C.MUTED_C)
        if self._spider_mode:
            if self.speaking:
                return qcol("#ff073a"), qcol("#ff3860")
            if self.state in ("THINKING", "PROCESSING"):
                return qcol("#ff453a"), qcol("#ff0038")
            if self.state == "LISTENING":
                return qcol("#ff073a"), qcol("#ff0038")
            return qcol("#a80024"), qcol("#ff073a")
        if self.speaking:
            return qcol(C.PRI), qcol(C.ACC)
        if self.state in ("THINKING", "PROCESSING"):
            return qcol(C.ACC2), qcol(C.RED)
        if self.state == "LISTENING":
            return qcol(C.PRI), qcol(C.GREEN)
        # STANDBY / SLEEPING / INITIALISING: calm emerald breathing ring
        return qcol(C.PRI_DIM), qcol(C.PRI)

    def _draw_core_half(self, p: QPainter, cx: float, cy: float, r: float,
                        W: float, H: float, main: QColor, acc: QColor, bg: QColor,
                        amp: float, t: float, live: bool):
        def blend(col: QColor, a: float) -> QColor:
            k = max(0.0, min(1.0, a))
            return QColor(int(bg.red()   + (col.red()   - bg.red())   * k),
                          int(bg.green() + (col.green() - bg.green()) * k),
                          int(bg.blue()  + (col.blue()  - bg.blue())  * k))

        p.setBrush(Qt.BrushStyle.NoBrush)
        is_intr = self._is_interrupt_flash()
        is_proc = self.state in ("THINKING", "PROCESSING")
        is_standby = (self.state in ("STANDBY", "SLEEPING") or self.muted) and not is_intr
        breath = 0.5 + 0.5 * math.sin(self._breath_phase)

        # ── 1. Restrained Core Atmosphere (zero muddy bloom) ─────────────────
        lift = (0.75 + 0.25 * breath) if is_standby else (1.0 + 0.45 * amp + (0.18 if self.speaking else 0.0))
        p.setPen(Qt.PenStyle.NoPen)
        for gr, a0 in ((r * 0.72, 0.16), (r * 0.36, 0.26)):
            g = QRadialGradient(cx, cy, gr)
            g.setColorAt(0.00, blend(acc if (is_proc or is_intr) else main, min(0.55, a0 * lift)))
            g.setColorAt(0.55, blend(main, min(0.30, a0 * lift * 0.35)))
            g.setColorAt(1.00, blend(main, 0.0))
            p.setBrush(QBrush(g))
            p.drawEllipse(QRectF(cx - gr, cy - gr, gr * 2, gr * 2))
        p.setBrush(Qt.BrushStyle.NoBrush)

        # ── 2. Outer Field Corner Framing Brackets ───────────────────────────
        if W > 80 and H > 80:
            m, arm = min(W, H) * 0.035, min(W, H) * 0.055
            p.setPen(QPen(blend(main, 0.45), 1.2))
            for sx, sy in ((1, 1), (-1, 1), (1, -1), (-1, -1)):
                x = cx + sx * (W / 2 - m)
                y = cy + sy * (H / 2 - m)
                p.drawLine(QLineF(x, y, x - sx * arm, y))
                p.drawLine(QLineF(x, y, x, y - sy * arm))

        # ── 3. Precision Targeting Crosshairs ────────────────────────────────
        p.setPen(QPen(blend(main, 0.20), 1.0))
        gap = r * 1.04
        if W > gap * 2 + 20:
            p.drawLine(QLineF(cx - W / 2 + 16, cy, cx - gap, cy))
            p.drawLine(QLineF(cx + gap, cy, cx + W / 2 - 16, cy))
        if H > gap * 2 + 20:
            p.drawLine(QLineF(cx, cy - H / 2 + 16, cx, cy - gap))
            p.drawLine(QLineF(cx, cy + gap, cx, cy + H / 2 - 16))

        # ── 4. Outer Calibration Bezel + 72 Fine Radial Tick Marks ───────────
        bezel_r = r * 0.98
        bezel_alpha = (0.28 + 0.22 * breath) if is_standby else (0.50 + 0.30 * amp)
        p.setPen(QPen(blend(main, bezel_alpha), 1.1))
        p.drawEllipse(QPointF(cx, cy), bezel_r, bezel_r)

        minor_ticks, major_ticks = [], []
        for i in range(72):
            ang = math.radians(i * 5.0)
            ca, sa = math.cos(ang), math.sin(ang)
            is_maj = (i % 6 == 0)
            r_in = r * (0.915 if is_maj else 0.945)
            r_out = r * 0.98
            line = QLineF(cx + ca * r_in, cy + sa * r_in, cx + ca * r_out, cy + sa * r_out)
            (major_ticks if is_maj else minor_ticks).append(line)
        p.setPen(QPen(blend(main, 0.35 if is_standby else 0.45), 1.0))
        p.drawLines(minor_ticks)
        p.setPen(QPen(blend(acc, 0.65 if is_standby else 0.85), 1.5))
        p.drawLines(major_ticks)

        # Cardinal degree labels (000°, 090°, 180°, 270°)
        if r >= 90:
            p.setFont(_mono_font(6, bold=True))
            p.setPen(QPen(blend(main, 0.55), 1))
            for deg, txt, dx, dy in (
                (-90, "000°", 0, -10), (0, "090°", 14, 0),
                (90, "180°", 0, 10), (180, "270°", -14, 0),
            ):
                ang = math.radians(deg)
                lx = cx + math.cos(ang) * (r * 1.05) + dx
                ly = cy + math.sin(ang) * (r * 1.05) + dy
                p.drawText(QRectF(lx - 18, ly - 7, 36, 14), Qt.AlignmentFlag.AlignCenter, txt)

        # ── 5. Counter-Rotating Concentric Telemetry Arcs ────────────────────
        # Speed is already smoothly integrated into `t` (self._core_phase),
        # so entering STANDBY glides the rings slowly to a complete stop.
        arc_specs = (
            (0.885, 86,  3, +1, acc,  0.65 + (0.25 * breath if is_standby else 0.25), 2.1),
            (0.790, 64,  4, -1, main, 0.52, 1.4),
            (0.690, 118, 2, +1, acc,  0.60, 1.7),
            (0.575, 42,  6, -1, main, 0.38, 1.2),
        )
        for k, (rr, span, count, dirn, col, a, wid) in enumerate(arc_specs):
            rad = r * rr
            p.setPen(QPen(blend(col, a), wid, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
            box = QRectF(cx - rad, cy - rad, rad * 2, rad * 2)
            base = (t * (14 + k * 9) * dirn) % 360.0
            for sgm in range(count):
                p.drawArc(box, int((base + sgm * (360.0 / count)) * 16), int(span * 16))

        # ── 6. Audio-Reactive Radial Equalizer Ring ──────────────────────────
        n = 48
        ring = r * 0.415
        spikes = []
        for i in range(n):
            a = math.radians(i * (360.0 / n) + t * 4.5)
            ca, sa = math.cos(a), math.sin(a)
            wob = 0.55 + 0.45 * math.sin(t * 3.2 + i * 0.6)
            idle = 0.018 + 0.010 * math.sin(self._breath_phase + i * 0.5)
            h = r * (idle + (amp * 0.14 * wob if live else 0.0))
            spikes.append(QLineF(cx + ca * ring, cy + sa * ring,
                                 cx + ca * (ring + h), cy + sa * (ring + h)))
        eq_alpha = (0.30 + 0.20 * breath) if is_standby else (0.45 + 0.55 * amp)
        p.setPen(QPen(blend(acc if (live or is_intr or is_proc) else main, eq_alpha), 1.6))
        p.drawLines(spikes)

        # ── 7. Inner Precision Iris & Crosshair ──────────────────────────────
        inner = r * 0.34
        iris_alpha = (0.45 + 0.35 * breath) if is_standby else (0.65 + 0.35 * amp)
        p.setPen(QPen(blend(acc, iris_alpha), 1.8))
        p.drawEllipse(QRectF(cx - inner, cy - inner, inner * 2, inner * 2))

        p.setPen(QPen(blend(main, 0.28), 1.0))
        p.drawEllipse(QRectF(cx - inner * 0.84, cy - inner * 0.84, inner * 1.68, inner * 1.68))
        p.drawLine(QLineF(cx - inner * 0.52, cy, cx - inner * 0.22, cy))
        p.drawLine(QLineF(cx + inner * 0.22, cy, cx + inner * 0.52, cy))
        p.drawLine(QLineF(cx, cy - inner * 0.52, cx, cy - inner * 0.22))
        p.drawLine(QLineF(cx, cy + inner * 0.22, cx, cy + inner * 0.52))

        # ── 8. Geometric ULTRAVIS / SPIDERVIS Identity in Core ─────────────
        is_spider = getattr(self, "_spider_mode", False)
        brk = self._title_break
        if is_spider:
            if brk < 1.0:
                ease = 1.0 - (1.0 - brk) ** 3
                fade = max(0.0, 1.0 - brk ** 1.35)

                # Sculpted crimson Spider-Man emblem — cracks, expands & fades in standby
                p.save()
                if brk > 0.001:
                    p.translate(cx, cy)
                    sc = 1.0 + 0.16 * ease
                    p.scale(sc, sc)
                    p.rotate(math.sin(brk * math.pi) * 6.0)
                    p.translate(-cx, -cy)
                    p.setOpacity(fade)
                self._draw_spider_emblem(p, cx, cy, inner)
                p.restore()

                # Neon-red shard particles radiating from the emblem during shatter/reassemble
                if brk > 0.001:
                    p.save()
                    p.setPen(Qt.PenStyle.NoPen)
                    shard_col = QColor(255, 7, 58, int(230 * fade))
                    p.setBrush(QBrush(shard_col))
                    for k in range(12):
                        s_ang = k * (math.tau / 12.0) + 0.27
                        s_dist = inner * (0.28 + 0.72 * ease) * (0.85 + 0.25 * math.sin(k * 2.1))
                        sx = cx + math.cos(s_ang) * s_dist
                        sy = cy + math.sin(s_ang) * s_dist
                        sz = max(1.2, 3.8 * (1.0 - brk * 0.6))
                        p.drawRect(QRectF(sx - sz * 0.5, sy - sz * 0.5, sz, sz))
                    p.restore()

                name = "SPIDERVIS"
                space = max(1.4, r * 0.020)
                fsz = max(10, int(min(r * 0.108,
                                      (inner * 1.72) / max(1, len(name)) * 1.50 - space)))
                font = _display_font(fsz, bold=True, spacing=space)
                p.setFont(font)
                text_rect = QRectF(cx - inner * 1.15, cy - fsz * 1.05, inner * 2.3, fsz * 2.1)

                # Subtle dark backing band/glow fades smoothly as the title shatters
                fm = p.fontMetrics()
                tw = fm.horizontalAdvance(name) + fsz * 0.7
                th = fsz * 1.42
                band_rect = QRectF(cx - tw * 0.5, cy - th * 0.5, tw, th)
                p.save()
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(QColor(12, 1, 4, int(188 * fade))))
                p.drawRoundedRect(band_rect, 5, 5)
                p.setPen(QPen(QColor(255, 7, 58, int(115 * fade)), 0.9))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawRoundedRect(band_rect, 5, 5)
                p.restore()

                if brk <= 0.001:
                    # Intact neon-red SPIDERVIS text
                    p.setPen(QPen(QColor(255, 7, 58, 135), 1))
                    for ox, oy in ((-1.0, 0), (1.0, 0), (0, -1.0), (0, 1.0)):
                        p.drawText(text_rect.translated(ox, oy), Qt.AlignmentFlag.AlignCenter, name)
                    p.setPen(QPen(QColor(255, 26, 62, 255), 1))
                    p.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, name)
                else:
                    # Fractured per-character scatter identical to ULTRAVIS standby break
                    char_ws = [fm.horizontalAdvance(ch) for ch in name]
                    total_w = sum(char_ws)
                    mid = (len(name) - 1) * 0.5
                    cur_x = cx - total_w * 0.5
                    for idx, (ch, cw) in enumerate(zip(name, char_ws)):
                        ch_cx = cur_x + cw * 0.5
                        cur_x += cw
                        rel = idx - mid
                        seed = (idx + 1) * 2.399963
                        ang = math.atan2(math.sin(seed * 3.7), rel * 0.55 + math.cos(seed) * 0.45)
                        spread = inner * (0.42 + 0.38 * abs(math.sin(seed * 1.9)))
                        dx = math.cos(ang) * spread * ease + rel * r * 0.04 * ease
                        dy = (math.sin(ang) * spread * 0.72 + r * 0.08) * ease
                        rot = math.sin(seed * 2.3) * 48.0 * ease
                        alpha = 0.96 * fade

                        p.save()
                        p.translate(ch_cx + dx, cy + dy)
                        p.rotate(rot)
                        col = blend(qcol("#ff073a" if brk > 0.30 else "#ff2e54"), alpha)
                        p.setPen(QPen(col, 1))
                        box_w = max(cw * 1.8, fsz * 1.4)
                        p.drawText(QRectF(-box_w * 0.5, -fsz * 1.1, box_w, fsz * 2.2),
                                   Qt.AlignmentFlag.AlignCenter, ch)
                        p.restore()

                        # Neon-red shard particles breaking off each letter
                        p.setPen(Qt.PenStyle.NoPen)
                        p.setBrush(QBrush(blend(qcol("#ff073a"), alpha * 0.90)))
                        for s in range(3):
                            s_ang = seed + s * 2.1 + 0.5
                            s_dist = spread * (0.55 + 0.35 * s) * ease
                            sx = ch_cx + dx * 0.65 + math.cos(s_ang) * s_dist * 0.55
                            sy = cy + dy * 0.65 + math.sin(s_ang) * s_dist * 0.55
                            sz = max(1.0, (2.8 - s * 0.6) * (1.0 - brk * 0.65))
                            p.drawRect(QRectF(sx - sz * 0.5, sy - sz * 0.5, sz, sz))
                        p.setBrush(Qt.BrushStyle.NoBrush)
        else:
            brk = self._title_break
            if brk < 1.0:
                name = self._assistant_name or "ULTRAVIS"
                if name:
                    space = max(1.4, r * 0.022)
                    fsz = max(10, int(min(r * 0.112,
                                         (inner * 1.68) / max(1, len(name)) * 1.55 - space)))
                    font = _display_font(fsz, bold=True, spacing=space)
                    p.setFont(font)
                    if brk <= 0.001:
                        p.setPen(QPen(blend(qcol(C.WHITE), 0.94), 1))
                        p.drawText(QRectF(cx - inner, cy - fsz * 1.1, inner * 2, fsz * 2.2),
                                   Qt.AlignmentFlag.AlignCenter, name)
                    else:
                        fm = p.fontMetrics()
                        char_ws = [fm.horizontalAdvance(ch) for ch in name]
                        total_w = sum(char_ws)
                        ease = 1.0 - (1.0 - brk) ** 3
                        fade = max(0.0, 1.0 - brk ** 1.35)
                        mid = (len(name) - 1) * 0.5
                        cur_x = cx - total_w * 0.5
                        for idx, (ch, cw) in enumerate(zip(name, char_ws)):
                            ch_cx = cur_x + cw * 0.5
                            cur_x += cw
                            rel = idx - mid
                            # Deterministic per-character scatter vector
                            seed = (idx + 1) * 2.399963
                            ang = math.atan2(math.sin(seed * 3.7), rel * 0.55 + math.cos(seed) * 0.45)
                            spread = inner * (0.42 + 0.38 * abs(math.sin(seed * 1.9)))
                            dx = math.cos(ang) * spread * ease + rel * r * 0.04 * ease
                            dy = (math.sin(ang) * spread * 0.72 + r * 0.08) * ease
                            rot = math.sin(seed * 2.3) * 48.0 * ease
                            alpha = 0.94 * fade

                            # Glowing fractured letter
                            p.save()
                            p.translate(ch_cx + dx, cy + dy)
                            p.rotate(rot)
                            col = blend(acc if brk > 0.35 else qcol(C.WHITE), alpha)
                            p.setPen(QPen(col, 1))
                            box_w = max(cw * 1.8, fsz * 1.4)
                            p.drawText(QRectF(-box_w * 0.5, -fsz * 1.1, box_w, fsz * 2.2),
                                       Qt.AlignmentFlag.AlignCenter, ch)
                            p.restore()

                            # Tiny shard particles breaking off each letter
                            p.setPen(Qt.PenStyle.NoPen)
                            p.setBrush(QBrush(blend(acc, alpha * 0.85)))
                            for s in range(3):
                                s_ang = seed + s * 2.1 + 0.5
                                s_dist = spread * (0.55 + 0.35 * s) * ease
                                sx = ch_cx + dx * 0.65 + math.cos(s_ang) * s_dist * 0.55
                                sy = cy + dy * 0.65 + math.sin(s_ang) * s_dist * 0.55
                                sz = max(1.0, (2.8 - s * 0.6) * (1.0 - brk * 0.65))
                                p.drawRect(QRectF(sx - sz * 0.5, sy - sz * 0.5, sz, sz))
                            p.setBrush(Qt.BrushStyle.NoBrush)

    def _draw_spider_emblem(self, p: QPainter, cx: float, cy: float, inner: float):
        """Draw the sharp, sculpted crimson Spider-Man emblem centered at (cx, cy)."""
        s = inner * 0.98
        path = QPainterPath()

        # Helper to add a closed polygon mirrored on both left and right sides
        def add_sym_poly(pts_right):
            if not pts_right:
                return
            for side in (1.0, -1.0):
                p0 = pts_right[0]
                path.moveTo(cx + side * p0[0] * s, cy + p0[1] * s)
                for x, y in pts_right[1:]:
                    path.lineTo(cx + side * x * s, cy + y * s)
                path.closeSubpath()

        # Central body: sharp head/cephalothorax + pinched waist + pointed abdomen
        body_right = [
            (0.00, -0.34),
            (0.08, -0.25),
            (0.11, -0.14),
            (0.05, -0.05),
            (0.16,  0.08),
            (0.18,  0.26),
            (0.11,  0.48),
            (0.00,  0.68),
            (0.00, -0.34),
        ]
        path.moveTo(cx + body_right[0][0] * s, cy + body_right[0][1] * s)
        for x, y in body_right[1:]:
            path.lineTo(cx + x * s, cy + y * s)
        for x, y in reversed(body_right[:-1]):
            path.lineTo(cx - x * s, cy + y * s)
        path.closeSubpath()

        # Twin sharp fangs / pincers at top of head
        add_sym_poly([
            (0.04, -0.29), (0.09, -0.43), (0.05, -0.49), (0.015, -0.34),
        ])

        # Leg 1 — inner upper sweeping legs curving sharply inward above head
        add_sym_poly([
            (0.08, -0.20), (0.24, -0.36), (0.27, -0.62), (0.13, -0.84),
            (0.20, -0.61), (0.16, -0.40), (0.05, -0.26),
        ])

        # Leg 2 — outer upper sweeping legs arching wide and high
        add_sym_poly([
            (0.11, -0.14), (0.37, -0.34), (0.48, -0.64), (0.39, -0.92),
            (0.56, -0.62), (0.44, -0.27), (0.14, -0.09),
        ])

        # Leg 3 — outer lower legs extending wide and plunging sharply downward
        add_sym_poly([
            (0.13, -0.05), (0.47,  0.03), (0.64,  0.34), (0.45,  0.76),
            (0.55,  0.34), (0.40,  0.10), (0.12,  0.02),
        ])

        # Leg 4 — inner lower legs hugging alongside the abdomen past its tip
        add_sym_poly([
            (0.14,  0.04), (0.34,  0.22), (0.39,  0.54), (0.20,  0.90),
            (0.31,  0.52), (0.25,  0.27), (0.11,  0.12),
        ])

        # 1. Soft dark drop-shadow for sculpted 3D depth
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        p.translate(2.5, 3.0)
        p.setBrush(QBrush(QColor(8, 0, 2, 185)))
        p.drawPath(path)
        p.restore()

        # 2. Rich sculpted crimson-red gradient matching the PS5 Spider-Man reference
        grad = QLinearGradient(cx - s * 0.4, cy - s * 0.9, cx + s * 0.4, cy + s * 0.9)
        grad.setColorAt(0.00, QColor("#ff1f33"))
        grad.setColorAt(0.45, QColor("#cc0018"))
        grad.setColorAt(1.00, QColor("#6e000e"))

        p.save()
        p.setBrush(QBrush(grad))
        p.setPen(QPen(QColor(255, 72, 88, 175), 1.15, Qt.PenStyle.SolidLine,
                      Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.MiterJoin))
        p.drawPath(path)

        # 3. Subtle dark central spine facet on the abdomen for crisp 3D relief
        spine = QPainterPath()
        spine.moveTo(cx, cy + 0.02 * s)
        spine.lineTo(cx + 0.08 * s, cy + 0.24 * s)
        spine.lineTo(cx, cy + 0.56 * s)
        spine.lineTo(cx - 0.08 * s, cy + 0.24 * s)
        spine.closeSubpath()
        p.setBrush(QBrush(QColor(80, 0, 12, 95)))
        p.setPen(QPen(QColor(255, 50, 68, 95), 0.7))
        p.drawPath(spine)
        p.restore()

    def _draw_corner_webs(self, p: QPainter, W: float, H: float):
        """Draw crisp white spider webs in the top-left and bottom-right corners."""
        p.save()
        p.setBrush(Qt.BrushStyle.NoBrush)

        def _draw_web(ox: float, oy: float, start_deg: float, end_deg: float,
                      max_r: float, spokes: int, rings: int):
            angles = [
                math.radians(start_deg + (end_deg - start_deg) * (i / (spokes - 1)))
                for i in range(spokes)
            ]
            # Radial anchor spokes
            p.setPen(QPen(QColor(255, 255, 255, 118), 1.05))
            for a in angles:
                p.drawLine(QLineF(ox, oy, ox + math.cos(a) * max_r, oy + math.sin(a) * max_r))

            # Concentric scalloped silk arcs sagging gently toward the corner
            for r_idx in range(1, rings + 1):
                rad = max_r * (r_idx / rings) ** 1.08
                alpha = int(125 - (r_idx / rings) * 42)
                p.setPen(QPen(QColor(255, 255, 255, max(52, alpha)), 0.9))
                arc_path = QPainterPath()
                for i in range(len(angles) - 1):
                    a1, a2 = angles[i], angles[i + 1]
                    x1, y1 = ox + math.cos(a1) * rad, oy + math.sin(a1) * rad
                    x2, y2 = ox + math.cos(a2) * rad, oy + math.sin(a2) * rad
                    amid = (a1 + a2) * 0.5
                    sag = rad * 0.86
                    cx_q, cy_q = ox + math.cos(amid) * sag, oy + math.sin(amid) * sag
                    if i == 0:
                        arc_path.moveTo(x1, y1)
                    arc_path.quadTo(cx_q, cy_q, x2, y2)
                p.drawPath(arc_path)

            # Fine delicate outer silk threads beyond the main web
            p.setPen(QPen(QColor(255, 255, 255, 62), 0.75))
            for idx in (1, spokes - 2):
                a = angles[idx]
                p.drawLine(QLineF(
                    ox + math.cos(a) * max_r * 0.92,
                    oy + math.sin(a) * max_r * 0.92,
                    ox + math.cos(a) * max_r * 1.18,
                    oy + math.sin(a) * max_r * 1.18,
                ))

        web_r = max(120.0, min(W, H) * 0.34)
        # Top-left corner (0°, 90°)
        _draw_web(0.0, 0.0, 0.0, 90.0, web_r, spokes=7, rings=5)
        # Bottom-right corner (180°, 270°)
        _draw_web(float(W), float(H), 180.0, 270.0, web_r, spokes=7, rings=5)
        p.restore()

    def _paint_core(self, p: QPainter, cx: float, cy: float, r: float,
                    W: float = 0.0, H: float = 0.0):
        """Draw the 3D concentric orbital gyroscope & energy sphere at (cx, cy)."""
        main, acc = self._core_colours()
        bg = qcol(C.BG)
        amp = self._amp_disp
        t = self._core_phase
        live = (self.speaking or amp > 0.04) and not self.muted
        is_intr = self._is_interrupt_flash()
        is_standby = (self.state in ("STANDBY", "SLEEPING") or self.muted) and not is_intr
        breath = 0.5 + 0.5 * math.sin(self._breath_phase)

        cyan = qcol(C.RED) if is_intr else (qcol(C.TEXT_DIM) if is_standby else qcol(C.PRI))
        emerald = qcol(C.RED) if is_intr else (qcol(C.PRI_DIM) if is_standby else qcol(C.GREEN))

        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        # Layered atmospheric radial core glow
        glow_scale = 1.0 + 0.25 * amp + (0.10 if self.speaking else 0.0) + 0.06 * breath
        for gr, col, a0 in (
            (r * 1.18 * glow_scale, cyan, 32),
            (r * 0.80 * glow_scale, emerald, 38),
            (r * 0.50 * glow_scale, cyan, 72),
            (r * 0.26 * glow_scale, qcol(C.WHITE), 60),
        ):
            g = QRadialGradient(cx, cy, max(4.0, gr))
            c0 = QColor(col); c0.setAlpha(a0)
            c1 = QColor(col); c1.setAlpha(int(a0 * 0.3))
            c2 = QColor(col); c2.setAlpha(0)
            g.setColorAt(0.0, c0)
            g.setColorAt(0.55, c1)
            g.setColorAt(1.0, c2)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(g))
            p.drawEllipse(QPointF(cx, cy), gr, gr)

        # Subtle outer radar reticle ring + rotating dashed ticks
        outer_r = r * 1.04
        p.setBrush(Qt.BrushStyle.NoBrush)
        dash_pen = QPen(QColor(cyan.red(), cyan.green(), cyan.blue(), 120), 1.2, Qt.PenStyle.DashLine)
        dash_pen.setDashPattern([4, 6])
        p.save()
        p.translate(cx, cy)
        p.rotate((t * 14.0) % 360.0)
        p.setPen(dash_pen)
        p.drawEllipse(QPointF(0, 0), outer_r, outer_r)
        # Outer 60 fine radial ticks
        tick_r0 = r * 0.96
        tick_r1 = r * 1.01
        for i in range(60):
            ang = math.radians(i * 6.0)
            maj = (i % 5 == 0)
            p.setPen(QPen(QColor(emerald.red() if maj else cyan.red(),
                                 emerald.green() if maj else cyan.green(),
                                 emerald.blue() if maj else cyan.blue(),
                                 200 if maj else 95), 1.4 if maj else 0.8))
            ri = r * (0.935 if maj else 0.965)
            p.drawLine(QPointF(math.cos(ang) * ri, math.sin(ang) * ri),
                       QPointF(math.cos(ang) * tick_r1, math.sin(ang) * tick_r1))
        p.restore()

        # Concentric circular rings moving in rotary motion (classic GUI style)
        p.setBrush(Qt.BrushStyle.NoBrush)
        rot_rings = (
            (r * 0.88,  18.0 * t, 2.2, cyan,    220, ((0, 82), (120, 74), (240, 82))),
            (r * 0.78, -28.0 * t, 1.8, cyan,    185, ((20, 62), (110, 56), (200, 62), (290, 56))),
            (r * 0.68,  38.0 * t, 1.4, emerald, 190, ((0, 96), (180, 96))),
            (r * 0.58, -52.0 * t, 1.2, cyan,    165, ((30, 52), (120, 44), (210, 52), (300, 44))),
        )
        for rr, rot_deg, lw, col, alpha, arcs in rot_rings:
            rect = QRectF(cx - rr, cy - rr, rr * 2.0, rr * 2.0)
            rc = QColor(col); rc.setAlpha(alpha)
            p.setPen(QPen(rc, lw, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            base = int(rot_deg) % 360
            for start_off, span in arcs:
                p.drawArc(rect, (base + start_off) * 16, span * 16)

        # Subtle continuous guide circles between rotary arcs
        for gr_frac, a in ((0.83, 60), (0.63, 70)):
            gc = QColor(cyan); gc.setAlpha(a)
            p.setPen(QPen(gc, 0.9, Qt.PenStyle.DotLine))
            p.drawEllipse(QPointF(cx, cy), r * gr_frac, r * gr_frac)

        # Inner bright energy sphere + segmented rotating arcs
        core_r = r * 0.46
        sphere_g = QRadialGradient(cx, cy - core_r * 0.2, core_r * 1.1)
        sphere_g.setColorAt(0.0, qcol(C.PANEL2, 230))
        sphere_g.setColorAt(0.75, qcol(C.DARK, 235))
        sphere_g.setColorAt(1.0, QColor(cyan.red(), cyan.green(), cyan.blue(), 110))
        p.setBrush(QBrush(sphere_g))
        p.setPen(QPen(QColor(cyan.red(), cyan.green(), cyan.blue(), 220), 1.8))
        p.drawEllipse(QPointF(cx, cy), core_r, core_r)

        seg_r = core_r * 1.12
        seg_rect = QRectF(cx - seg_r, cy - seg_r, seg_r * 2.0, seg_r * 2.0)
        base_a = int((-t * 48.0) % 360.0)
        p.setBrush(Qt.BrushStyle.NoBrush)
        for off, span, col in ((0, 72, cyan), (120, 68, emerald), (240, 72, cyan)):
            sc = QColor(col); sc.setAlpha(215)
            p.setPen(QPen(sc, 2.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawArc(seg_rect, (base_a + off) * 16, span * 16)

        # Centered bold ULTRAVIS / SPIDERVIS identity + standby break/reassemble effect
        is_spider = bool(getattr(self, "_spider_mode", False))
        label_txt = "SPIDERVIS" if is_spider else (getattr(self, "_assistant_name", None) or "ULTRAVIS").upper()
        brk = float(getattr(self, "_title_break", 0.0))
        f_sz = max(10, min(19, int(core_r * (0.25 if is_spider else 0.27))))
        p.setFont(_display_font(f_sz, bold=True, spacing=2.4 if is_spider else 2.6))
        fm = p.fontMetrics()

        if brk < 1.0:
            ease = 1.0 - (1.0 - brk) ** 3
            fade = max(0.0, 1.0 - brk ** 1.35)

            # In Spidervis mode, draw the Spider-Man logo inside the non-rotating inner circle
            # (between the SPIDERVIS name and the rotating outer rings).
            if is_spider:
                p.save()
                if brk > 0.001:
                    p.translate(cx, cy)
                    sc = 1.0 + 0.16 * ease
                    p.scale(sc, sc)
                    p.rotate(math.sin(brk * math.pi) * 6.0)
                    p.translate(-cx, -cy)
                    p.setOpacity(fade)
                self._draw_spider_emblem(p, cx, cy, core_r * 0.90)
                p.restore()

                if brk > 0.001:
                    p.save()
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QBrush(QColor(255, 7, 58, int(230 * fade))))
                    for k in range(12):
                        s_ang = k * (math.tau / 12.0) + 0.27
                        s_dist = core_r * (0.26 + 0.72 * ease) * (0.85 + 0.25 * math.sin(k * 2.1))
                        sx = cx + math.cos(s_ang) * s_dist
                        sy = cy + math.sin(s_ang) * s_dist
                        sz = max(1.2, 3.8 * (1.0 - brk * 0.6))
                        p.drawRect(QRectF(sx - sz * 0.5, sy - sz * 0.5, sz, sz))
                    p.restore()

            # Backing band behind SPIDERVIS text so it stays crisp over the spider emblem
            if is_spider:
                tw = fm.horizontalAdvance(label_txt) + f_sz * 0.8
                th = f_sz * 1.55
                band_rect = QRectF(cx - tw * 0.5, cy - th * 0.5, tw, th)
                p.save()
                p.setPen(QPen(QColor(255, 7, 58, int(130 * fade)), 1.0))
                p.setBrush(QBrush(QColor(12, 1, 4, int(195 * fade))))
                p.drawRoundedRect(band_rect, 5.0, 5.0)
                p.restore()

            if brk <= 0.001:
                text_rect = QRectF(cx - core_r, cy - 18, core_r * 2.0, 36)
                if is_spider:
                    p.setPen(QPen(QColor(255, 7, 58, 155), 1))
                    for ox, oy in ((-1.0, 0), (1.0, 0), (0, -1.0), (0, 1.0)):
                        p.drawText(text_rect.translated(ox, oy), Qt.AlignmentFlag.AlignCenter, label_txt)
                    p.setPen(QPen(QColor(255, 42, 74, 255), 1))
                    p.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, label_txt)
                else:
                    glow_pen = QColor(cyan); glow_pen.setAlpha(110)
                    p.setPen(QPen(glow_pen, 1))
                    p.drawText(text_rect.translated(0, 1), Qt.AlignmentFlag.AlignCenter, label_txt)
                    p.setPen(QPen(qcol(C.WHITE), 1))
                    p.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, label_txt)
            else:
                # Per-character shatter/break animation in STANDBY for BOTH ULTRAVIS & SPIDERVIS
                char_ws = [fm.horizontalAdvance(ch) for ch in label_txt]
                total_w = sum(char_ws)
                mid = (len(label_txt) - 1) * 0.5
                cur_x = cx - total_w * 0.5
                shard_base = QColor(255, 7, 58) if is_spider else QColor(cyan)
                for idx, (ch, cw) in enumerate(zip(label_txt, char_ws)):
                    ch_cx = cur_x + cw * 0.5
                    cur_x += cw
                    rel = idx - mid
                    seed = (idx + 1) * 2.399963
                    ang = math.atan2(math.sin(seed * 3.7), rel * 0.55 + math.cos(seed) * 0.45)
                    spread = core_r * (0.42 + 0.36 * abs(math.sin(seed * 1.9)))
                    dx = math.cos(ang) * spread * ease + rel * r * 0.04 * ease
                    dy = (math.sin(ang) * spread * 0.72 + r * 0.06) * ease
                    rot = math.sin(seed * 2.3) * 48.0 * ease
                    alpha = int(245 * fade)

                    p.save()
                    p.translate(ch_cx + dx, cy + dy)
                    p.rotate(rot)
                    if is_spider:
                        txt_col = QColor(255, 26, 62, alpha)
                    else:
                        txt_col = QColor(cyan.red(), cyan.green(), cyan.blue(), alpha) if brk > 0.35 else qcol(C.WHITE, alpha)
                    p.setPen(QPen(txt_col, 1))
                    box_w = max(cw * 1.8, f_sz * 1.4)
                    p.drawText(QRectF(-box_w * 0.5, -f_sz * 1.1, box_w, f_sz * 2.2),
                               Qt.AlignmentFlag.AlignCenter, ch)
                    p.restore()

                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QBrush(QColor(shard_base.red(), shard_base.green(), shard_base.blue(), int(220 * fade))))
                    for s in range(3):
                        s_ang = seed + s * 2.1 + 0.5
                        s_dist = spread * (0.55 + 0.35 * s) * ease
                        sx = ch_cx + dx * 0.65 + math.cos(s_ang) * s_dist * 0.55
                        sy = cy + dy * 0.65 + math.sin(s_ang) * s_dist * 0.55
                        sz = max(1.0, (2.8 - s * 0.6) * (1.0 - brk * 0.65))
                        p.drawRect(QRectF(sx - sz * 0.5, sy - sz * 0.5, sz, sz))
                    p.setBrush(Qt.BrushStyle.NoBrush)

            # Tiny live energy underline inside sphere (fades out with break)
            bar_w = core_r * (0.55 + 0.35 * amp)
            bar_col = QColor(255, 7, 58, int(230 * fade)) if is_spider else QColor(
                (emerald if live else cyan).red(),
                (emerald if live else cyan).green(),
                (emerald if live else cyan).blue(),
                int(230 * fade),
            )
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(bar_col))
            p.drawRoundedRect(QRectF(cx - bar_w / 2.0, cy + 16.0, bar_w, 2.2), 1.1, 1.1)

        p.restore()

    def show_uploaded_image(self, path: str) -> bool:
        """Show an uploaded image in place of the HUD centrepiece."""
        pixmap = QPixmap(path)
        if pixmap.isNull():
            return False
        self._uploaded_image = pixmap
        self._uploaded_image_name = Path(path).name
        self.update()
        return True

    def clear_uploaded_image(self) -> None:
        self._uploaded_image = None
        self._uploaded_image_name = ""
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        if not p.isActive():      # device not ready (e.g. 0-size during layout) — skip cleanly
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), qcol(C.BG))

        W, H = self.width(), self.height()
        cx, cy = W / 2, H / 2
        fw = min(W, H)

        # grid dots — blitted from a cached layer; rebuilt only when the size
        # or the theme's ghost colour changes (so live re-theming still works).
        _gkey = (W, H, C.PRI_GHO)
        if self._grid_cache is None or self._grid_key != _gkey:
            self._grid_cache = self._make_grid(W, H)
            self._grid_key   = _gkey
        p.drawPixmap(0, 0, self._grid_cache)

        # Crisp white spider webs in top-left & bottom-right corners (Spider Mode)
        if getattr(self, "_spider_mode", False):
            self._draw_corner_webs(p, W, H)

        # ── holographic head ────────────────────────────────────────────────
        # Sized to the band between the top of the canvas and the status line,
        # capped by width, so it fills the HUD at any window size — including
        # fullscreen — without ever colliding with the status text below.
        _sy_status = min(H - 58.0, cy + fw * 0.35)
        if self._uploaded_image is not None and not self._uploaded_image.isNull():
            _photo_rect = QRectF(22.0, 38.0, max(1.0, W - 44.0), max(1.0, _sy_status - 54.0))
            _photo = self._uploaded_image.scaled(
                max(1, int(_photo_rect.width() - 16)),
                max(1, int(_photo_rect.height() - 16)),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            _photo_x = _photo_rect.center().x() - _photo.width() / 2.0
            _photo_y = _photo_rect.center().y() - _photo.height() / 2.0
            p.save()
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.setPen(QPen(qcol(C.PRI, 190), 1.2))
            p.setBrush(QBrush(qcol(C.PANEL, 220)))
            p.drawRoundedRect(_photo_rect, 10, 10)
            p.drawPixmap(QRectF(_photo_x, _photo_y, _photo.width(), _photo.height()),
                         _photo, QRectF(_photo.rect()))
            p.setPen(QPen(qcol(C.TEXT_MED), 1))
            p.setFont(QFont("Courier New", 8, QFont.Weight.Bold))
            p.drawText(QRectF(28, 10, max(80, W - 76), 22),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       f"◈  {self._uploaded_image_name[:48]}")
            p.setPen(QPen(qcol(C.PRI), 1.2))
            p.setBrush(QBrush(qcol(C.PANEL2, 235)))
            p.drawEllipse(QRectF(W - 38, 10, 26, 26))
            p.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
            p.drawText(QRectF(W - 38, 10, 26, 26), Qt.AlignmentFlag.AlignCenter, "×")
            p.restore()
        elif self._avatar is not None and self.hud_style == "face":
            _band_t = 12.0
            _band_h = max(60.0, _sy_status - 12.0 - _band_t)
            _r_head = min(fw * 0.28, _band_h / (self._avatar.SPAN + 0.35)) * self.gesture_scale
            _head_cy = _band_t + (_band_h - self._avatar.SPAN * _r_head) / 2.0 + _r_head

            if self.muted:
                _main = _acc = qcol(C.MUTED_C)
            else:
                _main = qcol(C.PRI)
                if self.speaking:
                    _acc = qcol(C.ACC)
                elif self.state in ("THINKING", "PROCESSING"):
                    _acc = qcol(C.ACC2)
                elif self.state == "LISTENING":
                    _acc = qcol(C.GREEN)
                else:
                    _acc = qcol(C.PRI)
            self._avatar.paint(p, cx, _head_cy, _r_head, _main, _acc, qcol(C.BG))

        # reactor core — the other centrepiece, and the fallback if the head
        # could not be built. There is no third path: the old face.png branch
        # was unreachable (no such file ships) and the bare orb it fell through
        # to is what this replaces.
        else:
            _band_t = 14.0
            _band_h = max(80.0, _sy_status - 18.0 - _band_t)
            _r = min(W * 0.34, _band_h * 0.42) * self.gesture_scale
            self._paint_core(p, cx, _band_t + _band_h / 2.0, _r, W, _band_h)

        # ── Persistent "Chief" Logo (bottom-right, visible in ALL modes & standby) ──
        if getattr(self, "_chief_logo", None) is not None and not self._chief_logo.isNull():
            _lsz = max(68.0, min(116.0, fw * 0.19))
            _scaled_logo = self._chief_logo.scaled(
                int(_lsz),
                int(_lsz),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            _lx = W - _scaled_logo.width() - 18.0
            _ly = H - _scaled_logo.height() - 14.0
            p.save()
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.setOpacity(0.95)
            p.drawPixmap(int(_lx), int(_ly), _scaled_logo)
            p.restore()

        # ── Holographic Hand Gesture Banner ──
        if self.gesture_banner_alpha > 0.02 and self.gesture_banner_text:
            p.save()
            gb_col = qcol(C.PRI, int(min(1.0, self.gesture_banner_alpha) * 255))
            gb_bg = qcol(C.PANEL2, int(min(1.0, self.gesture_banner_alpha) * 220))
            p.setPen(QPen(gb_col, 1.2))
            p.setBrush(QBrush(gb_bg))
            gb_rect = QRectF(cx - 150, 18, 300, 28)
            p.drawRoundedRect(gb_rect, 6, 6)
            p.setFont(QFont("Courier New", 9, QFont.Weight.Bold))
            p.drawText(gb_rect, Qt.AlignmentFlag.AlignCenter, self.gesture_banner_text)
            p.restore()

        # ── 10. Floating Holographic News Cards with Connector Arrows ──
        if self.floating_news:
            p.save()
            for card in self.floating_news:
                cx_c = card['x']
                cy_c = card['y']
                cw_c = card['w']
                ch_c = card['h']

                # Holographic Connector Arrow (Small & Sleek)
                if cx_c < cx:
                    # Left side card pointing right towards center (─▷)
                    ax = cx_c + cw_c + 2.0
                    ay = cy_c + ch_c / 2.0
                    p.setPen(QPen(qcol(C.PRI, 220), 1.2))
                    p.drawLine(QLineF(ax, ay, ax + 8.0, ay))
                    p.drawLine(QLineF(ax + 8.0, ay, ax + 5.0, ay - 3.0))
                    p.drawLine(QLineF(ax + 8.0, ay, ax + 5.0, ay + 3.0))
                else:
                    # Right side card pointing left towards center (◁─)
                    ax = cx_c - 2.0
                    ay = cy_c + ch_c / 2.0
                    p.setPen(QPen(qcol(C.PRI, 220), 1.2))
                    p.drawLine(QLineF(ax, ay, ax - 8.0, ay))
                    p.drawLine(QLineF(ax - 8.0, ay, ax - 5.0, ay - 3.0))
                    p.drawLine(QLineF(ax - 8.0, ay, ax - 5.0, ay + 3.0))

                # Transparent Glass Card
                is_dragged = (card == self._drag_card)
                card_rect = QRectF(cx_c, cy_c, cw_c, ch_c)
                p.setBrush(QBrush(qcol(C.PANEL, 215 if not is_dragged else 245)))
                p.setPen(QPen(qcol(C.PRI if is_dragged else C.BORDER_B, 220), 1.4 if not is_dragged else 2.0))
                p.drawRoundedRect(card_rect, 5, 5)

                # Corner brackets
                p.setPen(QPen(qcol(C.PRI, 255), 1.8))
                m = 4
                p.drawLine(QLineF(cx_c, cy_c + m, cx_c, cy_c))
                p.drawLine(QLineF(cx_c, cy_c, cx_c + m, cy_c))
                p.drawLine(QLineF(cx_c + cw_c - m, cy_c, cx_c + cw_c, cy_c))
                p.drawLine(QLineF(cx_c + cw_c, cy_c, cx_c + cw_c, cy_c + m))

                # Category Badge
                p.setFont(QFont("Courier New", 7, QFont.Weight.Bold))
                p.setPen(QPen(qcol(C.PRI_DIM, 255), 1))
                p.drawText(QRectF(cx_c + 7, cy_c + 4, cw_c - 26, 12), Qt.AlignmentFlag.AlignLeft, "◈ INTEL")

                # Close Button '✕'
                p.setFont(QFont("Courier New", 8, QFont.Weight.Bold))
                p.setPen(QPen(qcol(C.RED, 220), 1))
                p.drawText(QRectF(cx_c + cw_c - 16, cy_c + 3, 12, 12), Qt.AlignmentFlag.AlignCenter, "✕")

                # News Title
                p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
                p.setPen(QPen(qcol(C.WHITE, 240), 1))
                fm = p.fontMetrics()
                elided = fm.elidedText(card['title'], Qt.TextElideMode.ElideRight, int(cw_c - 14))
                p.drawText(QRectF(cx_c + 7, cy_c + 18, cw_c - 14, 34), Qt.TextFlag.TextWordWrap, elided)

            # ── Draw OPEN OPTION Zone (Bottom-Left) ──
            open_rect = QRectF(16, H - 56, 140, 38)
            p.setBrush(QBrush(qcol(C.PRI if self._over_open else C.PANEL2, 160 if not self._over_open else 235)))
            p.setPen(QPen(qcol(C.PRI if self._over_open else C.BORDER_B, 255 if self._over_open else 180),
                          2.0 if self._over_open else 1.2,
                          Qt.PenStyle.SolidLine if self._over_open else Qt.PenStyle.DashLine))
            p.drawRoundedRect(open_rect, 6, 6)
            p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
            p.setPen(QPen(qcol(C.WHITE if self._over_open else C.PRI_DIM, 255), 1))
            p.drawText(open_rect, Qt.AlignmentFlag.AlignCenter, "📂 DROP TO EXPAND" if self._over_open else "📂 OPEN FULLSCREEN")

            # ── Draw Dustbin / Trash Can Zone (Bottom-Right) ──
            trash_rect = QRectF(W - 135, H - 56, 122, 38)
            p.setBrush(QBrush(qcol(C.RED if self._over_trash else C.PANEL2, 160 if not self._over_trash else 230)))
            p.setPen(QPen(qcol(C.RED if self._over_trash else C.BORDER_B, 255 if self._over_trash else 180),
                          2.0 if self._over_trash else 1.2,
                          Qt.PenStyle.SolidLine if self._over_trash else Qt.PenStyle.DashLine))
            p.drawRoundedRect(trash_rect, 6, 6)
            p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
            p.setPen(QPen(qcol(C.WHITE if self._over_trash else C.TEXT_DIM, 255), 1))
            p.drawText(trash_rect, Qt.AlignmentFlag.AlignCenter, "🗑️ DROP TO DELETE" if self._over_trash else "🗑️ TRASH ZONE")
            p.restore()

        # ── Holographic Fingertip Cursor Reticle ──
        if getattr(self, '_finger_pos', None) is not None:
            fx, fy = self._finger_pos
            p.save()
            act = getattr(self, '_finger_action', None)
            is_2f = (act == "open_2finger")
            is_pick = (act == "pick")
            if is_2f:
                cur_col = qcol(C.GREEN)
                lbl = "✌️ 2-FINGER OPEN"
            elif is_pick:
                cur_col = qcol(C.ACC)
                lbl = "🤏 PINCH & DRAG"
            else:
                cur_col = qcol(C.PRI)
                lbl = "☝️ 1-FINGER DRAG"

            p.setPen(QPen(cur_col, 1.8))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(fx, fy), 14, 14)
            p.drawEllipse(QPointF(fx, fy), 5, 5)
            p.drawLine(QLineF(fx - 22, fy, fx - 8, fy))
            p.drawLine(QLineF(fx + 8, fy, fx + 22, fy))
            p.drawLine(QLineF(fx, fy - 22, fx, fy - 8))
            p.drawLine(QLineF(fx, fy + 8, fx, fy + 22))
            p.setFont(QFont("Courier New", 7, QFont.Weight.Bold))
            p.setPen(QPen(cur_col, 1))
            p.drawText(QRectF(fx + 16, fy - 8, 140, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, lbl)
            p.restore()


        # ── Crisp State Status Pill ─────────────────────────────────────────
        sy = _sy_status
        if self._is_interrupt_flash():
            txt, col, muted_pill = "▲  INTERRUPT", qcol(C.RED), False
        elif self.state in ("STANDBY", "SLEEPING"):
            txt, col, muted_pill = f"○  {self.state}", qcol(C.TEXT_DIM), True
        elif self.muted:
            txt, col, muted_pill = "⊘  MUTED", qcol(C.MUTED_C), True
        elif self.speaking:
            txt, col, muted_pill = "●  SPEAKING", qcol(C.ACC), False
        elif self.state in ("THINKING", "PROCESSING"):
            sym = "◈" if self._blink else "◇"
            txt, col, muted_pill = f"{sym}  PROCESSING", qcol(C.ACC2), False
        elif self.state == "LISTENING":
            sym = "●" if self._blink else "○"
            txt, col, muted_pill = f"{sym}  LISTENING", qcol(C.GREEN), False
        else:
            sym = "●" if self._blink else "○"
            txt, col, muted_pill = f"{sym}  {self.state}", qcol(C.PRI), False

        pill_w, pill_h = 186.0, 26.0
        pill_rect = QRectF(cx - pill_w / 2.0, sy - 6.0, pill_w, pill_h)
        p.setBrush(QBrush(QColor(12, 24, 36, 225)))
        pill_border = QColor(col)
        pill_border.setAlpha(110 if muted_pill else 210)
        p.setPen(QPen(pill_border, 1.1))
        p.drawRoundedRect(pill_rect, 13.0, 13.0)
        p.setFont(_mono_font(9, bold=True))
        p.setPen(QPen(col, 1))
        p.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, txt)

        # VOICE ID sub-label beneath status pill
        _v_ok = getattr(self, "_voice_verified", True)
        _em_ok = getattr(self, "_emergency_mode", False)
        _owner_lock = getattr(self, "_owner_lock_enabled", True)
        if not _owner_lock:
            _v_txt = "OWNER LOCK OFF — OPEN ACCESS"
            _v_col = C.PRI
        elif _v_ok:
            _v_txt = "VOICE ID VERIFIED"
            _v_col = C.GREEN if not self.muted else C.TEXT_DIM
        elif _em_ok:
            _rem = int(getattr(self, "_guest_remaining_sec", 0) or 0)
            if _rem > 0:
                _m, _s = divmod(_rem, 60)
                _v_txt = f"GUEST ACCESS — {_m:02d}:{_s:02d} LEFT (VOICE LOCKED)"
            else:
                _v_txt = "EMERGENCY ACCESS — VOICE LOCKED"
            _v_col = C.ACC2
        else:
            _v_txt = "OFFLINE / STANDBY — VOICE LOCKED"
            _v_col = C.RED
        p.setFont(_mono_font(7, bold=True))
        p.setPen(QPen(qcol(_v_col, 215), 1))
        p.drawText(QRectF(cx - 160.0, sy + 21.0, 320.0, 14.0),
                   Qt.AlignmentFlag.AlignCenter, _v_txt)

        # ── Audio-Reactive Waveform Beneath Core ────────────────────────────
        wy = sy + 36.0
        N, bw = 36, 7
        wx0 = (W - N * bw) / 2.0
        amp = self._amp_disp
        mid = (N - 1) / 2.0
        is_listening = (self.state == "LISTENING" and not self.muted)
        for i in range(N):
            if self.muted or self.state in ("STANDBY", "SLEEPING"):
                hgt = 2
                cl = qcol(C.MUTED_C if self.muted else C.PRI_DIM, 110)
            else:
                env     = (1.0 - abs(i - mid) / mid) ** 0.7
                shimmer = 0.55 + 0.45 * math.sin(self._tick * 0.18 + i * 0.7)
                idle    = 2.5 + 1.5 * math.sin(self._tick * 0.09 + i * 0.6)
                hgt     = int(max(2, min(20, idle + amp * 18.0 * env * shimmer)))
                active_col = C.GREEN if is_listening else (C.ACC if self.speaking else C.PRI)
                cl = qcol(active_col if hgt > 9 else C.PRI_DIM, 235 if hgt > 9 else 160)
            p.fillRect(QRectF(wx0 + i * bw, wy + 20.0 - hgt, bw - 2, hgt), cl)

        p.end()   # end deterministically so the backing store never flushes an active painter

class NetworkPacketFlowMonitor(QWidget):
    """Live packet-flow scope for the ULTRAVIS secure-link panel."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(88)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._history_in: list[float] = [0.0] * 42
        self._history_out: list[float] = [0.0] * 42
        try:
            self._last = psutil.net_io_counters()
        except Exception:
            self._last = None
        self._last_t = time.monotonic()
        self._in_rate = self._out_rate = 0.0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._sample)
        self._timer.start(500)

    def _sample(self) -> None:
        if not self.isVisible():
            return
        now = time.monotonic()
        try:
            cur = psutil.net_io_counters()
        except Exception:
            return
        if self._last is None:
            self._last, self._last_t = cur, now
            return
        dt = max(now - self._last_t, 0.05)
        self._in_rate = max(0.0, (cur.bytes_recv - self._last.bytes_recv) / dt / 1024)
        self._out_rate = max(0.0, (cur.bytes_sent - self._last.bytes_sent) / dt / 1024)
        self._history_in = (self._history_in + [self._in_rate])[-42:]
        self._history_out = (self._history_out + [self._out_rate])[-42:]
        self._last, self._last_t = cur, now
        self.update()

    @staticmethod
    def _rate(value: float) -> str:
        return f"{value / 1024:.1f}M" if value >= 1024 else f"{value:.0f}K"

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect().adjusted(1, 1, -1, -1))
        _draw_panel_frame(p, r)

        # Header
        p.setFont(_display_font(8, bold=True, spacing=0.8))
        p.setPen(QPen(qcol(C.TEXT), 1))
        p.drawText(QRectF(8, 3, 155, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "DATA PACKET FLOW")

        total_rate = self._in_rate + self._out_rate
        p.setFont(_mono_font(8, bold=True))
        p.setPen(QPen(qcol(C.RED), 1))
        p.drawText(QRectF(self.width() - 88, 3, 80, 16),
                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                   self._rate(total_rate))

        # Divider
        p.setPen(QPen(qcol(C.BORDER, 140), 1))
        p.drawLine(QPointF(6, 20), QPointF(self.width() - 6, 20))

        # Plot area with Y-axis scale markers (single red combined line)
        axis_w = 34.0
        graph = QRectF(axis_w + 6, 24, max(1.0, self.width() - axis_w - 14), max(1.0, self.height() - 30))
        combined = [a + b for a, b in zip(self._history_in, self._history_out)]
        scale = max(32.0, max(combined) * 1.15)

        p.setFont(_mono_font(7))
        for i, frac in enumerate((1.0, 0.5, 0.0)):
            y = graph.bottom() - graph.height() * frac
            p.setPen(QPen(qcol(C.BORDER, 110 if frac > 0 else 170), 1,
                          Qt.PenStyle.DotLine if frac > 0 else Qt.PenStyle.SolidLine))
            p.drawLine(QPointF(graph.left(), y), QPointF(graph.right(), y))
            p.setPen(QPen(qcol(C.TEXT_MED), 1))
            lbl = self._rate(scale * frac) if frac > 0 else "0"
            p.drawText(QRectF(3, y - 7, axis_w, 14),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, lbl)

        path = QPainterPath()
        for i, value in enumerate(combined):
            x = graph.left() + graph.width() * i / max(len(combined) - 1, 1)
            y = graph.bottom() - min(value / scale, 1.0) * graph.height()
            pt = QPointF(x, y)
            if i == 0:
                path.moveTo(pt)
            else:
                path.lineTo(pt)
        p.setPen(QPen(qcol(C.RED, 240), 1.9))
        p.drawPath(path)
        p.end()


class NetworkThroughputChart(QWidget):
    """Live download/upload stacked bar chart and thin-stroke circular telemetry donuts."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(132)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._in: list[float] = [0.0] * 16
        self._out: list[float] = [0.0] * 16
        self._tot: list[float] = [0.0] * 16
        try:
            self._last = psutil.net_io_counters()
        except Exception:
            self._last = None
        self._last_t = time.monotonic()
        self._in_rate = 0.0
        self._out_rate = 0.0
        self._peak_in = 512.0
        self._peak_out = 256.0
        self._peak_tot = 512.0
        self._in_pct = 0.0
        self._out_pct = 0.0
        self._act_pct = 0.0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._sample)
        self._timer.start(500)

    def _sample(self) -> None:
        if not self.isVisible():
            return
        now = time.monotonic()
        try:
            cur = psutil.net_io_counters()
        except Exception:
            return
        if self._last is None:
            self._last, self._last_t = cur, now
            return
        dt = max(now - self._last_t, 0.05)
        down = max(0.0, (cur.bytes_recv - self._last.bytes_recv) / dt / 1024.0)
        up = max(0.0, (cur.bytes_sent - self._last.bytes_sent) / dt / 1024.0)
        tot = down + up

        self._in_rate = down
        self._out_rate = up
        self._in = (self._in + [down])[-16:]
        self._out = (self._out + [up])[-16:]
        self._tot = (self._tot + [tot])[-16:]
        self._last, self._last_t = cur, now

        self._peak_in = max(512.0, max(self._in) * 1.10, self._peak_in * 0.98)
        self._peak_out = max(256.0, max(self._out) * 1.10, self._peak_out * 0.98)
        self._peak_tot = max(512.0, max(self._tot) * 1.10, self._peak_tot * 0.98)

        self._in_pct = min(100.0, (down / self._peak_in) * 100.0) if down > 0.05 else 0.0
        self._out_pct = min(100.0, (up / self._peak_out) * 100.0) if up > 0.05 else 0.0
        self._act_pct = min(100.0, (tot / self._peak_tot) * 100.0) if tot > 0.05 else 0.0

        self.update()

    def set_snapshot(self, snapshot: dict) -> None:
        """Optional adapter snapshot hook (keeps telemetry synchronized)."""
        pass

    @staticmethod
    def _rate(value: float) -> str:
        return f"{value / 1024:.1f}M/s" if value >= 1024 else f"{value:.0f}K/s"

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        W, H = float(self.width()), float(self.height())
        r = QRectF(1.0, 1.0, W - 2.0, H - 2.0)
        _draw_panel_frame(p, r)

        # Header
        p.setFont(_display_font(8, bold=True, spacing=1.0))
        p.setPen(QPen(qcol(C.TEXT_MED), 1))
        p.drawText(QRectF(10, 5, 190, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "DATA PACKET FLOW")

        p.setFont(_mono_font(8, bold=True))
        p.setPen(QPen(qcol(C.PRI), 1))
        p.drawText(QRectF(W - 96, 5, 86, 16),
                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                   self._rate(self._in_rate))

        p.setPen(QPen(qcol(C.BORDER, 160), 1))
        p.drawLine(QPointF(10, 23), QPointF(W - 10, 23))

        # Single smooth glowing cyan spline line chart with vertical gradient fill
        graph = QRectF(12.0, 30.0, max(1.0, W - 24.0), max(24.0, H - 56.0))
        vals = list(self._in)
        scale = max(64.0, max(vals) * 1.25)

        # Subtle horizontal grid lines
        p.setPen(QPen(qcol(C.BORDER, 100), 1, Qt.PenStyle.DotLine))
        for frac in (0.0, 0.5, 1.0):
            gy = graph.bottom() - graph.height() * frac
            p.drawLine(QPointF(graph.left(), gy), QPointF(graph.right(), gy))

        n = len(vals)
        if n >= 2:
            pts: list[QPointF] = []
            for i, v in enumerate(vals):
                px = graph.left() + (i / (n - 1)) * graph.width()
                py = graph.bottom() - min(1.0, max(0.0, v / scale)) * (graph.height() - 4.0) - 2.0
                pts.append(QPointF(px, py))

            # Build smooth cubic spline path
            line_path = QPainterPath(pts[0])
            for i in range(n - 1):
                mid_x = (pts[i].x() + pts[i + 1].x()) * 0.5
                line_path.cubicTo(QPointF(mid_x, pts[i].y()), QPointF(mid_x, pts[i + 1].y()), pts[i + 1])

            # Vertical gradient fill underneath
            fill_path = QPainterPath(line_path)
            fill_path.lineTo(pts[-1].x(), graph.bottom())
            fill_path.lineTo(pts[0].x(), graph.bottom())
            fill_path.closeSubpath()

            grad = QLinearGradient(0, graph.top(), 0, graph.bottom())
            grad.setColorAt(0.0, qcol(C.PRI, 115))
            grad.setColorAt(0.7, qcol(C.PRI, 28))
            grad.setColorAt(1.0, qcol(C.PRI, 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(grad))
            p.drawPath(fill_path)

            # Soft outer glow + crisp cyan stroke
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(qcol(C.PRI, 65), 4.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawPath(line_path)
            p.setPen(QPen(qcol(C.PRI, 245), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawPath(line_path)

            # Glowing endpoint beacon
            last_pt = pts[-1]
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(qcol(C.PRI, 110)))
            p.drawEllipse(last_pt, 5.0, 5.0)
            p.setBrush(QBrush(qcol(C.WHITE, 245)))
            p.drawEllipse(last_pt, 2.2, 2.2)

        # Footer stats: ● INBOUND   <speed>    ● LIVE THROUGHPUT
        fy = H - 20.0
        p.setPen(QPen(qcol(C.BORDER, 120), 1))
        p.drawLine(QPointF(10, fy - 2), QPointF(W - 10, fy - 2))

        p.setFont(_mono_font(7, bold=True))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(qcol(C.PRI)))
        p.drawEllipse(QPointF(14.0, fy + 8.0), 2.6, 2.6)
        p.setPen(QPen(qcol(C.TEXT_MED), 1))
        p.drawText(QRectF(21, fy, 130, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   f"INBOUND  {self._rate(self._in_rate)}")

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(qcol(C.GREEN)))
        p.drawEllipse(QPointF(W - 112.0, fy + 8.0), 2.6, 2.6)
        p.setPen(QPen(qcol(C.GREEN), 1))
        p.drawText(QRectF(W - 105, fy, 95, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   "LIVE THROUGHPUT")
        p.end()


class SecureLinkStatus(QWidget):
    """Sector Network topology graph; never displays a synthetic link score."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(122)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._pulse = 0.0
        self._connections = -1
        self._interfaces = -1
        self._link_percent = -1.0
        self._peers: tuple[str, ...] = ()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._step)
        self._timer.start(100)

    def _step(self) -> None:
        if not self.isVisible():
            return
        self._pulse = (self._pulse + 0.14) % (math.pi * 2)
        self.update()

    def set_snapshot(self, snapshot: dict) -> None:
        values = (snapshot.get("connections", -1), snapshot.get("interfaces", -1),
                  snapshot.get("link_percent", -1.0), tuple(snapshot.get("peers", ())))
        if values != (self._connections, self._interfaces, self._link_percent, self._peers):
            self._connections, self._interfaces, self._link_percent, self._peers = values
            self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect().adjusted(1, 1, -1, -1))
        _draw_panel_frame(p, r)

        p.setFont(_display_font(7, bold=True, spacing=0.8))
        p.setPen(QPen(qcol(C.TEXT), 1))
        p.drawText(QRectF(8, 3, 130, 14), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "SECTOR NETWORK")

        p.setFont(_mono_font(7, bold=True))
        if self._link_percent >= 0:
            status_txt = f"{self._link_percent:.0f}% UP"
            status_col = qcol(C.GREEN if self._link_percent > 0 else C.ACC2)
        else:
            status_txt = "N/A"
            status_col = qcol(C.TEXT_DIM)
        p.setPen(QPen(status_col, 1))
        p.drawText(QRectF(self.width() - 92, 3, 84, 14),
                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, status_txt)

        p.setPen(QPen(qcol(C.BORDER, 140), 1))
        p.drawLine(QPointF(6, 18), QPointF(self.width() - 6, 18))

        cx, cy = self.width() * 0.5, 60.0
        rx = max(48.0, self.width() * 0.34)
        ry = 23.0

        # Subtle reference ring
        p.setPen(QPen(qcol(C.BORDER, 90), 1.0, Qt.PenStyle.DotLine))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(cx, cy), rx * 0.88, ry * 0.92)

        peers = self._peers
        for i, peer in enumerate(peers):
            angle = (-math.pi / 2) + (math.pi * 2 * i / max(len(peers), 1))
            x, y = cx + math.cos(angle) * rx, cy + math.sin(angle) * ry
            p.setPen(QPen(qcol(C.PRI_DIM, 165), 1.0))
            p.drawLine(QPointF(cx, cy), QPointF(x, y))

            radius = 3.0 + 0.5 * math.sin(self._pulse + i * 0.9)
            p.setBrush(QBrush(qcol(C.PANEL2)))
            p.setPen(QPen(qcol(C.ACC, 220), 1.3))
            p.drawEllipse(QPointF(x, y), radius + 1.8, radius + 1.8)
            p.setBrush(QBrush(qcol(C.PRI)))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QPointF(x, y), 2.0, 2.0)

            label = peer if len(peer) <= 15 else peer[:13] + ".."
            p.setFont(_mono_font(6))
            lw = min(84.0, max(44.0, len(label) * 5.2 + 8.0))
            lx = max(6.0, min(self.width() - lw - 6.0, x - lw / 2.0))
            ly = y + 6.0 if y >= cy else y - 16.0
            pill = QRectF(lx, ly, lw, 11.0)
            p.setBrush(QBrush(qcol(C.PANEL, 220)))
            p.setPen(QPen(qcol(C.BORDER, 160), 0.8))
            p.drawRoundedRect(pill, 2.0, 2.0)
            p.setPen(QPen(qcol(C.TEXT_MED), 1))
            p.drawText(pill, Qt.AlignmentFlag.AlignCenter, label)

        # Central local core node
        p.setPen(QPen(qcol(C.PRI, 170), 1.2))
        p.setBrush(QBrush(qcol(C.PRI_GHO, 220)))
        p.drawEllipse(QPointF(cx, cy), 8.5, 8.5)
        p.setPen(QPen(qcol(C.WHITE, 230), 1.2))
        p.setBrush(QBrush(qcol(C.PRI)))
        p.drawEllipse(QPointF(cx, cy), 3.2, 3.2)

        if not peers:
            p.setFont(_mono_font(7))
            p.setPen(QPen(qcol(C.TEXT_DIM), 1))
            p.drawText(QRectF(8, cy + 14, self.width() - 16, 14),
                       Qt.AlignmentFlag.AlignCenter, "NO ACTIVE TCP PEERS")

        p.setFont(_mono_font(6))
        p.setPen(QPen(qcol(C.TEXT_DIM), 1))
        sessions = f"{self._connections} TCP" if self._connections >= 0 else "TCP N/A"
        ifaces = f"{self._interfaces} IFACES UP" if self._interfaces >= 0 else "IFACE N/A"
        p.drawText(QRectF(8, self.height() - 15, self.width() - 16, 12),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   f"NODE: LOCAL  ·  {sessions}  ·  {ifaces}")
        p.end()


class RadialGauge(QWidget):
    """Semicircular analog needle gauge with glowing cyan/emerald arcs and animated needle."""

    def __init__(self, label: str, color: str = C.PRI, parent=None):
        super().__init__(parent)
        self._label, self._color = label, color
        self._value, self._disp_val, self._text = 0.0, 0.0, "0%"
        self._peak = 0.0
        self.setMinimumSize(116, 112)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(118)
        self._anim = QTimer(self)
        self._anim.setInterval(30)
        self._anim.timeout.connect(self._step_needle)

    def _step_needle(self) -> None:
        diff = self._value - self._disp_val
        if abs(diff) < 0.25:
            self._disp_val = self._value
            self._anim.stop()
        else:
            self._disp_val += diff * 0.22
        self.update()

    def set_value(self, value: float, text: str) -> None:
        value = max(0.0, min(100.0, float(value)))
        new_peak = value if text != "N/A" else 0.0
        if (value, text, round(new_peak, 1)) != (self._value, self._text, round(self._peak, 1)):
            self._value, self._text, self._peak = value, text, new_peak
            if not self._anim.isActive():
                self._anim.start()
            self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        W, H = float(self.width()), float(self.height())
        r = QRectF(1.0, 1.0, W - 2.0, H - 2.0)

        _draw_panel_frame(p, r, fill=QColor(10, 20, 32, 220), border=qcol(C.BORDER), radius=8.0)

        # Header Label
        p.setFont(_display_font(8, bold=True, spacing=1.0))
        p.setPen(QPen(qcol(C.TEXT_MED), 1))
        p.drawText(QRectF(6, 4, W - 12, 15), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._label)

        # Active arc color
        if self._text == "N/A":
            val_col = C.TEXT_DIM
        elif self._value > 85:
            val_col = C.RED
        elif self._value > 65:
            val_col = C.ACC2
        else:
            val_col = self._color

        # Mini live status dot top-right
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(qcol(val_col, 225)))
        p.drawEllipse(QPointF(W - 11.0, 11.5), 2.5, 2.5)

        # Semicircle geometry (180° left to 0° right)
        R = min(W * 0.40, H * 0.54)
        cx, cy = W / 2.0, H - 28.0
        arc_rect = QRectF(cx - R, cy - R, R * 2.0, R * 2.0)

        # Background track
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(qcol(C.BORDER, 185), 5.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(arc_rect, 180 * 16, -180 * 16)

        # Glow + active value arc
        frac = max(0.0, min(1.0, self._disp_val / 100.0))
        active_span = 180.0 * frac
        if active_span > 0.5 and self._text != "N/A":
            glow_c = qcol(val_col, 70)
            p.setPen(QPen(glow_c, 8.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawArc(arc_rect, 180 * 16, int(-active_span * 16))
            p.setPen(QPen(qcol(val_col, 240), 4.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawArc(arc_rect, 180 * 16, int(-active_span * 16))

        # Scale ticks along outer semicircle
        for i in range(11):
            tf = i / 10.0
            ang = math.radians(180.0 - 180.0 * tf)
            ca, sa = math.cos(ang), math.sin(ang)
            maj = (i % 5 == 0)
            r_in = R - (6.0 if maj else 3.5)
            r_out = R + (4.5 if maj else 2.5)
            p.setPen(QPen(qcol(val_col if (self._text != "N/A" and tf <= frac) else C.TEXT_DIM, 200 if maj else 100),
                          1.2 if maj else 0.8))
            p.drawLine(QPointF(cx + ca * r_in, cy - sa * r_in),
                       QPointF(cx + ca * r_out, cy - sa * r_out))

        # Animated analog needle
        n_ang = math.radians(180.0 - 180.0 * frac)
        nx = cx + math.cos(n_ang) * (R - 5.0)
        ny = cy - math.sin(n_ang) * (R - 5.0)
        p.setPen(QPen(qcol(C.WHITE, 235), 1.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(cx, cy), QPointF(nx, ny))
        # Center pivot hub
        p.setPen(QPen(qcol(val_col, 220), 1.4))
        p.setBrush(QBrush(qcol(C.DARK)))
        p.drawEllipse(QPointF(cx, cy), 4.2, 4.2)

        # Crisp readout below pivot
        p.setFont(_mono_font(10, bold=True))
        p.setPen(QPen(qcol(C.WHITE if self._text != "N/A" else C.TEXT_DIM), 1))
        p.drawText(QRectF(4, H - 20, W - 8, 17), Qt.AlignmentFlag.AlignCenter, self._text)
        p.end()


class MetricBar(QWidget):
    """Standardized telemetry bar with uniform height, rounded track, and tabular readout."""

    def __init__(self, label: str, color: str = C.PRI, parent=None):
        super().__init__(parent)
        self._label = label
        self._color = color
        self._value = 0.0
        self._text  = "N/A"
        self.setFixedHeight(36)
        self.setMinimumWidth(80)

    def set_value(self, pct: float, text: str):
        v = max(0.0, min(100.0, pct))
        if v == self._value and text == self._text:
            return
        self._value = v
        self._text  = text
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        W, H = self.width(), self.height()

        p.setBrush(QBrush(qcol(C.PANEL2)))
        p.setPen(QPen(qcol(C.BORDER), 1))
        p.drawRoundedRect(QRectF(0.5, 0.5, W - 1, H - 1), 3, 3)

        bar_h   = 5.0
        bar_y   = H - bar_h - 5.0
        bar_w   = W - 14.0
        bar_x   = 7.0
        fill_w  = bar_w * self._value / 100.0

        p.setBrush(QBrush(qcol(C.BAR_BG)))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(bar_x, bar_y, bar_w, bar_h), 2.5, 2.5)

        unavail = (self._text in ("N/A", "--"))
        if unavail:
            bar_col = qcol(C.TEXT_DIM)
        elif self._value > 85:
            bar_col = qcol(C.RED)
        elif self._value > 65:
            bar_col = qcol(C.ACC2)
        else:
            bar_col = qcol(self._color)

        if not unavail and fill_w > 1.0:
            p.setBrush(QBrush(bar_col))
            p.drawRoundedRect(QRectF(bar_x, bar_y, max(5.0, fill_w), bar_h), 2.5, 2.5)

        p.setFont(_mono_font(8, bold=True))
        p.setPen(QPen(qcol(C.TEXT_MED), 1))
        p.drawText(QRectF(8, 3, 60, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._label)

        p.setFont(_mono_font(9, bold=True))
        p.setPen(QPen(bar_col if not unavail else qcol(C.TEXT_DIM), 1))
        p.drawText(QRectF(66, 2, W - 74, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, self._text)
        p.end()


class SystemHealthLogWidget(QWidget):
    """2-column system health stats card with enlarged readable status rows."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(96)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._lines = [
            ("PROCS",     "NOMINAL",     C.PRI),
            ("RAM LOAD",  "NOMINAL",     C.GREEN),
            ("THREADS",   "DAEMON SYNC", C.PRI),
            ("INTEGRITY", "VERIFIED",    C.GREEN),
        ]

    def update_status(self, snapshot: dict) -> None:
        if not snapshot:
            return
        mem = snapshot.get("mem", 0.0)
        procs = snapshot.get("proc_count", 0)
        p_str = f"{procs} ACTIVE" if procs > 0 else "NOMINAL"
        ram_col = C.RED if mem >= 85 else (C.ACC2 if mem >= 70 else C.GREEN)
        self._lines = [
            ("PROCS",     p_str,                 C.PRI),
            ("RAM LOAD",  f"{mem:.0f}% OPTIMAL" if mem < 85 else f"{mem:.0f}% HIGH", ram_col),
            ("THREADS",   "DAEMON SYNC",         C.PRI),
            ("INTEGRITY", "REALTIME OK",         C.GREEN),
        ]
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        W, H = float(self.width()), float(self.height())
        r = QRectF(1.0, 1.0, W - 2.0, H - 2.0)
        _draw_panel_frame(p, r)

        p.setFont(_display_font(9, bold=True, spacing=1.0))
        p.setPen(QPen(qcol(C.TEXT_MED), 1))
        p.drawText(QRectF(12, 6, 180, 17), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "SYSTEM HEALTH")
        p.setFont(_mono_font(7, bold=True))
        p.setPen(QPen(qcol(C.GREEN), 1))
        p.drawText(QRectF(W - 68, 6, 56, 17), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "● LIVE")

        p.setPen(QPen(qcol(C.BORDER, 150), 1))
        p.drawLine(QPointF(12, 25), QPointF(W - 12, 25))

        # 2-column grid for PROCS | RAM LOAD / THREADS | INTEGRITY
        col_w = (W - 26.0) / 2.0
        for i, (key, val, col) in enumerate(self._lines):
            row = i // 2
            cx = 12.0 + (i % 2) * (col_w + 4.0)
            ry = 31.0 + row * 30.0
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(qcol(col, 235)))
            p.drawEllipse(QPointF(cx + 3.5, ry + 13.0), 2.8, 2.8)

            p.setFont(_mono_font(7, bold=True))
            p.setPen(QPen(qcol(C.TEXT_DIM), 1))
            p.drawText(QRectF(cx + 11.0, ry, col_w - 12.0, 12.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, key)

            p.setFont(_mono_font(8, bold=True))
            p.setPen(QPen(qcol(col if col in (C.RED, C.ACC2) else C.WHITE), 1))
            p.drawText(QRectF(cx + 11.0, ry + 12.5, col_w - 12.0, 14.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, val)
        p.end()


class _PillToggleSwitch(QWidget):
    """Compact rounded pill slider toggle switch matching the clean toggle style."""

    toggled = pyqtSignal(bool)

    def __init__(self, checked: bool = False, parent=None):
        super().__init__(parent)
        self._checked = bool(checked)
        self.setFixedSize(44, 22)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, checked: bool, emit_signal: bool = False) -> None:
        val = bool(checked)
        if val == self._checked:
            return
        self._checked = val
        self.update()
        if emit_signal:
            self.toggled.emit(self._checked)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.setChecked(not self._checked, emit_signal=True)
            event.accept()
            return
        super().mousePressEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = float(self.width()), float(self.height())
        track = QRectF(1.0, 1.0, w - 2.0, h - 2.0)
        radius = (h - 2.0) / 2.0
        if self._checked:
            p.setBrush(QBrush(qcol(C.PRI, 70)))
            p.setPen(QPen(qcol(C.PRI, 220), 1.3))
        else:
            p.setBrush(QBrush(qcol(C.BAR_BG, 230)))
            p.setPen(QPen(qcol(C.BORDER_B, 140), 1.1))
        p.drawRoundedRect(track, radius, radius)

        knob_d = h - 8.0
        kx = (w - knob_d - 4.0) if self._checked else 4.0
        ky = 4.0
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(qcol(C.PRI if self._checked else C.TEXT_DIM, 250)))
        p.drawEllipse(QRectF(kx, ky, knob_d, knob_d))
        p.end()


class LiveHudDock(QWidget):
    """Compact pill-toggle dock with LIVE HUD and VOICE LOCK switches."""

    toggled = pyqtSignal(bool)
    owner_lock_toggled = pyqtSignal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(142)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._on = False
        self._owner_lock = True

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(8)

        hdr = QLabel("ACCESS & VISION")
        hdr.setFont(_display_font(8, bold=True, spacing=1.2))
        hdr.setStyleSheet(f"color: {C.TEXT_MED}; background: transparent; border: none;")
        lay.addWidget(hdr)

        def _make_row(title: str, sub: str, initial: bool) -> tuple[QFrame, QLabel, QLabel, _PillToggleSwitch]:
            box = QFrame()
            box.setMinimumHeight(46)
            box.setStyleSheet(f"""
                QFrame {{
                    background: rgba(12, 24, 36, 215);
                    border: 1px solid {C.BORDER_B};
                    border-radius: 8px;
                }}
            """)
            bl = QHBoxLayout(box)
            bl.setContentsMargins(12, 7, 10, 7)
            bl.setSpacing(8)
            tl = QVBoxLayout()
            tl.setSpacing(2)
            name_lbl = QLabel(title)
            name_lbl.setFont(_mono_font(8, bold=True))
            name_lbl.setStyleSheet(f"color: {C.WHITE}; background: transparent; border: none;")
            state_lbl = QLabel(sub)
            state_lbl.setFont(_mono_font(7, bold=True))
            state_lbl.setStyleSheet(f"color: {C.PRI if initial else C.TEXT_DIM}; background: transparent; border: none;")
            tl.addWidget(name_lbl)
            tl.addWidget(state_lbl)
            bl.addLayout(tl, stretch=1)
            sw = _PillToggleSwitch(initial)
            bl.addWidget(sw)
            return box, name_lbl, state_lbl, sw

        hud_box, _, self._hud_state_lbl, self._hud_switch = _make_row(
            "LIVE HUD", "OFF", False
        )
        self._hud_switch.toggled.connect(self._on_hud_toggled)
        lay.addWidget(hud_box)

        self._owner_box, _, self._owner_state_lbl, self._owner_switch = _make_row(
            "VOICE LOCK", "ON", True
        )
        self._owner_switch.toggled.connect(self._on_owner_lock_toggled)
        lay.addWidget(self._owner_box)

    def set_voice_lock_visible(self, visible: bool) -> None:
        """Hide the VOICE LOCK toggle whenever voice is NOT verified as the owner."""
        if hasattr(self, "_owner_box"):
            self._owner_box.setVisible(bool(visible))
            self.setMinimumHeight(142 if visible else 92)
            self.updateGeometry()

    def _on_hud_toggled(self, on: bool) -> None:
        self._on = bool(on)
        self._hud_state_lbl.setText("ON" if on else "OFF")
        self._hud_state_lbl.setStyleSheet(
            f"color: {C.PRI if on else C.TEXT_DIM}; background: transparent; border: none;"
        )
        self.toggled.emit(self._on)

    def _on_owner_lock_toggled(self, on: bool) -> None:
        self._owner_lock = bool(on)
        self._owner_state_lbl.setText("ON" if on else "OFF — OPEN")
        self._owner_state_lbl.setStyleSheet(
            f"color: {C.GREEN if on else C.ACC2}; background: transparent; border: none;"
        )
        self.owner_lock_toggled.emit(self._owner_lock)

    def set_state(self, on: bool) -> None:
        on = bool(on)
        self._on = on
        self._hud_switch.setChecked(on, emit_signal=False)
        self._hud_state_lbl.setText("ON" if on else "OFF")
        self._hud_state_lbl.setStyleSheet(
            f"color: {C.PRI if on else C.TEXT_DIM}; background: transparent; border: none;"
        )
        self.update()

    def set_owner_lock(self, on: bool) -> None:
        on = bool(on)
        self._owner_lock = on
        self._owner_switch.setChecked(on, emit_signal=False)
        self._owner_state_lbl.setText("ON" if on else "OFF — OPEN")
        self._owner_state_lbl.setStyleSheet(
            f"color: {C.GREEN if on else C.ACC2}; background: transparent; border: none;"
        )
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect().adjusted(1, 1, -1, -1))
        _draw_panel_frame(p, r)
        p.end()
        p.setPen(QPen(qcol(C.GREEN if self._on else C.TEXT_DIM), 1))
        p.drawText(QRectF(self.width() - 60, 3, 52, 16),
                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                   "ON" if self._on else "OFF")
        p.setPen(QPen(qcol(C.BORDER, 140), 1))
        p.drawLine(QPointF(6, 20), QPointF(self.width() - 6, 20))
        p.end()


class NetworkTopologyWidget(QWidget):
    """Dedicated Network Topology dot-and-line glowing cyan node mesh card."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(98)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        W, H = float(self.width()), float(self.height())
        r = QRectF(1.0, 1.0, W - 2.0, H - 2.0)
        _draw_panel_frame(p, r)

        p.setFont(_display_font(8, bold=True, spacing=1.0))
        p.setPen(QPen(qcol(C.TEXT_MED), 1))
        p.drawText(QRectF(10, 4, W - 70, 15), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   "NETWORK TOPOLOGY")
        p.setFont(_mono_font(6, bold=True))
        p.setPen(QPen(qcol(C.PRI), 1))
        p.drawText(QRectF(W - 72, 4, 62, 15), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                   "● MESH")
        p.setPen(QPen(qcol(C.BORDER, 150), 1))
        p.drawLine(QPointF(10, 21), QPointF(W - 10, 21))

        nodes = [
            (W * 0.50, 56.0, "KERNEL",    C.GREEN, True),
            (W * 0.16, 39.0, "127.0.0.1", C.PRI,   False),
            (W * 0.84, 39.0, "GATEWAY",   C.PRI,   False),
            (W * 0.22, 75.0, "LOCAL LAN", C.PRI,   False),
            (W * 0.78, 75.0, "AES-256",   C.GREEN, False),
        ]
        edges = [(0, 1), (0, 2), (0, 3), (0, 4), (1, 3), (2, 4), (3, 4)]
        p.setPen(QPen(qcol(C.PRI_DIM, 145), 1.0))
        for a, b in edges:
            p.drawLine(QPointF(nodes[a][0], nodes[a][1]), QPointF(nodes[b][0], nodes[b][1]))

        for nx, ny, lbl, col, is_core in nodes:
            glow_r = 9.0 if is_core else 5.8
            dot_r = 4.2 if is_core else 2.8
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(qcol(col, 68)))
            p.drawEllipse(QPointF(nx, ny), glow_r, glow_r)
            p.setBrush(QBrush(qcol(col, 240)))
            p.drawEllipse(QPointF(nx, ny), dot_r, dot_r)
            p.setFont(_mono_font(6, bold=is_core))
            p.setPen(QPen(qcol(C.WHITE if is_core else C.TEXT_MED), 1))
            p.drawText(QRectF(nx - 40, ny + (8.0 if is_core else 5.5), 80, 11),
                       Qt.AlignmentFlag.AlignCenter, lbl)
        p.end()


class CybersecurityWidget(QWidget):
    """Dedicated Firewall & Integrity status card (separated from Network Topology)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(86)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._firewall_pct = 100.0
        self._integrity_pct = 100.0
        self._ports_text = "ACTIVE"
        self._threat_text = "0 THREATS"
        self._crypto_text = "AES-256"
        self._status_text = "100% OK"
        self._pulse = 0.0

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._sample)
        self._timer.start(1500)
        self._sample()

    def _sample(self) -> None:
        if not self.isVisible():
            return
        try:
            conns = psutil.net_connections(kind="tcp")
            listening = sum(1 for c in conns if c.status == psutil.CONN_LISTEN)
            self._firewall_pct = 100.0
            self._ports_text = f"{listening} LISTEN" if listening > 0 else "ACTIVE"
            self._threat_text = "0 THREATS"
        except Exception:
            self._firewall_pct = 100.0
            self._ports_text = "ACTIVE"
            self._threat_text = "0 THREATS"

        try:
            mem = psutil.virtual_memory().percent
            integrity = max(10.0, 100.0 - max(0.0, (mem - 85.0) * 2.0))
            self._integrity_pct = round(integrity, 1)
            self._status_text = f"{int(self._integrity_pct)}% OK" if integrity > 80 else f"{int(self._integrity_pct)}% WARN"
            self._crypto_text = "AES-256"
        except Exception:
            self._integrity_pct = 100.0
            self._status_text = "100% OK"
            self._crypto_text = "AES-256"
        self.update()

    def update_status(self, snapshot: dict) -> None:
        if not snapshot:
            return
        mem = snapshot.get("mem", 0.0)
        integrity = max(10.0, 100.0 - max(0.0, (mem - 85.0) * 2.0))
        self._integrity_pct = round(integrity, 1)
        self._status_text = f"{int(self._integrity_pct)}% OK" if integrity > 80 else f"{int(self._integrity_pct)}% WARN"
        self.update()

    @staticmethod
    def _draw_shield(p: QPainter, cx: float, cy: float, r: float, has_check: bool = False, col: str = C.PRI) -> None:
        path = QPainterPath()
        top_y = cy - r * 0.75
        bot_y = cy + r * 0.85
        w = r * 0.72
        path.moveTo(cx, top_y)
        path.lineTo(cx + w, top_y + r * 0.25)
        path.lineTo(cx + w, cy + r * 0.2)
        path.quadTo(cx + w * 0.8, bot_y - r * 0.1, cx, bot_y)
        path.quadTo(cx - w * 0.8, bot_y - r * 0.1, cx - w, cy + r * 0.2)
        path.lineTo(cx - w, top_y + r * 0.25)
        path.closeSubpath()
        p.setBrush(QBrush(qcol(col, 40)))
        p.setPen(QPen(qcol(col, 220), 1.2))
        p.drawPath(path)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        W, H = float(self.width()), float(self.height())

        # Header (outer box covering & title removed; status badge kept)
        p.setFont(_mono_font(6, bold=True))
        p.setPen(QPen(qcol(C.GREEN), 1))
        p.drawText(QRectF(W - 76, 4, 66, 15), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                   "● ARMORED")

        # Two crisp status rows: FIREWALL + INTEGRITY
        rows = (
            ("FIREWALL",  self._ports_text,  self._threat_text, C.PRI,   26.0, self._firewall_pct),
            ("INTEGRITY", self._status_text, "KERNEL ARMORED",  C.GREEN if self._integrity_pct > 80 else C.ACC2, 54.0, self._integrity_pct),
        )
        for name, stat1, stat2, col, y, pct in rows:
            cx, cy = 22.0, y + 11.0
            self._draw_shield(p, cx, cy, 7.5, has_check=True, col=col)
            tx = 36.0
            tw = W - 46.0
            p.setFont(_mono_font(7, bold=True))
            p.setPen(QPen(qcol(C.WHITE), 1))
            p.drawText(QRectF(tx, y - 1, tw * 0.55, 13), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, name)
            p.setPen(QPen(qcol(col), 1))
            p.drawText(QRectF(tx + tw * 0.45, y - 1, tw * 0.55, 13), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{stat1} • {stat2}")

            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(qcol(C.BAR_BG)))
            p.drawRoundedRect(QRectF(tx, y + 14.0, tw, 4.0), 2.0, 2.0)
            p.setBrush(QBrush(qcol(col, 230)))
            p.drawRoundedRect(QRectF(tx, y + 14.0, max(4.0, tw * (pct / 100.0)), 4.0), 2.0, 2.0)
        p.end()


# Simplified continent point data for tactical 3D holographic globe
_CONTINENT_POINTS = (
    # North America
    (55, -120), (50, -100), (45, -90), (40, -100), (35, -90), (35, -115), (60, -140), (30, -100), (20, -100),
    (48, -122), (38, -122), (34, -118), (42, -71), (30, -82), (25, -80), (65, -150),
    # South America
    (5, -60), (0, -70), (-10, -60), (-15, -48), (-23, -46), (-34, -58), (-45, -68), (-5, -80), (-20, -70),
    # Europe
    (52, 0), (48, 2), (52, 13), (45, 9), (40, -4), (38, 23), (55, 37), (60, 25), (60, 10),
    # Africa
    (30, 31), (25, 15), (15, 0), (5, 10), (0, 20), (-15, 25), (-25, 30), (-34, 18), (10, 40), (0, 40),
    # Asia
    (35, 105), (30, 120), (40, 116), (55, 83), (60, 100), (28, 77), (20, 80), (13, 100), (35, 137),
    (1, 104), (25, 55), (32, 53), (50, 130), (60, 150),
    # Australia
    (-25, 135), (-33, 151), (-37, 145), (-32, 116), (-20, 118), (-20, 148), (-12, 132),
)


class TacticalGlobeMapWidget(QWidget):
    """Dual rotating tactical radar/globe tracking displays with crisp coordinate readouts."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(106)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._phase = 0.0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(50)

    def _tick(self):
        if not self.isVisible():
            return
        self._phase = (self._phase + 1.0) % 360.0
        self.update()

    def _draw_globe(self, p: QPainter, cx: float, cy: float, R: float, base_lon_offset: float, label: str):
        p.setBrush(QBrush(qcol(C.PANEL, 230)))
        p.setPen(QPen(qcol(C.BORDER_B, 175), 1.1))
        p.drawEllipse(QPointF(cx, cy), R, R)

        # Subtle crosshair grid inside radar/globe
        p.setPen(QPen(qcol(C.PRI_DIM, 55), 0.8))
        p.drawLine(QPointF(cx - R, cy), QPointF(cx + R, cy))
        p.drawLine(QPointF(cx, cy - R), QPointF(cx, cy + R))
        p.drawEllipse(QPointF(cx, cy), R * 0.52, R * 0.52)

        cb = R + 4.0
        _draw_corner_brackets(p, QRectF(cx - cb, cy - cb, cb * 2.0, cb * 2.0), qcol(C.PRI_DIM, 175), size=5.0, width=1.0)

        tilt = math.radians(14.0)
        cos_tilt, sin_tilt = math.cos(tilt), math.sin(tilt)

        for lat_deg in (-60, -30, 0, 30, 60):
            phi = math.radians(lat_deg)
            lat_r = R * math.cos(phi)
            lat_y = cy - R * math.sin(phi) * cos_tilt
            lat_h = lat_r * sin_tilt * 0.42
            p.setPen(QPen(qcol(C.PRI_DIM, 105 if lat_deg == 0 else 45), 0.9 if lat_deg == 0 else 0.7))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(cx, lat_y), lat_r, max(1.5, lat_h))

        p.setPen(QPen(qcol(C.PRI_DIM, 65), 0.75))
        cur_rot = self._phase + base_lon_offset
        for lon_deg in range(0, 360, 30):
            rel_lon = math.radians((lon_deg + cur_rot) % 360.0)
            if math.cos(rel_lon) > 0:
                p.drawEllipse(QPointF(cx, cy), abs(R * math.sin(rel_lon)), R)

        for lat, lon in _CONTINENT_POINTS:
            phi = math.radians(lat)
            lam = math.radians(lon + cur_rot)
            z = math.cos(phi) * math.cos(lam)
            if z > 0.05:
                x = math.cos(phi) * math.sin(lam)
                y = -math.sin(phi)
                y_tilted = y * cos_tilt - z * sin_tilt
                z_tilted = y * sin_tilt + z * cos_tilt
                if z_tilted > 0:
                    px = cx + x * R
                    py = cy + y_tilted * R
                    alpha = int(90 + 165 * z_tilted)
                    sz = 1.9 if z_tilted > 0.4 else 1.3
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QBrush(qcol(C.PRI, alpha)))
                    p.drawEllipse(QPointF(px, py), sz, sz)

        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(qcol(C.PRI, 200), 1.3))
        p.drawArc(QRectF(cx - R, cy - R, R * 2, R * 2), 45 * 16, 90 * 16)
        p.drawArc(QRectF(cx - R, cy - R, R * 2, R * 2), 225 * 16, 90 * 16)

        p.setFont(_mono_font(6, bold=True))
        p.setPen(QPen(qcol(C.TEXT_MED), 1))
        p.drawText(QRectF(cx - 56, cy + R + 5, 112, 12), Qt.AlignmentFlag.AlignCenter, label)

    def paintEvent(self, _event):
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        W, H = float(self.width()), float(self.height())

        # Curved outer panel covering & SPATIAL TRACKING header
        _draw_panel_frame(p, QRectF(1.0, 1.0, W - 2.0, H - 2.0))
        p.setFont(_display_font(8, bold=True, spacing=1.0))
        p.setPen(QPen(qcol(C.TEXT_MED), 1))
        p.drawText(QRectF(10, 4, 170, 15), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "SPATIAL TRACKING")
        p.setFont(_mono_font(6, bold=True))
        p.setPen(QPen(qcol(C.GREEN), 1))
        p.drawText(QRectF(W - 96, 4, 86, 15), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "● ORBIT SYNC")
        p.setPen(QPen(qcol(C.BORDER, 150), 1))
        p.drawLine(QPointF(10, 21), QPointF(W - 10, 21))

        # Mini wireframe radar/globe reticle on the left
        R = 32.0
        cx, cy = 48.0, 62.0
        self._draw_globe(p, cx, cy, R, 0.0, "")

        # Coordinate telemetry on the right
        tx = 96.0
        tw = max(80.0, W - tx - 10.0)
        rows = (
            ("LAT",          "34.05° N",  C.WHITE),
            ("LON",          "118.24° W", C.WHITE),
            ("ALT",          "420 KM",    C.PRI),
            ("ORBITAL LOCK", "12 NODES",  C.GREEN),
        )
        for i, (k, v, col) in enumerate(rows):
            ry = 26.0 + i * 13.5
            p.setFont(_mono_font(6, bold=True))
            p.setPen(QPen(qcol(C.TEXT_DIM), 1))
            p.drawText(QRectF(tx, ry, tw * 0.52, 13.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, k)
            p.setFont(_mono_font(7, bold=True))
            p.setPen(QPen(qcol(col), 1))
            p.drawText(QRectF(tx + tw * 0.42, ry, tw * 0.58, 13.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, v)

        # Badge: GPS / ORBITAL LOCK: ACTIVE
        badge = QRectF(tx, 82.0, tw, 16.0)
        p.setBrush(QBrush(qcol(C.GREEN, 28)))
        p.setPen(QPen(qcol(C.GREEN, 160), 1.0))
        p.drawRoundedRect(badge, 5.0, 5.0)
        p.setFont(_mono_font(6, bold=True))
        p.setPen(QPen(qcol(C.GREEN), 1))
        p.drawText(badge, Qt.AlignmentFlag.AlignCenter, "GPS / ORBITAL LOCK: ACTIVE")
        p.end()


class CyberTerminalWidget(QWidget):
    """Live tactical terminal with syntax/status coloring and smooth auto-scrolling."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(128)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        now_s = time.strftime("%H:%M:%S")
        self._lines: list[tuple[str, str, str, str]] = [
            (now_s, "SYS",  "ULTRAVIS tactical command runtime initialised", C.PRI),
            (now_s, "NET",  "Telemetry bus & encrypted uplink active",       C.ACC),
            (now_s, "SEC",  "Kernel integrity shield verified [0 faults]",   C.GREEN),
            (now_s, "CMD",  "Awaiting operator directive...",                C.TEXT),
        ]
        self._chat_history: list[tuple[str, str, str]] = []
        self._visible_rows = 4
        self._scroll_idx = 0.0
        self._target_idx = 0.0
        self._cursor_blink = True
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(45)
        self._blink_cnt = 0

        # Clickable HISTORY icon button next to CLEAR
        self._history_btn = QPushButton("◷ HISTORY", self)
        self._history_btn.setFixedSize(64, 16)
        self._history_btn.setFont(_mono_font(6, bold=True))
        self._history_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._history_btn.setToolTip("View full chat history from this session")
        self._history_btn.setStyleSheet(f"""
            QPushButton {{
                background: rgba(0, 240, 255, 0.08); color: {C.PRI};
                border: 1px solid {C.BORDER_B}; border-radius: 3px;
                padding: 0 4px;
            }}
            QPushButton:hover {{
                background: rgba(0, 240, 255, 0.22); color: {C.WHITE};
                border-color: {C.PRI};
            }}
        """)
        self._history_btn.clicked.connect(self.open_chat_history)

        # Clickable CLEAR button in top-right corner
        self._clear_btn = QPushButton("CLEAR", self)
        self._clear_btn.setFixedSize(48, 16)
        self._clear_btn.setFont(_mono_font(6, bold=True))
        self._clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._clear_btn.setToolTip("Clear all recent chats & terminal logs")
        self._clear_btn.setStyleSheet(f"""
            QPushButton {{
                background: rgba(0, 240, 255, 0.10); color: {C.PRI};
                border: 1px solid {C.BORDER_B}; border-radius: 3px;
                padding: 0 4px;
            }}
            QPushButton:hover {{
                background: rgba(255, 59, 92, 0.22); color: {C.RED};
                border-color: {C.RED};
            }}
        """)
        self._clear_btn.clicked.connect(self.clear_lines)

        # Interactive vertical scrollbar slider for scrolling chats with mouse
        self._vscroll = QScrollBar(Qt.Orientation.Vertical, self)
        self._vscroll.setMinimum(0)
        self._vscroll.setMaximum(0)
        self._vscroll.setSingleStep(1)
        self._vscroll.setPageStep(self._visible_rows)
        self._vscroll.setCursor(Qt.CursorShape.PointingHandCursor)
        self._vscroll.setToolTip("Drag or scroll to browse chat history")
        self._vscroll.setStyleSheet(f"""
            QScrollBar:vertical {{
                background: rgba(8, 18, 28, 180);
                width: 8px;
                margin: 0px;
                border: 1px solid {C.BORDER};
                border-radius: 4px;
            }}
            QScrollBar::handle:vertical {{
                background: {C.PRI_DIM};
                min-height: 18px;
                border-radius: 3px;
            }}
            QScrollBar::handle:vertical:hover {{
                background: {C.PRI};
            }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
                height: 0px;
                border: none;
            }}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
                background: transparent;
            }}
        """)
        self._vscroll.valueChanged.connect(self._on_vscroll_changed)
        self._syncing_scroll = False

        self._position_controls()
        self._sync_scrollbar()

    def _on_vscroll_changed(self, value: int):
        if self._syncing_scroll:
            return
        self._target_idx = float(value)
        self._scroll_idx = float(value)
        self.update()

    def _sync_scrollbar(self):
        if not hasattr(self, "_vscroll") or self._vscroll is None:
            return
        max_top = max(0, len(self._lines) - self._visible_rows)
        self._syncing_scroll = True
        self._vscroll.setRange(0, max_top)
        self._vscroll.setPageStep(self._visible_rows)
        self._vscroll.setValue(int(round(max(0.0, min(float(max_top), self._target_idx)))))
        self._syncing_scroll = False

    def _position_controls(self):
        if hasattr(self, "_clear_btn") and self._clear_btn is not None:
            self._clear_btn.move(max(6, self.width() - self._clear_btn.width() - 8), 2)
        if hasattr(self, "_history_btn") and self._history_btn is not None:
            cx = max(6, self.width() - self._clear_btn.width() - self._history_btn.width() - 14)
            self._history_btn.move(cx, 2)
        if hasattr(self, "_vscroll") and self._vscroll is not None:
            self._vscroll.setGeometry(max(6, self.width() - 12), 23, 8, max(20, self.height() - 28))

    def open_chat_history(self):
        """Show a popup displaying the full chat history from this session."""
        dlg = QDialog(self)
        dlg.setWindowTitle("SESSION CHAT HISTORY")
        dlg.resize(560, 400)
        dlg.setStyleSheet(f"""
            QDialog {{ background: {C.BG}; border: 1px solid {C.PRI}; }}
            QLabel {{ color: {C.WHITE}; background: transparent; }}
            QTextEdit {{
                background: {C.PANEL2}; color: {C.TEXT};
                border: 1px solid {C.BORDER}; border-radius: 6px; padding: 8px;
            }}
            QPushButton {{
                background: {C.PANEL2}; color: {C.PRI};
                border: 1px solid {C.BORDER_B}; border-radius: 5px; padding: 5px 12px;
            }}
            QPushButton:hover {{ background: {C.PRI_GHO}; border-color: {C.PRI}; }}
        """)
        vl = QVBoxLayout(dlg)
        vl.setContentsMargins(14, 12, 14, 12)
        vl.setSpacing(8)
        hdr = QLabel("◷  SESSION CHAT HISTORY")
        hdr.setFont(_display_font(10, bold=True, spacing=1.0))
        hdr.setStyleSheet(f"color: {C.PRI};")
        vl.addWidget(hdr)

        view = QTextEdit()
        view.setReadOnly(True)
        view.setFont(_mono_font(9))
        if self._chat_history:
            lines = [f"[{ts}]  {tag}: {msg}" for ts, tag, msg in self._chat_history]
            view.setPlainText("\n\n".join(lines))
        else:
            view.setPlainText("No chat messages recorded in this session yet.")
        vl.addWidget(view, stretch=1)

        row = QHBoxLayout()
        clr = QPushButton("CLEAR HISTORY")
        clr.setFont(_mono_font(7, bold=True))
        clr.clicked.connect(lambda: (self._chat_history.clear(), view.setPlainText("History cleared.")))
        row.addWidget(clr)
        row.addStretch()
        close_btn = QPushButton("CLOSE")
        close_btn.setFont(_mono_font(7, bold=True))
        close_btn.clicked.connect(dlg.accept)
        row.addWidget(close_btn)
        vl.addLayout(row)
        dlg.exec()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._position_controls()

    def clear_lines(self):
        """Clear all recent chat/log entries from the Cyber Terminal."""
        self._lines.clear()
        self._scroll_idx = 0.0
        self._target_idx = 0.0
        self._sync_scrollbar()
        self.update()

    def _tick(self):
        self._blink_cnt = (self._blink_cnt + 1) % 11
        changed = False
        if self._blink_cnt == 0:
            self._cursor_blink = not self._cursor_blink
            changed = True
        if abs(self._target_idx - self._scroll_idx) > 0.02:
            self._scroll_idx += (self._target_idx - self._scroll_idx) * 0.35
            changed = True
        elif self._scroll_idx != self._target_idx:
            self._scroll_idx = self._target_idx
            changed = True
        if changed and self.isVisible():
            self.update()

    def wheelEvent(self, event):
        max_top = max(0, len(self._lines) - self._visible_rows)
        delta = -1 if event.angleDelta().y() > 0 else 1
        self._target_idx = max(0.0, min(float(max_top), self._target_idx + delta))
        self._sync_scrollbar()

    def add_line(self, text: str, col: str = C.PRI, tag: str = "SYS"):
        ts = time.strftime("%H:%M:%S")
        self._lines.append((ts, tag, text, col))
        if tag in ("CMD", "AI", "YOU"):
            self._chat_history.append((ts, tag, text))
            if len(self._chat_history) > 300:
                self._chat_history.pop(0)
        if len(self._lines) > 120:
            self._lines.pop(0)
        max_top = float(max(0, len(self._lines) - self._visible_rows))
        self._target_idx = max_top
        self._scroll_idx = max_top
        self._sync_scrollbar()
        self.update()

    def add_log_line(self, text: str):
        tl = text.lower()
        tag, col = "SYS", C.PRI
        msg = text
        if text.startswith("ERR:") or "fail" in tl or "error" in tl:
            tag, col = "ERR", C.RED
            msg = text[4:].strip() if text.startswith("ERR:") else text
        elif text.startswith("WARN:") or "warn" in tl:
            tag, col = "WARN", C.ACC2
            msg = text[5:].strip() if text.startswith("WARN:") else text
        elif text.startswith("SYS:"):
            tag, col = "SYS", C.PRI
            msg = text[4:].strip()
        elif text.startswith("FILE:"):
            tag, col = "FILE", C.ACC
            msg = text[5:].strip()
        elif text.startswith("You:"):
            tag, col = "CMD", C.WHITE
            msg = text[4:].strip()
        elif text.startswith(("AI:", "JARVIS:", "ULTRAVIS:")):
            tag, col = "AI", C.TEXT
            msg = text.split(":", 1)[1].strip()
        self.add_line(msg, col, tag)

    def paintEvent(self, _event):
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect().adjusted(1, 1, -1, -1))
        _draw_panel_frame(p, r)

        p.setFont(_display_font(8, bold=True, spacing=0.8))
        p.setPen(QPen(qcol(C.TEXT), 1))
        p.drawText(QRectF(8, 3, 210, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "CYBER-TERMINAL")
        p.setFont(_mono_font(7, bold=True))
        p.setPen(QPen(qcol(C.PRI_DIM), 1))
        p.drawText(QRectF(self.width() - 252, 3, 118, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "STREAM // AUTO")

        p.setPen(QPen(qcol(C.BORDER, 140), 1))
        p.drawLine(QPointF(6, 20), QPointF(self.width() - 6, 20))

        clip_rect = QRectF(6, 22, self.width() - 22, self.height() - 26)
        p.save()
        p.setClipRect(clip_rect)

        row_h = 22.0
        base_y = 25.0
        start_i = max(0, int(math.floor(self._scroll_idx)))
        frac = self._scroll_idx - start_i

        for slot in range(self._visible_rows + 1):
            idx = start_i + slot
            if idx >= len(self._lines):
                break
            ts, tag, msg, col = self._lines[idx]
            y = base_y + (slot - frac) * row_h

            # Muted timestamp
            p.setFont(_mono_font(8))
            p.setPen(QPen(qcol(C.TEXT_DIM), 1))
            p.drawText(QRectF(8, y, 64, row_h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, ts)

            # Status tag
            p.setFont(_mono_font(8, bold=True))
            p.setPen(QPen(qcol(col), 1))
            p.drawText(QRectF(72, y, 48, row_h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"[{tag}]")

            # Message text (elided cleanly)
            p.setFont(_mono_font(8))
            msg_col = col if col in (C.RED, C.ACC2) else C.TEXT
            p.setPen(QPen(qcol(msg_col), 1))
            avail = max(40, int(self.width() - 146))
            fm = p.fontMetrics()
            elided = fm.elidedText(msg, Qt.TextElideMode.ElideRight, avail)
            p.drawText(QRectF(122, y, avail, row_h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided)

            if idx == len(self._lines) - 1 and self._cursor_blink:
                cx = 122 + fm.horizontalAdvance(elided) + 4
                if cx < self.width() - 14:
                    p.fillRect(QRectF(cx, y + 5, 5, 12), qcol(C.PRI))

        p.restore()
        p.end()


class CriticalSystemNotificationWidget(QWidget):
    """Critical System Notifications with color-coded INFO/WARN/CRIT severity rows."""
    _sig = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(168)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._ai_name_lc = "ultravis"
        now_s = time.strftime("%H:%M:%S")
        self._notifications: list[tuple[str, str, str, str]] = [
            (now_s, "INFO", "Encryption protocol verified — zero breach", C.PRI),
            (now_s, "INFO", "Kernel integrity shield 100% armored",      C.GREEN),
            (now_s, "INFO", "Telemetry stream synchronized",             C.ACC),
        ]

    def append_log(self, text: str):
        now_str = time.strftime("%H:%M:%S")
        tl = text.lower()
        if text.startswith("ERR") or "fail" in tl or "error" in tl or "crit" in tl:
            sev, col = "CRIT", C.RED
        elif text.startswith("WARN") or "warn" in tl or "elevated" in tl:
            sev, col = "WARN", C.ACC2
        else:
            sev, col = "INFO", C.PRI

        msg = text
        for prefix in ("SYS:", "ERR:", "WARN:", "AI:", "FILE:", "HUD:", "QUIZ:", "You:"):
            if msg.startswith(prefix):
                msg = msg[len(prefix):].strip()
                break

        self._notifications.append((now_str, sev, msg, col))
        if len(self._notifications) > 6:
            self._notifications.pop(0)
        self.update()

    def clear(self):
        self._notifications.clear()
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect().adjusted(1, 1, -1, -1))
        _draw_panel_frame(p, r)

        p.setFont(_display_font(8, bold=True, spacing=0.8))
        p.setPen(QPen(qcol(C.TEXT), 1))
        p.drawText(QRectF(8, 3, 210, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "SYSTEM NOTIFICATIONS")

        has_crit = any(s == "CRIT" for _, s, _, _ in self._notifications[-5:])
        has_warn = any(s == "WARN" for _, s, _, _ in self._notifications[-5:])
        st_txt, st_col = ("ALERT", C.RED) if has_crit else (("WARN", C.ACC2) if has_warn else ("100% OK", C.GREEN))
        p.setFont(_mono_font(7, bold=True))
        p.setPen(QPen(qcol(st_col), 1))
        p.drawText(QRectF(self.width() - 74, 3, 66, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, st_txt)

        p.setPen(QPen(qcol(C.BORDER, 140), 1))
        p.drawLine(QPointF(6, 20), QPointF(self.width() - 6, 20))

        # Compact segmented integrity strip
        bar_y, bar_w, num_segs = 25.0, self.width() - 16.0, 24
        seg_w = (bar_w - (num_segs - 1) * 2.0) / num_segs
        for i in range(num_segs):
            sx = 8.0 + i * (seg_w + 2.0)
            seg_col = C.RED if (has_crit and i >= num_segs - 4) else (C.ACC2 if (has_warn and i >= num_segs - 6) else C.PRI)
            p.fillRect(QRectF(sx, bar_y, seg_w, 4.0), qcol(seg_col, 195))

        p.setPen(QPen(qcol(C.BORDER, 110), 1))
        p.drawLine(QPointF(6, 34), QPointF(self.width() - 6, 34))

        # Color-coded severity rows (INFO / WARN / CRIT)
        y_start = 38.0
        row_h = 24.0
        rows = self._notifications[-5:]
        for i, (ts, sev, msg, col) in enumerate(rows):
            ry = y_start + i * row_h
            row_rect = QRectF(7, ry, self.width() - 14, row_h - 2)
            if sev == "CRIT":
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(qcol("#2b0912", 180)))
                p.drawRoundedRect(row_rect, 5, 5)
            elif sev == "WARN":
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(qcol("#241806", 160)))
                p.drawRoundedRect(row_rect, 5, 5)

            # Left-aligned tabular timestamp
            p.setFont(_mono_font(7))
            p.setPen(QPen(qcol(C.TEXT_MED), 1))
            p.drawText(QRectF(10, ry, 54, row_h - 2), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, ts)

            # Severity pill
            sev_rect = QRectF(66, ry + 3, 38, row_h - 8)
            p.setBrush(QBrush(qcol(col, 35)))
            p.setPen(QPen(qcol(col, 180), 0.9))
            p.drawRoundedRect(sev_rect, 2, 2)
            p.setFont(_mono_font(7, bold=True))
            p.setPen(QPen(qcol(col), 1))
            p.drawText(sev_rect, Qt.AlignmentFlag.AlignCenter, sev)

            # Concise elided message
            p.setFont(_mono_font(8))
            p.setPen(QPen(qcol(C.WHITE if sev == "CRIT" else C.TEXT), 1))
            avail = max(40, int(self.width() - 118))
            elided = p.fontMetrics().elidedText(msg, Qt.TextElideMode.ElideRight, avail)
            p.drawText(QRectF(109, ry, avail, row_h - 2),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided)
        p.end()


class LogWidget(QTextEdit):
    _sig = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        # Cap scrollback so an hours-long session can't grow the document
        # without bound — keeps memory flat and every insert cheap. Oldest
        # lines drop off the top automatically.
        self.document().setMaximumBlockCount(600)
        self.setFont(QFont("Courier New", 9))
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
        self._typing  = False
        self._text    = ""
        self._pos     = 0
        self._tag     = "sys"
        self._ai_name_lc = "jarvis"   # updated when assistant name changes
        self._tmr = QTimer(self)
        self._tmr.timeout.connect(self._step)
        self._sig.connect(self._enqueue)

    def append_log(self, text: str):
        self._sig.emit(text)

    def _enqueue(self, text: str):
        self._queue.append(text)
        if not self._typing:
            self._next()

    def _next(self):
        if not self._queue:
            self._typing = False
            return
        self._typing = True
        self._text   = self._queue.pop(0)
        self._pos    = 0
        tl = self._text.lower()
        _ai_pfx = f"{self._ai_name_lc}:"
        if   tl.startswith("you:"):                              self._tag = "you"
        elif tl.startswith(_ai_pfx) or tl.startswith("jarvis:"): self._tag = "ai"
        elif tl.startswith("file:"):                             self._tag = "file"
        elif "err" in tl:                                        self._tag = "err"
        else:                                                    self._tag = "sys"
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
                # SYS lines are the bulk of the log. Amber fought the cyan HUD
                # and, being a fixed status colour rather than a hue-linked one,
                # stayed amber even after the accent picker retinted everything
                # else. TEXT_MED follows the theme and drops the contrast to a
                # level you can read past.
                "sys":  qcol(C.TEXT_MED),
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


class _MediaSyncService(QObject):
    """Background Windows SMTC (Spotify / browser / any media app) sync service."""
    state_changed = pyqtSignal(dict)

    _VK_MAP = {
        "next":       0xB0,  # VK_MEDIA_NEXT_TRACK
        "prev":       0xB1,  # VK_MEDIA_PREV_TRACK
        "play_pause": 0xB3,  # VK_MEDIA_PLAY_PAUSE
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        import queue
        self._cmd_q: "queue.Queue[str]" = queue.Queue()
        self._stop_evt = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_evt.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="ultravis-media-sync")
        self._thread.start()

    def stop(self) -> None:
        self._stop_evt.set()
        self._cmd_q.put("")

    def send_action(self, action: str) -> None:
        if action in ("prev", "play_pause", "next"):
            self._cmd_q.put(action)

    @staticmethod
    def _format_source(app_id: str) -> str:
        raw = (app_id or "").strip()
        if not raw:
            return "SYSTEM"
        low = raw.lower()
        known = (
            ("spotify",    "SPOTIFY"),
            ("chrome",     "CHROME"),
            ("msedge",     "EDGE"),
            ("edge",       "EDGE"),
            ("firefox",    "FIREFOX"),
            ("brave",      "BRAVE"),
            ("opera",      "OPERA"),
            ("vlc",        "VLC"),
            ("music.ui",   "MEDIA PLAYER"),
            ("groove",     "MEDIA PLAYER"),
            ("applemusic", "APPLE MUSIC"),
            ("itunes",     "ITUNES"),
            ("foobar",     "FOOBAR2000"),
            ("aimp",       "AIMP"),
            ("winamp",     "WINAMP"),
            ("tidal",      "TIDAL"),
            ("youtube",    "YOUTUBE"),
            ("soundcloud", "SOUNDCLOUD"),
            ("amazon",     "AMAZON MUSIC"),
            ("deezer",     "DEEZER"),
        )
        for key, label in known:
            if key in low:
                return label
        base = raw.split("!")[-1].split("\\")[-1]
        if base.lower().endswith(".exe"):
            base = base[:-4]
        base = re.sub(r"[^A-Za-z0-9 ]+", " ", base).strip()
        return (base[:14] or "SYSTEM").upper()

    @staticmethod
    def _send_vk(vk_code: int) -> None:
        if _OS != "Windows":
            return
        try:
            import ctypes
            KEYEVENTF_EXTENDEDKEY = 0x0001
            KEYEVENTF_KEYUP = 0x0002
            u32 = ctypes.windll.user32
            u32.keybd_event(vk_code, 0, KEYEVENTF_EXTENDEDKEY, 0)
            u32.keybd_event(vk_code, 0, KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP, 0)
        except Exception:
            pass

    @staticmethod
    def _td_seconds(td) -> float:
        try:
            if td is None:
                return 0.0
            return max(0.0, float(td.total_seconds()))
        except Exception:
            return 0.0

    def _run(self) -> None:
        if _OS != "Windows":
            self.state_changed.emit({
                "status": "STANDBY",
                "title": "NO MEDIA",
                "artist": "SMTC UNAVAILABLE ON THIS OS",
                "album": "",
                "source": "SYSTEM",
                "position": 0.0,
                "duration": 0.0,
            })
            return

        import asyncio
        try:
            from winrt.windows.media.control import (
                GlobalSystemMediaTransportControlsSessionManager as _SMTCManager,
                GlobalSystemMediaTransportControlsSessionPlaybackStatus as _PBStatus,
            )
        except Exception:
            _SMTCManager = None
            _PBStatus = None

        async def _loop():
            import queue
            mgr = None
            if _SMTCManager is not None:
                try:
                    mgr = await _SMTCManager.request_async()
                except Exception:
                    mgr = None

            def _pick_session():
                if mgr is None:
                    return None
                try:
                    sessions = list(mgr.get_sessions() or [])
                except Exception:
                    sessions = []
                # Prefer any actively PLAYING session so Spotify / browser music shows immediately
                for s in sessions:
                    try:
                        pb = s.get_playback_info()
                        if pb and _PBStatus is not None and pb.playback_status == _PBStatus.PLAYING:
                            return s
                    except Exception:
                        pass
                try:
                    cur = mgr.get_current_session()
                    if cur is not None:
                        return cur
                except Exception:
                    pass
                return sessions[0] if sessions else None

            async def _handle_action(action: str) -> None:
                handled = False
                sess = _pick_session()
                if sess is not None:
                    try:
                        if action == "play_pause":
                            handled = bool(await sess.try_toggle_play_pause_async())
                        elif action == "next":
                            handled = bool(await sess.try_skip_next_async())
                        elif action == "prev":
                            handled = bool(await sess.try_skip_previous_async())
                    except Exception:
                        handled = False
                if not handled:
                    vk = self._VK_MAP.get(action)
                    if vk is not None:
                        self._send_vk(vk)

            last_thumb_key = None
            last_thumb_bytes = b""

            async def _read_thumbnail_bytes(props) -> bytes:
                try:
                    thumb_ref = getattr(props, "thumbnail", None)
                    if thumb_ref is None:
                        return b""
                    from winrt.windows.storage.streams import DataReader as _DataReader
                    stream = await thumb_ref.open_read_async()
                    if stream is None:
                        return b""
                    size = int(getattr(stream, "size", 0) or 0)
                    if size <= 0 or size > 4 * 1024 * 1024:
                        return b""
                    reader = _DataReader(stream)
                    loaded = int(await reader.load_async(size))
                    if loaded <= 0:
                        return b""
                    data = bytearray(loaded)
                    reader.read_bytes(data)
                    try:
                        reader.detach_stream()
                    except Exception:
                        pass
                    return bytes(data)
                except Exception:
                    return b""

            while not self._stop_evt.is_set():
                # Drain any queued media transport commands first
                did_cmd = False
                while True:
                    try:
                        cmd = self._cmd_q.get_nowait()
                    except queue.Empty:
                        break
                    if not cmd:
                        continue
                    await _handle_action(cmd)
                    did_cmd = True
                if did_cmd:
                    await asyncio.sleep(0.18)

                snap = {
                    "status": "STANDBY",
                    "title": "",
                    "artist": "",
                    "album": "",
                    "source": "SYSTEM",
                    "position": 0.0,
                    "duration": 0.0,
                    "thumbnail": b"",
                }
                if mgr is None and _SMTCManager is not None:
                    try:
                        mgr = await _SMTCManager.request_async()
                    except Exception:
                        mgr = None

                sess = _pick_session()
                if sess is not None:
                    try:
                        pb = sess.get_playback_info()
                        st = pb.playback_status if pb else None
                        if _PBStatus is not None and st == _PBStatus.PLAYING:
                            snap["status"] = "PLAYING"
                        elif _PBStatus is not None and st == _PBStatus.PAUSED:
                            snap["status"] = "PAUSED"
                        elif _PBStatus is not None and st == _PBStatus.STOPPED:
                            snap["status"] = "STOPPED"
                        else:
                            snap["status"] = "STANDBY"
                    except Exception:
                        pass
                    try:
                        snap["source"] = self._format_source(sess.source_app_user_model_id)
                    except Exception:
                        snap["source"] = "SYSTEM"
                    try:
                        props = await sess.try_get_media_properties_async()
                        if props is not None:
                            snap["title"] = (props.title or "").strip()
                            snap["artist"] = (props.artist or props.album_artist or "").strip()
                            snap["album"] = (props.album_title or "").strip()
                            tkey = (snap["source"], snap["title"], snap["artist"])
                            if snap["title"]:
                                if tkey != last_thumb_key:
                                    last_thumb_key = tkey
                                    last_thumb_bytes = await _read_thumbnail_bytes(props)
                                snap["thumbnail"] = last_thumb_bytes
                            else:
                                last_thumb_key = None
                                last_thumb_bytes = b""
                    except Exception:
                        pass
                    try:
                        tl = sess.get_timeline_properties()
                        if tl is not None:
                            snap["position"] = self._td_seconds(tl.position)
                            snap["duration"] = self._td_seconds(tl.end_time)
                    except Exception:
                        pass

                self.state_changed.emit(snap)

                if snap.get("title"):
                    try:
                        from plugins._media_history import record_song as _record_song
                        _record_song(
                            title=snap["title"],
                            artist=snap.get("artist", ""),
                            album=snap.get("album", ""),
                            source=snap.get("source", "System"),
                            status=snap.get("status", "PLAYING"),
                        )
                    except Exception:
                        pass

                # Sleep in short slices so button clicks feel instant
                for _ in range(9):
                    if self._stop_evt.is_set() or not self._cmd_q.empty():
                        break
                    await asyncio.sleep(0.1)

        try:
            asyncio.run(_loop())
        except Exception:
            pass


class AudioMediaMatrixWidget(QWidget):
    """Tactical audio and media panel synced to Windows SMTC (Spotify & any app)."""

    _vol_read_sig = pyqtSignal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(208)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        self._status = "STANDBY"
        self._pending_status: str | None = None
        self._pending_until: float = 0.0
        self._title = ""
        self._artist = ""
        self._album = ""
        self._source = "SYSTEM"
        self._position = 0.0
        self._duration = 0.0
        self._last_sync_ts = time.monotonic()
        self._thumb_bytes: bytes = b""
        self._thumb_pixmap: QPixmap | None = None
        self._vol_guard = False
        self._last_vol = 70
        self._mute_restore = 70

        self._phase = 0.0
        self._scroll_px = 0.0
        self._scroll_pause = 0
        self._bar_count = 30
        self._bars = [0.12] * self._bar_count
        self._bar_seeds = [i * 0.67 + random.uniform(0.0, 2.5) for i in range(self._bar_count)]

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(0)
        lay.addStretch(1)

        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(0, 0, 0, 0)
        btn_row.setSpacing(5)

        self._btn_prev = self._make_ctrl_btn("|◀  PREV")
        self._btn_play = self._make_ctrl_btn("▶  PLAY")
        self._btn_next = self._make_ctrl_btn("NEXT  ▶|")

        self._btn_prev.clicked.connect(lambda: self._trigger("prev"))
        self._btn_play.clicked.connect(lambda: self._trigger("play_pause"))
        self._btn_next.clicked.connect(lambda: self._trigger("next"))

        btn_row.addWidget(self._btn_prev, 1)
        btn_row.addWidget(self._btn_play, 1)
        btn_row.addWidget(self._btn_next, 1)
        lay.addLayout(btn_row)

        # Song volume: changes the music app only, not the Windows volume.
        vol_row = QHBoxLayout()
        vol_row.setContentsMargins(0, 4, 0, 0)
        vol_row.setSpacing(5)

        self._btn_mute = self._make_ctrl_btn("MUTE")
        self._btn_mute.setFixedWidth(58)
        self._btn_mute.clicked.connect(self._toggle_song_mute)
        vol_row.addWidget(self._btn_mute)

        vol_lbl = QLabel("VOL")
        vol_lbl.setFont(_mono_font(7, bold=True))
        vol_lbl.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
        vol_row.addWidget(vol_lbl)

        self._vol_slider = QSlider(Qt.Orientation.Horizontal)
        self._vol_slider.setRange(0, 100)
        self._vol_slider.setValue(70)
        self._vol_slider.setFixedHeight(18)
        self._vol_slider.setStyleSheet(f"""
            QSlider::groove:horizontal {{ background: {C.BAR_BG}; height: 4px; border-radius: 2px; }}
            QSlider::sub-page:horizontal {{ background: {C.PRI}; border-radius: 2px; }}
            QSlider::handle:horizontal {{ background: {C.PRI}; width: 10px; margin: -4px 0; border-radius: 5px; }}
        """)
        self._vol_slider.valueChanged.connect(self._on_volume_changed)
        vol_row.addWidget(self._vol_slider, stretch=1)
        lay.addLayout(vol_row)

        self._sync = _MediaSyncService(self)
        self._sync.state_changed.connect(self._on_media_state)
        self._vol_read_sig.connect(self._on_volume_read)
        self._sync.start()

        self._anim_tmr = QTimer(self)
        self._anim_tmr.timeout.connect(self._tick)
        self._anim_tmr.start(45)

    def _make_ctrl_btn(self, text: str) -> QPushButton:
        btn = QPushButton(text)
        btn.setFixedHeight(26)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setFont(_mono_font(7, bold=True))
        btn.setStyleSheet(f"""
            QPushButton {{
                background: {C.PANEL};
                color: {C.TEXT};
                border: 1px solid {C.BORDER_A};
                border-radius: 2px;
                padding: 0 4px;
            }}
            QPushButton:hover {{
                background: {C.PRI_GHO};
                color: {C.WHITE};
                border: 1px solid {C.PRI};
            }}
            QPushButton:pressed {{
                background: {C.PRI_DIM};
                color: {C.WHITE};
                border: 1px solid {C.ACC};
            }}
        """)
        return btn

    def _trigger(self, action: str) -> None:
        if action == "play_pause" and self._status in ("PLAYING", "PAUSED"):
            target = "PAUSED" if self._status == "PLAYING" else "PLAYING"
            self._status = target
            self._pending_status = target
            self._pending_until = time.monotonic() + 1.8
            self._last_sync_ts = time.monotonic()
            self._update_play_button()
            self.update()
        self._sync.send_action(action)

    def _update_play_button(self) -> None:
        if self._status == "PLAYING":
            self._btn_play.setText("‖  PAUSE")
        else:
            self._btn_play.setText("▶  PLAY")

    def _on_media_state(self, state: dict) -> None:
        new_title = str(state.get("title", "") or "")
        if new_title != self._title:
            self._scroll_px = 0.0
            self._scroll_pause = 28
            self._refresh_song_volume()
        new_status = str(state.get("status", "STANDBY") or "STANDBY")
        now_m = time.monotonic()
        if self._pending_status is not None:
            if new_status == self._pending_status or now_m >= self._pending_until:
                self._pending_status = None
                self._pending_until = 0.0
                self._status = new_status
            # else: ignore stale SMTC poll during the brief toggle transition
        else:
            self._status = new_status
        self._title = new_title
        self._artist = str(state.get("artist", "") or "")
        self._album = str(state.get("album", "") or "")
        self._source = str(state.get("source", "SYSTEM") or "SYSTEM")
        self._position = float(state.get("position", 0.0) or 0.0)
        self._duration = float(state.get("duration", 0.0) or 0.0)
        thumb = state.get("thumbnail", b"") or b""
        if thumb != self._thumb_bytes:
            self._thumb_bytes = thumb
            if thumb:
                pm = QPixmap()
                if pm.loadFromData(thumb) and not pm.isNull():
                    self._thumb_pixmap = pm
                else:
                    self._thumb_pixmap = None
            else:
                self._thumb_pixmap = None
        self._last_sync_ts = time.monotonic()
        self._update_play_button()
        self.update()

    def _current_pos(self) -> float:
        pos = self._position
        if self._status == "PLAYING":
            pos += max(0.0, time.monotonic() - self._last_sync_ts)
        if self._duration > 0:
            pos = min(pos, self._duration)
        return pos

    @staticmethod
    def _fmt_time(sec: float) -> str:
        s = max(0, int(sec))
        m, s = divmod(s, 60)
        h, m = divmod(m, 60)
        if h > 0:
            return f"{h}:{m:02d}:{s:02d}"
        return f"{m:02d}:{s:02d}"

    def _set_song_volume(self, pct: int) -> None:
        src = self._source

        def _work():
            try:
                from core.media_volume import set_volume
                set_volume(src, int(pct))
            except Exception:
                pass

        threading.Thread(target=_work, daemon=True, name="ultravis-song-volume").start()

    def _on_volume_changed(self, pct: int) -> None:
        if self._vol_guard:
            return
        self._last_vol = int(pct)
        if int(pct) > 0:
            self._mute_restore = int(pct)
            self._btn_mute.setText("MUTE")
        self._set_song_volume(pct)

    def _on_volume_read(self, pct: int) -> None:
        self._vol_guard = True
        try:
            self._vol_slider.setValue(int(pct))
        finally:
            self._vol_guard = False
        self._last_vol = int(pct)
        if int(pct) > 0:
            self._mute_restore = int(pct)

    def _refresh_song_volume(self) -> None:
        src = self._source

        def _work():
            try:
                from core.media_volume import get_volume
                v = get_volume(src)
                if v is not None:
                    self._vol_read_sig.emit(int(v))
            except Exception:
                pass

        threading.Thread(target=_work, daemon=True, name="ultravis-song-volume-read").start()

    def _toggle_song_mute(self) -> None:
        if self._vol_slider.value() > 0:
            self._mute_restore = self._vol_slider.value()
            self._vol_slider.setValue(0)
            self._btn_mute.setText("UNMUTE")
        else:
            self._vol_slider.setValue(int(self._mute_restore or 70))
            self._btn_mute.setText("MUTE")

    def _tick(self) -> None:
        dt = 0.045
        playing = self._status == "PLAYING"
        self._phase += dt * (4.6 if playing else 1.2)
        if self._scroll_pause > 0:
            self._scroll_pause -= 1
        else:
            self._scroll_px += 0.9

        n = self._bar_count
        mid = (n - 1) / 2.0
        for i in range(n):
            dist = abs(i - mid) / max(1.0, mid)
            env = 0.35 + 0.65 * (1.0 - dist ** 1.6)
            seed = self._bar_seeds[i]
            if playing:
                wave = (
                    0.50
                    + 0.30 * math.sin(self._phase * 1.35 + seed * 1.7)
                    + 0.22 * math.sin(self._phase * 2.70 + i * 0.52)
                    + 0.14 * math.cos(self._phase * 0.85 - i * 0.33)
                )
                target = max(0.14, min(0.98, wave * env))
                self._bars[i] += (target - self._bars[i]) * 0.36
            elif self._status == "PAUSED":
                target = max(0.10, (0.20 + 0.06 * math.sin(seed * 1.4)) * env)
                self._bars[i] += (target - self._bars[i]) * 0.18
            else:
                pulse = 0.10 + 0.08 * (0.5 + 0.5 * math.sin(self._phase * 0.9 + i * 0.42))
                target = max(0.06, pulse * env)
                self._bars[i] += (target - self._bars[i]) * 0.14

        self.update()

    def stop(self) -> None:
        try:
            self._anim_tmr.stop()
        except Exception:
            pass
        try:
            self._sync.stop()
        except Exception:
            pass

    def closeEvent(self, event):
        self.stop()
        super().closeEvent(event)

    def paintEvent(self, _event):
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        r = QRectF(self.rect().adjusted(1, 1, -1, -1))
        _draw_panel_frame(p, r)

        # Header row: the title text was removed on request; status only.
        if self._status == "PLAYING":
            st_txt, st_col = "ACTIVE", C.GREEN
        elif self._status == "PAUSED":
            st_txt, st_col = "PAUSED", C.ACC2
        else:
            st_txt, st_col = "STANDBY", C.TEXT_DIM

        p.setFont(_mono_font(7, bold=True))
        p.setPen(QPen(qcol(st_col), 1))
        p.drawText(
            QRectF(self.width() - 80, 3, 72, 16),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            st_txt,
        )

        p.setPen(QPen(qcol(C.BORDER, 140), 1))
        p.drawLine(QPointF(6, 20), QPointF(self.width() - 6, 20))

        # Album-art / banner thumbnail box on the left (matches sample layout)
        inner_x = 9.0
        inner_w = self.width() - 18.0
        art_sz = 54.0
        art_rect = QRectF(inner_x, 26.0, art_sz, art_sz)
        art_border_col = C.PRI if self._status == "PLAYING" else C.BORDER_A

        p.save()
        clip_path = QPainterPath()
        clip_path.addRoundedRect(art_rect, 6.0, 6.0)
        p.setClipPath(clip_path)
        if self._thumb_pixmap is not None and not self._thumb_pixmap.isNull():
            scaled = self._thumb_pixmap.scaled(
                int(art_sz),
                int(art_sz),
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            sx = max(0, (scaled.width() - int(art_sz)) // 2)
            sy = max(0, (scaled.height() - int(art_sz)) // 2)
            p.drawPixmap(art_rect, scaled, QRectF(sx, sy, art_sz, art_sz))
        else:
            p.fillRect(art_rect, qcol(C.PANEL))
            acx, acy = art_rect.center().x(), art_rect.center().y()
            p.setPen(QPen(qcol(C.PRI_DIM, 175), 1.3))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(acx, acy), 14.0, 14.0)
            p.drawEllipse(QPointF(acx, acy), 4.5, 4.5)
            p.setPen(QPen(qcol(C.TEXT_DIM, 200), 1.0))
            p.setFont(_mono_font(9, bold=True))
            p.drawText(art_rect, Qt.AlignmentFlag.AlignCenter, "♪")
        p.restore()

        p.setPen(QPen(qcol(art_border_col, 220), 1.1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(art_rect, 6.0, 6.0)

        # Metadata area to the right of the banner thumbnail
        meta_x = inner_x + art_sz + 9.0
        meta_w = max(60.0, self.width() - 9.0 - meta_x)

        if self._title:
            title_line = self._title.upper()
            title_col = C.PRI if self._status == "PLAYING" else C.TEXT
        elif self._status == "PLAYING":
            title_line = "ACTIVE AUDIO"
            title_col = C.PRI
        else:
            title_line = "NO MEDIA"
            title_col = C.TEXT_DIM

        title_rect = QRectF(meta_x, 26, meta_w, 16)
        title_font = _display_font(8, bold=True, spacing=0.6)
        p.setFont(title_font)
        p.setPen(QPen(qcol(title_col), 1))
        fm = p.fontMetrics()
        tw = fm.horizontalAdvance(title_line)
        p.save()
        p.setClipRect(title_rect)
        if tw <= meta_w:
            p.drawText(title_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, title_line)
        else:
            gap = 42.0
            span = tw + gap
            off = self._scroll_px % span
            p.drawText(QRectF(meta_x - off, 26, tw + 4, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, title_line)
            p.drawText(QRectF(meta_x - off + span, 26, tw + 4, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, title_line)
        p.restore()

        # Artist line
        artist_txt = (self._artist or (self._album if self._title else "SPOTIFY / SYSTEM SYNC")).upper()
        p.setFont(_mono_font(7, bold=False))
        p.setPen(QPen(qcol(C.TEXT_MED if self._title else C.TEXT_DIM), 1))
        elided_artist = p.fontMetrics().elidedText(artist_txt, Qt.TextElideMode.ElideRight, int(meta_w))
        p.drawText(
            QRectF(meta_x, 42, meta_w, 13),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            elided_artist,
        )

        # Source pill badge + elapsed/duration time
        cur_pos = self._current_pos()
        if self._duration > 0:
            time_txt = f"{self._fmt_time(cur_pos)} / {self._fmt_time(self._duration)}"
        elif self._title:
            time_txt = "LIVE"
        else:
            time_txt = "--:--"

        src_txt = (self._source or "SYSTEM")[:12]
        p.setFont(_mono_font(6, bold=True))
        src_w = p.fontMetrics().horizontalAdvance(src_txt) + 12.0
        pill_rect = QRectF(meta_x, 57.5, src_w, 14.0)
        p.setPen(QPen(qcol(C.PRI_DIM if self._title else C.BORDER_A), 0.9))
        p.setBrush(qcol(C.PRI_GHO))
        p.drawRoundedRect(pill_rect, 4.0, 4.0)
        p.setPen(QPen(qcol(C.PRI if self._status == "PLAYING" else C.TEXT_MED), 1))
        p.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, src_txt)

        p.setFont(_mono_font(6, bold=False))
        p.setPen(QPen(qcol(C.TEXT_MED if self._duration > 0 else C.TEXT_DIM), 1))
        time_w = max(40.0, meta_w - src_w - 6.0)
        p.drawText(
            QRectF(meta_x + src_w + 6.0, 57.5, time_w, 14.0),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            time_txt,
        )

        # Thin progress bar under the banner metadata
        prog_y = 76.0
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(qcol(C.BAR_BG))
        p.drawRoundedRect(QRectF(meta_x, prog_y, meta_w, 3.5), 1.75, 1.75)
        if self._duration > 0:
            frac = max(0.0, min(1.0, cur_pos / self._duration))
            fill_w = max(2.0, meta_w * frac)
            p.setBrush(qcol(C.PRI if self._status == "PLAYING" else C.PRI_DIM))
            p.drawRoundedRect(QRectF(meta_x, prog_y, fill_w, 3.5), 1.75, 1.75)

        # Centered vertical waveform visualizer bars (matches screenshot style)
        viz_top = 87.0
        viz_h = 52.0
        viz_mid = viz_top + viz_h / 2.0
        gap = 3.0
        bar_w = max(2.0, (inner_w - (self._bar_count - 1) * gap) / self._bar_count)

        # Subtle center baseline
        p.setPen(QPen(qcol(C.BORDER, 130), 1))
        p.drawLine(QPointF(inner_x, viz_mid), QPointF(inner_x + inner_w, viz_mid))

        p.setPen(Qt.PenStyle.NoPen)
        for i, val in enumerate(self._bars):
            bh = max(4.0, val * viz_h)
            bx = inner_x + i * (bar_w + gap)
            by = viz_mid - bh / 2.0
            if self._status == "PLAYING":
                grad = QLinearGradient(bx, by, bx, by + bh)
                grad.setColorAt(0.0, qcol(C.ACC, 240))
                grad.setColorAt(0.5, qcol(C.GREEN, 255))
                grad.setColorAt(1.0, qcol(C.PRI_DIM, 230))
                p.setBrush(grad)
            elif self._status == "PAUSED":
                p.setBrush(qcol(C.PRI_DIM, 165))
            else:
                p.setBrush(qcol(C.PRI_DIM, 105))
            p.drawRoundedRect(QRectF(bx, by, bar_w, bh), 1.2, 1.2)


class FileDropZone(QWidget):
    file_selected = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(88)
        self._current_file: str | None = None
        self._hovering  = False
        self._drag_over = False
        self._dash_offset = 0.0
        self._anim_tmr = QTimer(self)
        self._anim_tmr.timeout.connect(self._animate)
        self._anim_tmr.start(45)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._canvas = _DropCanvas(self)
        layout.addWidget(self._canvas)

    def _animate(self):
        # The marching-ants dashed border is only meaningful while the user is
        # hovering or dragging a file over the zone. When idle, skip the repaint
        # entirely instead of redrawing the whole zone 25×/s forever — that idle
        # repaint held the GIL and stole time from the audio/response threads.
        if not (self._hovering or self._drag_over):
            return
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
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        z    = self._z
        W, H = self.width(), self.height()
        rect = QRectF(1.5, 1.5, W - 3.0, H - 3.0)

        bg_col = qcol(C.PRI_GHO if z._drag_over else ("#081d16" if z._hovering else C.PANEL2))
        p.setBrush(QBrush(bg_col)); p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(rect, 3, 3)

        if z._current_file:   border_col = qcol(C.GREEN, 210)
        elif z._drag_over:    border_col = qcol(C.PRI, 240)
        elif z._hovering:     border_col = qcol(C.PRI_DIM, 220)
        else:                 border_col = qcol(C.BORDER_B, 165)

        pen = QPen(border_col, 1.1, Qt.PenStyle.DashLine)
        pen.setDashOffset(z._dash_offset)
        p.setPen(pen); p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect, 3, 3)
        _draw_corner_brackets(p, rect, border_col, size=4.0, width=1.1)

        if z._current_file:   self._paint_file(p, W, H)
        elif z._drag_over:    self._paint_drag_over(p, W, H)
        else:                 self._paint_idle(p, W, H, z._hovering)

        p.end()

    def _paint_idle(self, p, W, H, hover):
        cx, cy = W / 2, H / 2
        col = qcol(C.PRI if hover else C.PRI_DIM)
        p.setPen(QPen(col, 1.5)); p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawLine(QPointF(cx, cy - 18), QPointF(cx, cy - 3))
        p.drawLine(QPointF(cx - 6, cy - 12), QPointF(cx, cy - 18))
        p.drawLine(QPointF(cx + 6, cy - 12), QPointF(cx, cy - 18))
        p.drawLine(QPointF(cx - 12, cy - 3), QPointF(cx + 12, cy - 3))
        p.setFont(_mono_font(7, bold=True))
        p.setPen(QPen(qcol(C.WHITE if hover else C.TEXT), 1))
        p.drawText(QRectF(8, cy + 2, W - 16, 15), Qt.AlignmentFlag.AlignCenter,
                   "DROP FILE OR CLICK TO INGEST")
        p.setFont(_mono_font(6))
        p.setPen(QPen(qcol(C.TEXT_DIM), 1))
        p.drawText(QRectF(8, cy + 18, W - 16, 14), Qt.AlignmentFlag.AlignCenter,
                   "PDF · DOCX · IMG · CODE · CSV · AUDIO")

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


class _CameraPreview(QWidget):
    """Floating overlay that briefly shows what the camera captured."""

    _W, _H = 244, 188

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(f"""
            _CameraPreview {{
                background: rgba(0, 6, 10, 242);
                border: 1px solid {C.PRI};
                border-radius: 6px;
            }}
        """)
        self.setFixedWidth(self._W)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 5, 6, 6)
        lay.setSpacing(4)

        hdr = QHBoxLayout()
        title = QLabel("◈  VISUAL INPUT")
        title.setFont(QFont("Courier New", 7, QFont.Weight.Bold))
        title.setStyleSheet(f"color: {C.PRI}; background: transparent;")
        hdr.addWidget(title)
        hdr.addStretch()
        close_btn = QPushButton("✕")
        close_btn.setFixedSize(16, 16)
        close_btn.setFont(QFont("Courier New", 8))
        close_btn.setStyleSheet(
            f"color: {C.TEXT_DIM}; background: transparent; border: none;"
        )
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.hide)
        hdr.addWidget(close_btn)
        lay.addLayout(hdr)

        self._img_lbl = QLabel()
        self._img_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._img_lbl.setStyleSheet("background: transparent;")
        lay.addWidget(self._img_lbl)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

        self.hide()

    def show_frame(self, img_bytes: bytes) -> None:
        px = QPixmap()
        px.loadFromData(img_bytes)
        if not px.isNull():
            max_w = self._W - 12
            scaled = px.scaled(
                max_w, 160,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            self._img_lbl.setPixmap(scaled)
            self._img_lbl.setFixedSize(scaled.width(), scaled.height())
            self.adjustSize()
        self.show()
        self.raise_()
        self._timer.start(6_000)   # auto-dismiss after 6 s


class SetupOverlay(QWidget):
    done = pyqtSignal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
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

        layout.addWidget(_lbl("◈  INITIALISATION REQUIRED", 13, True))
        layout.addWidget(_lbl("Configure J.A.R.V.I.S. before first boot.", 9, color=C.PRI_DIM))
        layout.addSpacing(6)

        sep = QFrame(); sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet(f"color: {C.BORDER};"); layout.addWidget(sep)
        layout.addSpacing(4)

        key_header = QHBoxLayout()
        key_header.setSpacing(6)
        key_header.addWidget(_lbl("GEMINI API KEY", 8, color=C.TEXT_DIM,
                                   align=Qt.AlignmentFlag.AlignLeft))
        key_header.addStretch()

        studio_link = QLabel('<a href="https://aistudio.google.com/app/apikey" style="color: #00d4ff; text-decoration: none; font-weight: bold;">🔑 Get Free Key ↗</a>')
        studio_link.setFont(QFont("Courier New", 8))
        studio_link.setOpenExternalLinks(True)
        studio_link.setCursor(Qt.CursorShape.PointingHandCursor)
        studio_link.setStyleSheet("background: transparent;")
        studio_link.setToolTip("Open Google AI Studio in your default browser to generate a free Gemini API key")
        key_header.addWidget(studio_link)
        layout.addLayout(key_header)

        self._key_input = QLineEdit()
        self._key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self._key_input.setPlaceholderText("Paste Gemini API Key (AIza...)")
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

        help_lbl = QLabel('Get your free API key at <a href="https://aistudio.google.com/app/apikey" style="color: #00d4ff; text-decoration: underline;">Google AI Studio</a>')
        help_lbl.setFont(QFont("Courier New", 7))
        help_lbl.setOpenExternalLinks(True)
        help_lbl.setCursor(Qt.CursorShape.PointingHandCursor)
        help_lbl.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent; padding-top: 1px;")
        layout.addWidget(help_lbl)
        layout.addSpacing(8)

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
        if not key:
            self._key_input.setStyleSheet(
                self._key_input.styleSheet() +
                f" QLineEdit {{ border: 1px solid {C.RED}; }}"
            )
            return
        self.done.emit(key, self._sel_os)


class HueWheel(QWidget):
    """
    Circular colour picker. The user drags the handle (small white circle)
    around the wheel to choose from ALL hues. The filled circle in the centre
    is a live preview of the selected colour.
    """

    hue_picked    = pyqtSignal(str)   # while dragging (live)
    hue_committed = pyqtSignal(str)   # when the handle is released

    _RING = 16   # ring thickness (px)

    def __init__(self, initial_hex: str = DEFAULT_UI_COLOR, parent=None):
        super().__init__(parent)
        self.setFixedSize(148, 148)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._hue  = 0.53
        self._drag = False
        self.set_color(initial_hex)

    # ── API ──────────────────────────────────────────────────────────────────
    def color(self) -> str:
        return QColor.fromHsvF(self._hue, 1.0, 1.0).name()

    def set_color(self, hex_str: str):
        c = QColor((hex_str or "").strip())
        if c.isValid() and c.hsvHueF() >= 0:
            self._hue = c.hsvHueF()
            self.update()

    # ── geometry helpers ─────────────────────────────────────────────────────
    def _ring_rect(self) -> QRectF:
        m = self._RING / 2 + 3
        return QRectF(self.rect()).adjusted(m, m, -m, -m)

    def _hue_from_pos(self, pos: QPointF) -> float:
        c  = QRectF(self.rect()).center()
        dx = pos.x() - c.x()
        dy = c.y() - pos.y()          # screen y goes down — flip to math axis
        ang = math.atan2(dy, dx)      # [-π, π], counter-clockwise
        return (ang / (2 * math.pi)) % 1.0

    # ── drawing ──────────────────────────────────────────────────────────────
    def paintEvent(self, _):
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect   = self._ring_rect()
        center = rect.center()

        grad = QConicalGradient(center, 0)
        for i in range(0, 361, 20):
            grad.setColorAt(i / 360.0, QColor.fromHsvF((i % 360) / 360.0, 1.0, 1.0))
        p.setPen(QPen(QBrush(grad), self._RING))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(rect)

        # centre preview circle
        preview = QColor.fromHsvF(self._hue, 1.0, 1.0)
        inner   = rect.adjusted(30, 30, -30, -30)
        p.setPen(QPen(qcol(C.BORDER_B), 1))
        p.setBrush(QBrush(preview))
        p.drawEllipse(inner)

        # draggable handle
        r   = rect.width() / 2
        ang = self._hue * 2 * math.pi
        hx  = center.x() + r * math.cos(ang)
        hy  = center.y() - r * math.sin(ang)
        p.setPen(QPen(QColor("#00060a"), 2))
        p.setBrush(QBrush(QColor("#ffffff")))
        p.drawEllipse(QPointF(hx, hy), 7.5, 7.5)
        p.end()

    # ── fare ─────────────────────────────────────────────────────────────────
    def mousePressEvent(self, e):
        self._drag = True
        self._hue  = self._hue_from_pos(e.position())
        self.update()
        self.hue_picked.emit(self.color())

    def mouseMoveEvent(self, e):
        if self._drag:
            self._hue = self._hue_from_pos(e.position())
            self.update()
            self.hue_picked.emit(self.color())

    def mouseReleaseEvent(self, e):
        if self._drag:
            self._drag = False
            self.hue_committed.emit(self.color())


class CustomizeOverlay(QWidget):
    """Floating overlay — change assistant name, user name, UI colour and voice."""

    saved = pyqtSignal(str, str, str, str)   # assistant_name, user_name, ui_color, voice
    _OW, _OH = 420, 640

    def __init__(self, assistant_name="JARVIS", user_name="",
                 ui_color=DEFAULT_UI_COLOR, voice="", parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(f"""
            CustomizeOverlay {{
                background: rgba(0, 6, 10, 245);
                border: 1px solid {C.BORDER_B};
                border-radius: 6px;
            }}
        """)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 18, 24, 18)
        lay.setSpacing(8)

        def _lbl(txt, fs=9, bold=False, color=C.PRI, align=Qt.AlignmentFlag.AlignCenter):
            w = QLabel(txt); w.setAlignment(align)
            w.setFont(QFont("Segoe UI", fs,
                            QFont.Weight.Bold if bold else QFont.Weight.DemiBold))
            w.setStyleSheet(f"color: {color}; background: transparent;")
            return w

        _fs = (f"QLineEdit {{ background: {C.PANEL2}; color: {C.TEXT}; "
               f"border: 1px solid {C.BORDER}; border-radius: 4px; padding: 4px 8px; font-weight: bold; }}"
               f"QLineEdit:focus {{ border: 1px solid {C.PRI}; }}")

        lay.addWidget(_lbl("⚙  CUSTOMISE ASSISTANT", 13, True))
        sep = QFrame(); sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet(f"color: {C.BORDER}; margin: 2px 0;")
        lay.addWidget(sep)

        lay.addWidget(_lbl("ASSISTANT NAME", 8, color=C.TEXT_DIM,
                            align=Qt.AlignmentFlag.AlignLeft))
        self._name_input = QLineEdit(assistant_name)
        self._name_input.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        self._name_input.setFixedHeight(32)
        self._name_input.setStyleSheet(_fs)
        lay.addWidget(self._name_input)

        lay.addSpacing(4)
        lay.addWidget(_lbl("YOUR NAME  (leave blank for default Sir / Efendim)", 8,
                            color=C.TEXT_DIM, align=Qt.AlignmentFlag.AlignLeft))
        self._user_input = QLineEdit(user_name)
        self._user_input.setPlaceholderText("e.g.  Tony   (leave blank for auto)")
        self._user_input.setFont(QFont("Segoe UI", 10))
        self._user_input.setFixedHeight(32)
        self._user_input.setStyleSheet(_fs)
        lay.addWidget(self._user_input)

        # ── Voice Engine Selector ─────────────────────────────────────────────
        from memory.config_manager import (
            AVAILABLE_VOICES, DEFAULT_VOICE, get_tts_engine, save_tts_engine,
            get_elevenlabs_config, save_elevenlabs_config,
            get_fish_audio_config, save_fish_audio_config,
        )
        lay.addSpacing(2)
        eng_hdr = QHBoxLayout()
        eng_hdr.addWidget(_lbl("VOICE ENGINE", 8, color=C.TEXT_DIM, align=Qt.AlignmentFlag.AlignLeft))
        eng_hdr.addStretch()
        lay.addLayout(eng_hdr)

        self._sel_engine = get_tts_engine()
        self._engine_btns: dict[str, QPushButton] = {}
        eng_row = QHBoxLayout(); eng_row.setSpacing(4)
        for e_key, e_label in [
            ("gemini_live", "⚡ Gemini Live"),
            ("elevenlabs", "🎙 ElevenLabs"),
            ("fish_audio", "🐟 Fish Audio"),
        ]:
            eb = QPushButton(e_label)
            eb.setFixedHeight(26)
            eb.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
            eb.setCursor(Qt.CursorShape.PointingHandCursor)
            eb.clicked.connect(lambda _=False, k=e_key: self._on_engine_pick(k))
            self._engine_btns[e_key] = eb
            eng_row.addWidget(eb)
        lay.addLayout(eng_row)

        # ── Engine Sub-Panels ────────────────────────────────────────────────
        # Container for Gemini Live voices
        self._gemini_cont = QWidget()
        self._gemini_cont.setStyleSheet("background: transparent;")
        gem_lay = QVBoxLayout(self._gemini_cont)
        gem_lay.setContentsMargins(0, 2, 0, 2)
        gem_lay.setSpacing(4)
        self._sel_voice = (voice or DEFAULT_VOICE)
        if self._sel_voice not in AVAILABLE_VOICES:
            self._sel_voice = DEFAULT_VOICE
        self._voice_btns: dict[str, QPushButton] = {}
        voice_row = QHBoxLayout(); voice_row.setSpacing(4)
        for _v in AVAILABLE_VOICES:
            b = QPushButton(_v)
            b.setCheckable(True)
            b.setFixedHeight(26)
            b.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, name=_v: self._on_voice_pick(name))
            self._voice_btns[_v] = b
            voice_row.addWidget(b)
        gem_lay.addLayout(voice_row)
        lay.addWidget(self._gemini_cont)

        # Container for ElevenLabs settings
        el_cfg = get_elevenlabs_config()
        self._eleven_cont = QWidget()
        self._eleven_cont.setStyleSheet("background: transparent;")
        el_lay = QVBoxLayout(self._eleven_cont)
        el_lay.setContentsMargins(0, 2, 0, 2)
        el_lay.setSpacing(3)
        
        el_hdr = QHBoxLayout()
        el_hdr.addWidget(_lbl("ELEVENLABS API KEY & VOICE ID", 7, color=C.TEXT_DIM, align=Qt.AlignmentFlag.AlignLeft))
        el_hdr.addStretch()
        el_link = QLabel('<a href="https://elevenlabs.io" style="color: #00d4ff; text-decoration: none; font-weight: bold; font-size: 10px;">Get Key (elevenlabs.io) ↗</a>')
        el_link.setOpenExternalLinks(True)
        el_link.setCursor(Qt.CursorShape.PointingHandCursor)
        el_link.setStyleSheet("background: transparent;")
        el_hdr.addWidget(el_link)
        el_lay.addLayout(el_hdr)

        self._eleven_key_input = QLineEdit(el_cfg.get("api_key", ""))
        self._eleven_key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self._eleven_key_input.setPlaceholderText("ElevenLabs API Key (sk_...)")
        self._eleven_key_input.setFont(QFont("Segoe UI", 9))
        self._eleven_key_input.setFixedHeight(26)
        self._eleven_key_input.setStyleSheet(_fs)
        el_lay.addWidget(self._eleven_key_input)

        self._eleven_voice_input = QLineEdit(el_cfg.get("voice_id", ""))
        self._eleven_voice_input.setPlaceholderText("Voice ID (e.g. pNInz6obpgDQGcFmaJgB or Custom Clone ID)")
        self._eleven_voice_input.setFont(QFont("Segoe UI", 9))
        self._eleven_voice_input.setFixedHeight(26)
        self._eleven_voice_input.setStyleSheet(_fs)
        el_lay.addWidget(self._eleven_voice_input)
        lay.addWidget(self._eleven_cont)

        # Container for Fish Audio settings
        fish_cfg = get_fish_audio_config()
        self._fish_cont = QWidget()
        self._fish_cont.setStyleSheet("background: transparent;")
        fish_lay = QVBoxLayout(self._fish_cont)
        fish_lay.setContentsMargins(0, 2, 0, 2)
        fish_lay.setSpacing(3)

        fish_hdr = QHBoxLayout()
        fish_hdr.addWidget(_lbl("FISH AUDIO API KEY & MODEL ID", 7, color=C.TEXT_DIM, align=Qt.AlignmentFlag.AlignLeft))
        fish_hdr.addStretch()
        fish_link = QLabel('<a href="https://fish.audio" style="color: #00d4ff; text-decoration: none; font-weight: bold; font-size: 10px;">Get Key (fish.audio) ↗</a>')
        fish_link.setOpenExternalLinks(True)
        fish_link.setCursor(Qt.CursorShape.PointingHandCursor)
        fish_link.setStyleSheet("background: transparent;")
        fish_hdr.addWidget(fish_link)
        fish_lay.addLayout(fish_hdr)

        self._fish_key_input = QLineEdit(fish_cfg.get("api_key", ""))
        self._fish_key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self._fish_key_input.setPlaceholderText("Fish Audio API Key")
        self._fish_key_input.setFont(QFont("Segoe UI", 9))
        self._fish_key_input.setFixedHeight(26)
        self._fish_key_input.setStyleSheet(_fs)
        fish_lay.addWidget(self._fish_key_input)

        self._fish_voice_input = QLineEdit(fish_cfg.get("voice_id", ""))
        self._fish_voice_input.setPlaceholderText("Voice Reference ID (e.g. Model Reference ID)")
        self._fish_voice_input.setFont(QFont("Segoe UI", 9))
        self._fish_voice_input.setFixedHeight(26)
        self._fish_voice_input.setStyleSheet(_fs)
        fish_lay.addWidget(self._fish_voice_input)
        lay.addWidget(self._fish_cont)

        self._refresh_engine_ui()
        self._refresh_voice_btns()

        # ── Preset themes (including Ultron) ──────────────────────────────────
        lay.addSpacing(4)
        preset_hdr = QHBoxLayout()
        preset_hdr.addWidget(_lbl("PRESET THEMES", 8, color=C.TEXT_DIM, align=Qt.AlignmentFlag.AlignLeft))
        preset_hdr.addStretch()
        lay.addLayout(preset_hdr)

        preset_row = QHBoxLayout(); preset_row.setSpacing(6)
        presets = [
            ("◈ ULTRAVIS", "#10e58a"),
            ("🟢 EMERALD", "#00ff88"),
            ("🔵 CYAN", "#22d3ee"),
            ("🟠 AMBER", "#f59e0b"),
        ]
        for p_label, p_hex in presets:
            pb = QPushButton(p_label)
            pb.setFixedHeight(26)
            pb.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
            pb.setCursor(Qt.CursorShape.PointingHandCursor)
            pb.setStyleSheet(f"""
                QPushButton {{
                    background: {C.PANEL2}; color: {p_hex};
                    border: 1px solid {p_hex}88; border-radius: 4px;
                }}
                QPushButton:hover {{ background: {p_hex}22; border-color: {p_hex}; }}
            """)
            pb.clicked.connect(lambda _=False, hx=p_hex: self._set_color(hx))
            preset_row.addWidget(pb)
        lay.addLayout(preset_row)

        # ── UI colour — colour wheel ─────────────────────────────────────────
        lay.addSpacing(4)
        clr_hdr = QHBoxLayout()
        clr_hdr.addWidget(_lbl("CUSTOM UI COLOUR", 8,
                               color=C.TEXT_DIM, align=Qt.AlignmentFlag.AlignLeft))
        clr_hdr.addStretch()
        df_btn = QPushButton("DEFAULT")
        df_btn.setFixedSize(64, 20)
        df_btn.setFont(QFont("Segoe UI", 7, QFont.Weight.Bold))
        df_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        df_btn.setStyleSheet(f"""
            QPushButton {{
                background: transparent; color: {C.TEXT_MED};
                border: 1px solid {C.BORDER}; border-radius: 3px;
            }}
            QPushButton:hover {{ color: {C.TEXT}; border-color: {C.BORDER_B}; }}
        """)
        df_btn.clicked.connect(lambda: self._set_color(DEFAULT_UI_COLOR))
        clr_hdr.addWidget(df_btn)
        lay.addLayout(clr_hdr)

        self._initial_color = (ui_color or DEFAULT_UI_COLOR).strip().lower()
        self._sel_color     = self._initial_color
        self.on_preview     = None   # callable(hex) — live preview; MainWindow wires it

        self._wheel = HueWheel(self._sel_color)
        wheel_row = QHBoxLayout()
        wheel_row.addStretch(); wheel_row.addWidget(self._wheel); wheel_row.addStretch()
        lay.addLayout(wheel_row)
        self._wheel.hue_picked.connect(self._on_wheel_pick)
        self._wheel.hue_committed.connect(self._on_wheel_commit)

        self._hex_input = QLineEdit(self._sel_color)
        self._hex_input.setPlaceholderText("#00d4ff   (custom hex colour)")
        self._hex_input.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        self._hex_input.setFixedHeight(28)
        self._hex_input.setStyleSheet(_fs)
        self._hex_input.textEdited.connect(self._on_hex_edited)
        lay.addWidget(self._hex_input)

        lay.addSpacing(6)
        btn_row = QHBoxLayout(); btn_row.setSpacing(8)

        save_btn = QPushButton("▸  APPLY CHANGES")
        save_btn.setFixedHeight(34)
        save_btn.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.setStyleSheet(f"""
            QPushButton {{
                background: transparent; color: {C.PRI};
                border: 1px solid {C.PRI_DIM}; border-radius: 4px;
            }}
            QPushButton:hover {{ background: {C.PRI_GHO}; border: 1px solid {C.PRI}; }}
        """)
        save_btn.clicked.connect(self._save)
        btn_row.addWidget(save_btn)

        cancel_btn = QPushButton("CANCEL")
        cancel_btn.setFixedHeight(34)
        cancel_btn.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.setStyleSheet(f"""
            QPushButton {{
                background: transparent; color: {C.TEXT_MED};
                border: 1px solid {C.BORDER}; border-radius: 4px;
            }}
            QPushButton:hover {{ color: {C.TEXT}; border-color: {C.BORDER_B}; }}
        """)
        cancel_btn.clicked.connect(self._cancel)
        btn_row.addWidget(cancel_btn)
        lay.addLayout(btn_row)

    # ── engine selection ─────────────────────────────────────────────────────
    def _on_engine_pick(self, engine_key: str):
        self._sel_engine = engine_key
        self._refresh_engine_ui()

    def _refresh_engine_ui(self):
        for k, btn in self._engine_btns.items():
            on = (k == self._sel_engine)
            if on:
                btn.setStyleSheet(f"""
                    QPushButton {{ background: {C.PRI_GHO}; color: {C.PRI};
                        border: 1px solid {C.PRI}; border-radius: 4px; font-weight: bold; }}
                """)
            else:
                btn.setStyleSheet(f"""
                    QPushButton {{ background: transparent; color: {C.TEXT_MED};
                        border: 1px solid {C.BORDER}; border-radius: 4px; }}
                    QPushButton:hover {{ color: {C.TEXT}; border-color: {C.BORDER_B}; }}
                """)
        self._gemini_cont.setVisible(self._sel_engine == "gemini_live")
        self._eleven_cont.setVisible(self._sel_engine == "elevenlabs")
        self._fish_cont.setVisible(self._sel_engine == "fish_audio")

    # ── voice selection ──────────────────────────────────────────────────────
    def _on_voice_pick(self, name: str):
        self._sel_voice = name
        self._refresh_voice_btns()

    def _refresh_voice_btns(self):
        """Highlight the selected voice pill; dim the rest."""
        for name, b in self._voice_btns.items():
            on = (name == self._sel_voice)
            b.setChecked(on)
            if on:
                b.setStyleSheet(f"""
                    QPushButton {{ background: {C.PRI_GHO}; color: {C.PRI};
                        border: 1px solid {C.PRI}; border-radius: 3px; font-weight: bold; }}
                """)
            else:
                b.setStyleSheet(f"""
                    QPushButton {{ background: transparent; color: {C.TEXT_MED};
                        border: 1px solid {C.BORDER}; border-radius: 3px; }}
                    QPushButton:hover {{ color: {C.TEXT}; border-color: {C.BORDER_B}; }}
                """)

    # ── colour flow ──────────────────────────────────────────────────────────
    def _set_color(self, hx: str, update_wheel: bool = True, preview: bool = True):
        """Updates the selected colour; hex box + wheel stay in sync, theme is live-previewed."""
        self._sel_color = hx.strip().lower()
        self._hex_input.blockSignals(True)
        self._hex_input.setText(self._sel_color)
        self._hex_input.blockSignals(False)
        if update_wheel:
            self._wheel.set_color(self._sel_color)
        if preview and self.on_preview:
            self.on_preview(self._sel_color)

    def _on_wheel_pick(self, hx: str):
        self._sel_color = hx
        self._hex_input.blockSignals(True)
        self._hex_input.setText(hx)
        self._hex_input.blockSignals(False)

    def _on_wheel_commit(self, hx: str):
        self._set_color(hx, update_wheel=False)

    def _on_hex_edited(self, text: str):
        t = text.strip().lower()
        if t.startswith("#") and len(t) == 7:
            try:
                int(t[1:], 16)
            except ValueError:
                return
            self._set_color(t, update_wheel=True, preview=True)

    def _cancel(self):
        if self.on_preview and self._sel_color != self._initial_color:
            self.on_preview(self._initial_color)
        self.hide()

    def _save(self):
        from memory.config_manager import save_tts_engine, save_elevenlabs_config, save_fish_audio_config
        name = self._name_input.text().strip() or "JARVIS"
        user = self._user_input.text().strip()

        # Save engine and specific API credentials
        save_tts_engine(self._sel_engine)
        if self._sel_engine == "elevenlabs":
            save_elevenlabs_config(
                self._eleven_key_input.text().strip(),
                self._eleven_voice_input.text().strip(),
            )
        elif self._sel_engine == "fish_audio":
            save_fish_audio_config(
                self._fish_key_input.text().strip(),
                self._fish_voice_input.text().strip(),
            )

        self.saved.emit(name, user, self._sel_color or DEFAULT_UI_COLOR, self._sel_voice)
        self.hide()


class PluginManagerOverlay(QWidget):
    """Floating overlay — lists discovered plugins with per-plugin ON/OFF toggles."""

    _OW = 420

    def __init__(self, plugins: list[dict], parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(f"""
            PluginManagerOverlay {{
                background: rgba(0, 6, 10, 245);
                border: 1px solid {C.BORDER_B};
                border-radius: 6px;
            }}
        """)
        self.setFixedWidth(self._OW)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(6)

        hdr = QLabel("🧩  PLUGIN MANAGER")
        hdr.setFont(QFont("Courier New", 12, QFont.Weight.Bold))
        hdr.setStyleSheet(f"color: {C.PRI}; background: transparent;")
        lay.addWidget(hdr)
        sep = QFrame(); sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet(f"color: {C.BORDER}; margin: 2px 0;")
        lay.addWidget(sep)

        if not plugins:
            empty = QLabel("No plugins found in /plugins.")
            empty.setFont(QFont("Courier New", 8))
            empty.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
            lay.addWidget(empty)

        for p in plugins:
            lay.addLayout(self._build_row(p))

        lay.addSpacing(4)
        close_btn = QPushButton("CLOSE")
        close_btn.setFixedHeight(30)
        close_btn.setFont(QFont("Courier New", 9))
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setStyleSheet(f"""
            QPushButton {{
                background: transparent; color: {C.TEXT_MED};
                border: 1px solid {C.BORDER}; border-radius: 3px;
            }}
            QPushButton:hover {{ color: {C.TEXT}; border-color: {C.BORDER_B}; }}
        """)
        close_btn.clicked.connect(self.hide)
        lay.addWidget(close_btn)
        self.adjustSize()

    def _build_row(self, p: dict) -> QHBoxLayout:
        row = QHBoxLayout(); row.setSpacing(6)

        label_text = p["name"] if p["valid"] else f"{p['name']}  (⚠ {p['file']})"
        lbl = QLabel(label_text)
        lbl.setFont(QFont("Courier New", 8))
        lbl.setStyleSheet(f"color: {C.TEXT if p['valid'] else C.TEXT_DIM}; background: transparent;")
        lbl.setToolTip(p["description"] if p["valid"] else p["error"])
        lbl.setWordWrap(False)
        row.addWidget(lbl, stretch=1)

        btn = QPushButton()
        btn.setFixedSize(72, 24)
        btn.setFont(QFont("Courier New", 7, QFont.Weight.Bold))
        if not p["valid"]:
            btn.setText("BROKEN")
            btn.setEnabled(False)
            btn.setStyleSheet(f"""
                QPushButton {{
                    background: transparent; color: {C.TEXT_DIM};
                    border: 1px solid {C.BORDER}; border-radius: 3px;
                }}
            """)
        else:
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self._style_toggle(btn, p["enabled"])
            btn.clicked.connect(lambda _, name=p["name"], b=btn: self._toggle(name, b))
        row.addWidget(btn)
        return row

    def _style_toggle(self, btn: QPushButton, enabled: bool):
        if enabled:
            btn.setText("ON")
            btn.setStyleSheet(f"""
                QPushButton {{
                    background: #001a08; color: {C.GREEN};
                    border: 1px solid {C.GREEN_D}; border-radius: 3px;
                }}
                QPushButton:hover {{ background: #002010; }}
            """)
        else:
            btn.setText("OFF")
            btn.setStyleSheet(f"""
                QPushButton {{
                    background: transparent; color: {C.TEXT_DIM};
                    border: 1px solid {C.BORDER}; border-radius: 3px;
                }}
                QPushButton:hover {{ color: {C.TEXT}; border-color: {C.BORDER_B}; }}
            """)

    def _toggle(self, name: str, btn: QPushButton):
        from memory.config_manager import get_plugin_enabled, save_plugin_enabled
        new_val = not get_plugin_enabled(name)
        save_plugin_enabled(name, new_val)
        self._style_toggle(btn, new_val)


class _HudOverlay(QWidget):
    """Base for the floating panels placed by hand over the HUD.

    They are children of the central widget but sit in no layout, so Qt never
    invalidates the region they occupy when they hide or shrink: the HUD keeps
    painting around them and their last frame stays on screen as a ghost. Any
    overlay positioned with _centre_overlay needs this."""

    def hideEvent(self, e):
        p = self.parentWidget()
        if p is not None:
            # Repaint exactly what we were covering, before we stop covering it.
            p.update(self.geometry())
        super().hideEvent(e)

    def closeEvent(self, e):
        p = self.parentWidget()
        if p is not None:
            p.update(self.geometry())
        super().closeEvent(e)


class ConfirmBanner(_HudOverlay):
    """The gate in front of an action that cannot be taken back.

    The old confirmation was a tool parameter the model filled in itself, which
    means it confirmed its own shutdown requests. This is the interface asking,
    and the answer travels from a human finger to core/confirm.py without the
    model in the loop. Nothing blocks while it is up: the assistant keeps
    talking, so this costs no latency — unlike the old gate, which spent two
    tool round trips on every power command."""

    answered = pyqtSignal(bool)
    _OW = 430

    def __init__(self, title: str, detail: str, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(f"""
            ConfirmBanner {{
                background: rgba(18, 6, 8, 248);
                border: 1px solid {C.RED};
                border-radius: 4px;
            }}
        """)
        self.setFixedWidth(self._OW)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(8)

        hdr = QLabel("⚠  CONFIRM ACTION")
        hdr.setFont(_display_font(11, bold=True))
        hdr.setStyleSheet(f"color: {C.ACC2}; background: transparent;")
        lay.addWidget(hdr)

        ttl = QLabel(title)
        ttl.setWordWrap(True)
        ttl.setFont(_mono_font(10, bold=True))
        ttl.setStyleSheet(f"color: {C.TEXT}; background: transparent;")
        lay.addWidget(ttl)

        if detail:
            dtl = QLabel(detail)
            dtl.setWordWrap(True)
            dtl.setFont(_mono_font(8))
            dtl.setStyleSheet(f"color: {C.TEXT_MED}; background: transparent;")
            lay.addWidget(dtl)

        row = QHBoxLayout(); row.setSpacing(8)

        yes = QPushButton("▸  CONFIRM")
        yes.setFixedHeight(32)
        yes.setFont(_mono_font(9, bold=True))
        yes.setCursor(Qt.CursorShape.PointingHandCursor)
        yes.setStyleSheet(f"""
            QPushButton {{ background: transparent; color: {C.RED};
                border: 1px solid {C.RED}; border-radius: 3px; }}
            QPushButton:hover {{ background: rgba(244, 63, 94, 40); }}
        """)
        yes.clicked.connect(lambda: self.answered.emit(True))
        row.addWidget(yes)

        no = QPushButton("CANCEL")
        no.setFixedHeight(32)
        no.setFont(QFont("Courier New", 9))
        no.setCursor(Qt.CursorShape.PointingHandCursor)
        no.setStyleSheet(f"""
            QPushButton {{ background: transparent; color: {C.TEXT_MED};
                border: 1px solid {C.BORDER}; border-radius: 3px; }}
            QPushButton:hover {{ color: {C.TEXT}; border-color: {C.BORDER_B}; }}
        """)
        no.clicked.connect(lambda: self.answered.emit(False))
        row.addWidget(no)
        lay.addLayout(row)

        # Default focus on CANCEL: if someone hits Enter without reading, the
        # safe answer wins.
        no.setDefault(True)
        no.setFocus()


class AudioDeviceOverlay(_HudOverlay):
    """Choose which microphone JARVIS listens to and which speakers it uses.

    Both audio streams used to open with no `device=` at all, so they always
    took the OS default — which on Windows moves by itself the moment a headset
    is plugged in. 'JARVIS can't hear me' is usually 'JARVIS is listening to the
    webcam'."""

    picked = pyqtSignal()      # emitted after Apply, when something changed
    _OW = 460

    def __init__(self, parent=None):
        super().__init__(parent)
        from core.audio_devices import list_devices, DEFAULT_LABEL
        from memory.config_manager import get_input_device, get_output_device

        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(f"""
            AudioDeviceOverlay {{
                background: rgba(0, 6, 10, 245);
                border: 1px solid {C.BORDER_B};
                border-radius: 6px;
            }}
        """)
        self.setFixedWidth(self._OW)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(6)

        hdr = QLabel("🎧  AUDIO DEVICES")
        hdr.setFont(QFont("Courier New", 12, QFont.Weight.Bold))
        hdr.setStyleSheet(f"color: {C.PRI}; background: transparent;")
        lay.addWidget(hdr)

        sep = QFrame(); sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet(f"color: {C.BORDER}; margin: 2px 0;")
        lay.addWidget(sep)

        _combo_css = (
            f"QComboBox {{ background: #000d12; color: {C.TEXT}; "
            f"border: 1px solid {C.BORDER}; border-radius: 3px; padding: 4px 8px; }}"
            f"QComboBox:hover {{ border-color: {C.BORDER_B}; }}"
            f"QComboBox QAbstractItemView {{ background: #000d12; color: {C.TEXT}; "
            f"selection-background-color: {C.PRI_GHO}; border: 1px solid {C.BORDER}; }}"
        )

        def _row(label: str, kind: str, current: str) -> QComboBox:
            cap = QLabel(label)
            cap.setFont(QFont("Courier New", 8))
            cap.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
            lay.addWidget(cap)

            box = QComboBox()
            box.setFont(QFont("Courier New", 9))
            box.setFixedHeight(30)
            box.setStyleSheet(_combo_css)
            # The list is served from a cache warmed on a background thread at
            # startup, so opening this panel never blocks the Qt thread on the
            # host audio API.
            box.addItem(DEFAULT_LABEL, "")
            for name in list_devices(kind):
                box.addItem(name, name)
            idx = box.findData(current) if current else 0
            box.setCurrentIndex(idx if idx >= 0 else 0)
            if current and idx < 0:
                # Saved device is not plugged in right now. Show it rather than
                # silently resetting the user's choice to default.
                box.addItem(f"{current}  (not connected)", current)
                box.setCurrentIndex(box.count() - 1)
            lay.addWidget(box)
            return box

        self._in_box  = _row("MICROPHONE — what JARVIS hears you with",
                             "input", get_input_device())
        lay.addSpacing(4)
        self._out_box = _row("SPEAKERS — what JARVIS talks through",
                             "output", get_output_device())

        note = QLabel("Applying reconnects the session. Your conversation is kept.")
        note.setWordWrap(True)
        note.setFont(QFont("Courier New", 7))
        note.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
        lay.addSpacing(6)
        lay.addWidget(note)

        row = QHBoxLayout(); row.setSpacing(8)
        ok = QPushButton("▸  APPLY")
        ok.setFixedHeight(32)
        ok.setFont(QFont("Courier New", 9, QFont.Weight.Bold))
        ok.setCursor(Qt.CursorShape.PointingHandCursor)
        ok.setStyleSheet(f"""
            QPushButton {{ background: transparent; color: {C.PRI};
                border: 1px solid {C.PRI_DIM}; border-radius: 3px; }}
            QPushButton:hover {{ background: {C.PRI_GHO}; border-color: {C.PRI}; }}
        """)
        ok.clicked.connect(self._apply)
        row.addWidget(ok)

        cancel = QPushButton("CLOSE")
        cancel.setFixedHeight(32)
        cancel.setFont(QFont("Courier New", 9))
        cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel.setStyleSheet(f"""
            QPushButton {{ background: transparent; color: {C.TEXT_MED};
                border: 1px solid {C.BORDER}; border-radius: 3px; }}
            QPushButton:hover {{ color: {C.TEXT}; border-color: {C.BORDER_B}; }}
        """)
        cancel.clicked.connect(self.hide)
        row.addWidget(cancel)
        lay.addLayout(row)

    def _apply(self):
        from memory.config_manager import (
            get_input_device, get_output_device,
            save_input_device, save_output_device,
        )
        new_in  = self._in_box.currentData()  or ""
        new_out = self._out_box.currentData() or ""
        changed = (new_in != get_input_device()) or (new_out != get_output_device())
        save_input_device(new_in)
        save_output_device(new_out)
        self.hide()
        # Only rebuild the session if something actually moved — a no-op Apply
        # should not cost a reconnect.
        if changed:
            self.picked.emit()


class MemoryOverlay(_HudOverlay):
    """Everything JARVIS has stored about you, and when it learned it.

    Memory used to be a 2200-character store that deleted its oldest entries
    when full and mentioned it only on stdout. The cap is gone; this panel is
    the other half of that change — a memory you cannot inspect is a memory you
    cannot trust, and 'delete' has to be something the person can do."""

    _OW = 520

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(f"""
            MemoryOverlay {{
                background: rgba(0, 6, 10, 246);
                border: 1px solid {C.BORDER_B};
                border-radius: 6px;
            }}
        """)
        self.setFixedWidth(self._OW)

        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(20, 16, 20, 16)
        self._lay.setSpacing(5)
        self._rebuild()

    def _clear_layout(self):
        """Take every item out of the layout and detach it from the widget tree
        in this call.

        deleteLater() on its own is not enough: it queues destruction for the
        next event-loop pass, and until then the old rows are still children of
        this widget and still paint — which is what drew half of the previous
        panel over the new one. setParent(None) removes them from the tree now;
        deleteLater() then frees them safely."""
        while self._lay.count():
            item = self._lay.takeAt(0)
            w = item.widget()
            if w is not None:
                # hide() stops it painting in this frame; deleteLater() frees it
                # safely afterwards. setParent(None) would also stop the paint,
                # but it turns the widget into a top-level window for the moment
                # between the two calls, which is not something to leave lying
                # around inside a click handler.
                w.hide()
                w.deleteLater()
                continue
            sub = item.layout()
            if sub is not None:
                while sub.count():
                    si = sub.takeAt(0)
                    sw = si.widget()
                    if sw is not None:
                        sw.hide()
                        sw.deleteLater()
                sub.deleteLater()

    def _settle(self, before):
        """Size the panel to its content, re-centre it, and repaint what the old
        size covered.

        The re-size has to happen here rather than at the end of _rebuild
        because Qt has not polished the freshly-created children at that point,
        so the size hint it would read is the empty-layout one. Measured: a
        first adjustSize() returned 32 px for a panel whose content needed 155,
        and a second call — after the same widgets had been through the event
        loop — returned 155. So this runs twice: once now, once on the next
        turn, from _rebuild.

        The re-centre and the repaint are needed because the overlay is placed
        by hand and is in no layout: shrinking it leaves it off-centre and
        leaves its former pixels on screen, since nothing tells the parent that
        region changed. The repaint has to cover the union of the old and new
        rectangles."""
        self._lay.invalidate()
        self._lay.activate()
        self.updateGeometry()
        self.adjustSize()

        p = self.parentWidget()
        if p is None:
            self.update()
            return
        self.move(max(0, (p.width()  - self.width())  // 2),
                  max(0, (p.height() - self.height()) // 2))
        p.update(before.united(self.geometry()))
        self.update()

    def _rebuild(self):
        before = self.geometry()
        self._clear_layout()

        from memory.memory_manager import all_entries_for_ui

        hdr = QLabel("🧠  WHAT JARVIS REMEMBERS")
        hdr.setFont(QFont("Courier New", 12, QFont.Weight.Bold))
        hdr.setStyleSheet(f"color: {C.PRI}; background: transparent;")
        self._lay.addWidget(hdr)

        sep = QFrame(); sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet(f"color: {C.BORDER}; margin: 2px 0;")
        self._lay.addWidget(sep)

        rows = all_entries_for_ui()

        cap = QLabel(f"{len(rows)} stored facts — newest first. "
                     f"Nothing here is sent anywhere; it lives in "
                     f"memory/long_term.json on this machine.")
        cap.setWordWrap(True)
        cap.setFont(QFont("Courier New", 7))
        cap.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
        self._lay.addWidget(cap)

        if not rows:
            empty = QLabel("Nothing stored yet.")
            empty.setFont(QFont("Courier New", 9))
            empty.setStyleSheet(f"color: {C.TEXT_MED}; background: transparent;")
            self._lay.addWidget(empty)
        else:
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFixedHeight(min(420, 34 * len(rows) + 10))
            scroll.setStyleSheet(
                f"QScrollArea {{ border: 1px solid {C.BORDER}; border-radius: 3px; "
                f"background: transparent; }}"
            )
            inner = QWidget()
            ilay  = QVBoxLayout(inner)
            ilay.setContentsMargins(6, 6, 6, 6)
            ilay.setSpacing(3)

            for r in rows:
                line = QHBoxLayout(); line.setSpacing(6)
                txt = QLabel(f"<b>{r['key'].replace('_', ' ')}</b> "
                             f"<span style='color:{C.TEXT_MED}'>— {r['value']}</span>")
                txt.setWordWrap(True)
                txt.setFont(QFont("Courier New", 8))
                txt.setStyleSheet(f"color: {C.TEXT}; background: transparent;")
                line.addWidget(txt, 1)

                meta = QLabel(f"{r['category'][:4]} · {r['updated'] or '—'}")
                meta.setFont(QFont("Courier New", 7))
                meta.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
                line.addWidget(meta)

                rm = QPushButton("✕")
                rm.setFixedSize(20, 20)
                rm.setFont(QFont("Courier New", 8, QFont.Weight.Bold))
                rm.setCursor(Qt.CursorShape.PointingHandCursor)
                rm.setToolTip("Forget this")
                rm.setStyleSheet(f"""
                    QPushButton {{ background: transparent; color: {C.TEXT_DIM};
                        border: 1px solid {C.BORDER}; border-radius: 3px; }}
                    QPushButton:hover {{ color: {C.RED}; border-color: {C.RED}; }}
                """)
                rm.clicked.connect(
                    lambda _=False, c=r["category"], k=r["key"]: self._forget(c, k))
                line.addWidget(rm)

                holder = QWidget()
                holder.setLayout(line)
                ilay.addWidget(holder)

            ilay.addStretch()
            scroll.setWidget(inner)
            self._lay.addWidget(scroll)

        close = QPushButton("CLOSE")
        close.setFixedHeight(30)
        close.setFont(QFont("Courier New", 9))
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.setStyleSheet(f"""
            QPushButton {{ background: transparent; color: {C.TEXT_MED};
                border: 1px solid {C.BORDER}; border-radius: 3px; }}
            QPushButton:hover {{ color: {C.TEXT}; border-color: {C.BORDER_B}; }}
        """)
        close.clicked.connect(self.hide)
        self._lay.addWidget(close)

        self._settle(before)
        # …and again once Qt has polished the new children, because the size
        # hint is not final until then. Harmless when the first pass already
        # got it right: _settle is idempotent.
        QTimer.singleShot(0, lambda g=before: self._settle(g))

    def _forget(self, category: str, key: str):
        from memory.memory_manager import forget
        forget(key, category)
        # Rebuild on the NEXT event-loop turn, not inside this click handler.
        # The rebuild destroys the very ✕ button that emitted this signal, and
        # Qt is entitled to touch the sender after a slot returns; tearing it
        # down mid-emission is how a widget ends up half-alive on screen.
        QTimer.singleShot(0, self._rebuild)


class ClipboardPanel(QWidget):
    """Floating panel shown when text is copied — offers quick Jarvis actions."""

    action_requested = pyqtSignal(str)
    _W, _H = 326, 112

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(f"""
            ClipboardPanel {{
                background: rgba(0, 8, 14, 248);
                border: 1px solid {C.BORDER_B};
                border-radius: 6px;
            }}
        """)
        self.setFixedWidth(self._W)
        self._clip_text = ""

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 7)
        lay.setSpacing(4)

        hdr = QHBoxLayout(); hdr.setSpacing(4)
        icon_lbl = QLabel("◈  CLIPBOARD DETECTED")
        icon_lbl.setFont(QFont("Courier New", 7, QFont.Weight.Bold))
        icon_lbl.setStyleSheet(f"color: {C.ACC2}; background: transparent;")
        hdr.addWidget(icon_lbl); hdr.addStretch()
        x_btn = QPushButton("✕")
        x_btn.setFixedSize(16, 16)
        x_btn.setFont(QFont("Courier New", 8))
        x_btn.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent; border: none;")
        x_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        x_btn.clicked.connect(self.hide)
        hdr.addWidget(x_btn)
        lay.addLayout(hdr)

        self._preview = QLabel()
        self._preview.setFont(QFont("Courier New", 8))
        self._preview.setStyleSheet(f"""
            color: {C.TEXT}; background: {C.PANEL2};
            border: 1px solid {C.BORDER}; border-radius: 3px; padding: 4px 6px;
        """)
        self._preview.setWordWrap(False)
        self._preview.setFixedHeight(28)
        lay.addWidget(self._preview)

        btn_row = QHBoxLayout(); btn_row.setSpacing(4)
        _bs = (f"QPushButton {{ background: {C.PANEL2}; color: {C.TEXT_MED}; "
               f"border: 1px solid {C.BORDER}; border-radius: 2px; }}"
               f"QPushButton:hover {{ color: {C.PRI}; border-color: {C.BORDER_B}; }}")
        for label, cmd_fmt in [
            ("TRANSLATE", "Translate this text to English: {text}"),
            ("SUMMARISE", "Summarise this: {text}"),
            ("EXPLAIN",   "Explain this: {text}"),
            ("FIX",       "Fix grammar and spelling: {text}"),
        ]:
            b = QPushButton(label)
            b.setFixedHeight(22)
            b.setFont(QFont("Courier New", 7, QFont.Weight.Bold))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet(_bs)
            b.clicked.connect(lambda _, c=cmd_fmt: self._trigger(c))
            btn_row.addWidget(b)
        lay.addLayout(btn_row)

        self._dismiss_timer = QTimer(self)
        self._dismiss_timer.setSingleShot(True)
        self._dismiss_timer.timeout.connect(self.hide)
        self.hide()

    def _trigger(self, cmd_fmt: str):
        if self._clip_text:
            self.action_requested.emit(cmd_fmt.format(text=self._clip_text[:800]))
        self.hide()

    def show_clipboard(self, text: str):
        self._clip_text = text
        preview = text[:58].replace('\n', ' ')
        if len(text) > 58:
            preview += "…"
        self._preview.setText(f'"{preview}"')
        self.show(); self.raise_()
        self._dismiss_timer.start(8000)


class PluginSettingsOverlay(QWidget):
    """Floating overlay — renders per-plugin settings forms.

    Fully generic: it iterates the settings schemas a plugin declared via its
    PLUGIN_SETTINGS constant (delivered by PluginRegistry.settings_schemas) and
    builds a form for each. It knows NOTHING about any specific plugin, so the
    core stays clean and plugins remain pure drop-in — install a plugin that
    declares fields (e.g. the 3D-printer suite) and its section appears here;
    install none and this panel simply says there's nothing to configure.
    """

    _test_done = pyqtSignal(str, bool, str)   # namespace, ok, message
    _OW = 460

    def __init__(self, sections: list[dict], parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(f"""
            PluginSettingsOverlay {{
                background: rgba(0, 6, 10, 245);
                border: 1px solid {C.BORDER_B};
                border-radius: 6px;
            }}
        """)
        self._sections = sections or []
        self._widgets: dict[tuple, object] = {}    # (namespace, key) -> input widget
        self._types:   dict[tuple, str]    = {}     # (namespace, key) -> field type
        self._status_labels: dict[str, QLabel] = {} # namespace -> status QLabel
        self._test_done.connect(self._on_test_done)

        self._fs = (f"QLineEdit {{ background: #000d12; color: {C.TEXT}; "
                    f"border: 1px solid {C.BORDER}; border-radius: 3px; padding: 4px 8px; }}"
                    f"QLineEdit:focus {{ border: 1px solid {C.PRI}; }}")

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 16, 22, 16)
        root.setSpacing(8)

        root.addWidget(self._lbl("⚙  PLUGIN SETTINGS", 12, True))
        sep = QFrame(); sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet(f"color: {C.BORDER}; margin: 2px 0;")
        root.addWidget(sep)

        if not self._sections:
            root.addWidget(self._lbl(
                "No configurable plugins are installed.\nDrop a plugin that needs "
                "settings (like the 3D-printer suite) into the plugins folder and "
                "it will show up here.", 9, color=C.TEXT_DIM))
        else:
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setStyleSheet("QScrollArea { background: transparent; }")
            inner = QWidget()
            inner.setStyleSheet("background: transparent;")
            form = QVBoxLayout(inner)
            form.setContentsMargins(0, 0, 6, 0)
            form.setSpacing(6)
            for sec in self._sections:
                self._build_section(form, sec)
            form.addStretch(1)
            scroll.setWidget(inner)
            root.addWidget(scroll, 1)

        # ── bottom buttons ───────────────────────────────────────────────────
        btn_row = QHBoxLayout(); btn_row.setSpacing(8)
        if self._sections:
            save_btn = QPushButton("▸  SAVE")
            save_btn.setFixedHeight(34)
            save_btn.setFont(QFont("Courier New", 9, QFont.Weight.Bold))
            save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            save_btn.setStyleSheet(f"""
                QPushButton {{ background: transparent; color: {C.PRI};
                    border: 1px solid {C.PRI_DIM}; border-radius: 3px; }}
                QPushButton:hover {{ background: {C.PRI_GHO}; border: 1px solid {C.PRI}; }}
            """)
            save_btn.clicked.connect(self._save_all)
            btn_row.addWidget(save_btn)

        close_btn = QPushButton("CLOSE")
        close_btn.setFixedHeight(34)
        close_btn.setFont(QFont("Courier New", 9))
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setStyleSheet(f"""
            QPushButton {{ background: transparent; color: {C.TEXT_MED};
                border: 1px solid {C.BORDER}; border-radius: 3px; }}
            QPushButton:hover {{ color: {C.TEXT}; border-color: {C.BORDER_B}; }}
        """)
        close_btn.clicked.connect(self.hide)
        btn_row.addWidget(close_btn)
        root.addLayout(btn_row)

    # ── helpers ───────────────────────────────────────────────────────────────
    def _lbl(self, txt, fs=9, bold=False, color=C.PRI,
             align=Qt.AlignmentFlag.AlignLeft):
        w = QLabel(txt); w.setAlignment(align); w.setWordWrap(True)
        w.setFont(QFont("Courier New", fs,
                        QFont.Weight.Bold if bold else QFont.Weight.Normal))
        w.setStyleSheet(f"color: {color}; background: transparent;")
        return w

    def _build_section(self, form: QVBoxLayout, sec: dict):
        ns     = sec.get("namespace") or sec.get("plugin") or "plugin"
        title  = sec.get("title") or ns
        fields = sec.get("fields") or []
        values = sec.get("values") or {}

        form.addSpacing(4)
        form.addWidget(self._lbl(title, 10, True, C.PRI))

        for field in fields:
            if not isinstance(field, dict) or not field.get("key"):
                continue
            key   = field["key"]
            ftype = (field.get("type") or "text").lower()
            label = field.get("label") or key
            default = field.get("default")
            stored  = values.get(key, default)

            form.addWidget(self._lbl(label.upper(), 8, color=C.TEXT_DIM))

            if ftype == "choice":
                w = QComboBox()
                w.addItems([str(o) for o in field.get("options", [])])
                w.setFont(QFont("Courier New", 9))
                w.setFixedHeight(30)
                w.setStyleSheet(
                    f"QComboBox {{ background: #000d12; color: {C.TEXT}; "
                    f"border: 1px solid {C.BORDER}; border-radius: 3px; padding: 2px 8px; }}"
                    f"QComboBox QAbstractItemView {{ background: #000d12; color: {C.TEXT}; "
                    f"selection-background-color: {C.PRI_GHO}; }}")
                if stored is not None:
                    w.setCurrentText(str(stored))
            elif ftype == "toggle":
                w = QPushButton()
                w.setCheckable(True)
                w.setChecked(bool(stored))
                w.setFixedHeight(28)
                w.setFont(QFont("Courier New", 8, QFont.Weight.Bold))
                w.setCursor(Qt.CursorShape.PointingHandCursor)
                self._style_toggle(w)
                w.toggled.connect(lambda _=False, b=w: self._style_toggle(b))
            else:  # text / password
                w = QLineEdit("" if stored is None else str(stored))
                w.setFont(QFont("Courier New", 10))
                w.setFixedHeight(30)
                w.setStyleSheet(self._fs)
                if field.get("placeholder"):
                    w.setPlaceholderText(str(field["placeholder"]))
                if ftype == "password":
                    w.setEchoMode(QLineEdit.EchoMode.Password)

            self._widgets[(ns, key)] = w
            self._types[(ns, key)]   = ftype
            form.addWidget(w)

        # optional test/connect action button + status line
        action = sec.get("action")
        if isinstance(action, dict) and callable(action.get("run")):
            form.addSpacing(2)
            ab = QPushButton(str(action.get("label") or "TEST"))
            ab.setFixedHeight(30)
            ab.setFont(QFont("Courier New", 8, QFont.Weight.Bold))
            ab.setCursor(Qt.CursorShape.PointingHandCursor)
            ab.setStyleSheet(f"""
                QPushButton {{ background: #00091a; color: {C.PRI};
                    border: 1px solid {C.PRI_DIM}; border-radius: 3px; }}
                QPushButton:hover {{ background: {C.PRI_GHO}; border-color: {C.PRI}; }}
            """)
            ab.clicked.connect(lambda _=False, n=ns: self._run_action(n))
            form.addWidget(ab)

        status = self._lbl("", 8, color=C.TEXT_DIM)
        self._status_labels[ns] = status
        form.addWidget(status)

        line = QFrame(); line.setFrameShape(QFrame.Shape.HLine)
        line.setStyleSheet(f"color: {C.BORDER}; margin: 4px 0;")
        form.addWidget(line)

    def _style_toggle(self, btn: QPushButton):
        on = btn.isChecked()
        btn.setText("ON" if on else "OFF")
        if on:
            btn.setStyleSheet(f"QPushButton {{ background: {C.PRI_GHO}; color: {C.PRI}; "
                              f"border: 1px solid {C.PRI}; border-radius: 3px; }}")
        else:
            btn.setStyleSheet(f"QPushButton {{ background: transparent; color: {C.TEXT_MED}; "
                              f"border: 1px solid {C.BORDER}; border-radius: 3px; }}")

    # ── data ──────────────────────────────────────────────────────────────────
    def _gather(self, ns: str) -> dict:
        out = {}
        for (n, key), w in self._widgets.items():
            if n != ns:
                continue
            t = self._types.get((n, key), "text")
            if t == "choice":
                out[key] = w.currentText()
            elif t == "toggle":
                out[key] = w.isChecked()
            else:
                out[key] = w.text().strip()
        return out

    def _save_ns(self, ns: str):
        from memory.config_manager import save_plugin_config
        save_plugin_config(ns, self._gather(ns))

    def _save_all(self):
        for sec in self._sections:
            ns = sec.get("namespace") or sec.get("plugin")
            if ns:
                self._save_ns(ns)
                lbl = self._status_labels.get(ns)
                if lbl:
                    lbl.setText("Saved ✓")
                    lbl.setStyleSheet(f"color: {C.PRI}; background: transparent;")

    def _run_action(self, ns: str):
        sec = next((s for s in self._sections
                    if (s.get("namespace") or s.get("plugin")) == ns), None)
        if not sec:
            return
        run_fn = (sec.get("action") or {}).get("run")
        if not callable(run_fn):
            return
        self._save_ns(ns)                 # persist what the user typed before testing
        values = self._gather(ns)
        lbl = self._status_labels.get(ns)
        if lbl:
            lbl.setText("Testing…")
            lbl.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")

        def worker():
            try:
                res = run_fn(values)
                if isinstance(res, tuple) and len(res) == 2:
                    ok, msg = bool(res[0]), str(res[1])
                else:
                    ok, msg = bool(res), str(res)
            except Exception as e:
                ok, msg = False, str(e)
            self._test_done.emit(ns, ok, msg)

        threading.Thread(target=worker, daemon=True).start()

    def _on_test_done(self, ns: str, ok: bool, msg: str):
        lbl = self._status_labels.get(ns)
        if not lbl:
            return
        lbl.setText(msg)
        color = C.PRI if ok else "#ff6b6b"
        lbl.setStyleSheet(f"color: {color}; background: transparent;")


class RemoteKeyOverlay(QWidget):
    """Floating overlay — QR code for instant phone pairing + manual key fallback."""

    closed = pyqtSignal()

    _OW, _OH = 400, 465

    def __init__(self, url: str, key: str, auto_login_url: str = "",
                 manual_url: str = "", expiry_secs: int = 600, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(f"""
            RemoteKeyOverlay {{
                background: rgba(0, 4, 12, 0.95);
                border: 1px solid {C.BORDER_B};
                border-radius: 14px;
            }}
        """)
        self._expiry          = time.time() + expiry_secs
        self._on_new_key      = None
        self._auto_login_url  = auto_login_url
        self._manual_url      = manual_url or url

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 16, 24, 16)
        lay.setSpacing(5)

        def _lbl(txt, fs=9, bold=False, color=C.PRI,
                 align=Qt.AlignmentFlag.AlignCenter):
            w = QLabel(txt)
            w.setAlignment(align)
            w.setFont(QFont("Courier New", fs,
                            QFont.Weight.Bold if bold else QFont.Weight.Normal))
            w.setStyleSheet(f"color: {color}; background: transparent;")
            w.setWordWrap(True)
            return w

        lay.addWidget(_lbl("◈  REMOTE ACCESS", 12, True))
        sep = QFrame(); sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet(f"color: {C.BORDER}; margin: 1px 0;")
        lay.addWidget(sep)

        # ── QR code ───────────────────────────────────────────────────────────
        self._qr_label = QLabel()
        self._qr_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._qr_label.setFixedSize(176, 176)
        self._qr_label.setStyleSheet(
            "background: white; border-radius: 10px; padding: 4px;"
        )
        qr_row = QHBoxLayout()
        qr_row.addStretch()
        qr_row.addWidget(self._qr_label)
        qr_row.addStretch()
        lay.addLayout(qr_row)

        self._update_qr(auto_login_url)

        lay.addWidget(_lbl("Scan with phone camera to connect instantly", 8, color=C.TEXT_DIM))

        sep2 = QFrame(); sep2.setFrameShape(QFrame.Shape.HLine)
        sep2.setStyleSheet(f"color: {C.BORDER}; margin: 1px 0;")
        lay.addWidget(sep2)

        lay.addWidget(_lbl("Or enter manually:", 7, color=C.TEXT_DIM,
                           align=Qt.AlignmentFlag.AlignLeft))

        self._url_lbl = QLabel(self._manual_url)
        self._url_lbl.setFont(QFont("Courier New", 8))
        self._url_lbl.setStyleSheet(f"color: {C.PRI_DIM}; background: transparent;")
        self._url_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._url_lbl.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(self._url_lbl)

        self._key_lbl = QLabel(key)
        self._key_lbl.setFont(QFont("Courier New", 28, QFont.Weight.Bold))
        self._key_lbl.setStyleSheet(f"""
            color: {C.ACC};
            background: {C.PANEL2};
            border: 1px solid {C.BORDER_B};
            border-radius: 8px;
            padding: 6px 4px;
            letter-spacing: 10px;
        """)
        self._key_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self._key_lbl)

        self._timer_lbl = QLabel()
        self._timer_lbl.setFont(QFont("Courier New", 8))
        self._timer_lbl.setStyleSheet(f"color: {C.TEXT_MED}; background: transparent;")
        self._timer_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self._timer_lbl)

        btn_row = QHBoxLayout(); btn_row.setSpacing(8)
        new_btn = QPushButton("NEW KEY")
        new_btn.setFixedHeight(32)
        new_btn.setFont(QFont("Courier New", 8, QFont.Weight.Bold))
        new_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        new_btn.setStyleSheet(f"""
            QPushButton {{
                background: {C.PANEL}; color: {C.PRI};
                border: 1px solid {C.PRI_DIM}; border-radius: 5px;
            }}
            QPushButton:hover {{ background: {C.PRI_GHO}; border: 1px solid {C.PRI}; }}
        """)
        new_btn.clicked.connect(self._refresh_key)
        btn_row.addWidget(new_btn)

        close_btn = QPushButton("DISMISS")
        close_btn.setFixedHeight(32)
        close_btn.setFont(QFont("Courier New", 8, QFont.Weight.Bold))
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setStyleSheet(f"""
            QPushButton {{
                background: transparent; color: {C.TEXT_MED};
                border: 1px solid {C.BORDER}; border-radius: 5px;
            }}
            QPushButton:hover {{ color: {C.TEXT}; border: 1px solid {C.BORDER_B}; }}
        """)
        close_btn.clicked.connect(self._do_close)
        btn_row.addWidget(close_btn)
        lay.addLayout(btn_row)

        self._ctimer = QTimer(self)
        self._ctimer.timeout.connect(self._tick)
        self._ctimer.start(1000)
        self._tick()

    def set_new_key_callback(self, fn) -> None:
        self._on_new_key = fn

    def _update_qr(self, url: str) -> None:
        if not url:
            self._qr_label.setText("—")
            return
        try:
            import qrcode as _qrmod
            from io import BytesIO
            qr = _qrmod.QRCode(
                box_size=5, border=2,
                error_correction=_qrmod.constants.ERROR_CORRECT_M,
            )
            qr.add_data(url)
            qr.make(fit=True)
            img = qr.make_image(fill_color="black", back_color="white")
            buf = BytesIO()
            img.save(buf, format="PNG")
            px = QPixmap()
            px.loadFromData(buf.getvalue())
            self._qr_label.setPixmap(
                px.scaled(170, 170,
                          Qt.AspectRatioMode.KeepAspectRatio,
                          Qt.TransformationMode.SmoothTransformation)
            )
        except ImportError:
            self._qr_label.setText("pip install\nqrcode[pil]")
            self._qr_label.setFont(QFont("Courier New", 8))
            self._qr_label.setStyleSheet(
                "color: #888; background: white; border-radius: 10px; padding: 4px;"
            )
        except Exception:
            self._qr_label.setText(url[:28])
            self._qr_label.setFont(QFont("Courier New", 7))
            self._qr_label.setStyleSheet(
                f"color: {C.PRI}; background: white; border-radius: 10px; padding: 4px;"
            )

    def _tick(self):
        remaining = max(0, int(self._expiry - time.time()))
        m, s = divmod(remaining, 60)
        self._timer_lbl.setText(f"Key expires in  {m:02d}:{s:02d}")
        if remaining == 0:
            self._do_close()

    def mark_connected(self) -> None:
        """Call from any thread when a phone successfully connects."""
        self._ctimer.stop()
        self._key_lbl.setText("CONNECTED")
        self._key_lbl.setStyleSheet(f"""
            color: {C.GREEN};
            background: rgba(34,197,94,0.08);
            border: 2px solid rgba(34,197,94,0.4);
            border-radius: 8px;
            padding: 6px 4px;
            letter-spacing: 4px;
        """)
        self._qr_label.setText("✓")
        self._qr_label.setFont(QFont("Courier New", 54, QFont.Weight.Bold))
        self._qr_label.setStyleSheet(
            f"color: {C.GREEN}; background: {C.PRI_GHO}; border-radius: 10px;"
        )
        self._timer_lbl.setText("Phone connected — JARVIS ready")
        self._timer_lbl.setStyleSheet(f"color: {C.GREEN}; background: transparent;")

    def _refresh_key(self):
        if self._on_new_key:
            result = self._on_new_key()
            if result:
                url    = result[0]
                key    = result[1]
                auto   = result[2] if len(result) >= 3 else ""
                manual = result[3] if len(result) >= 4 else url
                self._manual_url     = manual or url
                self._url_lbl.setText(self._manual_url)
                self._key_lbl.setText(key)
                self._auto_login_url = auto
                self._update_qr(auto or url)
                self._expiry = time.time() + 600
                self._key_lbl.setStyleSheet(f"""
                    color: {C.ACC};
                    background: {C.PANEL2};
                    border: 1px solid {C.BORDER_B};
                    border-radius: 8px;
                    padding: 6px 4px;
                    letter-spacing: 10px;
                """)
                self._timer_lbl.setStyleSheet(
                    f"color: {C.TEXT_MED}; background: transparent;"
                )
                self._ctimer.start(1000)
                self._tick()

    def _do_close(self):
        self._ctimer.stop()
        self.hide()
        self.closed.emit()


class FullscreenNewsModal(QWidget):
    """
    Stunning Fullscreen JARVIS Holographic Intelligence Overlay.
    Provides glassmorphic backdrop, glowing neon cybernetic borders, 
    large title, full formatted story text, inside navigation arrows, and close button.
    """
    closed = pyqtSignal()
    prev_requested = pyqtSignal()
    next_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(f"""
            FullscreenNewsModal {{
                background: rgba(0, 8, 14, 0.96);
                border: 2px solid {C.PRI};
                border-radius: 8px;
            }}
        """)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(10)

        # Header bar
        hdr = QHBoxLayout()
        icon = QLabel("◈")
        icon.setFont(QFont("Courier New", 12, QFont.Weight.Bold))
        icon.setStyleSheet(f"color: {C.PRI}; background: transparent;")
        hdr.addWidget(icon)

        title_badge = QLabel("J.A.R.V.I.S INTELLIGENCE ARCHIVE — FULLSCREEN INTEL")
        title_badge.setFont(QFont("Courier New", 9, QFont.Weight.Bold))
        title_badge.setStyleSheet(f"color: {C.PRI}; background: transparent; letter-spacing: 2px;")
        hdr.addWidget(title_badge)
        hdr.addStretch()

        self._counter_lbl = QLabel("[ 1 / 1 ]")
        self._counter_lbl.setFont(QFont("Courier New", 9, QFont.Weight.Bold))
        self._counter_lbl.setStyleSheet(f"color: {C.ACC2}; background: transparent;")
        hdr.addWidget(self._counter_lbl)

        hdr.addSpacing(10)
        close_btn = QPushButton("✕  CLOSE (ESC)")
        close_btn.setFont(QFont("Courier New", 9, QFont.Weight.Bold))
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setStyleSheet(f"""
            QPushButton {{
                background: rgba(255, 51, 85, 0.15); color: {C.RED};
                border: 1px solid {C.RED}; border-radius: 4px; padding: 4px 10px;
            }}
            QPushButton:hover {{
                background: {C.RED}; color: #ffffff;
            }}
        """)
        close_btn.clicked.connect(self.hide_modal)
        hdr.addWidget(close_btn)
        lay.addLayout(hdr)

        # Main Article Title
        self._title_lbl = QLabel("")
        self._title_lbl.setFont(QFont("Segoe UI", 14, QFont.Weight.Bold))
        self._title_lbl.setStyleSheet(f"color: {C.WHITE}; background: transparent; padding: 4px 0;")
        self._title_lbl.setWordWrap(True)
        lay.addWidget(self._title_lbl)

        # Body row with inside navigation arrows
        body_row = QHBoxLayout()
        body_row.setSpacing(10)

        prev_btn = QPushButton("◀\n\nP\nR\nE\nV")
        prev_btn.setFixedWidth(38)
        prev_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        prev_btn.setFont(QFont("Courier New", 9, QFont.Weight.Bold))
        prev_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        prev_btn.setStyleSheet(f"""
            QPushButton {{
                background: rgba(0, 19, 30, 0.85); color: {C.PRI};
                border: 1px solid {C.BORDER_B}; border-radius: 5px;
            }}
            QPushButton:hover {{
                background: {C.PRI_GHO}; color: {C.WHITE}; border-color: {C.PRI};
            }}
        """)
        prev_btn.clicked.connect(self.prev_requested.emit)
        body_row.addWidget(prev_btn)

        self._text_edit = QTextEdit()
        self._text_edit.setReadOnly(True)
        self._text_edit.setFont(QFont("Segoe UI", 11))
        self._text_edit.setStyleSheet(f"""
            QTextEdit {{
                background: rgba(0, 10, 18, 0.80);
                color: {C.TEXT};
                border: 1px solid {C.BORDER};
                border-radius: 6px;
                padding: 14px 18px;
                line-height: 1.6;
            }}
            QScrollBar:vertical {{
                background: {C.BG}; width: 8px; border: none;
            }}
            QScrollBar::handle:vertical {{
                background: {C.BORDER_B}; border-radius: 4px; min-height: 24px;
            }}
        """)
        body_row.addWidget(self._text_edit)

        next_btn = QPushButton("▶\n\nN\nE\nX\nT")
        next_btn.setFixedWidth(38)
        next_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        next_btn.setFont(QFont("Courier New", 9, QFont.Weight.Bold))
        next_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        next_btn.setStyleSheet(f"""
            QPushButton {{
                background: rgba(0, 19, 30, 0.85); color: {C.PRI};
                border: 1px solid {C.BORDER_B}; border-radius: 5px;
            }}
            QPushButton:hover {{
                background: {C.PRI_GHO}; color: {C.WHITE}; border-color: {C.PRI};
            }}
        """)
        next_btn.clicked.connect(self.next_requested.emit)
        body_row.addWidget(next_btn)

        lay.addLayout(body_row)
        self.hide()

    def show_article(self, title: str, body: str, index: int = 1, total: int = 1):
        self._title_lbl.setText(title)
        self._text_edit.setPlainText(body)
        self._text_edit.moveCursor(self._text_edit.textCursor().MoveOperation.Start)
        self._counter_lbl.setText(f"[ {index} / {total} ]")
        self.show()
        self.raise_()

    def hide_modal(self):
        self.hide()
        self.closed.emit()


class MainWindow(QMainWindow):
    _log_sig        = pyqtSignal(str)
    _state_sig      = pyqtSignal(str)
    _listening_sig  = pyqtSignal(bool)       # core listening authority changed
    _spider_sig     = pyqtSignal(bool)       # Spider Mode toggled (True=SPIDERVIS, False=NORMAL)
    _content_sig    = pyqtSignal(str, str)   # (title, text) — thread-safe content display
    _reconfig_sig   = pyqtSignal()           # trigger setup overlay from any thread
    _camera_sig     = pyqtSignal(bytes)      # show camera frame preview (small overlay)
    _cam_stream_sig = pyqtSignal(bool)       # True=start live stream, False=stop
    _cam_frame_sig  = pyqtSignal(bytes)      # live camera frame → HUD area
    _dm_search_sig  = pyqtSignal()           # Ctrl+K: focus the command / DM search box
    _video_open_sig  = pyqtSignal(str, str, bool, str)  # video, title, muted, audio
    _video_close_sig = pyqtSignal()
    _video_mute_sig  = pyqtSignal(bool)
    _clipboard_sig  = pyqtSignal(str)        # clipboard text changed (thread-safe)
    _confirm_sig    = pyqtSignal(str, str)   # (title, detail) — irreversible-action gate
    _confirm_hide_sig = pyqtSignal()
    _wake_dl_sig    = pyqtSignal(bool, str)  # wake-word install finished (ok, message)
    _quiz_sig       = pyqtSignal(str, object, object)  # (topic, questions, grader)
    _quiz_hide_sig  = pyqtSignal()
    _review_sig     = pyqtSignal(str, str, object, object)  # document review payload
    _gesture_swipe_sig = pyqtSignal(str)       # "left" | "right" | "up" | "down"
    _gesture_zoom_sig  = pyqtSignal(float)     # scale factor from 2-hand gesture
    _gesture_pan_sig   = pyqtSignal(float, float) # (dx, dy) avatar look pan
    _finger_pointer_sig = pyqtSignal(float, float, str) # (norm_x, norm_y, action: "move"|"open_2finger"|"release")
    _gesture_close_hud_sig = pyqtSignal()
    _gesture_desktop_sig   = pyqtSignal()
    _gesture_drag_sig      = pyqtSignal(str, bool)      # (window_title, is_dragging)
    _gesture_select_sig    = pyqtSignal(str)            # (selected_window_title)
    _gesture_enable_sig    = pyqtSignal(bool)           # thread-safe toggle from voice AI tool
    _gesture_calibrate_sig = pyqtSignal()
    _news_cmd_sig       = pyqtSignal(str, int)          # ("close"|"open", index)


    def __init__(self, face_path: str):
        super().__init__()
        self._face_path = face_path

        # Load customization from config
        _cfg = _read_full_config()
        self._assistant_name: str = (_cfg.get("assistant_name") or "ULTRAVIS").strip()
        _display = self._assistant_name.upper()

        # Apply the saved UI colour BEFORE panels/stylesheets are built
        _ui_color = (_cfg.get("ui_color") or "").strip()
        if _ui_color and _ui_color.lower() != DEFAULT_UI_COLOR:
            apply_ui_accent(_ui_color)

        self.setWindowTitle(f"{_display} — {APP_VERSION}")
        self.setMinimumSize(_MIN_W, _MIN_H)
        self.resize(_DEFAULT_W, _DEFAULT_H)

        screen = QApplication.primaryScreen().availableGeometry()
        self.move(
            (screen.width()  - _DEFAULT_W) // 2,
            (screen.height() - _DEFAULT_H) // 2,
        )

        self.on_text_command   = None
        self.on_remote_clicked = None   # callable: () -> (url, key) | None
        self.on_interrupt      = None   # callable: () -> None — stop JARVIS mid-speech
        self.on_voice_change   = None   # callable: () -> None — rebuild session with new voice
        self.on_audio_device_change = None  # callable: () -> None — reopen audio streams
        self.on_listening_toggle = None     # callable: () -> bool — LISTENING <-> STANDBY
        self.on_mode_toggle      = None     # callable: () -> bool — NORMAL <-> SPIDER
        self._confirm_overlay  = None   # live ConfirmBanner, if one is on screen
        self.get_plugins       = None   # callable: () -> list[dict], set by JarvisLive
        self.get_plugin_settings = None # callable: () -> list[dict] settings schemas, set by JarvisLive
        self.on_wake_toggle    = None   # callable: (enable: bool) -> str, set by JarvisLive
        self.on_wake_manual    = None   # callable: () -> None — manual sleep/wake
        self.on_push_to_talk   = None   # callable: (enable: bool) -> str scope
        self.ptt_hold          = None   # callable: (held: bool) -> None — windowed chord
        self.wake_get_state    = None   # callable: () -> dict {enabled, awake, ready}
        self._muted            = False
        self._listening        = True
        self._spider_mode      = False
        self._normal_palette: dict[str, str] | None = None
        self._current_file: str | None = None
        self._remote_overlay: RemoteKeyOverlay | None = None
        self._customize_overlay: CustomizeOverlay | None = None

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
        body.addWidget(self._left_panel, stretch=24)

        # Center column: HUD + resizable content panel via QSplitter
        self.hud = HudCanvas(face_path, _display)
        self.hud.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.hud.on_card_click = self._on_floating_card_clicked
        self._content_panel = self._build_content_panel()
        self._quiz_panel = self._build_quiz_panel()

        # Live camera container — replaces HUD when camera stream is active
        _cam_cont = QWidget()
        _cam_cont.setStyleSheet("background: #000308;")
        _cam_v = QVBoxLayout(_cam_cont)
        _cam_v.setContentsMargins(0, 0, 0, 0)
        _cam_v.setSpacing(0)
        _cam_hdr = QHBoxLayout()
        _cam_hdr.setContentsMargins(8, 5, 8, 5)
        _cam_title = QLabel("◈  CAMERA FEED")
        _cam_title.setFont(QFont("Courier New", 8, QFont.Weight.Bold))
        _cam_title.setStyleSheet(f"color: {C.PRI}; background: transparent;")
        _cam_hdr.addWidget(_cam_title)
        _cam_hdr.addStretch()
        _cam_x = QPushButton("✕  CLOSE")
        _cam_x.setFont(QFont("Courier New", 8, QFont.Weight.Bold))
        _cam_x.setCursor(Qt.CursorShape.PointingHandCursor)
        _cam_x.setStyleSheet(f"""
            QPushButton {{
                color: {C.TEXT_DIM}; background: transparent;
                border: none; padding: 2px 6px;
            }}
            QPushButton:hover {{ color: {C.PRI}; }}
        """)
        _cam_x.clicked.connect(self.stop_camera_stream)
        _cam_hdr.addWidget(_cam_x)
        _cam_v.addLayout(_cam_hdr)
        self._cam_live_lbl = QLabel()
        self._cam_live_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._cam_live_lbl.setStyleSheet("background: transparent;")
        self._cam_live_lbl.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        _cam_v.addWidget(self._cam_live_lbl, stretch=1)

        # ── Mark LV: Video surface (shares center stack with HUD & camera) ──
        self._video_split = False
        self._video_auto_muted = False
        self._video_on = False
        self._video_cont = QWidget()
        self._video_cont.setStyleSheet(f"background: {C.BG};")
        _vid_v = QVBoxLayout(self._video_cont)
        _vid_v.setContentsMargins(8, 6, 8, 8)
        _vid_v.setSpacing(4)

        _vid_hdr = QHBoxLayout()
        self._video_title = QLabel("▶  VIDEO")
        self._video_title.setFont(_mono_font(9, bold=True))
        self._video_title.setStyleSheet(f"color: {C.PRI}; background: transparent;")
        _vid_hdr.addWidget(self._video_title)
        _vid_hdr.addStretch()

        def _vid_btn(text: str) -> QPushButton:
            b = QPushButton(text)
            b.setFont(_mono_font(8, bold=True))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setStyleSheet(f"""
                QPushButton {{
                    color: {C.TEXT_DIM}; background: transparent;
                    border: none; padding: 2px 6px;
                }}
                QPushButton:hover {{ color: {C.PRI}; }}
            """)
            return b

        self._video_mute_btn = _vid_btn("🔇  SOUND OFF")
        self._video_mute_btn.clicked.connect(self._toggle_video_mute)
        _vid_hdr.addWidget(self._video_mute_btn)

        _vid_x = _vid_btn("✕  CLOSE")
        _vid_x.clicked.connect(self.stop_video)
        _vid_hdr.addWidget(_vid_x)
        _vid_v.addLayout(_vid_hdr)

        if HAVE_VIDEO:
            self._video_scene = QGraphicsScene(self)
            self._video_item = QGraphicsVideoItem()
            self._video_scene.addItem(self._video_item)
            self._video_widget = QGraphicsView(self._video_scene)
            self._video_widget.setStyleSheet("background: #000; border: none;")
            self._video_widget.setFrameShape(QGraphicsView.Shape.NoFrame)
            self._video_widget.setHorizontalScrollBarPolicy(
                Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self._video_widget.setVerticalScrollBarPolicy(
                Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self._video_widget.setSizePolicy(
                QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
            )
            _vid_v.addWidget(self._video_widget, stretch=1)

            self._video_audio = QAudioOutput()
            self._video_audio.setMuted(True)
            self._video_player = QMediaPlayer()
            self._video_player.setVideoOutput(self._video_item)
            self._video_item.nativeSizeChanged.connect(self._fit_video)
            self._video_player.setAudioOutput(self._video_audio)
            self._video_player.errorOccurred.connect(self._on_video_error)

            self._video_sound = QMediaPlayer()
            self._video_sound_out = QAudioOutput()
            self._video_sound_out.setMuted(True)
            self._video_sound.setAudioOutput(self._video_sound_out)

            self._video_sync = QTimer(self)
            self._video_sync.setInterval(1000)
            self._video_sync.timeout.connect(self._sync_video_sound)
        else:
            self._video_scene = None
            self._video_item = None
            self._video_widget = None
            self._video_player = None
            self._video_audio = None
            self._video_sound = None
            self._video_sound_out = None
            self._video_sync = None
            _miss = QLabel("Video playback is not available in this Qt install.")
            _miss.setAlignment(Qt.AlignmentFlag.AlignCenter)
            _miss.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
            _vid_v.addWidget(_miss, stretch=1)

        # Stack: 0 = animated HUD, 1 = live camera, 2 = video
        self._hud_cam_stack = QStackedWidget()
        self._hud_cam_stack.addWidget(self.hud)
        self._hud_cam_stack.addWidget(_cam_cont)
        self._hud_cam_stack.addWidget(self._video_cont)

        # Center Column: Floating Mission Banner + Animated 3D Orbital Gyroscope Core
        center_container = QWidget()
        center_container.setStyleSheet("background: transparent;")
        cc_lay = QVBoxLayout(center_container)
        cc_lay.setContentsMargins(6, 6, 6, 4)
        cc_lay.setSpacing(6)

        mission_row = QHBoxLayout()
        mission_row.addStretch()
        mission_pill = QLabel("⌜  MAIN MISSION — SATISFY THE PILOT!  ⌝")
        mission_pill.setFont(_display_font(9, bold=True, spacing=1.6))
        mission_pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mission_pill.setStyleSheet(f"""
            QLabel {{
                color: {C.WHITE};
                background: rgba(12, 24, 36, 217);
                border: 1px solid {C.PRI};
                border-radius: 14px;
                padding: 5px 20px;
            }}
        """)
        mission_row.addWidget(mission_pill)
        mission_row.addStretch()
        cc_lay.addLayout(mission_row)

        cc_lay.addWidget(self._hud_cam_stack, stretch=1)

        self._cyber_terminal = CyberTerminalWidget()
        self._globe_map = TacticalGlobeMapWidget()

        self._center_split = QSplitter(Qt.Orientation.Vertical)
        self._center_split.setStyleSheet(f"""
            QSplitter::handle {{
                background: {C.BORDER};
                height: 3px;
            }}
            QSplitter::handle:hover {{
                background: {C.PRI_DIM};
            }}
        """)
        self._center_split.addWidget(center_container)
        self._center_split.addWidget(self._content_panel)
        self._center_split.addWidget(self._quiz_panel)
        self._center_split.setStretchFactor(0, 3)
        self._center_split.setStretchFactor(1, 1)
        self._center_split.setCollapsible(0, False)
        body.addWidget(self._center_split, stretch=52)

        self._right_panel = self._build_right_panel()
        body.addWidget(self._right_panel, stretch=24)

        root.addLayout(body, stretch=1)
        root.addWidget(self._build_bottom_controls())
        root.addWidget(self._build_footer())

        # Quick-access drawer (floating overlay, built after central widget layout is done)
        self._quick_drawer = self._build_quick_drawer()
        self._update_autostart_btn(self._check_autostart())
        from memory.config_manager import get_brief_enabled as _gbe
        self._update_brief_btn(_gbe())

        self._clock_tmr = QTimer(self)
        self._clock_tmr.timeout.connect(self._tick_clock)
        self._clock_tmr.start(1000)
        self._tick_clock()

        # Metric update timer
        self._metric_tmr = QTimer(self)
        self._metric_tmr.timeout.connect(self._update_metrics)
        self._metric_tmr.start(500)
        self._update_metrics()

        self._log_sig.connect(self._log.append_log)
        self._log_sig.connect(self._cyber_terminal.add_log_line)
        self._state_sig.connect(self._apply_state)
        self._listening_sig.connect(self._set_listening_visual)
        self._spider_sig.connect(self._set_spider_visual)
        self._content_sig.connect(self._show_content)
        self._reconfig_sig.connect(lambda: self._log.append_log("ERR: Gemini API key missing or invalid — check config/api_keys.json or GEMINI_API_KEY."))
        self._camera_sig.connect(self._show_camera_frame)
        self._confirm_sig.connect(self._show_confirm_banner)
        self._confirm_hide_sig.connect(self._hide_confirm_banner)
        self._cam_stream_sig.connect(self._on_cam_stream)
        self._cam_frame_sig.connect(self._on_cam_frame)
        self._video_open_sig.connect(self._on_video_open)
        self._video_close_sig.connect(self._on_video_close)
        self._video_mute_sig.connect(self._on_video_mute)
        self._clipboard_sig.connect(self._show_clipboard_panel)
        self._wake_dl_sig.connect(self._on_wake_install_done)
        self._quiz_sig.connect(self._show_quiz)
        self._quiz_hide_sig.connect(self._hide_quiz)
        self._review_sig.connect(self._show_review)
        self._gesture_swipe_sig.connect(self._on_gesture_swipe)
        self._gesture_zoom_sig.connect(self._on_gesture_zoom)
        self._gesture_pan_sig.connect(self._on_gesture_pan)
        self._finger_pointer_sig.connect(self.hud.on_camera_finger_pointer)
        self._gesture_close_hud_sig.connect(self._on_gesture_close_hud)
        self._gesture_desktop_sig.connect(self._on_gesture_desktop)
        self._gesture_drag_sig.connect(self._on_gesture_window_drag)
        self._gesture_select_sig.connect(self._on_gesture_window_select)
        self._gesture_enable_sig.connect(self._toggle_gestures)
        self._gesture_calibrate_sig.connect(self._on_gesture_calibrate)
        self._gesture_tracker = None
        self._gesture_hud = None
        self._voice_box = None
        self._voice_verified = not _voice_enrolled_this_pc()
        self.hud._voice_verified = self._voice_verified
        self._emergency_mode = False
        self.hud._emergency_mode = False
        self._owner_lock_enabled = True
        try:
            from memory.config_manager import get_owner_lock_enabled
            self._owner_lock_enabled = get_owner_lock_enabled()
        except Exception:
            pass
        self.hud._owner_lock_enabled = self._owner_lock_enabled
        self.hud._guest_remaining_sec = 0
        self._emergency_setup_dlg = None
        self.on_voiceprint_updated = None
        self.on_voice_verified = None
        self.on_emergency_mode_changed = None
        self.on_owner_lock_changed = None
        self.on_gemini_model_change = None
        QTimer.singleShot(950, self._check_voice_enrollment_on_startup)
        QTimer.singleShot(1450, self._check_emergency_setup_on_startup)
        self._guest_timer = QTimer(self)
        self._guest_timer.setInterval(1000)
        self._guest_timer.timeout.connect(self._tick_guest_session)
        self._guest_timer.start()
        self._cam_stop = threading.Event()

        # App-only brightness overlay (never changes whole PC brightness)
        self._app_brightness = self._load_app_brightness()
        self._brightness_overlay = QWidget(self)
        self._brightness_overlay.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._brightness_overlay.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._brightness_overlay.setGeometry(self.rect())
        self._apply_app_brightness(self._app_brightness, save=False)

        self._fullscreen_news_modal = FullscreenNewsModal(self.centralWidget())
        self._fullscreen_news_modal.prev_requested.connect(self._prev_fullscreen_news)
        self._fullscreen_news_modal.next_requested.connect(self._next_fullscreen_news)
        self.hud.on_card_open_fullscreen = self._open_fullscreen_news
        self._news_cmd_sig.connect(self._handle_news_cmd)

        # Camera preview overlay (child of central widget, positioned in resizeEvent)
        self._cam_preview = _CameraPreview(self.centralWidget())

        # Clipboard panel (child of central widget, bottom-center)
        self._clipboard_panel = ClipboardPanel(self.centralWidget())
        self._clipboard_panel.action_requested.connect(self._on_clipboard_action)
        QApplication.clipboard().dataChanged.connect(self._on_clipboard_changed)

        self._overlay: SetupOverlay | None = None
        # Always boot directly into the live operational HUD dashboard (no first-run setup form)
        self._ready = True

        sc_mute = QShortcut(QKeySequence("F4"), self)
        sc_mute.activated.connect(self._toggle_mute)
        # Windows uses the core's global Ctrl+B watcher. Registering a second
        # foreground Qt shortcut there would toggle twice on one keypress.
        if platform.system() != "Windows":
            sc_listen = QShortcut(QKeySequence("Ctrl+B"), self)
            sc_listen.activated.connect(self._toggle_listening)
        sc_full = QShortcut(QKeySequence("F11"), self)
        sc_full.activated.connect(self._toggle_fullscreen)
        sc_intr = QShortcut(QKeySequence("Escape"), self)
        sc_intr.activated.connect(self._on_escape_pressed)

        # Ctrl+K: global search. Bring the app forward and focus the search box.
        sc_dm = QShortcut(QKeySequence("Ctrl+K"), self)
        sc_dm.activated.connect(self._focus_command_search)
        self._dm_hotkey = None
        try:
            from core.hotkey import ToggleHotkey
            self._dm_hotkey = ToggleHotkey(lambda: self._dm_search_sig.emit(), chord=("ctrl", "k"))
            self._dm_hotkey.start()
        except Exception:
            self._dm_hotkey = None
        self._dm_search_sig.connect(self._focus_command_search)

    def _show_camera_frame(self, img_bytes: bytes):
        """Slot — display camera preview overlay (main thread)."""
        self._cam_preview.show_frame(img_bytes)
        cw = self.centralWidget()
        pw = _CameraPreview._W
        ph = self._cam_preview.height()
        self._cam_preview.setGeometry(
            cw.width() - _RIGHT_W - pw - 12,
            cw.height() - ph - 28,
            pw, ph,
        )

    # --- Live camera stream in HUD area ------------------------------------
    def _on_cam_stream(self, start: bool) -> None:
        if start:
            self._hud_cam_stack.setCurrentIndex(1)
        else:
            self._hud_cam_stack.setCurrentIndex(0)
            self._cam_live_lbl.clear()

    def _on_cam_frame(self, data: bytes) -> None:
        px = QPixmap()
        px.loadFromData(data)
        if not px.isNull():
            w, h = self._cam_live_lbl.width(), self._cam_live_lbl.height()
            if w > 1 and h > 1:
                self._cam_live_lbl.setPixmap(
                    px.scaled(w, h,
                              Qt.AspectRatioMode.KeepAspectRatio,
                              Qt.TransformationMode.SmoothTransformation)
                )

    def start_camera_stream(self) -> None:
        self._cam_stop.clear()
        self._cam_stream_sig.emit(True)
        t = threading.Thread(target=self._cam_loop, daemon=True, name="cam-stream")
        t.start()

    def _cam_loop(self) -> None:
        try:
            import cv2
            # Reuse camera index detected by screen_processor (cached in api_keys.json)
            cam_idx = 0
            try:
                import json as _j
                cfg = _j.loads((CONFIG_DIR / "api_keys.json").read_text())
                cam_idx = int(cfg.get("camera_index", 0))
            except Exception:
                pass
            try:
                backend = cv2.CAP_DSHOW if _OS == "Windows" else cv2.CAP_ANY
            except AttributeError:
                backend = 0
            cap = cv2.VideoCapture(cam_idx, backend)
            if not cap.isOpened():
                cap = cv2.VideoCapture(0)
            if not cap.isOpened():
                return
            # warm-up frames
            for _ in range(5):
                cap.read()
            while not self._cam_stop.wait(0.033) and cap.isOpened():
                ret, frame = cap.read()
                if ret and frame is not None:
                    _, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 65])
                    self._cam_frame_sig.emit(buf.tobytes())
            cap.release()
        except Exception as e:
            print(f"[Camera] Stream error: {e}")
        finally:
            self._cam_stream_sig.emit(False)

    def stop_camera_stream(self) -> None:
        self._cam_stop.set()

    # ── Mark LV: Video in the HUD area ────────────────────────────────────────
    def _on_video_open(self, source: str, title: str, muted: bool,
                       audio_source: str = "") -> None:
        if not HAVE_VIDEO or not self._video_player:
            self.write_log("SYS: Video playback is not available in this Qt install.")
            return
        self._cam_stop.set()
        self._video_title.setText(f"▶  {(title or 'VIDEO')[:44].upper()}")
        self._video_split = bool(audio_source)
        self._set_video_muted(bool(muted))

        url = (QUrl.fromLocalFile(source) if Path(source).exists()
               else QUrl(source))
        self._video_player.setSource(url)
        if self._video_split:
            self._video_sound.setSource(QUrl(audio_source))
        self._hud_cam_stack.setCurrentIndex(2)
        self._video_on = True
        self._sync_mic_for_video()
        self._video_player.play()
        if self._video_split:
            self._video_sound.play()
            self._video_sync.start()

    def _fit_video(self, *_a) -> None:
        if not (self._video_item and self._video_widget):
            return
        try:
            native = self._video_item.nativeSize()
            if native.isEmpty():
                return
            view = self._video_widget.viewport().size()
            scale = min(view.width() / native.width(),
                        view.height() / native.height())
            w, h = native.width() * scale, native.height() * scale
            self._video_item.setSize(QSizeF(w, h))
            self._video_scene.setSceneRect(0, 0, w, h)
            self._video_widget.centerOn(self._video_item)
        except Exception:
            pass

    def _on_video_close(self) -> None:
        if self._video_sync:
            self._video_sync.stop()
        for p in (self._video_player, self._video_sound):
            if p:
                p.stop()
                p.setSource(QUrl())
        self._video_split = False
        self._video_on = False
        self._hud_cam_stack.setCurrentIndex(0)
        self._sync_mic_for_video()

    def _set_video_muted(self, muted: bool) -> None:
        muted = bool(muted)
        if self._video_audio:
            self._video_audio.setMuted(muted)
        if self._video_sound_out:
            self._video_sound_out.setMuted(muted)
        self._sync_video_mute_btn()
        self._sync_mic_for_video()

    def _on_video_mute(self, muted: bool) -> None:
        self._set_video_muted(muted)

    def _sync_mic_for_video(self) -> None:
        sound_on = bool(
            self._video_on
            and (
                (self._video_split and self._video_sound_out and not self._video_sound_out.isMuted())
                or (not self._video_split and self._video_audio and not self._video_audio.isMuted())
            )
        )
        if sound_on and not self._muted:
            self._video_auto_muted = True
            self._set_muted(True, "The video's sound is on — silence it, close it, or press F4 to talk. Typing still works.")
        elif not sound_on and self._video_auto_muted:
            self._video_auto_muted = False
            self._set_muted(False, "The video is quiet again.")

    def _sync_video_sound(self) -> None:
        if not (self._video_split and self._video_sound and self._video_player):
            return
        try:
            if self._video_player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
                return
            drift = self._video_sound.position() - self._video_player.position()
            if abs(drift) > 300:
                self._video_sound.setPosition(self._video_player.position())
        except Exception:
            pass

    def _sync_video_mute_btn(self) -> None:
        out = self._video_sound_out if self._video_split else self._video_audio
        muted = bool(out and out.isMuted())
        self._video_mute_btn.setText("🔇  SOUND OFF" if muted else "🔊  SOUND ON")

    def _toggle_video_mute(self) -> None:
        out = self._video_sound_out if self._video_split else self._video_audio
        if out:
            self._set_video_muted(not out.isMuted())

    def _on_video_error(self, *_a) -> None:
        err = ""
        try:
            err = self._video_player.errorString()
        except Exception:
            pass
        self.write_log(f"SYS: The video could not be played{(' — ' + err) if err else ''}.")
        self._on_video_close()

    def stop_video(self) -> None:
        self._video_close_sig.emit()

    def video_is_playing(self) -> bool:
        return bool(self._video_on)

    # ------------------------------------------------------------------
    # Icon generation — arc-reactor style, rendered with Pillow
    # ------------------------------------------------------------------
    @staticmethod
    def _build_jarvis_icon(out_path: Path) -> bool:
        """
        Render a JARVIS arc-reactor icon at 4× resolution and downsample
        for crisp results at all sizes. Saves a multi-res .ico to out_path.
        Returns True on success.
        """
        try:
            import math
            import PIL.Image
            import PIL.ImageDraw
            import PIL.ImageFilter
        except ImportError:
            return False

        CYAN   = (0, 212, 255)
        DIM    = (0, 100, 140)
        DARK   = (0, 6, 10)
        GLOW   = (0, 160, 200)
        WHITE  = (220, 240, 255)

        def _render(sz: int) -> PIL.Image.Image:
            S  = sz * 4                     # draw at 4× then downscale
            img = PIL.Image.new("RGBA", (S, S), (0, 0, 0, 0))
            d   = PIL.ImageDraw.Draw(img)
            cx = cy = S // 2

            # ── filled background circle ──────────────────────────────────
            R = S // 2 - 2
            d.ellipse([cx-R, cy-R, cx+R, cy+R], fill=(*DARK, 255))

            # ── outer border ring ─────────────────────────────────────────
            lw = max(2, S // 40)
            d.ellipse([cx-R, cy-R, cx+R, cy+R],
                      outline=(*CYAN, 220), width=lw)

            # ── mid decorative ring ───────────────────────────────────────
            R2 = int(R * 0.72)
            d.ellipse([cx-R2, cy-R2, cx+R2, cy+R2],
                      outline=(*DIM, 180), width=max(1, lw // 2))

            # ── 6 radial spokes (hex bolt) ────────────────────────────────
            R_inner = int(R * 0.30)
            R_outer = int(R * 0.62)
            spoke_w = max(1, S // 80)
            for i in range(6):
                angle = math.radians(i * 60 - 30)
                x1 = cx + int(R_inner * math.cos(angle))
                y1 = cy + int(R_inner * math.sin(angle))
                x2 = cx + int(R_outer * math.cos(angle))
                y2 = cy + int(R_outer * math.sin(angle))
                d.line([x1, y1, x2, y2], fill=(*GLOW, 200), width=spoke_w)

            # ── 6 tick marks on outer ring ────────────────────────────────
            for i in range(6):
                angle = math.radians(i * 60)
                for dr in range(lw * 2):
                    rx = (R - lw - dr)
                    d.point(
                        [cx + int(rx * math.cos(angle)),
                         cy + int(rx * math.sin(angle))],
                        fill=(*WHITE, 220),
                    )

            # ── inner glowing ring ────────────────────────────────────────
            Ri = int(R * 0.26)
            d.ellipse([cx-Ri, cy-Ri, cx+Ri, cy+Ri],
                      outline=(*CYAN, 255), width=max(2, lw))

            # ── bright glow soft blur applied before core ─────────────────
            # (draw a slightly larger cyan circle on a separate layer)
            glow_layer = PIL.Image.new("RGBA", (S, S), (0, 0, 0, 0))
            gd = PIL.ImageDraw.Draw(glow_layer)
            Rc = int(R * 0.13)
            gd.ellipse([cx-Rc*2, cy-Rc*2, cx+Rc*2, cy+Rc*2],
                       fill=(*CYAN, 110))
            glow_layer = glow_layer.filter(PIL.ImageFilter.GaussianBlur(S // 14))
            img = PIL.Image.alpha_composite(img, glow_layer)
            d   = PIL.ImageDraw.Draw(img)

            # ── core dot ──────────────────────────────────────────────────
            d.ellipse([cx-Rc, cy-Rc, cx+Rc, cy+Rc], fill=(*WHITE, 255))

            # ── downscale to target size ──────────────────────────────────
            return img.resize((sz, sz), PIL.Image.LANCZOS)

        try:
            sizes  = [256, 128, 64, 48, 32, 16]
            frames = [_render(s) for s in sizes]
            frames[0].save(
                out_path,
                format="ICO",
                append_images=frames[1:],
                sizes=[(s, s) for s in sizes],
            )
            return True
        except Exception as e:
            print(f"[Shortcut] ⚠️  Icon generation failed: {e}")
            return False

    @staticmethod
    def _create_lnk_windows(lnk: str, target: str, args: str,
                             work_dir: str, icon_loc: str) -> None:
        """
        Create a Windows .lnk shortcut WITHOUT launching PowerShell or cmd.
        Tries win32com (pywin32) first; falls back to wscript.exe + VBScript.
        wscript.exe is a GUI-mode host — it never opens a console window.
        """
        # ── Option 1: pywin32 (pure Python COM, zero subprocess) ──────────
        try:
            from win32com.client import Dispatch   # type: ignore
            sh = Dispatch("WScript.Shell")
            sc = sh.CreateShortCut(lnk)
            sc.TargetPath       = target
            sc.Arguments        = f'"{args}"'
            sc.WorkingDirectory = work_dir
            sc.Description      = "J.A.R.V.I.S AI Assistant"
            sc.IconLocation     = icon_loc
            sc.save()
            return
        except ImportError:
            pass

        # ── Option 2: wscript.exe + VBScript (always available on Windows,
        #    GUI-mode executable — never opens a console window) ────────────
        vbs = "\n".join([
            'Set ws = CreateObject("WScript.Shell")',
            f'Set sc = ws.CreateShortcut("{lnk}")',
            f'sc.TargetPath = "{target}"',
            f'sc.Arguments = Chr(34) & "{args}" & Chr(34)',
            f'sc.WorkingDirectory = "{work_dir}"',
            'sc.Description = "J.A.R.V.I.S AI Assistant"',
            f'sc.IconLocation = "{icon_loc}"',
            'sc.Save',
        ])
        import tempfile
        fd, tmp = tempfile.mkstemp(suffix=".vbs")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(vbs)
            proc = subprocess.Popen(
                ["wscript.exe", "/nologo", tmp],
                creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW,
            )
            proc.wait(timeout=10)
        finally:
            try:
                os.unlink(tmp)
            except Exception:
                pass

    @staticmethod
    def _get_desktop_dir() -> Path:
        """
        Resolve the user's REAL desktop directory instead of assuming
        ~/Desktop, which breaks when:
          • OneDrive "Known Folder Move" relocates the desktop
            (C:/Users/x/OneDrive/Desktop) — very common on Win 10/11;
          • the XDG desktop is localized on Linux (~/Masaüstü,
            ~/Schreibtisch, ~/Bureau, …).
        Falls back to ~/Desktop only as a last resort.
        """
        home = Path.home()
        _os = platform.system()

        if _os == "Windows":
            # ── 1) SHGetKnownFolderPath(FOLDERID_Desktop) — the canonical
            #       answer; follows OneDrive redirection. No dependencies. ──
            try:
                import ctypes
                from ctypes import wintypes

                class _GUID(ctypes.Structure):
                    _fields_ = [("Data1", wintypes.DWORD),
                                ("Data2", wintypes.WORD),
                                ("Data3", wintypes.WORD),
                                ("Data4", ctypes.c_ubyte * 8)]

                # FOLDERID_Desktop {B4BFCC3A-DB2C-424C-B029-7FE99A87C641}
                fid = _GUID(0xB4BFCC3A, 0xDB2C, 0x424C,
                            (ctypes.c_ubyte * 8)(0xB0, 0x29, 0x7F, 0xE9,
                                                 0x9A, 0x87, 0xC6, 0x41))
                buf = ctypes.c_wchar_p()
                if ctypes.windll.shell32.SHGetKnownFolderPath(
                        ctypes.byref(fid), 0, None, ctypes.byref(buf)) == 0:
                    p = Path(buf.value)
                    ctypes.windll.ole32.CoTaskMemFree(buf)
                    if p.is_dir():
                        return p
            except Exception:
                pass

            # ── 2) Registry: User Shell Folders (may contain %VARS%) ──────
            try:
                import winreg
                with winreg.OpenKey(
                        winreg.HKEY_CURRENT_USER,
                        r"Software\Microsoft\Windows\CurrentVersion"
                        r"\Explorer\User Shell Folders") as key:
                    val, _t = winreg.QueryValueEx(key, "Desktop")
                p = Path(os.path.expandvars(val))
                if p.is_dir():
                    return p
            except Exception:
                pass

        elif _os == "Linux":
            # ── xdg-user-dir honours localized names (~/Masaüstü, …) ──────
            try:
                out = subprocess.run(["xdg-user-dir", "DESKTOP"],
                                     capture_output=True, text=True, timeout=5)
                p = Path(out.stdout.strip())
                if out.stdout.strip() and p != home and p.is_dir():
                    return p
            except Exception:
                pass
            try:
                cfg = home / ".config" / "user-dirs.dirs"
                for line in cfg.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if line.startswith("XDG_DESKTOP_DIR"):
                        val = line.split("=", 1)[1].strip().strip('"')
                        p = Path(val.replace("$HOME", str(home)))
                        if p != home and p.is_dir():
                            return p
            except Exception:
                pass

        # macOS: ~/Desktop is always the real path (localization is
        # display-only). Everything else lands here as a last resort.
        return home / "Desktop"

    def _create_desktop_shortcut(self):
        """
        Create a desktop shortcut on Windows / macOS / Linux.
        Never opens a terminal, console, or PowerShell window on any platform.
        """
        import stat as _stat
        is_frozen = getattr(sys, "frozen", False)
        script  = BASE_DIR / "main.py"
        python  = Path(sys.executable)
        desktop = self._get_desktop_dir()

        # Arc-reactor icon (.ico — also exported as .png for Linux/macOS)
        ico_path = BASE_DIR / "config" / "jarvis.ico"
        if not ico_path.exists():
            meipass = getattr(sys, "_MEIPASS", None)
            if meipass and (Path(meipass) / "config" / "jarvis.ico").exists():
                ico_path = Path(meipass) / "config" / "jarvis.ico"
            else:
                self._build_jarvis_icon(ico_path)

        try:
            _os = platform.system()

            # ── Windows ───────────────────────────────────────────────────────
            if _os == "Windows":
                if is_frozen:
                    target = str(python)
                    args = ""
                else:
                    pythonw = python.parent / "pythonw.exe"
                    target  = str(pythonw if pythonw.exists() else python)
                    args    = str(script)
                lnk      = str(desktop / "ULTRAVIS.lnk")
                icon_loc = str(ico_path) if ico_path.exists() else f"{target},0"
                self._create_lnk_windows(lnk, target, args,
                                         str(BASE_DIR), icon_loc)

            # ── macOS — proper .app bundle (no Terminal window) ───────────────
            elif _os == "Darwin":
                app     = desktop / "J.A.R.V.I.S.app"
                mac_dir = app / "Contents" / "MacOS"
                res_dir = app / "Contents" / "Resources"
                mac_dir.mkdir(parents=True, exist_ok=True)
                res_dir.mkdir(exist_ok=True)

                # Launcher executable (bash — runs as background process,
                # macOS does NOT open Terminal for executables inside .app bundles)
                launcher = mac_dir / "JARVIS"
                launcher.write_text(
                    "#!/usr/bin/env bash\n"
                    f'cd "{script.parent}"\n'
                    f'exec "{python}" "{script}"\n'
                )
                launcher.chmod(launcher.stat().st_mode
                               | _stat.S_IEXEC | _stat.S_IXGRP | _stat.S_IXOTH)

                # Minimal Info.plist (required for .app recognition)
                (app / "Contents" / "Info.plist").write_text(
                    '<?xml version="1.0" encoding="UTF-8"?>\n'
                    '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
                    '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
                    '<plist version="1.0"><dict>\n'
                    '  <key>CFBundleExecutable</key><string>JARVIS</string>\n'
                    '  <key>CFBundleIdentifier</key>'
                    '<string>com.jarvis.assistant</string>\n'
                    '  <key>CFBundleName</key><string>J.A.R.V.I.S</string>\n'
                    '  <key>CFBundlePackageType</key><string>APPL</string>\n'
                    '  <key>CFBundleVersion</key><string>1.0</string>\n'
                    '</dict></plist>\n'
                )

                # Optional: copy icon as .icns (skip silently if Pillow is missing)
                try:
                    import PIL.Image
                    icns = res_dir / "AppIcon.icns"
                    PIL.Image.open(ico_path).save(icns, format="ICNS")
                    # Inject icon reference into plist
                    plist = app / "Contents" / "Info.plist"
                    txt = plist.read_text()
                    plist.write_text(
                        txt.replace(
                            '</dict></plist>',
                            '  <key>CFBundleIconFile</key>'
                            '<string>AppIcon</string>\n</dict></plist>\n',
                        )
                    )
                except Exception:
                    pass  # icon is optional

            # ── Linux — .desktop file (Terminal=false, no console) ────────────
            else:
                # Export .ico → .png for better desktop integration
                png_path = ico_path.with_suffix(".png")
                if not png_path.exists() and ico_path.exists():
                    try:
                        import PIL.Image
                        PIL.Image.open(ico_path).resize(
                            (256, 256), PIL.Image.LANCZOS
                        ).save(png_path, format="PNG")
                    except Exception:
                        png_path = ico_path  # fallback to .ico

                icon_line = f"Icon={png_path}\n" if png_path.exists() else ""
                desk = desktop / "J.A.R.V.I.S.desktop"
                desk.write_text(
                    "[Desktop Entry]\n"
                    "Name=J.A.R.V.I.S\n"
                    f"Exec={python} {script}\n"
                    f"Path={script.parent}\n"
                    "Type=Application\n"
                    "Terminal=false\n"
                    "Categories=Utility;\n"
                    + icon_line
                )
                desk.chmod(desk.stat().st_mode | 0o755)

            self._log.append_log("SYS: Desktop shortcut created.")
        except Exception as e:
            self._log.append_log(f"ERR: Shortcut failed — {e}")

    def _toggle_fullscreen(self):
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_video()
        cw = self.centralWidget()
        if self._overlay and self._overlay.isVisible():
            ow, oh = 460, 390
            self._overlay.setGeometry(
                (cw.width()  - ow) // 2,
                (cw.height() - oh) // 2,
                ow, oh,
            )
        if self._remote_overlay and self._remote_overlay.isVisible():
            ow, oh = RemoteKeyOverlay._OW, RemoteKeyOverlay._OH
            self._remote_overlay.setGeometry(
                (cw.width()  - ow) // 2,
                (cw.height() - oh) // 2,
                ow, oh,
            )
        if self._customize_overlay and self._customize_overlay.isVisible():
            ow, oh = CustomizeOverlay._OW, CustomizeOverlay._OH
            self._customize_overlay.setGeometry(
                (cw.width()  - ow) // 2,
                (cw.height() - oh) // 2,
                ow, oh,
            )
        # Camera preview — bottom-right corner of the center/HUD area
        pw = _CameraPreview._W
        ph = self._cam_preview.height() or _CameraPreview._H
        self._cam_preview.setGeometry(
            cw.width() - _RIGHT_W - pw - 12,
            cw.height() - ph - 28,
            pw, ph,
        )
        if hasattr(self, '_fullscreen_news_modal') and self._fullscreen_news_modal.isVisible():
            self._fullscreen_news_modal.setGeometry(
                12, 12,
                cw.width() - 24,
                cw.height() - 24,
            )
        if hasattr(self, '_clipboard_panel') and self._clipboard_panel.isVisible():
            self._position_clipboard_panel()
        # Quick drawer — reposition if open
        if hasattr(self, '_quick_drawer') and self._quick_drawer.isVisible():
            self._position_quick_drawer()
        # App-only brightness overlay
        if hasattr(self, '_brightness_overlay') and self._brightness_overlay is not None:
            self._brightness_overlay.setGeometry(self.rect())
            self._brightness_overlay.raise_()

    def closeEvent(self, event):
        if self._gesture_tracker:
            try:
                self._gesture_tracker.stop()
            except Exception:
                pass
            self._gesture_tracker = None
        if getattr(self, "_gesture_hud", None) is not None:
            try:
                self._gesture_hud.close()
            except Exception:
                pass
            self._gesture_hud = None
        if getattr(self, "_media_matrix", None) is not None:
            try:
                self._media_matrix.stop()
            except Exception:
                pass
        if getattr(self, "_dm_hotkey", None) is not None:
            try:
                self._dm_hotkey.stop()
            except Exception:
                pass
        self.stop_camera_stream()
        super().closeEvent(event)


    def _update_metrics(self):
        snap = _metrics.snapshot()

        # CPU
        cpu = snap["cpu"]
        self._cpu_gauge.set_value(cpu, f"{cpu:.0f}%")

        # MEM
        mem = snap["mem"]
        self._bar_mem.set_value(mem, f"{mem:.0f}%")

        # NET (update both legacy MetricBar shim and semicircular analog needle gauge)
        net = snap["net"]
        if net < 1.0:
            net_str = f"{net*1024:.0f}KB/s"
        else:
            net_str = f"{net:.1f}MB/s"
        net_pct = min(100, net * 10)  # 10 MB/s = %100
        self._bar_net.set_value(net_pct, net_str)
        if hasattr(self, "_net_gauge"):
            self._net_gauge.set_value(net_pct, net_str)

        # GPU
        gpu = snap["gpu"]
        if gpu >= 0:
            self._gpu_gauge.set_value(gpu, f"{gpu:.0f}%")
        else:
            self._gpu_gauge.set_value(0, "N/A")

        # TMP
        tmp = snap["tmp"]
        if tmp >= 0:
            tmp_pct = min(100, (tmp / 100) * 100)
            self._bar_tmp.set_value(tmp_pct, f"{tmp:.0f}°C")
            if hasattr(self, "_tmp_gauge"):
                self._tmp_gauge.set_value(tmp_pct, f"{tmp:.0f}°C")
        else:
            self._bar_tmp.set_value(0, "N/A")
            if hasattr(self, "_tmp_gauge"):
                self._tmp_gauge.set_value(0, "N/A")

        try:
            boot_t  = psutil.boot_time()
            elapsed = time.time() - boot_t
            h = int(elapsed // 3600)
            m = int((elapsed % 3600) // 60)
            self._uptime_lbl.setText(f"UP  {h:02d}:{m:02d}")
        except Exception:
            self._uptime_lbl.setText("UP  --:--")

        try:
            proc_count = len(psutil.pids())
            self._proc_lbl.setText(f"PROC  {proc_count}")
            snap["proc_count"] = proc_count
        except Exception:
            self._proc_lbl.setText("PROC  --")

        # The link map receives exactly the same adapter snapshot as the
        # meters.  It does not poll the OS from paintEvent.
        self._secure_link.set_snapshot(snap)
        if hasattr(self, '_throughput'):
            self._throughput.set_snapshot(snap)
        if hasattr(self, '_cybersecurity'):
            self._cybersecurity.update_status(snap)
        if hasattr(self, '_health_log'):
            self._health_log.update_status(snap)


    def _build_header(self) -> QWidget:
        w = QWidget()
        w.setFixedHeight(62)
        w.setStyleSheet(f"background: {C.DARK}; border-bottom: 1px solid {C.BORDER};")
        lay = QHBoxLayout(w)
        lay.setContentsMargins(14, 0, 14, 0)
        lay.setSpacing(8)

        # Left: CF32 badge + Bold white ULTRAVIS title immediately followed by 5 compact pill buttons
        cf_badge = QLabel("CF32")
        cf_badge.setFont(_mono_font(8, bold=True))
        cf_badge.setStyleSheet(
            f"color: {C.PRI}; background: rgba(0, 240, 255, 0.12);"
            f"border: 1px solid {C.BORDER_B}; border-radius: 5px; padding: 3px 8px;"
        )
        lay.addWidget(cf_badge)

        self._title_lbl = QLabel(self._assistant_name.upper())
        self._title_lbl.setFont(_display_font(16, bold=True, spacing=2.4))
        self._title_lbl.setStyleSheet(f"color: {C.WHITE}; background: transparent; border: none; padding-right: 6px;")
        lay.addWidget(self._title_lbl)

        self._sub_lbl = QLabel("")
        self._sub_lbl.hide()

        self._interrupt_btn = QPushButton("INTERRUPT [ESC]")
        self._interrupt_btn.setFixedHeight(28)
        self._interrupt_btn.setFont(_mono_font(7, bold=True))
        self._interrupt_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._interrupt_btn.setStyleSheet(f"""
            QPushButton {{
                background: rgba(255, 59, 92, 0.14); color: {C.RED};
                border: 1px solid {C.RED}; border-radius: 14px; padding: 0 11px;
            }}
            QPushButton:hover {{ background: rgba(255, 59, 92, 0.28); }}
            QPushButton:pressed {{ background: rgba(255, 59, 92, 0.40); }}
            QPushButton:focus {{ border: 1.5px solid {C.WHITE}; }}
        """)
        self._interrupt_btn.clicked.connect(self._do_interrupt)
        lay.addWidget(self._interrupt_btn)

        self._mute_btn = QPushButton("MIC: ACTIVE")
        self._mute_btn.setFixedHeight(28)
        self._mute_btn.setFont(_mono_font(7, bold=True))
        self._mute_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._mute_btn.clicked.connect(self._toggle_mute)
        self._style_mute_btn()
        lay.addWidget(self._mute_btn)

        self._listen_btn = QPushButton()
        self._listen_btn.setFixedHeight(28)
        self._listen_btn.setFont(_mono_font(7, bold=True))
        self._listen_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._listen_btn.clicked.connect(self._toggle_listening)
        self._style_listen_btn()
        lay.addWidget(self._listen_btn)

        self._gesture_btn = QPushButton("GESTURE: OFF")
        self._gesture_btn.setFixedHeight(28)
        self._gesture_btn.setFont(_mono_font(7, bold=True))
        self._gesture_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._gesture_btn.setToolTip("Toggle Hand Swipe & Pointer Gestures")
        self._gesture_btn.setCheckable(True)
        self._gesture_btn.setStyleSheet(f"""
            QPushButton {{
                background: rgba(12, 24, 36, 217); color: {C.TEXT_MED};
                border: 1px solid {C.BORDER}; border-radius: 14px; padding: 0 11px;
            }}
            QPushButton:hover {{ color: {C.PRI}; border-color: {C.PRI}; }}
            QPushButton:checked {{
                background: {C.PRI_GHO}; color: {C.GREEN};
                border: 1px solid {C.GREEN};
            }}
        """)
        self._gesture_btn.clicked.connect(self._toggle_gestures)
        lay.addWidget(self._gesture_btn)

        self._voice_id_btn = QPushButton("VOICE ID")
        self._voice_id_btn.setFixedHeight(28)
        self._voice_id_btn.setFont(_mono_font(7, bold=True))
        self._voice_id_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._voice_id_btn.setToolTip("Open Voice Recognition Box (PC-bound voice lock & test)")
        self._voice_id_btn.setStyleSheet(f"""
            QPushButton {{
                background: rgba(12, 24, 36, 217); color: {C.PRI};
                border: 1px solid {C.BORDER_B}; border-radius: 14px; padding: 0 11px;
            }}
            QPushButton:hover {{ background: {C.PRI_GHO}; border-color: {C.PRI}; }}
            QPushButton:focus {{ border: 1.5px solid {C.PRI}; }}
        """)
        self._voice_id_btn.clicked.connect(lambda: self.open_voice_recognition_box(first_run=False))
        lay.addWidget(self._voice_id_btn)

        lay.addStretch()

        # Right: Live digital clock, status pills SECURE & LINK: LIVE, and Settings Gear (⚙)
        right_col = QVBoxLayout()
        right_col.setSpacing(1)
        right_col.setContentsMargins(0, 2, 4, 2)
        self._clock_lbl = QLabel("00:00:00")
        self._clock_lbl.setFont(_mono_font(22, bold=True))
        self._clock_lbl.setStyleSheet(f"color: {C.PRI}; background: transparent; border: none;")
        self._clock_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom)
        right_col.addWidget(self._clock_lbl)
        self._date_lbl = QLabel("")
        self._date_lbl.setFont(_mono_font(10, bold=True))
        self._date_lbl.setStyleSheet(f"color: {C.TEXT_MED}; background: transparent; border: none;")
        self._date_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)
        right_col.addWidget(self._date_lbl)
        lay.addLayout(right_col)

        secure_pill = QLabel("● SECURE")
        secure_pill.setFont(_mono_font(7, bold=True))
        secure_pill.setStyleSheet(
            f"color: {C.GREEN}; background: rgba(0, 230, 153, 0.12);"
            f"border: 1px solid {C.GREEN}; border-radius: 11px; padding: 3px 9px;"
        )
        lay.addWidget(secure_pill)

        self._core_status_lbl = QLabel("● LINK: LIVE")
        self._core_status_lbl.setObjectName("CoreStatus")
        self._core_status_lbl.setFont(_mono_font(7, bold=True))
        self._core_status_lbl.setStyleSheet(
            f"color: {C.PRI}; background: rgba(0, 240, 255, 0.10);"
            f"border: 1px solid {C.PRI}; border-radius: 11px; padding: 3px 9px;"
        )
        lay.addWidget(self._core_status_lbl)

        self._drawer_btn = QPushButton("⚙")
        self._drawer_btn.setFixedSize(30, 30)
        self._drawer_btn.setFont(_mono_font(12))
        self._drawer_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._drawer_btn.setToolTip("Settings & Secondary Controls")
        self._drawer_btn.setStyleSheet(f"""
            QPushButton {{
                background: rgba(12, 24, 36, 217); color: {C.TEXT_MED};
                border: 1px solid {C.BORDER}; border-radius: 15px;
            }}
            QPushButton:hover {{ color: {C.PRI}; border-color: {C.PRI}; }}
            QPushButton:checked {{ color: {C.PRI}; border-color: {C.PRI}; background: {C.PRI_GHO}; }}
        """)
        self._drawer_btn.setCheckable(True)
        self._drawer_btn.clicked.connect(self._toggle_drawer)
        lay.addWidget(self._drawer_btn)
        return w

    def _tick_clock(self):
        self._clock_lbl.setText(time.strftime("%H:%M:%S"))
        self._date_lbl.setText(time.strftime("%a %d %b %Y").upper())

    def _build_left_panel(self) -> QWidget:
        """Left Column (24%): OS MODE, HARDWARE TELEMETRY (large CPU/GPU gauges + simple RAM/NET/TEMP bars), MEDIA PLAYER, LIVE HUD bar."""
        w = QWidget()
        w.setMinimumWidth(262)
        w.setMaximumWidth(370)
        w.setStyleSheet("background: transparent; border: none;")
        outer = QVBoxLayout(w)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet(f"""
            QScrollArea {{ background: transparent; border: none; }}
            QScrollBar:vertical {{ background: transparent; width: 4px; border: none; }}
            QScrollBar::handle:vertical {{ background: {C.BORDER_A}; min-height: 20px; border-radius: 2px; }}
            QScrollBar::handle:vertical:hover {{ background: {C.PRI}; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; border: none; }}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: none; }}
        """)

        inner = QWidget()
        inner.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(8, 6, 4, 6)
        lay.setSpacing(7)

        _CARD_QSS = f"""
            QFrame#HudCard {{
                background: rgba(12, 24, 36, 217);
                border: 1px solid {C.BORDER};
                border-radius: 10px;
            }}
        """

        # Card 1: OS MODE
        os_card = QFrame()
        os_card.setObjectName("HudCard")
        os_card.setStyleSheet(_CARD_QSS)
        os_lay = QHBoxLayout(os_card)
        os_lay.setContentsMargins(10, 7, 10, 7)
        os_lay.setSpacing(6)
        detected_os = {"Windows": "WINDOWS", "Darwin": "MACOS", "Linux": "LINUX"}.get(
            _OS, (_OS or "UNKNOWN").upper()
        )
        os_dot = QLabel(f"●  OS MODE: {detected_os}")
        os_dot.setFont(_display_font(8, bold=True, spacing=0.9))
        os_dot.setStyleSheet(f"color: {C.GREEN}; background: transparent; border: none;")
        os_lay.addWidget(os_dot)
        os_lay.addStretch()
        mode_prefix = QLabel("MODE -")
        mode_prefix.setFont(_mono_font(7, bold=True))
        mode_prefix.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent; border: none;")
        os_lay.addWidget(mode_prefix)
        self._mode_val_lbl = QPushButton("NORMAL")
        self._mode_val_lbl.setFont(_mono_font(7, bold=True))
        self._mode_val_lbl.setCursor(Qt.CursorShape.PointingHandCursor)
        self._mode_val_lbl.setToolTip("Click to switch between NORMAL and SPIDER mode")
        self._mode_val_lbl.setStyleSheet(
            f"color: {C.GREEN}; background: rgba(0, 230, 153, 0.14);"
            f"border: 1px solid {C.GREEN}; border-radius: 9px; padding: 2px 8px;"
        )
        self._mode_val_lbl.clicked.connect(self._on_mode_btn_clicked)
        os_lay.addWidget(self._mode_val_lbl)
        lay.addWidget(os_card)

        # Card 2: Telemetry gauges & bars (SYSTEM LOAD header text removed)
        tel_card = QFrame()
        tel_card.setObjectName("HudCard")
        tel_card.setStyleSheet(_CARD_QSS)
        tel_lay = QVBoxLayout(tel_card)
        tel_lay.setContentsMargins(8, 7, 8, 8)
        tel_lay.setSpacing(6)

        # Larger, clearly visible CPU & GPU gauges side-by-side
        dial_row = QHBoxLayout()
        dial_row.setContentsMargins(0, 0, 0, 0)
        dial_row.setSpacing(6)
        self._cpu_gauge = RadialGauge("CPU", C.PRI)
        self._gpu_gauge = RadialGauge("GPU", C.GREEN)
        dial_row.addWidget(self._cpu_gauge)
        dial_row.addWidget(self._gpu_gauge)
        tel_lay.addLayout(dial_row)

        # Simple horizontal MetricBars for RAM, NET, and TEMP (like previous UI)
        self._bar_mem = MetricBar("RAM",  C.PRI)
        self._bar_net = MetricBar("NET",  C.TEXT_MED)
        self._bar_tmp = MetricBar("TEMP", C.PRI_DIM)
        for bar in (self._bar_mem, self._bar_net, self._bar_tmp):
            tel_lay.addWidget(bar)

        lay.addWidget(tel_card)

        # Keep hidden legacy widget references so existing callbacks never break
        self._uptime_lbl = QLabel("UP --:--"); self._uptime_lbl.hide()
        self._proc_lbl = QLabel("PROC --"); self._proc_lbl.hide()
        self._packet_flow = NetworkPacketFlowMonitor(); self._packet_flow.hide()

        # Card 3: MEDIA PLAYER & AUDIO MIXER (outer wrapper box removed; inner card kept)
        self._media_matrix = AudioMediaMatrixWidget()
        lay.addWidget(self._media_matrix)

        # LIVE HUD + VOICE LOCK slider/toggle bar right after Media Control
        self._live_hud_dock = LiveHudDock()
        self._live_hud_dock.set_owner_lock(getattr(self, "_owner_lock_enabled", True))
        self._live_hud_dock.set_voice_lock_visible(getattr(self, "_voice_verified", False))
        self._live_hud_dock.toggled.connect(self._toggle_gestures)
        self._live_hud_dock.owner_lock_toggled.connect(self._toggle_owner_lock)
        lay.addWidget(self._live_hud_dock)

        lay.addStretch()
        scroll.setWidget(inner)
        outer.addWidget(scroll)
        return w

    def _build_right_panel(self) -> QWidget:
        """Right Column (24%): Separate cards — Data Packet Flow, Network Topology, Firewall & Integrity, Spatial Tracking, System Health, Data Uplink."""
        w = QWidget()
        w.setMinimumWidth(262)
        w.setMaximumWidth(380)
        w.setStyleSheet("background: transparent; border: none;")
        outer = QVBoxLayout(w)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setStyleSheet(f"""
            QScrollArea {{ background: transparent; border: none; }}
            QScrollBar:vertical {{ background: transparent; width: 4px; border: none; }}
            QScrollBar::handle:vertical {{ background: {C.BORDER_A}; min-height: 20px; border-radius: 2px; }}
            QScrollBar::handle:vertical:hover {{ background: {C.PRI}; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; border: none; }}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: none; }}
        """)

        inner = QWidget()
        inner.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(4, 6, 8, 6)
        lay.setSpacing(7)

        # Silent shim for legacy log callers
        self._log = type(
            "_SilentLogShim",
            (),
            {
                "_ai_name_lc": "ultravis",
                "append_log": staticmethod(lambda msg: None),
            },
        )()

        # Legacy hidden SecureLinkStatus reference so _update_metrics stays untouched
        self._secure_link = SecureLinkStatus()
        self._secure_link.hide()

        # Card 1: DATA PACKET FLOW (renamed from NETWORK THROUGHPUT)
        self._throughput = NetworkThroughputChart()
        lay.addWidget(self._throughput)

        # Card 2: NETWORK TOPOLOGY (separate card)
        self._net_topology = NetworkTopologyWidget()
        lay.addWidget(self._net_topology)

        # Card 3: FIREWALL & INTEGRITY (separate card)
        self._cybersecurity = CybersecurityWidget()
        lay.addWidget(self._cybersecurity)

        # Card 4: SPATIAL TRACKING
        if not hasattr(self, "_globe_map") or self._globe_map is None:
            self._globe_map = TacticalGlobeMapWidget()
        lay.addWidget(self._globe_map)

        # Card 5: SYSTEM HEALTH (separate card)
        self._health_log = SystemHealthLogWidget()
        lay.addWidget(self._health_log)

        # Card 6: DATA UPLINK / DROP FILE (separate card)
        uplink_card = QFrame()
        uplink_card.setObjectName("DataUplinkCard")
        uplink_card.setStyleSheet(f"""
            QFrame#DataUplinkCard {{
                background: rgba(12, 24, 36, 217);
                border: 1px solid {C.BORDER};
                border-radius: 10px;
            }}
        """)
        ul_lay = QVBoxLayout(uplink_card)
        ul_lay.setContentsMargins(8, 6, 8, 7)
        ul_lay.setSpacing(5)

        ul_hdr = QLabel("DATA UPLINK")
        ul_hdr.setFont(_display_font(8, bold=True, spacing=1.0))
        ul_hdr.setStyleSheet(
            f"color: {C.TEXT_MED}; background: transparent; border: none;"
            f"border-bottom: 1px solid {C.BORDER}; padding-bottom: 3px;"
        )
        ul_lay.addWidget(ul_hdr)

        self._drop_zone = FileDropZone()
        self._drop_zone.file_selected.connect(self._on_file_selected)
        ul_lay.addWidget(self._drop_zone)

        self._file_hint = QLabel("DROP FILE OR CLICK TO INGEST — PDF • DOCX • IMG • CODE • CSV • AUDIO")
        self._file_hint.setFont(_mono_font(6, bold=True))
        self._file_hint.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent; border: none;")
        self._file_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._file_hint.setWordWrap(True)
        ul_lay.addWidget(self._file_hint)

        lay.addWidget(uplink_card)
        lay.addStretch()
        scroll.setWidget(inner)
        outer.addWidget(scroll)
        return w

    def _build_bottom_controls(self) -> QWidget:
        """Full-width bottom CYBER-TERMINAL dock: log output (left) + command input & quick pills (right)."""
        wrap = QWidget()
        wrap.setStyleSheet("background: transparent;")
        w_lay = QVBoxLayout(wrap)
        w_lay.setContentsMargins(8, 2, 8, 6)
        w_lay.setSpacing(0)

        dock = QFrame()
        dock.setObjectName("CyberDock")
        dock.setStyleSheet(f"""
            QFrame#CyberDock {{
                background: rgba(12, 24, 36, 217);
                border: 1px solid {C.BORDER};
                border-radius: 10px;
            }}
        """)
        lay = QHBoxLayout(dock)
        lay.setContentsMargins(6, 6, 8, 6)
        lay.setSpacing(10)

        # Left side: timestamped, color-coded terminal log output
        lay.addWidget(self._cyber_terminal, stretch=3)

        # Right side: command input + attachment + quick status pills
        right_box = QVBoxLayout()
        right_box.setContentsMargins(2, 6, 2, 4)
        right_box.setSpacing(8)

        cmd_hdr = QLabel("COMMAND CONSOLE")
        cmd_hdr.setFont(_display_font(8, bold=True, spacing=1.0))
        cmd_hdr.setStyleSheet(f"color: {C.TEXT_MED}; background: transparent; border: none;")
        right_box.addWidget(cmd_hdr)

        inp_row = QHBoxLayout()
        inp_row.setSpacing(6)

        self._input = QLineEdit()
        self._input.setPlaceholderText("Ask Ultravis anything")
        self._input.setFont(_mono_font(9))
        self._input.setFixedHeight(34)
        self._input.setStyleSheet(f"""
            QLineEdit {{
                background: {C.DARK}; color: {C.WHITE};
                border: 1px solid {C.BORDER}; border-radius: 8px; padding: 0 11px;
            }}
            QLineEdit:hover {{ border: 1px solid {C.BORDER_B}; }}
            QLineEdit:focus {{ border: 1.5px solid {C.PRI}; }}
        """)
        self._input.returnPressed.connect(self._send)
        inp_row.addWidget(self._input, stretch=1)

        attach_btn = QPushButton("📎")
        attach_btn.setFixedSize(34, 34)
        attach_btn.setFont(_mono_font(10))
        attach_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        attach_btn.setToolTip("Attach / Ingest File")
        attach_btn.setStyleSheet(f"""
            QPushButton {{
                background: rgba(12, 24, 36, 217); color: {C.TEXT_MED};
                border: 1px solid {C.BORDER}; border-radius: 8px;
            }}
            QPushButton:hover {{ color: {C.PRI}; border-color: {C.PRI}; }}
        """)
        attach_btn.clicked.connect(lambda: self._drop_zone._browse() if hasattr(self._drop_zone, "_browse") else None)
        inp_row.addWidget(attach_btn)

        send = QPushButton("▸")
        send.setFixedSize(38, 34)
        send.setFont(_mono_font(12, bold=True))
        send.setCursor(Qt.CursorShape.PointingHandCursor)
        send.setToolTip("Execute Command")
        send.setStyleSheet(f"""
            QPushButton {{
                background: rgba(0, 240, 255, 0.14); color: {C.PRI};
                border: 1px solid {C.PRI}; border-radius: 8px;
            }}
            QPushButton:hover {{ background: rgba(0, 240, 255, 0.28); }}
            QPushButton:focus {{ border: 1.5px solid {C.WHITE}; }}
        """)
        send.clicked.connect(self._send)
        inp_row.addWidget(send)
        right_box.addLayout(inp_row)

        lay.addLayout(right_box, stretch=2)
        w_lay.addWidget(dock)
        return wrap

    def _focus_command_search(self) -> None:
        """Ctrl+K: bring ULTRAVIS to the front and focus the command search box."""
        try:
            self.showNormal()
            self.raise_()
            self.activateWindow()
        except Exception:
            pass
        try:
            self._input.setFocus(Qt.FocusReason.ShortcutFocusReason)
            self._input.selectAll()
        except Exception:
            pass

    def _check_voice_enrollment_on_startup(self) -> None:
        """Open Voice Recognition Box: enroll ONCE on a new PC, otherwise prompt Voice Test only."""
        if VoiceRecognitionBox is None:
            return
        try:
            if not _voice_enrolled_this_pc():
                self._voice_verified = True
                self.hud._voice_verified = True
                self._log.append_log("SYS: No voiceprint bound to this PC — opening Voice Recognition Box.")
                self.open_voice_recognition_box(first_run=True, test_only=False)
            else:
                self._voice_verified = False
                self.hud._voice_verified = False
                self.hud.update()
                self._log.append_log("SYS: Voice memorized — complete the quick Voice Test to unlock full mode.")
                self.open_voice_recognition_box(first_run=False, test_only=True)
        except Exception as e:
            self._log.append_log(f"ERR: Voice Recognition Box check failed: {e}")

    def open_voice_recognition_box(self, first_run: bool = False, test_only: bool | None = None) -> None:
        """Pop up the PC-bound Voice Recognition / Voice Test dialog."""
        if VoiceRecognitionBox is None:
            self._log.append_log("ERR: Voice Recognition Box module not available.")
            return
        if test_only is None:
            test_only = bool(_voice_enrolled_this_pc() and not first_run)
        if self._voice_box is not None and self._voice_box.isVisible():
            self._voice_box.raise_()
            self._voice_box.activateWindow()
            return
        self._voice_box = VoiceRecognitionBox(self, first_run=first_run, test_only=test_only)
        self._voice_box.voiceprint_updated.connect(self._on_voiceprint_updated)
        self._voice_box.voice_verified_changed.connect(self._on_voice_verified)
        self._voice_box.show()
        self._voice_box.raise_()
        self._voice_box.activateWindow()

    def _on_voice_verified(self, verified: bool) -> None:
        self._voice_verified = bool(verified) or not _voice_enrolled_this_pc()
        self.hud._voice_verified = self._voice_verified
        if hasattr(self, "_live_hud_dock") and self._live_hud_dock is not None:
            self._live_hud_dock.set_voice_lock_visible(self._voice_verified)
        if self._voice_verified:
            self._emergency_mode = False
            self.hud._emergency_mode = False
            if _emergency_manager is not None:
                _emergency_manager.deactivate()
                _emergency_manager.clear_lockout_by_owner()
        self.hud.update()
        cb = getattr(self, "on_voice_verified", None)
        if callable(cb):
            try:
                cb(self._voice_verified)
            except Exception as e:
                self._log.append_log(f"ERR: Failed to apply voice verification state: {e}")

    def _check_emergency_setup_on_startup(self) -> None:
        """Pop up Emergency Password / Gmail setup ONLY ONCE if not yet saved."""
        try:
            if not _emergency_pw_configured() and EmergencySetupDialog is not None:
                self._log.append_log("SYS: First-time setup — set your Emergency Access password, phone, and Gmail.")
                dlg = EmergencySetupDialog(self)
                dlg.setup_completed.connect(
                    lambda: self._log.append_log("SYS: Emergency password, phone & Gmail memorized — will not prompt again.")
                )
                self._emergency_setup_dlg = dlg
                dlg.show()
                dlg.raise_()
                dlg.activateWindow()
            elif not _emergency_gmail_configured() and GmailSetupDialog is not None:
                self._log.append_log("SYS: First-time Gmail setup — enter your Gmail once for 6-digit OTP security.")
                dlg = GmailSetupDialog(self)
                dlg.gmail_saved.connect(
                    lambda: self._log.append_log("SYS: Owner Gmail memorized — will not prompt again.")
                )
                self._emergency_setup_dlg = dlg
                dlg.show()
                dlg.raise_()
                dlg.activateWindow()
        except Exception as e:
            self._log.append_log(f"ERR: Emergency setup check failed: {e}")

    def _toggle_owner_lock(self, enabled: bool) -> None:
        """Toggle Owner Lock ON (owner-only voice) or OFF (open to any voice)."""
        enabled = bool(enabled)
        self._owner_lock_enabled = enabled
        self.hud._owner_lock_enabled = enabled
        self.hud.update()
        try:
            from memory.config_manager import save_owner_lock_enabled
            save_owner_lock_enabled(enabled)
        except Exception:
            pass
        cb = getattr(self, "on_owner_lock_changed", None)
        if callable(cb):
            try:
                cb(enabled)
            except Exception as e:
                self._log.append_log(f"ERR: Failed to apply owner lock state: {e}")
        if hasattr(self, "_cyber_terminal"):
            self._cyber_terminal.add_line(
                "Owner Lock ON — owner voice only" if enabled else "Owner Lock OFF — open to all voices",
                C.GREEN if enabled else C.ACC2,
                "SEC",
            )

    def _tick_guest_session(self) -> None:
        """Update remaining guest session countdown and auto-lock when expired."""
        if _emergency_manager is None or not getattr(self, "_emergency_mode", False):
            return
        if _emergency_manager.check_session_expiry():
            self.hud._guest_remaining_sec = 0
            self._set_emergency_mode(False)
            self._log.append_log("SYS: Guest session expired — auto-locked to OFFLINE / STANDBY.")
            if hasattr(self, "_cyber_terminal"):
                self._cyber_terminal.add_line("Guest session expired — auto-locked", C.RED, "SEC")
            return
        rem = _emergency_manager.session_remaining_seconds()
        if rem != getattr(self.hud, "_guest_remaining_sec", 0):
            self.hud._guest_remaining_sec = rem
            self.hud.update()

    def _set_emergency_mode(self, enabled: bool) -> None:
        self._emergency_mode = bool(enabled)
        self.hud._emergency_mode = self._emergency_mode
        self.hud.update()
        cb = getattr(self, "on_emergency_mode_changed", None)
        if callable(cb):
            try:
                cb(self._emergency_mode)
            except Exception as e:
                self._log.append_log(f"ERR: Failed to apply emergency mode state: {e}")

    def _open_emergency_access(self) -> None:
        """Open Emergency Access dialog (password -> WhatsApp confirmation -> non-voice mode)."""
        if hasattr(self, "_drawer_btn"):
            self._drawer_btn.setChecked(False)
        if hasattr(self, "_quick_drawer"):
            self._quick_drawer.hide()
        if EmergencyAccessDialog is None:
            self._log.append_log("ERR: Emergency Access module unavailable.")
            return
        if not _emergency_pw_configured() and EmergencySetupDialog is not None:
            setup = EmergencySetupDialog(self)
            if setup.exec() != QDialog.DialogCode.Accepted:
                return
        dlg = EmergencyAccessDialog(self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._set_emergency_mode(True)
            self._log.append_log(
                "SYS: Emergency Access APPROVED by owner — Tactical Command active, VOICE CONTROLS LOCKED."
            )
            if hasattr(self, "_cyber_terminal"):
                self._cyber_terminal.add_line("Emergency Access ACTIVE (voice locked)", C.ACC2, "SEC")
        else:
            if not (_emergency_manager and _emergency_manager.is_emergency_active):
                self._set_emergency_mode(False)

    def _open_change_password(self) -> None:
        """Open Change Password dialog (requires earlier password first)."""
        if hasattr(self, "_drawer_btn"):
            self._drawer_btn.setChecked(False)
        if hasattr(self, "_quick_drawer"):
            self._quick_drawer.hide()
        if ChangePasswordDialog is None:
            self._log.append_log("ERR: Change Password module unavailable.")
            return
        if not _emergency_pw_configured() and EmergencySetupDialog is not None:
            setup = EmergencySetupDialog(self)
            setup.exec()
            return
        dlg = ChangePasswordDialog(self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._log.append_log("SYS: Emergency password updated.")
            if hasattr(self, "_cyber_terminal"):
                self._cyber_terminal.add_line("Emergency password updated", C.GREEN, "SEC")

    def _open_change_phone(self) -> None:
        """Open Change Phone Number dialog for owner WhatsApp/SMS confirmation."""
        if hasattr(self, "_drawer_btn"):
            self._drawer_btn.setChecked(False)
        if hasattr(self, "_quick_drawer"):
            self._quick_drawer.hide()
        if ChangePhoneDialog is None:
            self._log.append_log("ERR: Change Phone module unavailable.")
            return
        if not _emergency_pw_configured() and EmergencySetupDialog is not None:
            setup = EmergencySetupDialog(self)
            setup.exec()
            return
        dlg = ChangePhoneDialog(self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._log.append_log("SYS: Owner WhatsApp/SMS phone number updated.")
            if hasattr(self, "_cyber_terminal"):
                self._cyber_terminal.add_line("Owner phone number updated", C.GREEN, "SEC")

    def _open_change_gmail(self) -> None:
        """Open Change Gmail dialog for memorized 6-digit OTP delivery."""
        if hasattr(self, "_drawer_btn"):
            self._drawer_btn.setChecked(False)
        if hasattr(self, "_quick_drawer"):
            self._quick_drawer.hide()
        if ChangeGmailDialog is None:
            self._log.append_log("ERR: Change Gmail module unavailable.")
            return
        if not _emergency_gmail_configured() and GmailSetupDialog is not None:
            setup = GmailSetupDialog(self)
            if setup.exec() == QDialog.DialogCode.Accepted:
                self._log.append_log("SYS: Owner Gmail memorized for OTP security.")
                if hasattr(self, "_cyber_terminal"):
                    self._cyber_terminal.add_line("Owner Gmail saved for OTP", C.GREEN, "SEC")
            return
        dlg = ChangeGmailDialog(self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._log.append_log("SYS: Owner Gmail updated.")
            if hasattr(self, "_cyber_terminal"):
                self._cyber_terminal.add_line("Owner Gmail updated", C.GREEN, "SEC")

    def _on_voiceprint_updated(self) -> None:
        self._log.append_log("SYS: PC-bound voiceprint updated — speaker lock refreshed.")
        cb = getattr(self, "on_voiceprint_updated", None)
        if callable(cb):
            try:
                cb()
            except Exception as e:
                self._log.append_log(f"ERR: Failed to reload speaker verifier: {e}")

    def _build_quick_drawer(self) -> QWidget:
        """Centered modal Settings popup shown when the ⚙ header button is clicked."""
        _BTN_STYLE_PRI = f"""
            QPushButton {{
                background: rgba(0, 240, 255, 0.12); color: {C.WHITE};
                border: 1px solid {C.BORDER_B}; border-radius: 6px;
                text-align: left; padding: 0 12px;
            }}
            QPushButton:hover {{ background: rgba(0, 240, 255, 0.24); border-color: {C.PRI}; }}
        """
        _BTN_STYLE_DIM = f"""
            QPushButton {{
                background: rgba(12, 24, 36, 210); color: {C.TEXT};
                border: 1px solid {C.BORDER}; border-radius: 6px;
                text-align: left; padding: 0 12px;
            }}
            QPushButton:hover {{ color: {C.PRI}; border-color: {C.PRI}; background: rgba(16, 38, 54, 230); }}
        """

        w = QWidget(self.centralWidget())
        w.setObjectName("QuickDrawer")
        w.setStyleSheet(f"""
            QWidget#QuickDrawer {{
                background: rgba(7, 15, 23, 248);
                border: 1.5px solid {C.PRI};
                border-radius: 12px;
            }}
        """)
        w.hide()

        outer = QVBoxLayout(w)
        outer.setContentsMargins(18, 14, 18, 16)
        outer.setSpacing(12)

        # Modal header bar
        hdr_row = QHBoxLayout()
        hdr = QLabel("◈  ULTRAVIS SETTINGS")
        hdr.setFont(_display_font(12, bold=True, spacing=1.6))
        hdr.setStyleSheet(f"color: {C.PRI}; background: transparent; border: none;")
        hdr_row.addWidget(hdr)
        hdr_row.addStretch()
        close_btn = QPushButton("✕")
        close_btn.setFixedSize(28, 28)
        close_btn.setFont(_mono_font(10, bold=True))
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setStyleSheet(f"""
            QPushButton {{
                background: rgba(255, 59, 92, 0.14); color: {C.RED};
                border: 1px solid {C.RED}; border-radius: 14px;
            }}
            QPushButton:hover {{ background: rgba(255, 59, 92, 0.30); color: {C.WHITE}; }}
        """)
        close_btn.clicked.connect(lambda: (self._drawer_btn.setChecked(False), w.hide()))
        hdr_row.addWidget(close_btn)
        outer.addLayout(hdr_row)

        div = QFrame()
        div.setFrameShape(QFrame.Shape.HLine)
        div.setStyleSheet(f"background: {C.BORDER_B}; border: none; max-height: 1px;")
        outer.addWidget(div)

        # 3-column categorized settings grid
        grid = QHBoxLayout()
        grid.setSpacing(14)

        def _make_col(title: str) -> QVBoxLayout:
            card = QFrame()
            card.setStyleSheet(f"""
                QFrame {{
                    background: rgba(10, 22, 34, 215);
                    border: 1px solid {C.BORDER};
                    border-radius: 9px;
                }}
            """)
            cl = QVBoxLayout(card)
            cl.setContentsMargins(10, 10, 10, 10)
            cl.setSpacing(6)
            lbl = QLabel(title)
            lbl.setFont(_mono_font(7, bold=True))
            lbl.setStyleSheet(f"color: {C.PRI}; background: transparent; border: none; padding-bottom: 4px;")
            cl.addWidget(lbl)
            grid.addWidget(card, stretch=1)
            return cl

        col_sec = _make_col("SECURITY & ACCESS")
        col_sys = _make_col("AI & SYSTEM")
        col_ui  = _make_col("AUDIO, VOICE & UI")

        # Column 1: Security & Access
        em_btn = QPushButton("🛡  EMERGENCY ACCESS")
        em_btn.setFixedHeight(32)
        em_btn.setFont(_mono_font(8, bold=True))
        em_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        em_btn.setToolTip("Unlock non-voice controls using a one-time 6-digit OTP sent to memorized Gmail")
        em_btn.setStyleSheet(_BTN_STYLE_PRI)
        em_btn.clicked.connect(self._open_emergency_access)
        col_sec.addWidget(em_btn)

        pw_btn = QPushButton("🔐  CHANGE PASSWORD")
        pw_btn.setFixedHeight(30)
        pw_btn.setFont(_mono_font(7, bold=True))
        pw_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        pw_btn.setToolTip("Change/reset password via earlier password or phone + 6-digit Gmail OTP")
        pw_btn.setStyleSheet(_BTN_STYLE_DIM)
        pw_btn.clicked.connect(self._open_change_password)
        col_sec.addWidget(pw_btn)

        ph_btn = QPushButton("📱  CHANGE PHONE NUMBER")
        ph_btn.setFixedHeight(30)
        ph_btn.setFont(_mono_font(7, bold=True))
        ph_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        ph_btn.setToolTip("Update owner WhatsApp / SMS number")
        ph_btn.setStyleSheet(_BTN_STYLE_DIM)
        ph_btn.clicked.connect(self._open_change_phone)
        col_sec.addWidget(ph_btn)

        gm_btn = QPushButton("✉  CHANGE GMAIL")
        gm_btn.setFixedHeight(30)
        gm_btn.setFont(_mono_font(7, bold=True))
        gm_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        gm_btn.setToolTip("Update memorized owner Gmail for one-time 6-digit OTPs")
        gm_btn.setStyleSheet(_BTN_STYLE_DIM)
        gm_btn.clicked.connect(self._open_change_gmail)
        col_sec.addWidget(gm_btn)

        remote_btn = QPushButton("◉  REMOTE CONTROL")
        remote_btn.setFixedHeight(30)
        remote_btn.setFont(_mono_font(7, bold=True))
        remote_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        remote_btn.setStyleSheet(_BTN_STYLE_PRI)
        remote_btn.clicked.connect(self._open_remote)
        col_sec.addWidget(remote_btn)
        col_sec.addStretch()

        # Column 2: AI & System
        api_btn = QPushButton("🔑  CHANGE API KEY")
        api_btn.setFixedHeight(32)
        api_btn.setFont(_mono_font(8, bold=True))
        api_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        api_btn.setStyleSheet(_BTN_STYLE_PRI)
        api_btn.clicked.connect(self._open_change_api_key)
        col_sys.addWidget(api_btn)

        model_btn = QPushButton("✦  CHANGE GEMINI MODEL")
        model_btn.setFixedHeight(30)
        model_btn.setFont(_mono_font(7, bold=True))
        model_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        model_btn.setStyleSheet(_BTN_STYLE_PRI)
        model_btn.clicked.connect(self._open_change_gemini_model)
        col_sys.addWidget(model_btn)

        cust_btn = QPushButton("⚙  CUSTOMISE ASSISTANT")
        cust_btn.setFixedHeight(30)
        cust_btn.setFont(_mono_font(7, bold=True))
        cust_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cust_btn.setStyleSheet(_BTN_STYLE_DIM)
        cust_btn.clicked.connect(self._open_customize)
        col_sys.addWidget(cust_btn)

        self._autostart_btn = QPushButton("◉  AUTO-START: OFF")
        self._autostart_btn.setFixedHeight(30)
        self._autostart_btn.setFont(_mono_font(7, bold=True))
        self._autostart_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._autostart_btn.clicked.connect(self._toggle_autostart)
        col_sys.addWidget(self._autostart_btn)

        fs_btn = QPushButton("⛶  FULLSCREEN  [F11]")
        fs_btn.setFixedHeight(30)
        fs_btn.setFont(_mono_font(7, bold=True))
        fs_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        fs_btn.setStyleSheet(_BTN_STYLE_DIM)
        fs_btn.clicked.connect(self._toggle_fullscreen)
        col_sys.addWidget(fs_btn)

        sc_btn = QPushButton("⊞  DESKTOP SHORTCUT")
        sc_btn.setFixedHeight(30)
        sc_btn.setFont(_mono_font(7, bold=True))
        sc_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        sc_btn.setStyleSheet(_BTN_STYLE_DIM)
        sc_btn.clicked.connect(self._create_desktop_shortcut)
        col_sys.addWidget(sc_btn)

        mem_btn = QPushButton("🧠  MEMORY")
        mem_btn.setFixedHeight(30)
        mem_btn.setFont(_mono_font(7, bold=True))
        mem_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        mem_btn.setStyleSheet(_BTN_STYLE_DIM)
        mem_btn.clicked.connect(self._open_memory_panel)
        col_sys.addWidget(mem_btn)
        col_sys.addStretch()

        # Column 3: Audio, Voice & UI
        self._brief_btn = QPushButton()
        self._brief_btn.setFixedHeight(30)
        self._brief_btn.setFont(_mono_font(7, bold=True))
        self._brief_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._brief_btn.clicked.connect(self._toggle_brief)
        col_ui.addWidget(self._brief_btn)

        self._wake_btn = QPushButton("🎙  WAKE WORD")
        self._wake_btn.setFixedHeight(30)
        self._wake_btn.setFont(_mono_font(7, bold=True))
        self._wake_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._wake_btn.setStyleSheet(_BTN_STYLE_DIM)
        self._wake_btn.clicked.connect(self._toggle_wake_word)
        col_ui.addWidget(self._wake_btn)

        self._wake_sleep_btn = QPushButton()
        self._wake_sleep_btn.setFixedHeight(28)
        self._wake_sleep_btn.setFont(_mono_font(7, bold=True))
        self._wake_sleep_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._wake_sleep_btn.clicked.connect(self._tap_wake_manual)
        self._wake_sleep_btn.hide()
        col_ui.addWidget(self._wake_sleep_btn)

        self._ptt_btn = QPushButton()
        self._ptt_btn.setFixedHeight(30)
        self._ptt_btn.setFont(_mono_font(7, bold=True))
        self._ptt_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._ptt_btn.clicked.connect(self._toggle_ptt)
        col_ui.addWidget(self._ptt_btn)
        self._refresh_talk_btns()

        self._hud_btn = QPushButton()
        self._hud_btn.setFixedHeight(30)
        self._hud_btn.setFont(_mono_font(7, bold=True))
        self._hud_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._hud_btn.clicked.connect(self._toggle_hud_style)
        col_ui.addWidget(self._hud_btn)
        self._refresh_hud_btn()

        audio_btn = QPushButton("🎧  AUDIO DEVICES")
        audio_btn.setFixedHeight(30)
        audio_btn.setFont(_mono_font(7, bold=True))
        audio_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        audio_btn.setStyleSheet(_BTN_STYLE_DIM)
        audio_btn.clicked.connect(self._open_audio_devices)
        col_ui.addWidget(audio_btn)

        plugin_btn = QPushButton("🧩  PLUGINS")
        plugin_btn.setFixedHeight(30)
        plugin_btn.setFont(_mono_font(7, bold=True))
        plugin_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        plugin_btn.setStyleSheet(_BTN_STYLE_DIM)
        plugin_btn.clicked.connect(self._open_plugin_manager)
        col_ui.addWidget(plugin_btn)

        settings_btn = QPushButton("⚙  PLUGIN SETTINGS")
        settings_btn.setFixedHeight(30)
        settings_btn.setFont(_mono_font(7, bold=True))
        settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        settings_btn.setStyleSheet(_BTN_STYLE_DIM)
        settings_btn.clicked.connect(self._open_plugin_settings)
        col_ui.addWidget(settings_btn)
        col_ui.addStretch()

        outer.addLayout(grid)

        # Bottom inline App Brightness control bar
        self._brightness_btn = QPushButton("☀  APP BRIGHTNESS")
        self._brightness_btn.setFixedHeight(28)
        self._brightness_btn.setFont(_mono_font(7, bold=True))
        self._brightness_btn.setCheckable(True)
        self._brightness_btn.setChecked(True)
        self._brightness_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._brightness_btn.setStyleSheet(_BTN_STYLE_PRI)

        self._brightness_panel = QFrame()
        self._brightness_panel.setStyleSheet(f"""
            QFrame {{
                background: rgba(10, 22, 34, 215);
                border: 1px solid {C.BORDER};
                border-radius: 8px;
            }}
        """)
        bp_lay = QHBoxLayout(self._brightness_panel)
        bp_lay.setContentsMargins(12, 6, 12, 6)
        bp_lay.setSpacing(10)
        bp_lbl = QLabel("☀  APP BRIGHTNESS")
        bp_lbl.setFont(_mono_font(7, bold=True))
        bp_lbl.setStyleSheet(f"color: {C.PRI}; background: transparent; border: none;")
        bp_lay.addWidget(bp_lbl)
        self._brightness_slider = QSlider(Qt.Orientation.Horizontal)
        self._brightness_slider.setRange(25, 125)
        init_br = getattr(self, "_app_brightness", self._load_app_brightness())
        self._brightness_slider.setValue(init_br)
        self._brightness_slider.setStyleSheet(f"""
            QSlider::groove:horizontal {{ background: {C.BAR_BG}; height: 6px; border-radius: 3px; }}
            QSlider::handle:horizontal {{ background: {C.PRI}; width: 14px; margin: -4px 0; border-radius: 7px; }}
            QSlider::sub-page:horizontal {{ background: {C.PRI_DIM}; border-radius: 3px; }}
        """)
        self._brightness_val_lbl = QLabel(f"{init_br}%")
        self._brightness_val_lbl.setFixedWidth(40)
        self._brightness_val_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._brightness_val_lbl.setFont(_mono_font(8, bold=True))
        self._brightness_val_lbl.setStyleSheet(f"color: {C.WHITE}; background: transparent; border: none;")
        self._brightness_slider.valueChanged.connect(lambda v: self._apply_app_brightness(v, save=True))
        bp_lay.addWidget(self._brightness_slider, stretch=1)
        bp_lay.addWidget(self._brightness_val_lbl)
        outer.addWidget(self._brightness_panel)

        w.adjustSize()
        return w

    def _load_app_brightness(self) -> int:
        try:
            from memory.config_manager import get_app_brightness
            return get_app_brightness()
        except Exception:
            return 100

    def _apply_app_brightness(self, level: int, save: bool = True) -> None:
        """Adjust only the ULTRAVIS app window brightness via a click-through tint overlay."""
        level = max(25, min(125, int(level)))
        self._app_brightness = level
        if hasattr(self, "_brightness_val_lbl") and self._brightness_val_lbl is not None:
            self._brightness_val_lbl.setText(f"{level}%")
        ov = getattr(self, "_brightness_overlay", None)
        if ov is not None:
            if level < 100:
                alpha = int((100 - level) / 75.0 * 195)
                ov.setStyleSheet(f"background-color: rgba(0, 0, 0, {alpha});")
                ov.setGeometry(self.rect())
                ov.show()
                ov.raise_()
            elif level > 100:
                alpha = int((level - 100) / 25.0 * 48)
                ov.setStyleSheet(f"background-color: rgba(255, 255, 255, {alpha});")
                ov.setGeometry(self.rect())
                ov.show()
                ov.raise_()
            else:
                ov.hide()
        if save:
            try:
                from memory.config_manager import save_app_brightness
                save_app_brightness(level)
            except Exception:
                pass

    def _open_change_gemini_model(self) -> None:
        """Open a dialog inside Settings to switch between Google Gemini models."""
        if hasattr(self, "_drawer_btn"):
            self._drawer_btn.setChecked(False)
        if hasattr(self, "_quick_drawer"):
            self._quick_drawer.hide()

        try:
            from memory.config_manager import (
                GEMINI_MODELS, get_gemini_model, save_gemini_model,
                get_gemini_live_model, save_gemini_live_model,
            )
        except Exception as e:
            self._log.append_log(f"ERR: Could not load Gemini model config: {e}")
            return

        dlg = QDialog(self)
        dlg.setWindowTitle("CHANGE GEMINI MODEL")
        dlg.setFixedWidth(480)
        dlg.setStyleSheet(f"""
            QDialog {{ background: {C.BG}; border: 1px solid {C.PRI}; }}
            QLabel {{ color: {C.TEXT}; background: transparent; }}
            QComboBox {{
                background: {C.DARK}; color: {C.WHITE};
                border: 1px solid {C.BORDER_B}; border-radius: 4px;
                padding: 5px 8px; font-family: 'Consolas', 'Courier New';
            }}
            QComboBox QAbstractItemView {{
                background: {C.DARK}; color: {C.WHITE};
                selection-background-color: {C.BORDER}; border: 1px solid {C.PRI};
            }}
            QPushButton {{
                background: {C.PRI_GHO}; color: {C.PRI};
                border: 1px solid {C.BORDER_B}; border-radius: 4px;
                padding: 6px 12px; font-weight: bold;
            }}
            QPushButton:hover {{ border-color: {C.PRI}; background: {C.BORDER}; }}
        """)

        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        title = QLabel("✦  CHANGE GEMINI MODEL")
        title.setFont(_display_font(12, bold=True, spacing=1.2))
        title.setStyleSheet(f"color: {C.WHITE};")
        lay.addWidget(title)

        cur_rest = get_gemini_model()
        cur_live = get_gemini_live_model().removeprefix("models/")

        info = QLabel(
            f"Current text/reasoning model: <b>{cur_rest}</b><br>"
            f"Current live voice model: <b>{cur_live}</b>"
        )
        info.setFont(_mono_font(8))
        info.setStyleSheet(f"color: {C.TEXT_DIM};")
        lay.addWidget(info)

        lbl = QLabel("Select or enter a Google Gemini model:")
        lbl.setFont(_mono_font(8, bold=True))
        lbl.setStyleSheet(f"color: {C.PRI};")
        lay.addWidget(lbl)

        combo = QComboBox()
        combo.setEditable(True)
        combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        seen: set[str] = set()
        for mid, desc in GEMINI_MODELS:
            combo.addItem(f"{mid}  —  {desc}", mid)
            seen.add(mid)
        if cur_rest and cur_rest not in seen:
            combo.addItem(cur_rest, cur_rest)
            seen.add(cur_rest)
        # Select current REST model
        idx = combo.findData(cur_rest)
        if idx >= 0:
            combo.setCurrentIndex(idx)
        else:
            combo.setCurrentText(cur_rest)
        lay.addWidget(combo)

        status_lbl = QLabel("Pick a model from the list or click 'Refresh from Google' for all models on your API key.")
        status_lbl.setWordWrap(True)
        status_lbl.setFont(_mono_font(7))
        status_lbl.setStyleSheet(f"color: {C.TEXT_DIM};")
        lay.addWidget(status_lbl)

        # Thread-safe signal bridge for Google model refresh
        class _RefreshBridge(QObject):
            done = pyqtSignal(list)
        bridge = _RefreshBridge(dlg)

        def _on_models_loaded(models: list):
            refresh_btn.setEnabled(True)
            refresh_btn.setText("↻  Refresh from Google")
            if not models:
                status_lbl.setText("Could not fetch models from Google (check API key / internet).")
                status_lbl.setStyleSheet(f"color: {C.RED};")
                return
            added = 0
            for m in models:
                if m not in seen:
                    combo.addItem(m, m)
                    seen.add(m)
                    added += 1
            status_lbl.setText(f"Loaded {len(models)} Gemini models from Google ({added} new added).")
            status_lbl.setStyleSheet(f"color: {C.GREEN};")

        bridge.done.connect(_on_models_loaded)

        def _do_refresh():
            refresh_btn.setEnabled(False)
            refresh_btn.setText("Loading...")
            status_lbl.setText("Fetching available Gemini models from Google...")
            status_lbl.setStyleSheet(f"color: {C.PRI};")

            def _worker():
                try:
                    from core.gemini import fetch_google_models
                    bridge.done.emit(fetch_google_models())
                except Exception:
                    bridge.done.emit([])

            threading.Thread(target=_worker, daemon=True).start()

        btn_row = QHBoxLayout()
        refresh_btn = QPushButton("↻  Refresh from Google")
        refresh_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        refresh_btn.clicked.connect(_do_refresh)
        btn_row.addWidget(refresh_btn)
        btn_row.addStretch()

        cancel_btn = QPushButton("CANCEL")
        cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cancel_btn.clicked.connect(dlg.reject)
        btn_row.addWidget(cancel_btn)

        save_btn = QPushButton("SAVE & APPLY")
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.setStyleSheet(
            f"background: rgba(0, 230, 153, 0.16); color: {C.GREEN}; "
            f"border: 1px solid {C.GREEN}; border-radius: 4px; padding: 6px 14px; font-weight: bold;"
        )

        def _apply():
            data = combo.currentData()
            raw_txt = combo.currentText().strip()
            # If user edited text manually and it doesn't match the combo item label, use raw text
            if data and raw_txt.startswith(str(data)):
                chosen = str(data).strip()
            else:
                chosen = raw_txt.split("—", 1)[0].strip()
            chosen = chosen.removeprefix("models/").strip()
            if not chosen:
                status_lbl.setText("Please select or enter a valid Gemini model name.")
                status_lbl.setStyleSheet(f"color: {C.RED};")
                return
            is_live = "live" in chosen.lower()
            if is_live:
                save_gemini_live_model(chosen)
            else:
                save_gemini_model(chosen)
            try:
                from core.gemini import clear_cooldowns
                clear_cooldowns()
            except Exception:
                pass
            cb = getattr(self, "on_gemini_model_change", None)
            if callable(cb):
                try:
                    cb(chosen, is_live)
                except Exception as e:
                    self._log.append_log(f"ERR: Failed to apply Gemini model: {e}")
            else:
                self._log.append_log(f"SYS: Gemini model saved: {chosen}")
            dlg.accept()

        save_btn.clicked.connect(_apply)
        btn_row.addWidget(save_btn)
        lay.addLayout(btn_row)
        dlg.exec()

    def _open_change_api_key(self) -> None:
        """Open a dialog inside Settings to replace the Gemini API key safely."""
        if hasattr(self, "_drawer_btn"):
            self._drawer_btn.setChecked(False)
        if hasattr(self, "_quick_drawer"):
            self._quick_drawer.hide()

        key_path = _base_dir() / "config" / "api_keys.json"
        dlg = QDialog(self)
        dlg.setWindowTitle("CHANGE GEMINI API KEY")
        dlg.setFixedWidth(440)
        dlg.setStyleSheet(f"""
            QDialog {{ background: {C.BG}; border: 1px solid {C.PRI}; }}
            QLabel {{ color: {C.TEXT}; background: transparent; }}
            QLineEdit {{
                background: {C.PANEL2}; color: {C.WHITE};
                border: 1px solid {C.BORDER_B}; border-radius: 6px; padding: 6px 10px;
            }}
            QPushButton {{
                background: {C.PANEL2}; color: {C.PRI};
                border: 1px solid {C.BORDER_B}; border-radius: 6px; padding: 6px 14px;
            }}
            QPushButton:hover {{ background: {C.PRI_GHO}; border-color: {C.PRI}; }}
        """)
        v = QVBoxLayout(dlg)
        v.setContentsMargins(16, 14, 16, 14)
        v.setSpacing(10)

        t = QLabel("🔑  CHANGE GEMINI API KEY")
        t.setFont(_display_font(11, bold=True, spacing=1.2))
        t.setStyleSheet(f"color: {C.WHITE};")
        v.addWidget(t)

        hint = QLabel("Enter a new Google AI Studio Gemini API key. All other settings, plugins, and memory stay untouched.")
        hint.setWordWrap(True)
        hint.setFont(_mono_font(7))
        hint.setStyleSheet(f"color: {C.TEXT_DIM};")
        v.addWidget(hint)

        inp = QLineEdit()
        inp.setEchoMode(QLineEdit.EchoMode.Password)
        inp.setPlaceholderText("Paste new AIza... Gemini API key")
        inp.setFont(_mono_font(9))
        v.addWidget(inp)

        status_lbl = QLabel("")
        status_lbl.setFont(_mono_font(7, bold=True))
        v.addWidget(status_lbl)

        row = QHBoxLayout()
        show_btn = QPushButton("SHOW")
        show_btn.setCheckable(True)
        show_btn.setFont(_mono_font(7, bold=True))
        show_btn.toggled.connect(
            lambda on: (inp.setEchoMode(QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password),
                        show_btn.setText("HIDE" if on else "SHOW"))
        )
        row.addWidget(show_btn)
        row.addStretch()

        cancel_btn = QPushButton("CANCEL")
        cancel_btn.setFont(_mono_font(8, bold=True))
        cancel_btn.clicked.connect(dlg.reject)
        row.addWidget(cancel_btn)

        save_btn = QPushButton("SAVE KEY")
        save_btn.setFont(_mono_font(8, bold=True))
        save_btn.setStyleSheet(f"background: {C.PRI_GHO}; color: {C.WHITE}; border: 1px solid {C.PRI}; border-radius: 6px; padding: 6px 14px;")

        def _do_save():
            new_key = inp.text().strip()
            if not new_key:
                status_lbl.setStyleSheet(f"color: {C.RED};")
                status_lbl.setText("Please enter a non-empty API key.")
                return
            try:
                key_path.parent.mkdir(parents=True, exist_ok=True)
                data = {}
                if key_path.is_file():
                    data = json.loads(key_path.read_text(encoding="utf-8"))
                data["gemini_api_key"] = new_key
                key_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
                try:
                    from core import gemini as _gem
                    _gem.api_key(refresh=True)
                except Exception:
                    pass
                self._log.append_log("SYS: Gemini API key updated — active immediately for new calls.")
                if hasattr(self, "_cyber_terminal"):
                    self._cyber_terminal.add_line("Gemini API key updated", C.GREEN, "SYS")
                dlg.accept()
            except Exception as e:
                status_lbl.setStyleSheet(f"color: {C.RED};")
                status_lbl.setText(f"Failed to save key: {e}")

        save_btn.clicked.connect(_do_save)
        row.addWidget(save_btn)
        v.addLayout(row)
        dlg.exec()

    def _toggle_drawer(self, checked: bool):
        if checked:
            self._refresh_wake_btns()   # resolve wake state on open (lazy)
            self._position_quick_drawer()
            self._quick_drawer.show()
            self._quick_drawer.raise_()
        else:
            self._quick_drawer.hide()

    def _position_quick_drawer(self):
        if not hasattr(self, '_quick_drawer'):
            return
        cw = self.centralWidget()
        _W = min(760, max(540, cw.width() - 60))
        self._quick_drawer.setFixedWidth(_W)
        self._quick_drawer.adjustSize()
        _H = min(cw.height() - 40, self._quick_drawer.sizeHint().height())
        x = max(12, (cw.width() - _W) // 2)
        y = max(12, (cw.height() - _H) // 2)
        self._quick_drawer.setGeometry(x, y, _W, _H)

    def set_gestures_enabled(self, enabled: bool) -> None:
        """Thread-safe entrypoint for voice AI tool actions/gesture_control.py."""
        self._gesture_enable_sig.emit(bool(enabled))

    def calibrate_gestures(self) -> None:
        """Thread-safe adaptive calibration trigger."""
        self._gesture_calibrate_sig.emit()

    def _on_gesture_calibrate(self) -> None:
        if self._gesture_tracker and self._gesture_tracker.is_running:
            self._gesture_tracker.calibrate()
            self.hud.show_gesture_feedback("◈ ADAPTIVE CALIBRATION STARTED")
            self._log.append_log("SYS: Gesture adaptive calibration started (slowly open & close hand).")

    def _on_gesture_desktop(self) -> None:
        _play_jarvis_hologram_sound()
        self.hud.show_gesture_feedback("◈ SHOW DESKTOP (OPEN+CLOSE ×1)")
        self._log.append_log("GESTURE: Open+Close hand (1×) → Show Main Desktop.")

    def _on_gesture_window_drag(self, title: str, dragging: bool) -> None:
        if dragging:
            self.hud.show_gesture_feedback(f"◈ DRAGGING: {title[:22]}")
            self._log.append_log(f"GESTURE: Pinch drag started → '{title}'.")
        else:
            self.hud.show_gesture_feedback("◈ WINDOW RELEASED")

    def _on_gesture_window_select(self, title: str) -> None:
        self.hud.show_gesture_feedback(f"◈ SELECTED: {title[:22]}")
        self._log.append_log(f"GESTURE: Window selected → '{title}' (pinch to drag it).")

    def _on_gesture_close_hud(self) -> None:
        _play_jarvis_hologram_sound()
        self.hud.show_gesture_feedback("◈ 2× OPEN+CLOSE → GESTURES & HUD CLOSED")
        self._log.append_log("GESTURE: Open+Close hand (2×) → Closing Live Gesture HUD & stopping gestures.")
        self._toggle_gestures(False)

    def _toggle_gestures(self, checked: bool = None):
        if checked is None:
            checked = getattr(self, '_gesture_btn', None) and self._gesture_btn.isChecked()
        if checked:
            if GestureTracker is None:
                self._log.append_log("ERR: Gesture Tracker not available (opencv missing).")
                if hasattr(self, '_gesture_btn'):
                    self._gesture_btn.setChecked(False)
                return
            if self._gesture_tracker and self._gesture_tracker.is_running:
                if self._gesture_hud is not None:
                    self._gesture_hud.show()
                    self._gesture_hud.raise_()
                return
            # -1 = let the tracker pick the first camera that gives a real
            # image (skips virtual cameras that only show noise).
            cam_idx = -1
            try:
                cfg = _read_full_config()
                if cfg.get("gesture_camera_index") is not None:
                    cam_idx = int(cfg.get("gesture_camera_index"))
            except Exception:
                pass

            # Create & show floating Live Gesture HUD
            if GestureHUDWindow is not None:
                if self._gesture_hud is None:
                    self._gesture_hud = GestureHUDWindow(None)
                    self._gesture_hud.close_requested.connect(lambda: self._toggle_gestures(False))
                    self._gesture_hud.calibrate_requested.connect(self._on_gesture_calibrate)
                    self._gesture_hud.pause_toggled.connect(
                        lambda p: self._gesture_tracker.set_paused(p) if self._gesture_tracker else None
                    )
                    self._gesture_hud.pc_control_toggled.connect(
                        lambda en: self._gesture_tracker.set_pc_control_enabled(en) if self._gesture_tracker else None
                    )
                self._gesture_hud.show()
                self._gesture_hud.raise_()

            hud_ref = self._gesture_hud
            self._gesture_tracker = GestureTracker(
                camera_index=cam_idx,
                on_swipe=lambda d: self._gesture_swipe_sig.emit(d),
                on_pan=lambda dx, dy: self._gesture_pan_sig.emit(dx, dy),
                on_finger_pointer=lambda x, y, act: self._finger_pointer_sig.emit(x, y, act),
                on_frame=(lambda fr: hud_ref.frame_received.emit(fr)) if hud_ref is not None else None,
                on_telemetry=(lambda data: hud_ref.telemetry_received.emit(data)) if hud_ref is not None else None,
                on_close_hud=lambda: self._gesture_close_hud_sig.emit(),
                on_desktop_toggle=lambda: self._gesture_desktop_sig.emit(),
                on_window_drag=lambda t, d: self._gesture_drag_sig.emit(t, d),
                on_window_select=lambda t: self._gesture_select_sig.emit(t),
                enable_pc_control=True,
            )
            if hud_ref is not None:
                try:
                    self._gesture_tracker.set_excluded_hwnd(int(hud_ref.winId()))
                except Exception:
                    pass
            # The main ULTRAVIS window is NOT excluded: the user wants to drag
            # it with the pinch gesture too.

            if self._gesture_tracker.start():
                self.hud.show_gesture_feedback("◈ ADAPTIVE GESTURES & LIVE HUD ACTIVE")
                self._log.append_log(
                    "SYS: Adaptive Gestures & Live HUD ON "
                    "(Pinch: Drag Window | Open+Close ×1: Desktop | Open+Close ×2: Close HUD)."
                )
                if hasattr(self, '_gesture_btn'):
                    self._gesture_btn.setChecked(True)
                    self._gesture_btn.setText("GESTURES: ON")
            else:
                self._gesture_tracker = None
                if self._gesture_hud is not None:
                    self._gesture_hud.hide()
                self._log.append_log("ERR: Failed to open camera for gesture tracking.")
                if hasattr(self, '_gesture_btn'):
                    self._gesture_btn.setChecked(False)
                    self._gesture_btn.setText("GESTURES: OFF")
        else:
            if self._gesture_tracker:
                self._gesture_tracker.stop()
                self._gesture_tracker = None
            if self._gesture_hud is not None:
                try:
                    self._gesture_hud.hide()
                except Exception:
                    pass
            self.hud.show_gesture_feedback("◈ GESTURE TRACKING & HUD OFF")
            self._log.append_log("SYS: Gesture Tracking & Live HUD stopped.")
            if hasattr(self, '_gesture_btn'):
                self._gesture_btn.setChecked(False)
                self._gesture_btn.setText("GESTURES: OFF")
        if getattr(self, "_live_hud_dock", None) is not None:
            self._live_hud_dock.set_state(
                bool(self._gesture_tracker and self._gesture_tracker.is_running))

    _THEME_PALETTES = [
        ("#38bdf8", "ULTRAVIS BLUE"),
        ("#ff3355", "REACTOR CRIMSON"),
        ("#ffaa00", "ULTRAVIS GOLD"),
        ("#00ff88", "MATRIX EMERALD"),
        ("#a855f7", "CYBER VIOLET"),
        ("#38bdf8", "STARK BLUE"),
    ]

    def _on_gesture_swipe(self, direction: str):
        """
        Hand swipe ONLY switches between the TWO HUD modes:
        1. JARVIS 3D Holographic Face Avatar ('face')
        2. Ultron Arc Reactor Core ('core')
        No theme colors and no news hijacking.
        """
        direction = (direction or "").lower()
        current = getattr(self.hud, 'hud_style', 'face')

        if direction == "left":
            new_style = "core"
        elif direction == "right":
            new_style = "face"
        else:
            new_style = "core" if current == "face" else "face"

        self.hud.hud_style = new_style
        self.hud.update()
        if hasattr(self, '_refresh_hud_btn'):
            self._refresh_hud_btn()
        _play_jarvis_hologram_sound()

        if new_style == "core":
            self.hud.glance(-1.0, 0.0, hold=0.6)
            self.hud.show_gesture_feedback("◈ HUD: ULTRON ARC REACTOR ⚡")
            self._log.append_log("HUD: Switched to Ultron Arc Reactor via Hand Swipe.")
        else:
            self.hud.glance(1.0, 0.0, hold=0.6)
            self.hud.show_gesture_feedback("◈ HUD: JARVIS 3D FACE AVATAR 👤")
            self._log.append_log("HUD: Switched to JARVIS 3D Hologram Face via Hand Swipe.")

        try:
            from memory.config_manager import save_hud_style
            save_hud_style(new_style)
        except Exception:
            pass

    def _on_gesture_zoom(self, scale: float):
        pass

    def _on_gesture_pan(self, dx: float, dy: float):
        self.hud.glance(dx * 0.85, -dy * 0.85, hold=0.35)

    def _build_input_row(self) -> QHBoxLayout:
        row = QHBoxLayout(); row.setSpacing(5)
        self._input = QLineEdit()
        self._input.setPlaceholderText("Type a command or question…")
        self._input.setFont(QFont("Courier New", 9))
        self._input.setFixedHeight(30)
        self._input.setStyleSheet(f"""
            QLineEdit {{
                background: {C.PANEL2}; color: {C.WHITE};
                border: 1px solid {C.BORDER_A}; border-radius: 3px; padding: 3px 7px;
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
                background: {C.PANEL2}; color: {C.PRI};
                border: 1px solid {C.BORDER_A}; border-radius: 3px;
            }}
            QPushButton:hover {{ background: {C.PRI_GHO}; border: 1px solid {C.PRI}; }}
        """)
        send.clicked.connect(self._send)
        row.addWidget(send)
        return row

    def _build_content_panel(self) -> QWidget:
        """
        Collapsible holographic glassmorphic news & briefing carousel panel.
        Contains inside-border navigation arrows (◀ / ▶) and prominent close cross (✕).
        """
        w = QWidget()
        w.setObjectName("ContentPanel")
        w.setStyleSheet(f"""
            QWidget#ContentPanel {{
                background: {C.PANEL};
                border-top: 2px solid {C.PRI_DIM};
                border-bottom: 1px solid {C.BORDER_B};
            }}
        """)
        w.hide()

        lay = QVBoxLayout(w)
        lay.setContentsMargins(10, 6, 10, 8)
        lay.setSpacing(4)

        # ── header row ───────────────────────────────────────────────────────
        hdr = QHBoxLayout(); hdr.setSpacing(8)

        dot = QLabel("◈")
        dot.setFont(QFont("Courier New", 10, QFont.Weight.Bold))
        dot.setStyleSheet(f"color: {C.PRI}; background: transparent;")
        hdr.addWidget(dot)

        self._content_title_lbl = QLabel("NEWS & BRIEFINGS")
        self._content_title_lbl.setFont(QFont("Courier New", 8, QFont.Weight.Bold))
        self._content_title_lbl.setStyleSheet(
            f"color: {C.PRI}; background: transparent; letter-spacing: 1px;"
        )
        hdr.addWidget(self._content_title_lbl)

        hdr.addStretch()

        # Carousel Page Indicator
        self._carousel_counter_lbl = QLabel("[ 1 / 1 ]")
        self._carousel_counter_lbl.setFont(QFont("Courier New", 8, QFont.Weight.Bold))
        self._carousel_counter_lbl.setStyleSheet(f"color: {C.PRI}; background: transparent;")
        hdr.addWidget(self._carousel_counter_lbl)

        self._content_ts_lbl = QLabel("")
        self._content_ts_lbl.setFont(QFont("Courier New", 7))
        self._content_ts_lbl.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
        hdr.addWidget(self._content_ts_lbl)

        # Prominent Close Cross Button
        self._content_close_btn = QPushButton("✕")
        self._content_close_btn.setFont(QFont("Courier New", 10, QFont.Weight.Bold))
        self._content_close_btn.setFixedSize(22, 22)
        self._content_close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._content_close_btn.setToolTip("Close News Panel (or Swipe Down)")
        self._content_close_btn.setStyleSheet(f"""
            QPushButton {{
                background: transparent; color: {C.TEXT_DIM};
                border: 1px solid {C.BORDER}; border-radius: 3px;
            }}
            QPushButton:hover {{ color: {C.RED}; border-color: {C.RED}; background: rgba(255, 51, 85, 0.15); }}
        """)
        self._content_close_btn.clicked.connect(self._close_content_panel)
        hdr.addWidget(self._content_close_btn)
        lay.addLayout(hdr)

        # ── body row with inside-border navigation arrows ────────────────────
        body_row = QHBoxLayout(); body_row.setSpacing(6)

        # Inside Left Border Arrow (◀ PREV)
        self._nav_left_btn = QPushButton("◀")
        self._nav_left_btn.setFixedWidth(28)
        self._nav_left_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self._nav_left_btn.setFont(QFont("Courier New", 12, QFont.Weight.Bold))
        self._nav_left_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._nav_left_btn.setToolTip("Previous News (or Swipe Right)")
        self._nav_left_btn.setStyleSheet(f"""
            QPushButton {{
                background: rgba(0, 13, 20, 0.80); color: {C.PRI};
                border: 1px solid {C.BORDER}; border-radius: 4px;
            }}
            QPushButton:hover {{
                color: {C.WHITE}; border-color: {C.PRI}; background: {C.PRI_GHO};
            }}
        """)
        self._nav_left_btn.clicked.connect(self._prev_news_item)
        body_row.addWidget(self._nav_left_btn)

        # Middle Text Display Area (Transparent / Glassmorphic)
        self._content_display = QTextEdit()
        self._content_display.setReadOnly(True)
        self._content_display.setFont(QFont("Courier New", 9))
        self._content_display.setMinimumHeight(70)
        self._content_display.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self._content_display.setStyleSheet(f"""
            QTextEdit {{
                background: {C.DARK};
                color: {C.TEXT};
                border: 1px solid {C.BORDER};
                border-radius: 4px;
                padding: 6px 10px;
                selection-background-color: {C.PRI_GHO};
            }}
            QScrollBar:vertical {{
                background: {C.BG}; width: 6px; border: none;
            }}
            QScrollBar::handle:vertical {{
                background: {C.BORDER_B}; border-radius: 3px; min-height: 16px;
            }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
                height: 0; border: none;
            }}
        """)
        body_row.addWidget(self._content_display)

        # Inside Right Border Arrow (NEXT ▶)
        self._nav_right_btn = QPushButton("▶")
        self._nav_right_btn.setFixedWidth(28)
        self._nav_right_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self._nav_right_btn.setFont(QFont("Courier New", 12, QFont.Weight.Bold))
        self._nav_right_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._nav_right_btn.setToolTip("Next News (or Swipe Left)")
        self._nav_right_btn.setStyleSheet(f"""
            QPushButton {{
                background: rgba(0, 13, 20, 0.80); color: {C.PRI};
                border: 1px solid {C.BORDER}; border-radius: 4px;
            }}
            QPushButton:hover {{
                color: {C.WHITE}; border-color: {C.PRI}; background: {C.PRI_GHO};
            }}
        """)
        self._nav_right_btn.clicked.connect(self._next_news_item)
        body_row.addWidget(self._nav_right_btn)

        lay.addLayout(body_row)
        return w

    def _show_content(self, title: str, text: str):
        """Slot — runs on Qt main thread. Updates and displays news carousel with sci-fi sound."""
        import time as _time
        _play_jarvis_hologram_sound()
        self.hud.glance(0.0, -0.85, hold=1.3)
        self._content_title_lbl.setText(title.upper()[:48])
        self._content_ts_lbl.setText(_time.strftime("%H:%M:%S"))

        raw = (text or "").strip()
        items = []
        # Parse by numbered items, bullets, or paragraphs
        parts = re.split(r'\n\s*(?:(?:\d+[\.\)]|\-|\*|•|##+)\s+)', raw)
        if len(parts) > 1:
            for p in parts:
                p_str = p.strip()
                if p_str:
                    items.append(p_str)
        else:
            paragraphs = [p.strip() for p in raw.split("\n\n") if p.strip()]
            if len(paragraphs) > 1:
                items = paragraphs
            else:
                items = [raw] if raw else ["No news items received."]

        self._news_items = items
        self._current_news_idx = 0
        self._update_news_card()

        # Spawn floating rectangular news widgets on left & right of HUD with arrows
        structured_cards = []
        for i, it in enumerate(items[:6]):
            lines = [l.strip(" #*-•") for l in it.strip().splitlines() if l.strip()]
            t = lines[0] if lines else f"News #{i+1}"
            b = it.strip()
            structured_cards.append({"title": t, "body": b})
        self.hud.set_floating_news(structured_cards)

        first_show = not self._content_panel.isVisible()
        self._content_panel.show()
        self._content_panel.raise_()
        if first_show:
            total = self._center_split.height()
            self._center_split.setSizes([max(total - 230, 120), 230])

    def _on_floating_card_clicked(self, card: dict):
        title = card.get("title", "NEWS")
        body = card.get("body", "")
        self._content_title_lbl.setText(title.upper()[:48])
        self._content_display.setPlainText(body)
        self._content_panel.show()
        self._content_panel.raise_()
        self.hud.show_gesture_feedback(f"◈ OPENED: {title[:18]} ↗")
        self.hud.glance(0.0, -0.6, hold=1.0)


    def _update_news_card(self):
        if not hasattr(self, '_news_items') or not self._news_items:
            self._content_display.setPlainText("")
            if hasattr(self, '_carousel_counter_lbl'):
                self._carousel_counter_lbl.setText("[ 0 / 0 ]")
            return
        total = len(self._news_items)
        idx = max(0, min(total - 1, self._current_news_idx))
        self._current_news_idx = idx
        if hasattr(self, '_carousel_counter_lbl'):
            self._carousel_counter_lbl.setText(f"[ {idx + 1} / {total} ]")
        item_text = self._news_items[idx]
        self._content_display.setPlainText(item_text)
        self._content_display.moveCursor(self._content_display.textCursor().MoveOperation.Start)

    def _next_news_item(self):
        if hasattr(self, '_news_items') and len(self._news_items) > 1:
            self._current_news_idx = (self._current_news_idx + 1) % len(self._news_items)
            self._update_news_card()
            _play_jarvis_hologram_sound()
            self.hud.show_gesture_feedback(f"◈ NEWS [{self._current_news_idx + 1}/{len(self._news_items)}] ▶")
            self.hud.glance(1.0, -0.4, hold=0.5)

    def _prev_news_item(self):
        if hasattr(self, '_news_items') and len(self._news_items) > 1:
            self._current_news_idx = (self._current_news_idx - 1) % len(self._news_items)
            self._update_news_card()
            _play_jarvis_hologram_sound()
            self.hud.show_gesture_feedback(f"◈ NEWS [{self._current_news_idx + 1}/{len(self._news_items)}] ◀")
            self.hud.glance(-1.0, -0.4, hold=0.5)

    def _on_escape_pressed(self):
        if hasattr(self, '_fullscreen_news_modal') and self._fullscreen_news_modal.isVisible():
            self._fullscreen_news_modal.hide_modal()
            return
        if hasattr(self, '_content_panel') and self._content_panel.isVisible():
            self._close_content_panel()
            return
        self._do_interrupt()

    def _open_fullscreen_news(self, card: dict):
        title = card.get("title", "INTELLIGENCE BRIEFING")
        body = card.get("body", "")
        idx = 1
        total = 1
        if hasattr(self, '_news_items') and self._news_items:
            total = len(self._news_items)
            for i, it in enumerate(self._news_items):
                if title.lower() in it.lower() or it.lower() in title.lower():
                    idx = i + 1
                    break
        cw = self.centralWidget()
        self._fullscreen_news_modal.setGeometry(12, 12, cw.width() - 24, cw.height() - 24)
        self._fullscreen_news_modal.show_article(title, body, idx, total)
        self.hud.glance(0.0, -0.6, hold=1.2)

    def _next_fullscreen_news(self):
        if hasattr(self, '_news_items') and len(self._news_items) > 1:
            self._current_news_idx = (self._current_news_idx + 1) % len(self._news_items)
            self._update_news_card()
            item_text = self._news_items[self._current_news_idx]
            lines = [l.strip(" #*-•") for l in item_text.splitlines() if l.strip()]
            t = lines[0] if lines else f"News #{self._current_news_idx+1}"
            self._fullscreen_news_modal.show_article(t, item_text, self._current_news_idx + 1, len(self._news_items))
            _play_jarvis_transition_sound()

    def _prev_fullscreen_news(self):
        if hasattr(self, '_news_items') and len(self._news_items) > 1:
            self._current_news_idx = (self._current_news_idx - 1) % len(self._news_items)
            self._update_news_card()
            item_text = self._news_items[self._current_news_idx]
            lines = [l.strip(" #*-•") for l in item_text.splitlines() if l.strip()]
            t = lines[0] if lines else f"News #{self._current_news_idx+1}"
            self._fullscreen_news_modal.show_article(t, item_text, self._current_news_idx + 1, len(self._news_items))
            _play_jarvis_transition_sound()

    def _handle_news_cmd(self, action: str, index: int = 0):
        if action == "close":
            self.close_all_news()
        elif action == "open":
            self.open_news_fullscreen(index)

    def close_all_news(self):
        self.floating_news = [] if hasattr(self, 'floating_news') else []
        self.hud.floating_news = []
        if hasattr(self, '_fullscreen_news_modal'):
            self._fullscreen_news_modal.hide_modal()
        if hasattr(self, '_content_panel'):
            self._content_panel.hide()
        _play_jarvis_hologram_sound()
        self.hud.show_gesture_feedback("◈ ALL NEWS CLOSED ✕")
        self.hud.update()

    def open_news_fullscreen(self, index: int = 0) -> bool:
        if not hasattr(self, '_news_items') or not self._news_items:
            return False
        idx = max(0, min(len(self._news_items) - 1, index))
        self._current_news_idx = idx
        item_text = self._news_items[idx]
        lines = [l.strip(" #*-•") for l in item_text.splitlines() if l.strip()]
        title = lines[0] if lines else f"News #{idx+1}"
        cw = self.centralWidget()
        self._fullscreen_news_modal.setGeometry(12, 12, cw.width() - 24, cw.height() - 24)
        self._fullscreen_news_modal.show_article(title, item_text, idx + 1, len(self._news_items))
        _play_jarvis_transition_sound()
        self.hud.show_gesture_feedback(f"◈ FULLSCREEN: {title[:16]} 📂")
        self.hud.glance(0.0, -0.6, hold=1.2)
        return True

    def _close_content_panel(self):
        if hasattr(self, '_content_panel'):
            self._content_panel.hide()
            self.hud.show_gesture_feedback("◈ NEWS CLOSED ✕")


    # ── document review ──────────────────────────────────────────────────────
    # Rendered as rich text into the content panel that already exists, rather
    # than into a panel of its own. A review is read, not clicked, so QTextEdit
    # gives scrolling, selection and copy for nothing, and the HUD gains no
    # widget it has to lay out. Severity decides colour and order here because
    # that is presentation; the plugin supplies no styling and knows no palette,
    # which is also what lets a re-theme repaint a review correctly.

    # Severity is marked by a symbol and a colour, not by a word. The findings
    # themselves are in the user's language, and "[SERIOUS]" sitting inside a
    # Turkish sentence is the kind of seam this project tries not to have —
    # while translating the tag would mean a table per language, which is worse.
    # A shape carries it in every language, and shape plus colour still reads
    # for someone who cannot separate red from amber. What the marks mean
    # arrives the way everything else does: JARVIS says it out loud.
    _REVIEW_MARKS = {"serious": ("RED", "▲"), "caution": ("ACC2", "●"), "note": ("PRI_DIM", "·")}

    @staticmethod
    def _esc(s) -> str:
        return (str(s or "").replace("&", "&amp;").replace("<", "&lt;")
                .replace(">", "&gt;").replace("\n", "<br>"))

    def _show_review(self, title: str, summary: str, findings, unclear):
        """Slot — Qt main thread. Lays a document review into the content panel."""
        e = self._esc
        parts = [f'<div style="color:{C.TEXT}; font-family:Courier New;">']

        if summary:
            parts.append(
                f'<div style="color:{C.WHITE}; border-left:2px solid {C.PRI};'
                f' padding-left:8px; margin-bottom:10px;">{e(summary)}</div>')

        for f in (findings or []):
            key, mark = self._REVIEW_MARKS.get(f.get("severity"), ("PRI_DIM", "·"))
            colour = getattr(C, key)
            parts.append(f'<div style="margin-bottom:11px;">')
            parts.append(
                f'<span style="color:{colour}; font-weight:bold;">{mark}</span> '
                f'<span style="color:{C.WHITE}; font-weight:bold;">'
                f'{e(f.get("heading"))}</span>')
            if f.get("detail"):
                parts.append(f'<div style="margin-left:12px;">{e(f["detail"])}</div>')
            if f.get("quote"):
                # The document's own wording, visually separated from the
                # explanation so the two are never mistaken for each other.
                parts.append(
                    f'<div style="margin-left:12px; color:{C.TEXT_DIM};'
                    f' border-left:1px solid {C.BORDER}; padding-left:7px;">'
                    f'&ldquo;{e(f["quote"])}&rdquo;</div>')
            if f.get("suggestion"):
                parts.append(
                    f'<div style="margin-left:12px; color:{C.PRI};">'
                    f'&rarr; {e(f["suggestion"])}</div>')
            parts.append('</div>')

        if unclear:
            parts.append(
                f'<div style="margin-top:6px; border-top:1px solid {C.BORDER};'
                f' padding-top:7px; color:{C.TEXT_MED};">'
                'The document does not settle:</div>')
            for u in unclear:
                parts.append(
                    f'<div style="margin-left:12px; color:{C.TEXT_MED};">'
                    f'&middot; {e(u)}</div>')
        parts.append('</div>')

        import time as _time
        self.hud.glance(0.0, -0.85, hold=1.3)
        # Left as written, not upper-cased. The other content-panel titles are
        # the app's own English labels, but this one is the document's name in
        # the user's language, and str.upper() applies English casing rules to
        # it: Turkish "Sözleşmesi" comes back "SÖZLEŞMESI", having lost the
        # dotted capital İ. Python has no locale-aware upper to reach for, and
        # imposing one language's rules on all of them is the bug, not the fix.
        self._content_title_lbl.setText((title or "Document")[:48])
        self._content_ts_lbl.setText(_time.strftime("%H:%M:%S"))
        self._content_display.setHtml("".join(parts))
        self._content_display.moveCursor(
            self._content_display.textCursor().MoveOperation.Start)
        first_show = not self._content_panel.isVisible()
        self._content_panel.show()
        if first_show:
            total = self._center_split.height()
            self._center_split.setSizes([max(total - 260, 120), 260, 0])

    # ── quiz panel ───────────────────────────────────────────────────────────
    # An interactive twin of the content panel. The plugin only ever hands over
    # questions; everything about asking, marking and reporting happens here,
    # and the finished result is pushed back into the conversation the same way
    # a dropped file is — as a message JARVIS reads and responds to. That keeps
    # the tool call short (it returns the moment the board is up) and leaves the
    # talking to the assistant, in the user's own language.

    def _quiz_btn(self, text: str, primary: bool = False) -> QPushButton:
        b = QPushButton(text)
        b.setFont(QFont("Courier New", 8))
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setMinimumHeight(24)
        edge = C.BORDER_B if primary else C.BORDER
        col = C.PRI if primary else C.TEXT_MED
        b.setStyleSheet(f"""
            QPushButton {{
                background: {C.PANEL2}; color: {col};
                border: 1px solid {edge}; border-radius: 2px;
                padding: 3px 9px; text-align: left;
            }}
            QPushButton:hover {{ color: {C.WHITE}; border-color: {C.PRI_DIM}; }}
            QPushButton:disabled {{ color: {C.TEXT_DIM}; border-color: {C.BORDER}; }}
        """)
        return b

    def _build_quiz_panel(self) -> QWidget:
        w = QWidget()
        w.setObjectName("QuizPanel")
        w.setStyleSheet(f"""
            QWidget#QuizPanel {{
                background: {C.PANEL};
                border-top: 1px solid {C.BORDER_B};
            }}
        """)
        w.hide()

        lay = QVBoxLayout(w)
        lay.setContentsMargins(12, 7, 12, 8)
        lay.setSpacing(6)

        hdr = QHBoxLayout(); hdr.setSpacing(6)
        dot = QLabel("◈")
        dot.setFont(QFont("Courier New", 9, QFont.Weight.Bold))
        dot.setStyleSheet(f"color: {C.PRI}; background: transparent;")
        hdr.addWidget(dot)

        self._quiz_title_lbl = QLabel("QUIZ")
        self._quiz_title_lbl.setFont(QFont("Courier New", 8, QFont.Weight.Bold))
        self._quiz_title_lbl.setStyleSheet(
            f"color: {C.PRI}; background: transparent; letter-spacing: 1px;")
        hdr.addWidget(self._quiz_title_lbl)
        hdr.addStretch()

        self._quiz_count_lbl = QLabel("")
        self._quiz_count_lbl.setFont(QFont("Courier New", 7))
        self._quiz_count_lbl.setStyleSheet(f"color: {C.TEXT_DIM}; background: transparent;")
        hdr.addWidget(self._quiz_count_lbl)

        quit_btn = QPushButton("DISMISS  ✕")
        quit_btn.setFont(QFont("Courier New", 7))
        quit_btn.setFixedHeight(18)
        quit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        quit_btn.setStyleSheet(f"""
            QPushButton {{
                background: transparent; color: {C.TEXT_DIM};
                border: 1px solid {C.BORDER}; border-radius: 2px; padding: 0 5px;
            }}
            QPushButton:hover {{ color: {C.TEXT}; border-color: {C.BORDER_B}; }}
        """)
        quit_btn.clicked.connect(self._hide_quiz)
        hdr.addWidget(quit_btn)
        lay.addLayout(hdr)

        rule = QFrame(); rule.setFixedHeight(1)
        rule.setStyleSheet(f"background: {C.BORDER};")
        lay.addWidget(rule)

        self._quiz_q_lbl = QLabel("")
        self._quiz_q_lbl.setWordWrap(True)
        self._quiz_q_lbl.setFont(QFont("Courier New", 9))
        self._quiz_q_lbl.setStyleSheet(f"color: {C.WHITE}; background: transparent;")
        lay.addWidget(self._quiz_q_lbl)

        self._quiz_answers = QWidget()
        self._quiz_answers.setStyleSheet("background: transparent;")
        self._quiz_answers_lay = QVBoxLayout(self._quiz_answers)
        self._quiz_answers_lay.setContentsMargins(0, 2, 0, 0)
        self._quiz_answers_lay.setSpacing(4)
        lay.addWidget(self._quiz_answers)

        self._quiz_note_lbl = QLabel("")
        self._quiz_note_lbl.setWordWrap(True)
        self._quiz_note_lbl.setFont(QFont("Courier New", 8))
        self._quiz_note_lbl.setStyleSheet(f"color: {C.TEXT_MED}; background: transparent;")
        self._quiz_note_lbl.hide()
        lay.addWidget(self._quiz_note_lbl)

        foot = QHBoxLayout()
        foot.addStretch()
        self._quiz_next_btn = self._quiz_btn("NEXT  →", primary=True)
        self._quiz_next_btn.setFixedWidth(110)
        self._quiz_next_btn.clicked.connect(self._quiz_next)
        self._quiz_next_btn.hide()
        foot.addWidget(self._quiz_next_btn)
        lay.addLayout(foot)

        self._quiz = None
        return w

    def _show_quiz(self, topic: str, questions, grader=None):
        """Slot — Qt main thread. Puts a fresh quiz on the board."""
        if not questions:
            return
        self._quiz = {
            "topic": topic or "",
            "questions": list(questions),
            "grader": grader,
            "i": 0,
            "results": [],
            "answered": False,
        }
        self._quiz_title_lbl.setText((topic or "quiz").upper()[:48])
        self.hud.glance(0.0, -0.85, hold=1.3)
        first_show = not self._quiz_panel.isVisible()
        self._quiz_panel.show()
        if first_show:
            total = self._center_split.height()
            self._center_split.setSizes([max(total - 250, 120), 0, 250])
        self._quiz_render()

    def _hide_quiz(self):
        self._quiz = None
        self._quiz_panel.hide()

    def _quiz_clear_answers(self):
        while self._quiz_answers_lay.count():
            item = self._quiz_answers_lay.takeAt(0)
            child = item.widget()
            if child is not None:
                child.setParent(None)
                child.deleteLater()

    def _quiz_render(self):
        q = self._quiz["questions"][self._quiz["i"]]
        n, total = self._quiz["i"] + 1, len(self._quiz["questions"])
        self._quiz_count_lbl.setText(f"{n} / {total}")
        self._quiz_q_lbl.setText(q.get("question", ""))
        self._quiz_note_lbl.hide()
        self._quiz_next_btn.hide()
        self._quiz["answered"] = False
        self._quiz_clear_answers()

        opts = q.get("options") or []
        if opts:
            for text in opts:
                b = self._quiz_btn("   " + text)
                b.clicked.connect(lambda _=False, t=text: self._quiz_submit(t))
                self._quiz_answers_lay.addWidget(b)
        else:
            row = QWidget(); row.setStyleSheet("background: transparent;")
            h = QHBoxLayout(row); h.setContentsMargins(0, 0, 0, 0); h.setSpacing(6)
            field = QLineEdit()
            field.setFont(QFont("Courier New", 9))
            field.setPlaceholderText("your answer")
            field.setStyleSheet(f"""
                QLineEdit {{
                    background: {C.PANEL2}; color: {C.WHITE};
                    border: 1px solid {C.BORDER}; border-radius: 2px; padding: 4px 7px;
                }}
                QLineEdit:focus {{ border-color: {C.PRI_DIM}; }}
            """)
            send = self._quiz_btn("ANSWER", primary=True)
            send.setFixedWidth(90)
            field.returnPressed.connect(lambda: self._quiz_submit(field.text()))
            send.clicked.connect(lambda: self._quiz_submit(field.text()))
            h.addWidget(field, stretch=1)
            h.addWidget(send)
            self._quiz_answers_lay.addWidget(row)
            field.setFocus()

    def _quiz_submit(self, given: str):
        if self._quiz is None or self._quiz["answered"]:
            return
        self._quiz["answered"] = True
        q = self._quiz["questions"][self._quiz["i"]]
        grader = self._quiz.get("grader")
        verdict = None
        if callable(grader):
            try:
                verdict = grader(q, given)
            except Exception:
                verdict = None
        self._quiz["results"].append({
            "question": q.get("question", ""),
            "type": q.get("type", ""),
            "given": str(given or "").strip(),
            "answer": q.get("answer", ""),
            "correct": verdict,
        })

        for i in range(self._quiz_answers_lay.count()):
            wdg = self._quiz_answers_lay.itemAt(i).widget()
            if wdg is not None:
                wdg.setEnabled(False)

        if verdict is True:
            mark, colour = "✓  correct", C.GREEN
        elif verdict is False:
            mark, colour = "✕  " + str(q.get("answer", "")), C.RED
        else:
            # Open answers and near-miss gap-fills are JARVIS's to judge. Saying
            # so is honest; marking it wrong here would be a guess.
            mark, colour = "…  noted — I'll go over this one with you", C.ACC2
        note = q.get("note") or ""
        self._quiz_note_lbl.setText(mark + (("\n" + note) if note else ""))
        self._quiz_note_lbl.setStyleSheet(f"color: {colour}; background: transparent;")
        self._quiz_note_lbl.show()

        last = self._quiz["i"] >= len(self._quiz["questions"]) - 1
        self._quiz_next_btn.setText("FINISH  →" if last else "NEXT  →")
        self._quiz_next_btn.show()
        self._quiz_next_btn.setFocus()

    def _quiz_next(self):
        if self._quiz is None:
            return
        if self._quiz["i"] >= len(self._quiz["questions"]) - 1:
            self._quiz_finish()
        else:
            self._quiz["i"] += 1
            self._quiz_render()

    def _quiz_finish(self):
        if self._quiz is None:
            return
        topic = self._quiz["topic"]
        results = self._quiz["results"]
        right = sum(1 for r in results if r["correct"] is True)
        unsure = sum(1 for r in results if r["correct"] is None)
        total = len(results)
        self._quiz_panel.hide()
        self._quiz = None

        self._log.append_log(f"QUIZ: {topic or 'quiz'} — {right}/{total} correct")

        # Hand it back to JARVIS as a message, not as a tool return: the tool
        # call ended minutes ago. This is the same channel a dropped file uses.
        lines = [f"[QUIZ_DONE] topic={topic or 'general'} | "
                 f"auto-marked {right}/{total} correct"
                 + (f", {unsure} still need your marking" if unsure else "")]
        for i, r in enumerate(results, 1):
            state = ("correct" if r["correct"] is True
                     else "wrong" if r["correct"] is False else "NEEDS MARKING")
            lines.append(
                f"{i}. [{r['type']}] {r['question']} | they answered: "
                f"{r['given'] or '(blank)'} | expected: {r['answer']} | {state}")
        lines.append(
            "Mark every question flagged NEEDS MARKING yourself — accept an answer "
            "that means the same thing. Then tell them how they did in their own "
            "language: the score, what they got wrong and why, in a couple of "
            "sentences. Offer another round only if it fits. "
            "Remember something only if it would still matter next week — that they "
            "are working through a subject, or keep missing the same thing. A score "
            "from one session is not worth a memory, and a memory per quiz would "
            "bury the things that are.")
        msg = "\n".join(lines)
        if self.on_text_command:
            threading.Thread(target=self.on_text_command, args=(msg,), daemon=True).start()

    def _build_footer(self) -> QWidget:
        w = QWidget()
        w.setFixedHeight(24)
        w.setStyleSheet(f"background: {C.DARK}; border-top: 1px solid {C.BORDER};")
        lay = QHBoxLayout(w); lay.setContentsMargins(14, 0, 14, 0); lay.setSpacing(8)

        def _fl(txt, color=C.TEXT_DIM):
            l = QLabel(txt); l.setFont(_mono_font(7))
            l.setStyleSheet(f"color: {color}; background: transparent;")
            return l

        lay.addWidget(_fl("[F4] Mute  ·  [Ctrl+B] Listen  ·  [Esc] Interrupt  ·  [F11] Fullscreen"))

        meta = _read_build_meta()
        if meta:
            ver = meta.get("version") or ""
            sha = (meta.get("commit_sha") or "")[:7]
            tag = f"BUILD v{ver}" + (f" ({sha})" if sha else "")
            lay.addSpacing(8)
            lay.addWidget(_fl(tag, C.PRI_DIM))

        lay.addStretch()

        by_lbl = QLabel(f'<a href="https://www.instagram.com/prikshit_anand/" style="color: {C.TEXT_MED}; text-decoration: none;">@prikshit_anand ↗</a>')
        by_lbl.setFont(_mono_font(7))
        by_lbl.setOpenExternalLinks(True)
        by_lbl.setCursor(Qt.CursorShape.PointingHandCursor)
        by_lbl.setStyleSheet("background: transparent;")
        by_lbl.setToolTip("Visit @prikshit_anand on Instagram")
        lay.addWidget(by_lbl)

        lay.addWidget(_fl("·"))

        yt_lbl = QLabel(f'<a href="https://www.youtube.com/@GPAEdits_Real" style="color: {C.TEXT_MED}; text-decoration: none;">@GPAEdits_Real ↗</a>')
        yt_lbl.setFont(_mono_font(7))
        yt_lbl.setOpenExternalLinks(True)
        yt_lbl.setCursor(Qt.CursorShape.PointingHandCursor)
        yt_lbl.setStyleSheet("background: transparent;")
        yt_lbl.setToolTip("Visit @GPAEdits_Real on YouTube")
        lay.addWidget(yt_lbl)

        lay.addWidget(_fl("·"))

        plugins_lbl = QLabel(f'<a href="http://127.0.0.1:5000/" style="color: {C.PRI}; text-decoration: none; font-weight: bold;">PLUGINS ↗</a>')
        plugins_lbl.setFont(_mono_font(7, bold=True))
        plugins_lbl.setOpenExternalLinks(True)
        plugins_lbl.setCursor(Qt.CursorShape.PointingHandCursor)
        plugins_lbl.setStyleSheet("background: transparent;")
        plugins_lbl.setToolTip("Open Plugins Dashboard (http://127.0.0.1:5000/)")
        lay.addWidget(plugins_lbl)

        return w

    def _on_file_selected(self, path: str):
        self._current_file = path
        p    = Path(path)
        cat  = _file_category(p)
        if cat == "image":
            self.hud.show_uploaded_image(path)
        icon, _ = _FILE_ICONS.get(cat, _FILE_ICONS["unknown"])
        size = _fmt_size(p.stat().st_size)
        self._file_hint.setText(f"{icon}  {p.name}  ·  {size}  ·  Tell {self._assistant_name} what to do with it")
        self._log.append_log(f"FILE: {p.name} ({size}) loaded")
        if self.on_text_command:
            msg = (
                f"[FILE_UPLOADED] path={path} | name={p.name} | "
                f"type={p.suffix.lstrip('.')} | size={size} | "
                f"Briefly tell the user you can see the file '{p.name}' "
                f"({size}) has been uploaded and ask what they'd like to do with it."
            )
            threading.Thread(target=self.on_text_command, args=(msg,), daemon=True).start()

    def notify_phone_connected(self) -> None:
        if self._remote_overlay and self._remote_overlay.isVisible():
            self._remote_overlay.mark_connected()

    def _open_remote(self):
        if not self.on_remote_clicked:
            self._log.append_log("SYS: Dashboard not running — remote unavailable.")
            return
        result = self.on_remote_clicked()
        if not result:
            self._log.append_log("SYS: Could not generate remote key.")
            return
        url    = result[0]
        key    = result[1]
        auto   = result[2] if len(result) >= 3 else ""
        manual = result[3] if len(result) >= 4 else url
        if self._remote_overlay:
            self._remote_overlay._do_close()
        cw  = self.centralWidget()
        ow, oh = RemoteKeyOverlay._OW, RemoteKeyOverlay._OH
        ov  = RemoteKeyOverlay(url, key, auto_login_url=auto, manual_url=manual,
                               expiry_secs=600, parent=cw)
        ov.set_new_key_callback(self.on_remote_clicked)
        ov.setGeometry(
            (cw.width()  - ow) // 2,
            (cw.height() - oh) // 2,
            ow, oh,
        )
        ov.closed.connect(lambda: setattr(self, '_remote_overlay', None))
        ov.show()
        self._remote_overlay = ov
        self._log.append_log(f"SYS: Remote key generated — manual: {manual or url}")

    # ── Auto-start ──────────────────────────────────────────────────────────────

    def _check_autostart(self) -> bool:
        """Returns True if auto-start is currently registered on this OS."""
        try:
            if _OS == "Windows":
                import winreg
                key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                    r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_READ)
                try:
                    winreg.QueryValueEx(key, "JARVIS_AI")
                    return True
                except FileNotFoundError:
                    return False
                finally:
                    winreg.CloseKey(key)
            elif _OS == "Darwin":
                return (Path.home() / "Library" / "LaunchAgents"
                        / "com.jarvis.assistant.plist").exists()
            else:
                return (Path.home() / ".config" / "autostart" / "jarvis.desktop").exists()
        except Exception:
            return False

    def _toggle_autostart(self):
        currently_on = self._check_autostart()
        try:
            script = str(Path(__file__).resolve().parent / "main.py")
            if _OS == "Windows":
                import winreg
                reg = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                    r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_ALL_ACCESS)
                if currently_on:
                    winreg.DeleteValue(reg, "JARVIS_AI")
                else:
                    if getattr(sys, "frozen", False):
                        cmd = f'"{sys.executable}"'
                    else:
                        pythonw = Path(sys.executable).parent / "pythonw.exe"
                        exe = str(pythonw if pythonw.exists() else sys.executable)
                        cmd = f'"{exe}" "{script}"'
                    winreg.SetValueEx(reg, "JARVIS_AI", 0, winreg.REG_SZ, cmd)
                winreg.CloseKey(reg)
            elif _OS == "Darwin":
                plist_dir = Path.home() / "Library" / "LaunchAgents"
                plist_dir.mkdir(parents=True, exist_ok=True)
                plist = plist_dir / "com.jarvis.assistant.plist"
                if currently_on:
                    plist.unlink(missing_ok=True)
                else:
                    plist.write_text(
                        '<?xml version="1.0" encoding="UTF-8"?>\n'
                        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
                        '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
                        '<plist version="1.0"><dict>\n'
                        '  <key>Label</key><string>com.jarvis.assistant</string>\n'
                        '  <key>ProgramArguments</key><array>\n'
                        f'    <string>{sys.executable}</string>\n'
                        f'    <string>{script}</string>\n'
                        '  </array>\n'
                        '  <key>RunAtLoad</key><true/>\n'
                        '</dict></plist>\n'
                    )
            else:
                desk_dir = Path.home() / ".config" / "autostart"
                desk_dir.mkdir(parents=True, exist_ok=True)
                desk = desk_dir / "jarvis.desktop"
                if currently_on:
                    desk.unlink(missing_ok=True)
                else:
                    desk.write_text(
                        "[Desktop Entry]\n"
                        f"Name={self._assistant_name}\n"
                        f"Exec={sys.executable} {script}\n"
                        "Type=Application\nTerminal=false\n"
                        "X-GNOME-Autostart-enabled=true\n"
                    )
            enabled = not currently_on
            self._update_autostart_btn(enabled)
            self._log.append_log(
                f"SYS: Auto-start {'enabled' if enabled else 'disabled'}.")
        except Exception as e:
            self._log.append_log(f"ERR: Auto-start failed — {e}")

    def _update_autostart_btn(self, enabled: bool):
        if not hasattr(self, '_autostart_btn'):
            return
        if enabled:
            self._autostart_btn.setText("◉  AUTO-START: ON")
            self._autostart_btn.setStyleSheet(f"""
                QPushButton {{
                    background: #001a08; color: {C.GREEN};
                    border: 1px solid {C.GREEN_D}; border-radius: 3px;
                }}
                QPushButton:hover {{ background: #002010; }}
            """)
        else:
            self._autostart_btn.setText("◉  AUTO-START: OFF")
            self._autostart_btn.setStyleSheet(f"""
                QPushButton {{
                    background: transparent; color: {C.TEXT_DIM};
                    border: 1px solid {C.BORDER}; border-radius: 3px;
                }}
                QPushButton:hover {{ color: {C.TEXT}; border: 1px solid {C.BORDER_B}; }}
            """)

    def _toggle_brief(self):
        from memory.config_manager import get_brief_enabled, save_brief_enabled
        new_val = not get_brief_enabled()
        save_brief_enabled(new_val)
        self._update_brief_btn(new_val)

    # ── Wake word settings ───────────────────────────────────────────────────

    def _wake_state(self) -> dict:
        """Combined state for the two wake-word buttons. Readiness is a cheap,
        deterministic on-disk check now (see core.wake_word.is_ready), so there
        is nothing to cache — the button never flickers to a stale value."""
        if self.wake_get_state:
            try:
                s = self.wake_get_state()
                return {"ready": bool(s.get("ready")),
                        "enabled": bool(s.get("enabled")),
                        "awake": bool(s.get("awake"))}
            except Exception:
                pass
        # Before JarvisLive has wired its callback (drawer built at startup).
        ready, enabled = False, False
        try:
            from core.wake_word import is_ready
            from memory.config_manager import get_wake_word_enabled
            ready, enabled = is_ready(), get_wake_word_enabled()
        except Exception:
            pass
        return {"ready": ready, "enabled": enabled, "awake": True}

    def _refresh_wake_btns(self):
        if not hasattr(self, '_wake_btn'):
            return
        st = self._wake_state()
        _on = f"""
            QPushButton {{ background: #001a08; color: {C.GREEN};
                border: 1px solid {C.GREEN_D}; border-radius: 3px;
                text-align: left; padding: 0 8px; }}
            QPushButton:hover {{ background: #002010; }}"""
        _off = f"""
            QPushButton {{ background: transparent; color: {C.TEXT_DIM};
                border: 1px solid {C.BORDER}; border-radius: 3px;
                text-align: left; padding: 0 8px; }}
            QPushButton:hover {{ color: {C.TEXT}; border: 1px solid {C.BORDER_B}; }}"""
        self._wake_btn.setEnabled(True)
        if not st["ready"]:
            self._wake_btn.setText("⬇  WAKE WORD: DOWNLOAD")
            self._wake_btn.setStyleSheet(_off)
            self._wake_sleep_btn.hide()
        elif st["enabled"]:
            self._wake_btn.setText("🎙  WAKE WORD: ON")
            self._wake_btn.setStyleSheet(_on)
            self._wake_sleep_btn.show()
            self._wake_sleep_btn.setText("😴  SLEEP NOW" if st["awake"] else "👂  WAKE NOW")
            self._wake_sleep_btn.setStyleSheet(_off)
        else:
            self._wake_btn.setText("🎙  WAKE WORD: OFF")
            self._wake_btn.setStyleSheet(_off)
            self._wake_sleep_btn.hide()

    def _refresh_talk_btns(self):
        """Repaint the push-to-talk row from the saved setting."""
        if not hasattr(self, "_ptt_btn"):
            return
        from core.hotkey import chord_label
        from memory.config_manager import get_push_to_talk_enabled
        _on = f"""
            QPushButton {{ background: #001a08; color: {C.GREEN};
                border: 1px solid {C.GREEN_D}; border-radius: 3px;
                text-align: left; padding: 0 8px; }}
            QPushButton:hover {{ background: #002010; }}"""
        _off = f"""
            QPushButton {{ background: transparent; color: {C.TEXT_DIM};
                border: 1px solid {C.BORDER}; border-radius: 3px;
                text-align: left; padding: 0 8px; }}
            QPushButton:hover {{ color: {C.TEXT}; border: 1px solid {C.BORDER_B}; }}"""

        ptt = get_push_to_talk_enabled()
        self._ptt_btn.setText(f"🎚  PUSH-TO-TALK: {chord_label()}" if ptt
                              else "🎚  PUSH-TO-TALK: OFF")
        self._ptt_btn.setStyleSheet(_on if ptt else _off)
        self._ptt_btn.setToolTip(
            "Microphone stays closed until you hold the key — nothing is sent "
            "while you are not holding it." if ptt
            else "Hold a key to talk instead of streaming the mic continuously.")


    def _refresh_hud_btn(self):
        from memory.config_manager import get_hud_style
        face = get_hud_style() == "face"
        # Neither state is "off", so both read as active — this is a choice
        # between two things, not a switch with a disabled side.
        style = f"""
            QPushButton {{ background: {C.PANEL2}; color: {C.PRI};
                border: 1px solid {C.BORDER_A}; border-radius: 3px;
                text-align: left; padding: 0 8px; }}
            QPushButton:hover {{ color: {C.WHITE}; border: 1px solid {C.BORDER_B}; }}"""
        self._hud_btn.setText("🧑  HUD: ANIMATED FACE" if face
                              else "◉  HUD: REACTOR CORE")
        self._hud_btn.setStyleSheet(style)
        self._hud_btn.setToolTip(
            "An animated head that speaks your words and shows what JARVIS is "
            "doing. Tap to switch to the reactor core."
            if face else
            "A reactor core that turns with the state and moves with your voice. "
            "Tap to switch to the animated head.")

    def _toggle_hud_style(self):
        """Swap the centrepiece. Both objects stay in memory, so the change is
        instant and switching back costs nothing."""
        from memory.config_manager import get_hud_style, save_hud_style
        want = "core" if get_hud_style() == "face" else "face"
        save_hud_style(want)
        try:
            self.hud.hud_style = want
            self.hud.update()
        except Exception:
            pass
        self._refresh_hud_btn()
        self._log.append_log(
            "SYS: HUD switched to the animated face." if want == "face"
            else "SYS: HUD switched to the reactor core.")

    def _toggle_ptt(self):
        from memory.config_manager import (get_push_to_talk_enabled,
                                           save_push_to_talk_enabled)
        want = not get_push_to_talk_enabled()
        save_push_to_talk_enabled(want)
        scope = None
        if self.on_push_to_talk:
            try:
                scope = self.on_push_to_talk(want)
            except Exception as e:
                self._log.append_log(f"ERR: Push-to-talk failed — {e}")
                save_push_to_talk_enabled(False)
                want = False
        self._apply_ptt_shortcut(want and scope != "global")
        self._refresh_talk_btns()

    def _apply_ptt_shortcut(self, needed: bool):
        """Bind the chord inside the window when no global hook is available.

        On macOS and Linux there is no dependency-free way to read global key
        state, so the chord is at least live whenever this window has focus.
        Qt gives no key-release for a QShortcut, so a press latches the mic open
        and a short timer closes it; held down, auto-repeat keeps pushing that
        timer out, which behaves like holding a key.
        """
        from PyQt6.QtGui import QKeySequence, QShortcut
        from core.hotkey import qt_sequence

        if not needed:
            sc = getattr(self, "_ptt_sc", None)
            if sc is not None:
                sc.setEnabled(False)
                self._ptt_sc = None
            self._ptt_hold(False)
            return
        if getattr(self, "_ptt_sc", None) is not None:
            return

        self._ptt_release = QTimer(self)
        self._ptt_release.setSingleShot(True)
        self._ptt_release.setInterval(420)
        self._ptt_release.timeout.connect(lambda: self._ptt_hold(False))

        def _press():
            self._ptt_hold(True)
            self._ptt_release.start()

        self._ptt_sc = QShortcut(QKeySequence(qt_sequence()), self)
        self._ptt_sc.setAutoRepeat(True)
        self._ptt_sc.activated.connect(_press)

    def _ptt_hold(self, held: bool):
        """Report a windowed press/release to whoever owns the microphone."""
        cb = getattr(self, "ptt_hold", None)
        if cb:
            try:
                cb(bool(held))
            except Exception:
                pass

    def _toggle_wake_word(self):
        st = self._wake_state()
        if not st["ready"]:
            # First time: download openwakeword + model in a worker thread.
            self._wake_btn.setText("⬇  DOWNLOADING… (one-time)")
            self._wake_btn.setEnabled(False)
            def _work():
                try:
                    from core.wake_word import install_and_download
                    ok, msg = install_and_download(
                        logger=lambda m: self._log_sig.emit(f"SYS: {m}"))
                except Exception as e:
                    ok, msg = False, str(e)
                if ok and self.on_wake_toggle:
                    try:
                        self.on_wake_toggle(True)   # auto-enable after a successful download
                    except Exception:
                        pass
                self._wake_dl_sig.emit(ok, msg)
            threading.Thread(target=_work, daemon=True).start()
            return
        # Already downloaded → just flip enabled/disabled through JarvisLive.
        if self.on_wake_toggle:
            try:
                self.on_wake_toggle(not st["enabled"])
            except Exception:
                pass
        self._refresh_wake_btns()

    def _on_wake_install_done(self, ok: bool, msg: str):
        self._log_sig.emit(f"SYS: {'Wake word ready.' if ok else 'Wake word setup failed: ' + msg}")
        self._refresh_wake_btns()

    def _tap_wake_manual(self):
        if self.on_wake_manual:
            try:
                self.on_wake_manual()
            except Exception:
                pass
        self._refresh_wake_btns()

    def _update_brief_btn(self, enabled: bool):
        if not hasattr(self, '_brief_btn'):
            return
        if enabled:
            self._brief_btn.setText("☀  MORNING BRIEF: ON")
            self._brief_btn.setStyleSheet(f"""
                QPushButton {{
                    background: #001a08; color: {C.GREEN};
                    border: 1px solid {C.GREEN_D}; border-radius: 3px;
                    text-align: left; padding: 0 8px;
                }}
                QPushButton:hover {{ background: #002010; }}
            """)
        else:
            self._brief_btn.setText("☀  MORNING BRIEF: OFF")
            self._brief_btn.setStyleSheet(f"""
                QPushButton {{
                    background: transparent; color: {C.TEXT_DIM};
                    border: 1px solid {C.BORDER}; border-radius: 3px;
                    text-align: left; padding: 0 8px;
                }}
                QPushButton:hover {{ color: {C.TEXT}; border: 1px solid {C.BORDER_B}; }}
            """)

    # ── Customization ────────────────────────────────────────────────────────────

    def _open_customize(self):
        cfg = _read_full_config()
        if self._customize_overlay:
            self._customize_overlay.hide()
        cw = self.centralWidget()
        ov = CustomizeOverlay(
            cfg.get("assistant_name", "ULTRAVIS") or "ULTRAVIS",
            cfg.get("user_name", ""),
            cfg.get("ui_color", "") or DEFAULT_UI_COLOR,
            cfg.get("voice_name", ""),
            parent=cw,
        )
        ow, oh = CustomizeOverlay._OW, CustomizeOverlay._OH
        oh = min(oh, cw.height() - 16)
        ov.setGeometry(
            (cw.width()  - ow) // 2,
            (cw.height() - oh) // 2,
            ow, oh,
        )
        ov.on_preview = self._preview_ui_color
        ov.saved.connect(self._apply_name_update)
        ov.show()
        self._customize_overlay = ov

    def _preview_ui_color(self, hex_color: str):
        """Live preview — paints the whole interface the new colour (does NOT write to config)."""
        old = current_palette()
        if apply_ui_accent(hex_color):
            retheme_all_widgets(old, current_palette())

    def _apply_name_update(self, name: str, user_name: str, ui_color: str = "",
                           voice: str = ""):
        """Update all name/theme-dependent UI elements and persist to config."""
        self._assistant_name = name.strip() or "ULTRAVIS"
        display = self._assistant_name.upper()
        self.setWindowTitle(f"{display} — {APP_VERSION}")
        self._title_lbl.setText(display)
        if hasattr(self, "_sub_lbl"):
            self._sub_lbl.setText("Upgrade Yourself")
            self._sub_lbl.setVisible(True)
        self._log._ai_name_lc = self._assistant_name.lower()
        self.hud._assistant_name = display

        color_changed = False
        if ui_color:
            old = current_palette()
            if apply_ui_accent(ui_color):
                # Live-paint the whole interface (panels, buttons, borders, HUD)
                retheme_all_widgets(old, current_palette())
                color_changed = old["PRI"] != C.PRI

        # Voice change → persist and, if it actually changed, rebuild the Live
        # session so the new voice takes effect (it's fixed at connect time).
        voice_changed = False
        if voice:
            from memory.config_manager import get_voice, save_voice
            if voice != get_voice():
                save_voice(voice)
                voice_changed = True

        try:
            data = _read_full_config()
            data["assistant_name"] = self._assistant_name
            data["user_name"] = user_name.strip()
            if ui_color:
                data["ui_color"] = ui_color.strip().lower()
            API_FILE.write_text(json.dumps(data, indent=4), encoding="utf-8")
            self._log.append_log(f"SYS: Identity updated — {display}")
            if color_changed:
                self._log.append_log(f"SYS: UI colour applied — {ui_color}")
            if voice_changed:
                self._log.append_log(f"SYS: Voice set — {voice}")
        except Exception as e:
            self._log.append_log(f"ERR: Config save failed — {e}")

        if voice_changed and self.on_voice_change:
            self.on_voice_change()

    def _centre_overlay(self, ov) -> None:
        """Place a floating overlay in the middle of the HUD and show it."""
        cw = self.centralWidget()
        ov.adjustSize()
        ov.setGeometry(
            max(0, (cw.width()  - ov.width())  // 2),
            max(0, (cw.height() - ov.height()) // 2),
            ov.width(), ov.height(),
        )
        ov.show()
        ov.raise_()

    # ── Audio devices ────────────────────────────────────────────────────────

    def _open_audio_devices(self):
        ov = AudioDeviceOverlay(parent=self.centralWidget())
        ov.picked.connect(self._on_audio_devices_applied)
        self._centre_overlay(ov)
        self._audio_overlay = ov            # keep a reference so it isn't GC'd

    def _on_audio_devices_applied(self):
        self._log.append_log("SYS: Audio devices updated.")
        if self.on_audio_device_change:
            self.on_audio_device_change()

    # ── Memory panel ─────────────────────────────────────────────────────────

    def _open_memory_panel(self):
        ov = MemoryOverlay(parent=self.centralWidget())
        self._centre_overlay(ov)
        self._memory_overlay = ov

    # ── Irreversible-action confirmation ─────────────────────────────────────

    def _show_confirm_banner(self, title: str, detail: str):
        self._hide_confirm_banner()
        ov = ConfirmBanner(title, detail, parent=self.centralWidget())
        ov.answered.connect(self._on_confirm_answered)
        self._centre_overlay(ov)
        self._confirm_overlay = ov

    def _hide_confirm_banner(self):
        ov = getattr(self, "_confirm_overlay", None)
        if ov is not None:
            ov.hide()
            ov.deleteLater()
            self._confirm_overlay = None

    def _on_confirm_answered(self, accepted: bool):
        # Tear the banner down first: core.confirm.resolve() may be about to
        # shut the machine down, and a live widget mid-callback is not where you
        # want to be when that happens.
        self._hide_confirm_banner()
        try:
            from core.confirm import resolve
            resolve(bool(accepted))
        except Exception as e:
            self._log.append_log(f"ERR: Confirmation failed — {e}")

    def _open_plugin_manager(self):
        plugins = self.get_plugins() if self.get_plugins else []
        cw = self.centralWidget()
        ov = PluginManagerOverlay(plugins, parent=cw)
        ov.adjustSize()
        ov.setGeometry(
            (cw.width()  - ov.width())  // 2,
            (cw.height() - ov.height()) // 2,
            ov.width(), ov.height(),
        )
        ov.show()
        ov.raise_()
        self._plugin_manager_overlay = ov   # keep a reference so it isn't GC'd

    def _open_plugin_settings(self):
        sections = self.get_plugin_settings() if self.get_plugin_settings else []
        cw = self.centralWidget()
        ov = PluginSettingsOverlay(sections, parent=cw)
        ow = PluginSettingsOverlay._OW
        oh = min(560, cw.height() - 16)
        ov.setGeometry(
            (cw.width()  - ow) // 2,
            (cw.height() - oh) // 2,
            ow, oh,
        )
        ov.show()
        ov.raise_()
        self._plugin_settings_overlay = ov   # keep a reference so it isn't GC'd

    # ── Clipboard intelligence ───────────────────────────────────────────────────

    def _on_clipboard_changed(self):
        try:
            text = QApplication.clipboard().text().strip()
            if len(text) >= 10:
                self._clipboard_sig.emit(text)
        except Exception:
            pass

    def _show_clipboard_panel(self, text: str):
        self._clipboard_panel.show_clipboard(text)
        self._position_clipboard_panel()

    def _position_clipboard_panel(self):
        cw = self.centralWidget()
        pw = ClipboardPanel._W
        ph = self._clipboard_panel.sizeHint().height() or ClipboardPanel._H
        x = (cw.width() - pw) // 2
        y = cw.height() - ph - 6
        self._clipboard_panel.setGeometry(x, y, pw, ph)
        self._clipboard_panel.raise_()

    def _on_clipboard_action(self, cmd: str):
        if self.on_text_command:
            threading.Thread(target=self.on_text_command, args=(cmd,), daemon=True).start()

    # ────────────────────────────────────────────────────────────────────────────

    def _do_interrupt(self):
        self.hud.trigger_interrupt_flash()
        if self.on_interrupt:
            self.on_interrupt()

    def _toggle_mute(self):
        self._video_auto_muted = False
        self._set_muted(not self._muted)

    def _set_muted(self, muted: bool, note: str = ""):
        muted = bool(muted)
        if muted == self._muted:
            return
        self._muted = muted
        self.hud.muted = muted
        self._style_mute_btn()
        if muted:
            self._apply_state("MUTED")
            self._log.append_log("SYS: Microphone muted." + (f" {note}" if note else ""))
        else:
            self._apply_state("LISTENING" if self._listening else "STANDBY")
            self._log.append_log("SYS: Microphone active." + (f" {note}" if note else ""))

    def _toggle_listening(self):
        """GUI/hotkey entry point; the core owns the actual state transition."""
        if self.on_listening_toggle:
            try:
                self.on_listening_toggle()
            except Exception as e:
                self._log.append_log(f"ERR: Could not change listening mode: {e}")

    def _on_mode_btn_clicked(self):
        """GUI MODE badge click: delegate to core if wired, else toggle locally."""
        if self.on_mode_toggle:
            try:
                self.on_mode_toggle()
            except Exception as e:
                self._log.append_log(f"ERR: Could not change operating mode: {e}")
        else:
            self._set_spider_visual(not self._spider_mode)

    def _set_spider_visual(self, enabled: bool):
        enabled = bool(enabled)
        if enabled == self._spider_mode:
            self._sync_mode_card()
            return
        old = snapshot_full_palette()
        if enabled:
            self._normal_palette = old
            apply_full_palette(_SPIDER_PALETTE)
        else:
            restore = self._normal_palette or {k: getattr(C, k) for k in _ALL_COLOR_KEYS}
            apply_full_palette(restore)
            self._normal_palette = None

        self._spider_mode = enabled
        self.hud._spider_mode = enabled
        new = snapshot_full_palette()
        retheme_all_widgets(old, new)

        display = "SPIDERVIS" if enabled else (self._assistant_name.upper() or "ULTRAVIS")
        if hasattr(self, "_title_lbl"):
            self._title_lbl.setText(display)
        self.setWindowTitle(f"{display} — {APP_VERSION}")

        self.hud._grid_cache = None
        self.hud.update()
        self._style_listen_btn()
        self._style_mute_btn()
        self._apply_state(getattr(self.hud, "state", "ONLINE"))
        self._sync_mode_card()

    def _set_listening_visual(self, enabled: bool):
        self._listening = bool(enabled)
        self._style_listen_btn()
        self._sync_mode_card(None if enabled else "STANDBY")

    def _sync_mode_card(self, state: str | None = None):
        if not hasattr(self, "_mode_val_lbl"):
            return
        cur = state if state is not None else getattr(self.hud, "state", "ONLINE")
        if self._spider_mode:
            if cur == "MUTED":
                mode_txt = "MUTED"
                col = C.MUTED_C
            elif cur == "SLEEPING":
                mode_txt = "SPIDER SLEEP"
                col = C.TEXT_MED
            elif cur == "STANDBY":
                mode_txt = "SPIDER STB"
                col = C.TEXT_MED
            else:
                mode_txt = "SPIDER"
                col = "#ff073a"
        elif cur == "SLEEPING":
            # Wake-word sleep is not standby: saying "Hey Jarvis" brings it
            # back. Showing "STANDBY" for both made a sleeping assistant look
            # like one that had switched its microphone off by itself.
            mode_txt = "SLEEPING"
            col = C.TEXT_MED
        elif cur == "STANDBY":
            mode_txt = "STANDBY"
            col = C.PRI
        elif cur == "MUTED":
            mode_txt = "MUTED"
            col = C.MUTED_C
        else:
            mode_txt = "NORMAL"
            col = C.GREEN
        self._mode_val_lbl.setText(mode_txt)
        self._mode_val_lbl.setStyleSheet(
            f"color: {col}; background: {C.PRI_GHO};"
            f"border: 1px solid {col}; border-radius: 3px; padding: 2px 10px;"
        )

    def _style_listen_btn(self):
        if self._listening:
            self._listen_btn.setText("STANDBY [CTRL+B]" if not self._listening else "LISTEN: ON [CTRL+B]")
            hover_bg = "#3d0611" if self._spider_mode else "rgba(0, 230, 153, 0.24)"
            self._listen_btn.setStyleSheet(f"""
                QPushButton {{ background: rgba(0, 230, 153, 0.14); color: {C.GREEN};
                    border: 1px solid {C.GREEN}; border-radius: 14px; padding: 0 11px; }}
                QPushButton:hover {{ background: {hover_bg}; }}
                QPushButton:focus {{ border: 1.5px solid {C.WHITE}; }}
            """)
        else:
            self._listen_btn.setText("STANDBY [CTRL+B]")
            self._listen_btn.setStyleSheet(f"""
                QPushButton {{ background: rgba(245, 158, 11, 0.12); color: {C.ACC2};
                    border: 1px solid {C.ACC2}; border-radius: 14px; padding: 0 11px; }}
                QPushButton:hover {{ background: rgba(245, 158, 11, 0.24); }}
                QPushButton:focus {{ border: 1.5px solid {C.WHITE}; }}
            """)

    def _style_mute_btn(self):
        if self._muted:
            self._mute_btn.setText("MIC: MUTED")
            self._mute_btn.setStyleSheet(f"""
                QPushButton {{
                    background: rgba(255, 59, 92, 0.14); color: {C.RED};
                    border: 1px solid {C.RED}; border-radius: 14px; padding: 0 11px;
                }}
                QPushButton:hover {{ background: rgba(255, 59, 92, 0.26); }}
                QPushButton:focus {{ border: 1.5px solid {C.WHITE}; }}
            """)
        else:
            self._mute_btn.setText("MIC: ACTIVE")
            hover_bg = "#3d0611" if self._spider_mode else "rgba(0, 230, 153, 0.24)"
            self._mute_btn.setStyleSheet(f"""
                QPushButton {{
                    background: rgba(0, 230, 153, 0.14); color: {C.GREEN};
                    border: 1px solid {C.GREEN}; border-radius: 14px; padding: 0 11px;
                }}
                QPushButton:hover {{ background: {hover_bg}; border: 1px solid {C.GREEN}; }}
                QPushButton:focus {{ border: 1.5px solid {C.WHITE}; }}
            """)

    def _send(self):
        txt = self._input.text().strip()
        if not txt: return
        self._input.clear()
        self._log.append_log(f"You: {txt}")
        if hasattr(self, "_cyber_terminal"):
            self._cyber_terminal.add_log_line(f"You: {txt}")
        if self.on_text_command:
            threading.Thread(target=self.on_text_command, args=(txt,), daemon=True).start()

    def _apply_state(self, state: str):
        self.hud.state    = state
        self.hud.speaking = (state == "SPEAKING")
        if hasattr(self, "_core_status_lbl"):
            label = ("●  CORE // LISTENING" if state == "LISTENING" else
                     f"○  CORE // {state}" if state in ("STANDBY", "SLEEPING", "MUTED") else
                     f"◈  CORE // {state}")
            colour = (C.GREEN if state == "LISTENING" else
                      C.TEXT_DIM if state in ("STANDBY", "SLEEPING") else
                      C.RED if state == "MUTED" else
                      C.ACC2 if state in ("THINKING", "PROCESSING") else C.PRI)
            self._core_status_lbl.setText(label)
            self._core_status_lbl.setStyleSheet(
                f"color: {colour}; background: {C.PANEL2}; border: 1px solid {C.BORDER};"
                f"border-radius: 3px; padding: 2px 8px;"
            )
        self._sync_mode_card(state)

    def _check_config(self) -> bool:
        if not API_FILE.exists(): return False
        try:
            d = json.loads(API_FILE.read_text(encoding="utf-8"))
            return bool(d.get("gemini_api_key")) and bool(d.get("os_system"))
        except Exception:
            return False

    def _show_setup(self):
        ov = SetupOverlay(self.centralWidget())
        cw = self.centralWidget()
        ow, oh = 480, 430
        ov.setGeometry(
            (cw.width()  - ow) // 2,
            (cw.height() - oh) // 2,
            ow, oh,
        )
        ov.done.connect(self._on_setup_done)
        ov.show()
        self._overlay = ov

    def _on_setup_done(self, key: str, os_name: str):
        os.makedirs(CONFIG_DIR, exist_ok=True)
        API_FILE.write_text(
            json.dumps({"gemini_api_key": key, "os_system": os_name}, indent=4),
            encoding="utf-8",
        )
        self._ready = True
        if self._overlay:
            self._overlay.hide()
            self._overlay = None
        self._apply_state("LISTENING")
        self._assistant_name = _read_full_config().get("assistant_name", "JARVIS") or "JARVIS"
        self._log.append_log(f"SYS: Initialised. OS={os_name.upper()}. {self._assistant_name} online.")


class _RootShim:
    def __init__(self, app: QApplication):
        self._app = app
    def mainloop(self):
        self._app.exec()
    def protocol(self, *_):
        pass


class JarvisUI:
    def __init__(self, face_path: str, size=None):
        self._app = QApplication.instance() or QApplication(sys.argv)
        self._app.setStyle("Fusion")
        self._win = MainWindow(face_path)
        self.root = _RootShim(self._app)
        self._win.show()

    @property
    def muted(self) -> bool:
        return self._win._muted

    @muted.setter
    def muted(self, v: bool):
        if v != self._win._muted:
            self._win._toggle_mute()

    @property
    def current_file(self) -> str | None:
        return self._win._drop_zone.current_file()

    @property
    def on_text_command(self):
        return self._win.on_text_command

    @on_text_command.setter
    def on_text_command(self, cb):
        self._win.on_text_command = cb

    @property
    def on_remote_clicked(self):
        return self._win.on_remote_clicked

    @on_remote_clicked.setter
    def on_remote_clicked(self, cb):
        self._win.on_remote_clicked = cb

    @property
    def on_interrupt(self):
        return self._win.on_interrupt

    @on_interrupt.setter
    def on_interrupt(self, cb):
        self._win.on_interrupt = cb

    @property
    def on_voice_change(self):
        return self._win.on_voice_change

    @on_voice_change.setter
    def on_voice_change(self, cb):
        self._win.on_voice_change = cb

    @property
    def on_voiceprint_updated(self):
        return self._win.on_voiceprint_updated

    @on_voiceprint_updated.setter
    def on_voiceprint_updated(self, cb):
        self._win.on_voiceprint_updated = cb

    @property
    def on_voice_verified(self):
        return self._win.on_voice_verified

    @on_voice_verified.setter
    def on_voice_verified(self, cb):
        self._win.on_voice_verified = cb

    @property
    def on_emergency_mode_changed(self):
        return self._win.on_emergency_mode_changed

    @on_emergency_mode_changed.setter
    def on_emergency_mode_changed(self, cb):
        self._win.on_emergency_mode_changed = cb

    @property
    def on_owner_lock_changed(self):
        return self._win.on_owner_lock_changed

    @on_owner_lock_changed.setter
    def on_owner_lock_changed(self, cb):
        self._win.on_owner_lock_changed = cb

    @property
    def on_gemini_model_change(self):
        return self._win.on_gemini_model_change

    @on_gemini_model_change.setter
    def on_gemini_model_change(self, cb):
        self._win.on_gemini_model_change = cb

    @property
    def on_audio_device_change(self):
        return self._win.on_audio_device_change

    @on_audio_device_change.setter
    def on_audio_device_change(self, cb):
        self._win.on_audio_device_change = cb

    @property
    def on_listening_toggle(self):
        return self._win.on_listening_toggle

    @on_listening_toggle.setter
    def on_listening_toggle(self, cb):
        self._win.on_listening_toggle = cb

    def set_listening_enabled(self, enabled: bool) -> None:
        """Thread-safe visual sync for the core-owned Listen/Standby state."""
        self._win._listening_sig.emit(bool(enabled))

    def show_confirm(self, title: str, detail: str) -> None:
        """Thread-safe: raise the irreversible-action gate. Called from action
        handlers running in executor threads, so it goes through a signal."""
        self._win._confirm_sig.emit(str(title)[:120], str(detail)[:300])

    def hide_confirm(self) -> None:
        """Thread-safe: take the gate down."""
        self._win._confirm_hide_sig.emit()

    @property
    def get_plugins(self):
        return self._win.get_plugins

    @get_plugins.setter
    def get_plugins(self, cb):
        self._win.get_plugins = cb

    @property
    def get_plugin_settings(self):
        return self._win.get_plugin_settings

    @get_plugin_settings.setter
    def get_plugin_settings(self, cb):
        self._win.get_plugin_settings = cb

    @property
    def on_wake_toggle(self):
        return self._win.on_wake_toggle

    @on_wake_toggle.setter
    def on_wake_toggle(self, cb):
        self._win.on_wake_toggle = cb

    @property
    def on_wake_manual(self):
        return self._win.on_wake_manual

    @on_wake_manual.setter
    def on_wake_manual(self, cb):
        self._win.on_wake_manual = cb

    @property
    def wake_get_state(self):
        return self._win.wake_get_state

    @wake_get_state.setter
    def wake_get_state(self, cb):
        self._win.wake_get_state = cb

    def set_audio_level(self, level: float) -> None:
        """Thread-safe: feed a 0.0–1.0 live audio level to the HUD waveform.
        Called from the audio threads; a plain float store is atomic under the
        GIL, so no signal/lock is needed for this cosmetic value."""
        try:
            self._win.hud.set_audio_level(level)
        except Exception:
            pass

    def glance(self, dx: float, dy: float, hold: float = 1.1) -> None:
        """Ask the avatar to look somewhere for a moment (see HoloAvatar.glance)."""
        try:
            if self._avatar is not None:
                self._avatar.glance(dx, dy, hold)
        except Exception:
            pass

    @property
    def ptt_hold(self):
        return self._win.ptt_hold

    @ptt_hold.setter
    def ptt_hold(self, cb):
        self._win.ptt_hold = cb

    @property
    def on_push_to_talk(self):
        return self._win.on_push_to_talk

    @on_push_to_talk.setter
    def on_push_to_talk(self, cb):
        self._win.on_push_to_talk = cb

    def push_visemes(self, frames, hop: float, at: float) -> None:
        """Thread-safe: post a schedule of (level, openness, width) mouth frames
        for JARVIS's own speech. `at` is the wall-clock time the batch begins to
        sound, not the time of the call. See HudCanvas.push_visemes()."""
        try:
            self._win.hud.push_visemes(frames, hop, at)
        except Exception:
            pass

    def notify_phone_connected(self) -> None:
        self._win.notify_phone_connected()

    def set_state(self, state: str):
        self._win._state_sig.emit(state)

    def write_log(self, text: str):
        self._win._log_sig.emit(text)

    def wait_for_api_key(self):
        while not self._win._ready:
            time.sleep(0.1)

    def show_content(self, title: str, text: str):
        """Thread-safe: display content in the panel below the HUD."""
        self._win._content_sig.emit(title[:48], text[:4000])

    def close_all_news(self) -> None:
        """Thread-safe: close and dismiss all news widgets from screen."""
        self._win._news_cmd_sig.emit("close", 0)

    def open_news_fullscreen(self, index: int = 0) -> None:
        """Thread-safe: open the specified news card in full screen."""
        self._win._news_cmd_sig.emit("open", int(index))

    def show_quiz(self, topic: str, questions, grade=None) -> None:
        """Thread-safe: put an interactive quiz on the board.

        `grade(question, given)` decides each answer — the plugin supplies it so
        the marking rules live with the questions rather than being duplicated
        here. Returning None from it means "JARVIS should judge this one", which
        is how open answers and near-miss gap-fills are handled.

        Returns immediately: the user answers at their own pace and the finished
        result is delivered back through on_text_command.
        """
        self._win._quiz_sig.emit(str(topic or ""), list(questions or []), grade)

    def hide_quiz(self) -> None:
        """Thread-safe: clear any quiz currently on the board."""
        self._win._quiz_hide_sig.emit()

    def show_review(self, title: str, summary: str, findings, unclear=None) -> None:
        """Thread-safe: lay a document review into the panel below the HUD.

        `findings` is a list of {heading, detail, severity, quote, suggestion};
        severity is one of 'serious' / 'caution' / 'note' and decides colour and
        order here, so the caller supplies no styling of its own.
        """
        self._win._review_sig.emit(str(title or ""), str(summary or ""),
                                   list(findings or []), list(unclear or []))

    def prompt_reconfig(self):
        """Thread-safe: surface key status in the live HUD log without blocking setup forms."""
        self._win._log_sig.emit("ERR: Gemini API key missing or invalid — check config/api_keys.json or GEMINI_API_KEY.")

    def show_camera_frame(self, img_bytes: bytes):
        """Thread-safe: show a webcam frame in the small overlay (screen captures)."""
        self._win._camera_sig.emit(img_bytes)

    def show_video(self, source: str, title: str = "", muted: bool = True,
                   audio_source: str = "") -> None:
        """Thread-safe: play a video inside the centre HUD stack (Mark LV)."""
        self._win._video_open_sig.emit(
            str(source or ""), str(title or ""), bool(muted), str(audio_source or "")
        )

    def stop_video(self) -> None:
        """Thread-safe: close the video and return the HUD to the core/avatar."""
        self._win._video_close_sig.emit()

    def set_video_muted(self, muted: bool) -> None:
        """Thread-safe: mute or unmute the active video."""
        self._win._video_mute_sig.emit(bool(muted))

    def video_is_playing(self) -> bool:
        return bool(self._win.video_is_playing())

    def start_camera_stream(self) -> None:
        """Thread-safe: start live camera feed in the full HUD area."""
        self._win.start_camera_stream()

    def stop_camera_stream(self) -> None:
        """Thread-safe: stop the live camera feed."""
        self._win.stop_camera_stream()

    @property
    def assistant_name(self) -> str:
        return "SPIDERVIS" if self._win._spider_mode else self._win._assistant_name

    @property
    def spider_mode(self) -> bool:
        return bool(self._win._spider_mode)

    @property
    def on_mode_toggle(self):
        return self._win.on_mode_toggle

    @on_mode_toggle.setter
    def on_mode_toggle(self, cb):
        self._win.on_mode_toggle = cb

    def set_spider_mode(self, enabled: bool) -> None:
        """Thread-safe: switch UI between Normal (ULTRAVIS) and Spider (SPIDERVIS) mode."""
        self._win._spider_sig.emit(bool(enabled))

    def start_speaking(self):
        self.set_state("SPEAKING")

    def stop_speaking(self):
        if not self.muted:
            self.set_state("LISTENING")
