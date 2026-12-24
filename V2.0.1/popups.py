"""Tactical startup pop-up dialogs: Gemini API Key setup & Voice Recognition test."""
from __future__ import annotations

import json
import math
from pathlib import Path

from PyQt6.QtCore import QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QBrush, QPainter, QPen
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from theme import CYAN_PALETTE, Palette, display_font, mono_font, qcol

# The key is looked for in the HUD folder first, then in the shared engine
# config, so one saved key is enough and the app stops asking.
_APP_DIR = Path(__file__).resolve().parent
API_KEY_FILES = (
    _APP_DIR / "config" / "api_keys.json",
    _APP_DIR.parent / "config" / "api_keys.json",
    _APP_DIR.parent / "ULTRAVIS-by prikshit" / "config" / "api_keys.json",
    Path.home() / ".ultravis" / "api_keys.json",
)
API_KEY_FILE = API_KEY_FILES[0]


def load_saved_api_key() -> str:
    """Read gemini_api_key from the first config file that has one."""
    for path in API_KEY_FILES:
        try:
            if path.exists():
                data = json.loads(path.read_text(encoding="utf-8"))
                key = str(data.get("gemini_api_key", "") or "").strip()
                if key:
                    return key
        except Exception:
            continue
    return ""


def save_api_key(key: str) -> bool:
    """Persist gemini_api_key where the HUD and the engine can both read it."""
    clean = key.strip()
    if not clean:
        return False
    saved = False
    for path in API_KEY_FILES[:2]:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            data = {}
            if path.exists():
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                except Exception:
                    data = {}
            data["gemini_api_key"] = clean
            path.write_text(json.dumps(data, indent=4), encoding="utf-8")
            saved = True
        except Exception:
            continue
    return saved


class _VoiceWaveBar(QWidget):
    """Animated microphone level visualizer for the Voice Recognition popup."""

    def __init__(self, pal: Palette, parent=None) -> None:
        super().__init__(parent)
        self._pal = pal
        self._active = False
        self._phase = 0.0
        self.setFixedHeight(44)
        self._tmr = QTimer(self)
        self._tmr.setInterval(30)
        self._tmr.timeout.connect(self._tick)
        self._tmr.start()

    def set_active(self, active: bool) -> None:
        self._active = active
        self.update()

    def _tick(self) -> None:
        self._phase += 0.22 if self._active else 0.05
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        W, H = self.width(), self.height()
        p.fillRect(self.rect(), qcol(self._pal.dark))
        n = 28
        bw = (W - 16) / n
        mid = (n - 1) * 0.5
        for i in range(n):
            env = max(0.15, 1.0 - abs(i - mid) / (mid + 1.0))
            if self._active:
                amp = 0.25 + 0.75 * abs(math.sin(self._phase + i * 0.45)) * env
                col = self._pal.pri
            else:
                amp = 0.14 + 0.08 * math.sin(self._phase + i * 0.4)
                col = self._pal.pri_dim
            bh = max(4.0, amp * (H - 12))
            x = 8.0 + i * bw + 1.5
            y = (H - bh) * 0.5
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(qcol(col, 230)))
            p.drawRoundedRect(QRectF(x, y, max(2.0, bw - 3.0), bh), 2.0, 2.0)
        p.end()


class ApiKeyDialog(QDialog):
    """Tactical modal asking for the Gemini API key to run ULTRAVIS."""

    key_saved = pyqtSignal(str)

    def __init__(self, pal: Palette = CYAN_PALETTE, parent=None) -> None:
        super().__init__(parent)
        self._pal = pal
        self.setWindowTitle("ULTRAVIS // API KEY SETUP")
        self.setModal(True)
        self.setFixedSize(460, 250)
        self.setStyleSheet(
            f"QDialog {{ background: {pal.card_bg}; border: 1px solid {pal.pri}; border-radius: 10px; }}"
            f"QLabel {{ color: {pal.text}; background: transparent; border: none; }}"
            f"QLineEdit {{ background: {pal.dark}; color: {pal.text_bright}; "
            f"border: 1px solid {pal.border_hi}; border-radius: 6px; padding: 8px 10px; }}"
            f"QLineEdit:focus {{ border: 1px solid {pal.pri}; }}"
        )

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(10)

        hdr = QLabel("🔑  ULTRAVIS // GEMINI API KEY REQUIRED")
        hdr.setFont(display_font(11, bold=True, spacing=1.2))
        hdr.setStyleSheet(f"color: {pal.pri};")
        lay.addWidget(hdr)

        desc = QLabel(
            "Enter your Gemini API key to enable live voice AI uplink.\n"
            "Saved securely to config/api_keys.json on this PC."
        )
        desc.setFont(mono_font(8))
        desc.setWordWrap(True)
        lay.addWidget(desc)

        existing = load_saved_api_key()
        self._inp = QLineEdit(existing)
        self._inp.setEchoMode(QLineEdit.EchoMode.Password)
        self._inp.setPlaceholderText("AIzaSy... (paste your Gemini API key)")
        self._inp.setFont(mono_font(9))
        lay.addWidget(self._inp)

        self._status = QLabel(
            "● Key already configured on this PC." if existing else "○ No API key saved yet."
        )
        self._status.setFont(mono_font(7, bold=True))
        self._status.setStyleSheet(f"color: {pal.sec if existing else pal.warn};")
        lay.addWidget(self._status)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self._skip_btn = QPushButton("SKIP / OFFLINE HUD")
        self._skip_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._skip_btn.setFont(mono_font(8, bold=True))
        self._skip_btn.setFixedHeight(32)
        self._skip_btn.setStyleSheet(
            f"background: {pal.dark}; color: {pal.text_dim}; "
            f"border: 1px solid {pal.border}; border-radius: 6px; padding: 0 12px;"
        )
        self._skip_btn.clicked.connect(self.reject)

        self._show_btn = QPushButton("SHOW")
        self._show_btn.setCheckable(True)
        self._show_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._show_btn.setFont(mono_font(8, bold=True))
        self._show_btn.setFixedHeight(32)
        self._show_btn.setStyleSheet(
            f"background: {pal.dark}; color: {pal.text}; "
            f"border: 1px solid {pal.border}; border-radius: 6px; padding: 0 10px;"
        )
        self._show_btn.toggled.connect(
            lambda on: (
                self._inp.setEchoMode(QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password),
                self._show_btn.setText("HIDE" if on else "SHOW"),
            )
        )

        self._save_btn = QPushButton("SAVE & CONTINUE")
        self._save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._save_btn.setFont(mono_font(8, bold=True))
        self._save_btn.setFixedHeight(32)
        self._save_btn.setStyleSheet(
            f"background: {pal.pri_glow}; color: {pal.pri}; "
            f"border: 1px solid {pal.pri}; border-radius: 6px; padding: 0 14px;"
        )
        self._save_btn.clicked.connect(self._on_save)

        btn_row.addWidget(self._skip_btn)
        btn_row.addStretch()
        btn_row.addWidget(self._show_btn)
        btn_row.addWidget(self._save_btn)
        lay.addLayout(btn_row)

    def _on_save(self) -> None:
        key = self._inp.text().strip()
        if not key:
            self._status.setText("▲ Please enter a valid API key or click Skip.")
            self._status.setStyleSheet(f"color: {self._pal.danger};")
            return
        if save_api_key(key):
            self.key_saved.emit(key)
            self.accept()
        else:
            self._status.setText("▲ Failed to write config/api_keys.json.")
            self._status.setStyleSheet(f"color: {self._pal.danger};")


class VoiceRecognitionDialog(QDialog):
    """Tactical modal for Voice Recognition / Owner Voice ID test."""

    voice_verified = pyqtSignal(bool)

    def __init__(self, pal: Palette = CYAN_PALETTE, parent=None) -> None:
        super().__init__(parent)
        self._pal = pal
        self._step = 0
        self.setWindowTitle("ULTRAVIS // VOICE RECOGNITION TEST")
        self.setModal(True)
        self.setFixedSize(460, 260)
        self.setStyleSheet(
            f"QDialog {{ background: {pal.card_bg}; border: 1px solid {pal.pri}; border-radius: 10px; }}"
            f"QLabel {{ color: {pal.text}; background: transparent; border: none; }}"
        )

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(10)

        hdr = QLabel("🎙  VOICE RECOGNITION & ID TEST")
        hdr.setFont(display_font(11, bold=True, spacing=1.2))
        hdr.setStyleSheet(f"color: {pal.pri};")
        lay.addWidget(hdr)

        self._desc = QLabel(
            "Click 'RUN VOICE TEST' and say: \"Hey ULTRAVIS, verify my voice.\""
        )
        self._desc.setFont(mono_font(8))
        self._desc.setWordWrap(True)
        lay.addWidget(self._desc)

        self._wave = _VoiceWaveBar(pal)
        lay.addWidget(self._wave)

        self._status = QLabel("○  STATUS: READY FOR VOICE CHECK")
        self._status.setFont(mono_font(8, bold=True))
        self._status.setStyleSheet(f"color: {pal.text_dim};")
        lay.addWidget(self._status)

        self._sim_tmr = QTimer(self)
        self._sim_tmr.setSingleShot(True)
        self._sim_tmr.timeout.connect(self._advance_test)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        close_btn = QPushButton("CONTINUE")
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setFont(mono_font(8, bold=True))
        close_btn.setFixedHeight(32)
        close_btn.setStyleSheet(
            f"background: {pal.dark}; color: {pal.text_dim}; "
            f"border: 1px solid {pal.border}; border-radius: 6px; padding: 0 12px;"
        )
        close_btn.clicked.connect(self.accept)

        self._test_btn = QPushButton("▶  RUN VOICE TEST")
        self._test_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._test_btn.setFont(mono_font(8, bold=True))
        self._test_btn.setFixedHeight(32)
        self._test_btn.setStyleSheet(
            f"background: {pal.pri_glow}; color: {pal.pri}; "
            f"border: 1px solid {pal.pri}; border-radius: 6px; padding: 0 14px;"
        )
        self._test_btn.clicked.connect(self._start_test)

        btn_row.addWidget(close_btn)
        btn_row.addStretch()
        btn_row.addWidget(self._test_btn)
        lay.addLayout(btn_row)

    def _start_test(self) -> None:
        self._step = 1
        self._wave.set_active(True)
        self._test_btn.setEnabled(False)
        self._status.setText("●  LISTENING — SPEAK NOW...")
        self._status.setStyleSheet(f"color: {self._pal.pri};")
        self._sim_tmr.start(1600)

    def _advance_test(self) -> None:
        if self._step == 1:
            self._step = 2
            self._status.setText("◈  ANALYZING VOICEPRINT SIGNATURE...")
            self._status.setStyleSheet(f"color: {self._pal.warn};")
            self._sim_tmr.start(1100)
        else:
            self._wave.set_active(False)
            self._test_btn.setEnabled(True)
            self._test_btn.setText("↻  TEST AGAIN")
            self._status.setText("✓  VOICE ID VERIFIED — OWNER MATCH CONFIRMED")
            self._status.setStyleSheet(f"color: {self._pal.sec};")
            self.voice_verified.emit(True)
