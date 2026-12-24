"""ULTRAVIS // Tactical Command Center — Standalone PyQt6 Desktop Application.

Run directly with:
    python main.py
"""
from __future__ import annotations

import platform
import sys
import time
import webbrowser
from pathlib import Path

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QSizePolicy,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

# Ensure local modules import cleanly regardless of current working directory
_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from assistant import UltravisAssistant
from telemetry import TelemetryCollector
from popups import ApiKeyDialog, VoiceRecognitionDialog, load_saved_api_key
from theme import CYAN_PALETTE, SPIDER_PALETTE, Palette, build_qss, display_font, mono_font
from widgets import (
    DataUplinkDropZone,
    MediaPlayerCard,
    NetworkSplineChart,
    OrbitalCoreWidget,
    RadarReticle,
    SemiCircularGauge,
    SettingsDrawer,
    SimpleMetricBar,
    TacticalBackground,
    TopologyMeshWidget,
    MediaWatcher,
)


def _make_card(title: str, pal: Palette) -> tuple[QFrame, QVBoxLayout, QLabel]:
    card = QFrame()
    card.setObjectName("HudCard")
    lay = QVBoxLayout(card)
    lay.setContentsMargins(12, 10, 12, 10)
    lay.setSpacing(6)
    hdr = QLabel(title)
    hdr.setObjectName("CardHeader")
    hdr.setFont(display_font(8, bold=True, spacing=1.2))
    hdr.setFixedHeight(16)
    if title:
        lay.addWidget(hdr)
    else:
        hdr.hide()          # no header text wanted, but callers still need the label
    return card, lay, hdr


class UltravisDashboard(QMainWindow):
    """Main ULTRAVIS Tactical HUD window (1920x1080 responsive layout)."""

    def __init__(self) -> None:
        super().__init__()
        self._pal: Palette = CYAN_PALETTE
        self._mic_active = True
        self._standby = False
        self._gesture_on = True
        self._spider_mode = False
        self._os_name = {
            "Windows": "WINDOWS",
            "Darwin": "MACOS",
            "Linux": "LINUX",
        }.get(platform.system(), platform.system().upper() or "UNKNOWN")
        self._telemetry = TelemetryCollector()
        self._assistant = UltravisAssistant(self)
        self._assistant.transcript_ready.connect(lambda t: self._append_log("CMD", f"You (voice): {t}"))
        self._assistant.reply_ready.connect(
            lambda r: self._append_log("SYS", f"{'SPIDERVIS' if self._spider_mode else 'ULTRAVIS'}: {r}")
        )
        self._assistant.status_changed.connect(lambda m: self._append_log("SYS", m))
        self._assistant.audio_level.connect(self._on_mic_level)
        self._assistant.command_detected.connect(self._on_voice_command)
        self._assistant.speaking_changed.connect(self._on_ai_speaking)

        # Live media: Windows SMTC first, then the audio mixer as a fallback.
        self._media_watch = MediaWatcher(self)
        self._media_watch.state_changed.connect(self._on_media_state)
        self._media_watch.start()

        self.setWindowTitle("ULTRAVIS // TACTICAL COMMAND CENTER — v2.4 • CORE ONLINE")
        self.resize(1440, 860)
        self.setMinimumSize(1180, 720)

        # Root background with subtle cyan coordinate grid
        self._bg = TacticalBackground(self._pal)
        self.setCentralWidget(self._bg)

        root = QVBoxLayout(self._bg)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(10)

        root.addWidget(self._build_header())

        # 3-Column Main Workspace (24% Left | 52% Center | 24% Right)
        body = QHBoxLayout()
        body.setSpacing(12)
        body.addWidget(self._build_left_column(), stretch=24)
        body.addWidget(self._build_center_column(), stretch=52)
        body.addWidget(self._build_right_column(), stretch=24)
        root.addLayout(body, stretch=1)

        # Full-Width Bottom Cyber-Terminal Console
        root.addWidget(self._build_bottom_console())

        # Settings Drawer overlay (positioned dynamically in resizeEvent)
        self._settings = SettingsDrawer(self._pal, self)
        self._settings.option_toggled.connect(self._on_setting_toggled)
        self._settings.fullscreen_requested.connect(self._toggle_fullscreen)

        # Global Keyboard Shortcuts
        QShortcut(QKeySequence("Esc"), self, activated=self._do_interrupt)
        QShortcut(QKeySequence("Ctrl+B"), self, activated=self._toggle_standby)
        QShortcut(QKeySequence("F11"), self, activated=self._toggle_fullscreen)

        # Apply QSS & seed initial logs
        self._apply_theme(CYAN_PALETTE)
        self._seed_boot_logs()

        # Timers
        self._clock_tmr = QTimer(self)
        self._clock_tmr.setInterval(1000)
        self._clock_tmr.timeout.connect(self._tick_clock)
        self._clock_tmr.start()
        self._tick_clock()

        self._tel_tmr = QTimer(self)
        self._tel_tmr.setInterval(1000)
        self._tel_tmr.timeout.connect(self._poll_telemetry)
        self._tel_tmr.start()
        self._poll_telemetry()

        # Launch startup pop-ups (API Key -> Voice Recognition Test) after UI renders
        QTimer.singleShot(350, self._run_startup_popups)

    # ── Top Header Bar ───────────────────────────────────────────────────────
    def _build_header(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName("HudCard")
        bar.setFixedHeight(58)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(16, 6, 14, 6)
        lay.setSpacing(10)

        self._brand_lbl = QLabel("ULTRAVIS")
        self._brand_lbl.setFont(display_font(20, bold=True, spacing=2.5))
        self._brand_lbl.setStyleSheet(f"color: {self._pal.text_bright}; border: none; background: transparent;")
        lay.addWidget(self._brand_lbl)
        lay.addSpacing(8)

        # 5 Compact Clickable Tactical Pill Buttons
        self._btn_interrupt = QPushButton("INTERRUPT [ESC]")
        self._btn_interrupt.setObjectName("DangerPill")
        self._btn_interrupt.setFont(mono_font(8, bold=True))
        self._btn_interrupt.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_interrupt.clicked.connect(self._do_interrupt)

        self._btn_mic = QPushButton("MIC: ACTIVE")
        self._btn_mic.setObjectName("ActiveCyanPill")
        self._btn_mic.setFont(mono_font(8, bold=True))
        self._btn_mic.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_mic.clicked.connect(self._toggle_mic)

        self._btn_standby = QPushButton("STANDBY [CTRL+B]")
        # Blue while the app runs normally, yellow only in STANDBY.
        self._btn_standby.setObjectName("ActiveCyanPill")
        self._btn_standby.setFont(mono_font(8, bold=True))
        self._btn_standby.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_standby.clicked.connect(self._toggle_standby)

        self._btn_gesture = QPushButton("GESTURE: ON")
        self._btn_gesture.setObjectName("HeaderPill")
        self._btn_gesture.setFont(mono_font(8, bold=True))
        self._btn_gesture.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_gesture.clicked.connect(self._toggle_gesture)

        self._btn_voice_id = QPushButton("VOICE ID")
        self._btn_voice_id.setObjectName("HeaderPill")
        self._btn_voice_id.setFont(mono_font(8, bold=True))
        self._btn_voice_id.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_voice_id.clicked.connect(self._open_voice_popup)

        for btn in (self._btn_interrupt, self._btn_mic, self._btn_standby, self._btn_gesture, self._btn_voice_id):
            btn.setFixedHeight(32)
            lay.addWidget(btn)

        lay.addStretch()

        # Right side: Clock + Date, SECURE, LINK: LIVE, Gear Icon
        clock_col = QVBoxLayout()
        clock_col.setSpacing(0)
        self._clock_lbl = QLabel("00:00:00")
        self._clock_lbl.setFont(mono_font(15, bold=True))
        self._clock_lbl.setAlignment(Qt.AlignmentFlag.AlignRight)
        self._clock_lbl.setStyleSheet(f"color: {self._pal.text_bright}; border: none; background: transparent;")
        self._date_lbl = QLabel("THU 24 DEC 2026")
        self._date_lbl.setFont(mono_font(7, bold=True))
        self._date_lbl.setAlignment(Qt.AlignmentFlag.AlignRight)
        self._date_lbl.setStyleSheet(f"color: {self._pal.text_dim}; border: none; background: transparent;")
        clock_col.addWidget(self._clock_lbl)
        clock_col.addWidget(self._date_lbl)
        lay.addLayout(clock_col)

        self._secure_pill = QLabel("SECURE")
        self._secure_pill.setFont(mono_font(7, bold=True))
        self._link_pill = QLabel("LINK: LIVE")
        self._link_pill.setFont(mono_font(7, bold=True))
        for p_lbl in (self._secure_pill, self._link_pill):
            p_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            p_lbl.setFixedHeight(26)
            lay.addWidget(p_lbl)

        self._gear_btn = QPushButton("⚙")
        self._gear_btn.setObjectName("IconBtn")
        self._gear_btn.setFixedSize(34, 34)
        self._gear_btn.setFont(display_font(14, bold=True))
        self._gear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._gear_btn.setToolTip("Open System Settings Drawer")
        self._gear_btn.clicked.connect(self._toggle_settings_drawer)
        lay.addWidget(self._gear_btn)
        return bar

    # ── Left Column (3 Stacked Cards) ────────────────────────────────────────
    def _build_left_column(self) -> QWidget:
        col = QWidget()
        col.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(col)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        # 1. OS Card (strictly synced to current OS; click to toggle Spidervis)
        os_card, os_lay, _ = _make_card("OPERATING SYSTEM", self._pal)
        os_row = QHBoxLayout()
        os_row.setSpacing(8)
        self._os_mode_btn = QPushButton(f"OS - {self._os_name}")
        self._os_mode_btn.setObjectName("ActiveCyanPill")
        self._os_mode_btn.setFont(mono_font(8, bold=True))
        self._os_mode_btn.setFixedHeight(32)
        self._os_mode_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._os_mode_btn.setToolTip("Click to toggle ULTRAVIS / SPIDERVIS mode")
        self._os_mode_btn.clicked.connect(self._cycle_os_mode)
        os_row.addWidget(self._os_mode_btn, stretch=1)

        # Live operating mode: NORMAL / STANDBY / SPIDER / SPIDER STB
        self._mode_pill = QLabel("NORMAL")
        self._mode_pill.setFont(mono_font(8, bold=True))
        self._mode_pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._mode_pill.setFixedHeight(32)
        self._mode_pill.setMinimumWidth(86)
        os_row.addWidget(self._mode_pill)
        os_lay.addLayout(os_row)
        lay.addWidget(os_card)

        # 2. HARDWARE TELEMETRY Card (CPU/GPU analog needles + simple NET/TEMP bars)
        hw_card, hw_lay, _ = _make_card("HARDWARE TELEMETRY", self._pal)
        dial_row = QHBoxLayout()
        dial_row.setSpacing(8)
        self._g_cpu = SemiCircularGauge("CPU", "pri", self._pal)
        self._g_gpu = SemiCircularGauge("GPU", "sec", self._pal)
        dial_row.addWidget(self._g_cpu)
        dial_row.addWidget(self._g_gpu)
        hw_lay.addLayout(dial_row)

        self._g_net = SimpleMetricBar("NET", "pri", self._pal)
        self._g_tmp = SimpleMetricBar("TEMP", "sec", self._pal)
        hw_lay.addWidget(self._g_net)
        hw_lay.addWidget(self._g_tmp)
        lay.addWidget(hw_card)

        # 3. MEDIA PLAYER & AUDIO MIXER Card
        media_card, media_lay, _ = _make_card("", self._pal)
        self._media = MediaPlayerCard(self._pal)
        self._media.action_triggered.connect(self._on_media_action)
        media_lay.addWidget(self._media)
        lay.addWidget(media_card)
        lay.addStretch()          # telemetry and media stay compact
        return col

    # ── Center Column (Mission Banner + 60 FPS Orbital Core) ─────────────────
    def _build_center_column(self) -> QWidget:
        col = QWidget()
        col.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(col)
        lay.setContentsMargins(0, 0, 0, 0)
        self._core = OrbitalCoreWidget(self._pal)
        self._core.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        lay.addWidget(self._core, stretch=1)
        return col

    # ── Right Column (4 Stacked Cards) ───────────────────────────────────────
    def _build_right_column(self) -> QWidget:
        col = QWidget()
        col.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(col)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        # 1. NETWORK THROUGHPUT Card (single smooth cyan spline chart)
        net_card, net_lay, _ = _make_card("NETWORK THROUGHPUT", self._pal)
        self._net_chart = NetworkSplineChart(self._pal)
        net_lay.addWidget(self._net_chart)
        lay.addWidget(net_card)

        # 2. FIREWALL & NETWORK TOPOLOGY Card
        fw_card, fw_lay, _ = _make_card("FIREWALL & NETWORK TOPOLOGY", self._pal)
        self._topology = TopologyMeshWidget(self._pal)
        fw_lay.addWidget(self._topology)
        lay.addWidget(fw_card, stretch=1)

        # 3. SPATIAL TRACKING Card
        sp_card, sp_lay, _ = _make_card("SPATIAL TRACKING", self._pal)
        sp_row = QHBoxLayout()
        sp_row.setSpacing(10)
        self._radar = RadarReticle(self._pal)
        sp_row.addWidget(self._radar)

        coords = QVBoxLayout()
        coords.setSpacing(2)
        self._sp_lines = [
            QLabel("LAT: 34.05° N  |  LON: 118.24° W"),
            QLabel("ALT: 420.19 KM"),
            QLabel("ORBITAL LOCK: SECURE"),
        ]
        for lbl in self._sp_lines:
            lbl.setFont(mono_font(7, bold=True))
            lbl.setStyleSheet(f"color: {self._pal.text}; border: none; background: transparent;")
            coords.addWidget(lbl)
        self._gps_badge = QLabel("●  GPS / ORBITAL LOCK: ACTIVE")
        self._gps_badge.setFont(mono_font(6, bold=True))
        self._gps_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._gps_badge.setFixedHeight(22)
        coords.addWidget(self._gps_badge)
        sp_row.addLayout(coords, stretch=1)
        sp_lay.addLayout(sp_row)
        lay.addWidget(sp_card)

        # 4. SYSTEM HEALTH & DATA UPLINK Card
        hl_card, hl_lay, _ = _make_card("SYSTEM HEALTH & DATA UPLINK", self._pal)
        hl_grid = QGridLayout()
        hl_grid.setSpacing(4)
        self._lbl_procs = QLabel("PROCS: 257 ACTIVE")
        self._lbl_threads = QLabel("THREADS: DAEMON SYNC")
        self._lbl_ram = QLabel("RAM LOAD: 73% OPTIMAL")
        self._lbl_integ = QLabel("INTEGRITY: 100% OK")
        for idx, lbl in enumerate((self._lbl_procs, self._lbl_threads, self._lbl_ram, self._lbl_integ)):
            lbl.setFont(mono_font(7, bold=True))
            lbl.setStyleSheet(f"color: {self._pal.text}; border: none; background: transparent;")
            hl_grid.addWidget(lbl, idx // 2, idx % 2)
        hl_lay.addLayout(hl_grid)

        self._drop_zone = DataUplinkDropZone(self._pal)
        self._drop_zone.file_ingested.connect(self._on_file_ingested)
        hl_lay.addWidget(self._drop_zone)
        lay.addWidget(hl_card)
        return col

    # ── Bottom Full-Width Cyber-Terminal Console ─────────────────────────────
    def _build_bottom_console(self) -> QWidget:
        card, lay, _ = _make_card("CYBER-TERMINAL", self._pal)
        card.setFixedHeight(148)

        row = QHBoxLayout()
        row.setSpacing(12)

        # Left side: timestamped color-coded log feed
        self._log = QTextEdit()
        self._log.setObjectName("TerminalLog")
        self._log.setReadOnly(True)
        self._log.setFont(mono_font(8))
        row.addWidget(self._log, stretch=42)

        # Right side: command console & quick status pills
        right = QVBoxLayout()
        right.setSpacing(8)
        sub_hdr = QLabel("⌨  CYBER-TERMINAL & COMMAND CONSOLE")
        sub_hdr.setFont(mono_font(7, bold=True))
        sub_hdr.setStyleSheet(f"color: {self._pal.text_dim}; border: none; background: transparent;")
        right.addWidget(sub_hdr)

        inp_row = QHBoxLayout()
        inp_row.setSpacing(8)
        self._cmd_input = QLineEdit()
        self._cmd_input.setObjectName("CmdInput")
        self._cmd_input.setPlaceholderText("ENTER TACTICAL COMMAND... [ENTER]")
        self._cmd_input.setFont(mono_font(9))
        self._cmd_input.setFixedHeight(36)
        self._cmd_input.returnPressed.connect(self._execute_command)
        inp_row.addWidget(self._cmd_input, stretch=1)

        attach_btn = QPushButton("📎")
        attach_btn.setObjectName("IconBtn")
        attach_btn.setFixedSize(36, 36)
        attach_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        attach_btn.setToolTip("Attach file to Data Uplink")
        attach_btn.clicked.connect(self._attach_via_dialog)
        inp_row.addWidget(attach_btn)

        # The MIC / HOTKEY / INTERRUPT buttons that used to sit here were
        # duplicates of the same buttons in the top header, so they are gone.
        right.addLayout(inp_row)

        credit_row = QHBoxLayout()
        credit_row.addStretch()
        self._credit_btn = QPushButton("By - Prikshit Anand")
        self._credit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._credit_btn.setFont(mono_font(7, bold=True))
        self._credit_btn.setToolTip("Open @prikshit_anand on Instagram")
        self._credit_btn.setStyleSheet(
            f"QPushButton {{ background: transparent; color: {self._pal.text_dim}; border: none; padding: 2px 4px; }}"
            f"QPushButton:hover {{ color: {self._pal.pri}; text-decoration: underline; }}"
        )
        self._credit_btn.clicked.connect(
            lambda: webbrowser.open("https://www.instagram.com/prikshit_anand/")
        )
        credit_row.addWidget(self._credit_btn)
        right.addLayout(credit_row)
        row.addLayout(right, stretch=58)
        lay.addLayout(row)
        return card

    # ── Theme Switching (ULTRAVIS Cyan ↔ SPIDERVIS Neon Red) ────────────────
    def _apply_theme(self, pal: Palette) -> None:
        self._pal = pal
        self._spider_mode = pal.is_spider
        self.setStyleSheet(build_qss(pal))
        self._bg.set_palette_theme(pal)
        self._core.set_palette_theme(pal)
        self._g_cpu.set_palette_theme(pal)
        self._g_gpu.set_palette_theme(pal)
        self._g_net.set_palette_theme(pal)
        self._g_tmp.set_palette_theme(pal)
        self._net_chart.set_palette_theme(pal)
        self._topology.set_palette_theme(pal)
        self._radar.set_palette_theme(pal)
        self._media.set_palette_theme(pal)
        self._drop_zone.set_palette_theme(pal)
        self._settings.set_palette_theme(pal)
        self._settings.set_spider_checked(self._spider_mode)

        if self._spider_mode:
            self._brand_lbl.setText('SPIDER <span style="color:#FF073A;">&#x1F577;</span> VIS')
            self.setWindowTitle("SPIDERVIS // RED OPS COMMAND CENTER — v2.4 • CORE ONLINE")
        else:
            self._brand_lbl.setText("ULTRAVIS")
            self.setWindowTitle("ULTRAVIS // TACTICAL COMMAND CENTER — v2.4 • CORE ONLINE")

        self._brand_lbl.setStyleSheet(f"color: {pal.text_bright}; border: none; background: transparent;")
        self._clock_lbl.setStyleSheet(f"color: {pal.text_bright}; border: none; background: transparent;")
        self._date_lbl.setStyleSheet(f"color: {pal.text_dim}; border: none; background: transparent;")
        for p_lbl in (self._secure_pill, self._link_pill):
            p_lbl.setStyleSheet(
                f"color: {pal.sec}; background: {pal.pri_glow};"
                f"border: 1px solid {pal.sec}; border-radius: 6px; padding: 0 9px;"
            )
        self._gps_badge.setStyleSheet(
            f"color: {pal.sec}; background: {pal.pri_glow};"
            f"border: 1px solid {pal.sec}; border-radius: 6px; padding: 0 8px;"
        )
        for lbl in self._sp_lines + [self._lbl_procs, self._lbl_threads, self._lbl_ram, self._lbl_integ]:
            lbl.setStyleSheet(f"color: {pal.text}; border: none; background: transparent;")
        self._update_mode_pill()

    def _set_spider_mode(self, enabled: bool) -> None:
        if enabled == self._spider_mode:
            return
        self._apply_theme(SPIDER_PALETTE if enabled else CYAN_PALETTE)
        self._assistant.set_spider_mode(enabled)
        self._os_mode_btn.setText(f"OS - {self._os_name}")
        self._update_mode_pill()
        if hasattr(self, "_credit_btn"):
            self._credit_btn.setStyleSheet(
                f"QPushButton {{ background: transparent; color: {self._pal.text_dim}; border: none; padding: 2px 4px; }}"
                f"QPushButton:hover {{ color: {self._pal.pri}; text-decoration: underline; }}"
            )
        name = "SPIDERVIS (Neon Red)" if enabled else "ULTRAVIS (Tactical Cyan)"
        self._append_log("SYS", f"Switched active identity to {name}.")
        self._core.trigger_pulse(1.0)

    # ── Interactive Handlers ─────────────────────────────────────────────────
    def _tick_clock(self) -> None:
        self._clock_lbl.setText(time.strftime("%H:%M:%S"))
        self._date_lbl.setText(time.strftime("%a %d %b %Y").upper())

    def _poll_telemetry(self) -> None:
        s = self._telemetry.sample()
        cpu_tag = "PASS" if s.cpu_pct < 60 else ("LOAD" if s.cpu_pct < 85 else "HIGH")
        gpu_tag = "IDLE" if s.gpu_pct < 35 else "ACTIVE"
        tmp_tag = "COOL" if s.temp_c < 65 else ("WARM" if s.temp_c < 80 else "HOT")
        ram_tag = "OPTIMAL" if s.ram_pct < 78 else "HIGH"

        self._g_cpu.set_reading(s.cpu_pct, f"{s.cpu_pct:.0f}% • {cpu_tag}")
        self._g_gpu.set_reading(s.gpu_pct, f"{s.gpu_pct:.0f}% • {gpu_tag}")
        net_pct = min(100.0, s.net_mbs * 12.0)
        self._g_net.set_reading(net_pct, f"{s.net_mbs:.2f} MB/s • SYNC")
        tmp_pct = min(100.0, max(0.0, (s.temp_c - 20.0) * 1.25))
        self._g_tmp.set_reading(tmp_pct, f"{s.temp_c:.0f}°C • {tmp_tag}")

        self._net_chart.push_sample(s.net_down_kbs, s.net_up_kbs)
        self._topology.set_listen_ports(s.listen_ports)

        self._lbl_procs.setText(f"PROCS: {s.procs} ACTIVE")
        self._lbl_threads.setText(f"THREADS: {s.threads} SYNC")
        self._lbl_ram.setText(f"RAM LOAD: {s.ram_pct:.0f}% {ram_tag}")
        self._lbl_integ.setText("INTEGRITY: 100% OK")

    def _run_startup_popups(self) -> None:
        if load_saved_api_key():
            if self._assistant.reload_api_key():
                self._append_log("SEC", "Saved Gemini API key loaded — key setup skipped.")
                self._append_log("SYS", "API key uplink verified — live voice & chat active.")
        else:
            self._open_api_key_popup()
        self._open_voice_popup()

    def _open_api_key_popup(self) -> None:
        dlg = ApiKeyDialog(self._pal, self)
        dlg.key_saved.connect(
            lambda _k: self._append_log("SEC", "Gemini API key saved to config/api_keys.json.")
        )
        dlg.exec()
        if self._assistant.reload_api_key() or load_saved_api_key():
            self._append_log("SYS", "API key uplink verified — live voice & chat active.")
        else:
            self._append_log("SYS", "Running in offline HUD mode — type 'api' anytime to add your key.")

    def _on_mic_level(self, lvl: float) -> None:
        self._core.set_level(lvl if (self._mic_active and not self._standby) else 0.0)
        if lvl > 0.08 and not self._standby and self._mic_active:
            self._core.trigger_pulse(min(1.0, lvl))

    def _on_ai_speaking(self, speaking: bool) -> None:
        self._core.set_speaking(speaking)
        if self._standby:
            return
        if speaking:
            self._core.set_state("SPEAKING")
        else:
            self._core.set_state("LISTENING" if self._mic_active else "MUTED")

    def _on_voice_command(self, cmd: str) -> None:
        if cmd == "spider_on":
            self._set_spider_mode(True)
        elif cmd == "spider_off":
            self._set_spider_mode(False)
        elif cmd == "standby" and not self._standby:
            self._toggle_standby()
        elif cmd == "resume" and self._standby:
            self._toggle_standby()

    def closeEvent(self, event) -> None:
        try:
            self._assistant.stop()
        except Exception:
            pass
        try:
            self._media_watch.stop()
        except Exception:
            pass
        super().closeEvent(event)

    def _open_voice_popup(self) -> None:
        dlg = VoiceRecognitionDialog(self._pal, self)
        dlg.voice_verified.connect(
            lambda _ok: self._append_log("SEC", "Voice ID signature verified — owner lock active.")
        )
        dlg.exec()

    def _do_interrupt(self) -> None:
        self._core.trigger_interrupt()
        self._append_log("CMD", "Interrupt signal [ESC] triggered — current operation halted.")

    def _toggle_mic(self) -> None:
        self._mic_active = not self._mic_active
        self._assistant.set_mic_enabled(self._mic_active)
        txt = "MIC: ACTIVE" if self._mic_active else "MIC: MUTED"
        self._btn_mic.setText(txt)
        obj = "ActiveCyanPill" if self._mic_active else "DangerPill"
        self._btn_mic.setObjectName(obj)
        self._btn_mic.style().unpolish(self._btn_mic)
        self._btn_mic.style().polish(self._btn_mic)
        if not self._standby:
            self._core.set_state("LISTENING" if self._mic_active else "MUTED")
        self._append_log("SYS", f"Microphone state changed -> {txt}")

    def _toggle_standby(self) -> None:
        self._standby = not self._standby
        self._assistant.set_standby(self._standby)
        if self._standby:
            self._core.set_state("STANDBY")
            self._btn_standby.setText("RESUME [CTRL+B]")
            self._btn_standby.setObjectName("WarnPill")
            self._append_log("SYS", "STANDBY engaged — core identity shatter active.")
            self._update_mode_pill()
        else:
            self._core.set_state("LISTENING" if self._mic_active else "MUTED")
            self._btn_standby.setText("STANDBY [CTRL+B]")
            self._btn_standby.setObjectName("ActiveCyanPill")
            self._append_log("SYS", "Active mode restored — core identity reassembled.")
        self._btn_standby.style().unpolish(self._btn_standby)
        self._btn_standby.style().polish(self._btn_standby)
        self._update_mode_pill()

    def _toggle_gesture(self) -> None:
        self._gesture_on = not self._gesture_on
        self._btn_gesture.setText(f"GESTURE: {'ON' if self._gesture_on else 'OFF'}")
        self._append_log("SYS", f"Gesture tracking {'enabled' if self._gesture_on else 'disabled'}.")

    def _cycle_os_mode(self) -> None:
        self._set_spider_mode(not self._spider_mode)

    def _toggle_settings_drawer(self) -> None:
        if self._settings.isVisible():
            self._settings.hide()
        else:
            self._position_settings_drawer()
            self._settings.show()
            self._settings.raise_()

    def _position_settings_drawer(self) -> None:
        self._settings.adjustSize()
        x = max(12, self.width() - self._settings.width() - 18)
        y = 74
        self._settings.move(x, y)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "_settings") and self._settings.isVisible():
            self._position_settings_drawer()

    def _on_setting_toggled(self, key: str, checked: bool) -> None:
        if key == "Spider Mode (SPIDERVIS)":
            self._set_spider_mode(checked)
        else:
            self._append_log("SYS", f"Setting '{key}' -> {'ON' if checked else 'OFF'}")

    def _toggle_fullscreen(self) -> None:
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    def _attach_via_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Select File for Data Uplink")
        if path:
            self._append_log("CMD", f"Attached file: {Path(path).name}")

    def _update_mode_pill(self) -> None:
        """Show the live mode next to the OS name: NORMAL / STANDBY / SPIDER."""
        if not hasattr(self, "_mode_pill"):
            return
        pal = self._pal
        if self._spider_mode and self._standby:
            text, col = "SPIDER STB", pal.warn
        elif self._spider_mode:
            text, col = "SPIDER", pal.pri
        elif self._standby:
            text, col = "STANDBY", pal.warn
        else:
            text, col = "NORMAL", pal.pri
        self._mode_pill.setText(text)
        self._mode_pill.setToolTip("Current operating mode")
        self._mode_pill.setStyleSheet(
            f"QLabel {{ color: {col}; background: {pal.pri_glow};"
            f" border: 1px solid {col}; border-radius: 7px; padding: 0 10px; }}"
        )

    def _on_media_state(self, state) -> None:
        try:
            self._media.set_media_state(state or {})
        except Exception:
            pass

    def _on_media_action(self, act: str) -> None:
        self._append_log("SYS", f"Media control: {act}")
        try:
            self._media_watch.send(act)
        except Exception:
            pass

    def _on_file_ingested(self, path: str) -> None:
        p = Path(path)
        self._append_log("CMD", f"Data uplink staged: {p.name}")
        if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".bmp", ".webp", ".gif"):
            if self._core.set_image(path):
                self._append_log("SYS", f"Photo shown in the core: {p.name}")

    def _append_log(self, tag: str, message: str) -> None:
        ts = time.strftime("%H:%M:%S")
        tag_colors = {
            "SYS": self._pal.pri,
            "NET": self._pal.sec,
            "SEC": self._pal.sec,
            "CMD": self._pal.warn,
        }
        col = tag_colors.get(tag, self._pal.text)
        html = (
            f'<span style="color:{self._pal.text_dim};">[{ts}]</span> '
            f'<span style="color:{col};font-weight:bold;">[{tag}]</span> '
            f'<span style="color:{self._pal.text};">{message}</span>'
        )
        self._log.append(html)

    def _seed_boot_logs(self) -> None:
        self._append_log("SYS", "ULTRAVIS tactical command runtime initialized...")
        self._append_log("NET", "Telemetry bus & live psutil sensors active.")
        self._append_log("SEC", "Kernel integrity shield verified (0 threats).")
        self._append_log("CMD", "Awaiting operator directive... Try 'switch to spidervis' or 'help'.")
        self._append_log("SYS", "Listen/standby hotkey ready — Ctrl+B.")

    def _execute_command(self) -> None:
        raw = self._cmd_input.text().strip()
        if not raw:
            return
        self._cmd_input.clear()
        self._append_log("CMD", f"&gt; {raw}")
        self._core.trigger_pulse(0.9)

        low = raw.lower()
        if any(k in low for k in ("switch to spidervis", "spidervis", "spider mode")):
            self._set_spider_mode(True)
        elif any(k in low for k in ("switch to ultravis", "normal mode", "ultravis mode")):
            self._set_spider_mode(False)
        elif "standby" in low or low == "sleep":
            if not self._standby:
                self._toggle_standby()
        elif any(k in low for k in ("resume", "wake", "active")):
            if self._standby:
                self._toggle_standby()
        elif low == "clear":
            self._log.clear()
        elif low == "status":
            s = self._telemetry.sample()
            self._append_log(
                "SYS",
                f"CPU {s.cpu_pct:.0f}% | RAM {s.ram_pct:.0f}% | PROCS {s.procs} | PORTS {s.listen_ports} LISTEN",
            )
        elif low in ("api", "api key", "apikey"):
            self._open_api_key_popup()
        elif low in ("voice", "voice test", "voice id"):
            self._open_voice_popup()
        elif low == "help":
            self._append_log(
                "SYS",
                "Commands: switch to spidervis | switch to ultravis | standby | resume | status | api | voice | clear | help",
            )
        else:
            self._assistant.ask_text(raw)


def main() -> int:
    app = QApplication(sys.argv)
    win = UltravisDashboard()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
