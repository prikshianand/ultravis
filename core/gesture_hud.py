"""
core/gesture_hud.py — ULTRAVIS Live Adaptive Gesture Control HUD

Floating, always-on-top, frameless tactical HUD window showing:
  - Live mirrored camera feed with AI hand skeleton / adaptive hull overlay
  - Real-time gesture state, openness & pinch confidence meters
  - Active/dragged PC window readout and 2x open+close countdown bar
  - One-click controls for Calibration, PC Control toggle, Pause, and Close
"""

from __future__ import annotations

import platform
from typing import Optional

import cv2
import numpy as np
from PyQt6.QtCore import QPoint, Qt, pyqtSignal
from PyQt6.QtGui import QFont, QGuiApplication, QImage, QPixmap
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


_OS = platform.system()


class _Palette:
    BG = "#020702"
    PANEL = "#040f04"
    PANEL2 = "#071807"
    BORDER = "#143d0c"
    BORDER_B = "#2fb818"
    PRI = "#39ff14"
    PRI_DIM = "#1d9c09"
    ACC = "#66ff33"
    AMBER = "#f59e0b"
    RED = "#ff2e2e"
    TEXT = "#dcfcd6"
    TEXT_DIM = "#639e58"
    WHITE = "#f3fff0"
    BAR_BG = "#0c2408"


def _mono(size: int, bold: bool = False) -> QFont:
    fam = "Consolas" if _OS == "Windows" else "Courier New"
    f = QFont(fam, size, QFont.Weight.Bold if bold else QFont.Weight.Normal)
    f.setStyleHint(QFont.StyleHint.Monospace)
    return f


def _display(size: int) -> QFont:
    fam = "Bahnschrift" if _OS == "Windows" else "Segoe UI"
    f = QFont(fam, size, QFont.Weight.Bold)
    f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.1)
    return f


class GestureHUDWindow(QWidget):
    """Floating Live Gesture Control HUD (thread-safe via Qt signals)."""

    # Thread-safe incoming signals (can be emitted from GestureTracker worker thread)
    frame_received = pyqtSignal(object)     # np.ndarray (BGR)
    telemetry_received = pyqtSignal(dict)   # telemetry dict

    # Outgoing UI control signals
    close_requested = pyqtSignal()
    calibrate_requested = pyqtSignal()
    pause_toggled = pyqtSignal(bool)
    pc_control_toggled = pyqtSignal(bool)

    _W = 340
    _CAM_W = 316
    _CAM_H = 224

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle("ULTRAVIS LIVE GESTURE HUD")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setWindowOpacity(0.95)
        self.setFixedWidth(self._W)

        self._drag_offset: Optional[QPoint] = None
        self._paused = False
        self._pc_enabled = True

        self._build_ui()
        self._position_bottom_right()

        self.frame_received.connect(self._update_frame)
        self.telemetry_received.connect(self._update_telemetry)

    def _build_ui(self) -> None:
        self.setStyleSheet(f"""
            QWidget#hud_root {{
                background: {_Palette.BG};
                border: 1px solid {_Palette.PRI};
                border-radius: 6px;
            }}
            QLabel {{
                color: {_Palette.TEXT};
                background: transparent;
            }}
            QProgressBar {{
                background: {_Palette.BAR_BG};
                border: 1px solid {_Palette.BORDER};
                border-radius: 2px;
                height: 8px;
                text-align: center;
                color: transparent;
            }}
            QProgressBar::chunk {{
                background: {_Palette.PRI};
                border-radius: 1px;
            }}
            QPushButton {{
                background: {_Palette.PANEL2};
                color: {_Palette.PRI};
                border: 1px solid {_Palette.BORDER_B};
                border-radius: 3px;
                padding: 3px 6px;
            }}
            QPushButton:hover {{
                background: #0d2b0d;
                border-color: {_Palette.PRI};
            }}
            QPushButton:checked {{
                background: #1a3b14;
                color: {_Palette.WHITE};
                border-color: {_Palette.ACC};
            }}
        """)
        self.setObjectName("hud_root")

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 9)
        root.setSpacing(6)

        # ── Header Bar (draggable) ────────────────────────────────────────────
        hdr = QHBoxLayout()
        hdr.setSpacing(6)

        dot = QLabel("●")
        dot.setFont(_mono(9, bold=True))
        dot.setStyleSheet(f"color: {_Palette.PRI};")
        hdr.addWidget(dot)
        self._dot_lbl = dot

        title = QLabel("LIVE GESTURE HUD")
        title.setFont(_display(9))
        title.setStyleSheet(f"color: {_Palette.WHITE};")
        hdr.addWidget(title)
        hdr.addStretch()

        self._engine_lbl = QLabel("AI INIT")
        self._engine_lbl.setFont(_mono(7, bold=True))
        self._engine_lbl.setStyleSheet(
            f"color: {_Palette.ACC}; background: {_Palette.PANEL2}; "
            f"border: 1px solid {_Palette.BORDER}; border-radius: 3px; padding: 1px 5px;"
        )
        hdr.addWidget(self._engine_lbl)

        close_btn = QPushButton("✕")
        close_btn.setFixedSize(20, 20)
        close_btn.setFont(_mono(8, bold=True))
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setStyleSheet(
            f"color: {_Palette.RED}; border: 1px solid {_Palette.BORDER}; "
            f"background: {_Palette.PANEL}; padding: 0;"
        )
        close_btn.setToolTip("Close Live HUD & Stop Gestures (or Open+Close Hand 2×)")
        close_btn.clicked.connect(self.close_requested.emit)
        hdr.addWidget(close_btn)
        root.addLayout(hdr)

        # ── Live Camera Canvas ────────────────────────────────────────────────
        self._cam_lbl = QLabel("INITIALIZING CAMERA AI…")
        self._cam_lbl.setFixedSize(self._CAM_W, self._CAM_H)
        self._cam_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._cam_lbl.setFont(_mono(8, bold=True))
        self._cam_lbl.setStyleSheet(
            f"background: {_Palette.PANEL}; color: {_Palette.TEXT_DIM}; "
            f"border: 1px solid {_Palette.BORDER_B}; border-radius: 4px;"
        )
        root.addWidget(self._cam_lbl, alignment=Qt.AlignmentFlag.AlignCenter)

        # ── State & Action Banner ─────────────────────────────────────────────
        state_row = QHBoxLayout()
        self._state_lbl = QLabel("TRACKING")
        self._state_lbl.setFont(_mono(9, bold=True))
        self._state_lbl.setStyleSheet(f"color: {_Palette.PRI};")
        state_row.addWidget(self._state_lbl)
        state_row.addStretch()

        self._fps_lbl = QLabel("-- FPS")
        self._fps_lbl.setFont(_mono(8))
        self._fps_lbl.setStyleSheet(f"color: {_Palette.TEXT_DIM};")
        state_row.addWidget(self._fps_lbl)
        root.addLayout(state_row)

        self._action_lbl = QLabel("READY • SHOW HAND TO CAMERA")
        self._action_lbl.setFont(_mono(7, bold=True))
        self._action_lbl.setStyleSheet(
            f"color: {_Palette.AMBER}; background: {_Palette.PANEL2}; "
            f"border: 1px solid {_Palette.BORDER}; border-radius: 3px; padding: 3px 6px;"
        )
        self._action_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        root.addWidget(self._action_lbl)


        # ── Divider ───────────────────────────────────────────────────────────
        div = QFrame()
        div.setFrameShape(QFrame.Shape.HLine)
        div.setStyleSheet(f"color: {_Palette.BORDER}; background: {_Palette.BORDER}; max-height: 1px;")
        root.addWidget(div)

        # ── Control Buttons ───────────────────────────────────────────────────
        btn_row = QHBoxLayout()
        btn_row.setSpacing(5)

        cal_btn = QPushButton("CAL")
        cal_btn.setFont(_mono(7, bold=True))
        cal_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cal_btn.setToolTip("Run adaptive calibration (open & close hand slowly)")
        cal_btn.clicked.connect(self.calibrate_requested.emit)
        btn_row.addWidget(cal_btn)

        self._pc_btn = QPushButton("PC CTRL: ON")
        self._pc_btn.setFont(_mono(7, bold=True))
        self._pc_btn.setCheckable(True)
        self._pc_btn.setChecked(True)
        self._pc_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._pc_btn.clicked.connect(self._on_pc_clicked)
        btn_row.addWidget(self._pc_btn)

        self._pause_btn = QPushButton("PAUSE")
        self._pause_btn.setFont(_mono(7, bold=True))
        self._pause_btn.setCheckable(True)
        self._pause_btn.setChecked(False)
        self._pause_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._pause_btn.clicked.connect(self._on_pause_clicked)
        btn_row.addWidget(self._pause_btn)

        root.addLayout(btn_row)

        # ── Gesture Legend ────────────────────────────────────────────────────
        legend = QLabel(
            "INDEX FINGER → MOVE CURSOR\n"
            "SHAKE FINGER → SELECT WINDOW\n"
            "PINCH → DRAG THAT WINDOW\n"
            "OPEN+CLOSE ×2 → CLOSE HUD & GESTURES"
        )
        legend.setFont(_mono(6))
        legend.setAlignment(Qt.AlignmentFlag.AlignCenter)
        legend.setStyleSheet(f"color: {_Palette.TEXT_DIM};")
        root.addWidget(legend)

    def _position_bottom_right(self) -> None:
        self.adjustSize()
        screen = QGuiApplication.primaryScreen()
        if not screen:
            return
        geo = screen.availableGeometry()
        x = geo.right() - self.width() - 18
        y = geo.bottom() - self.height() - 18
        self.move(max(geo.left(), x), max(geo.top(), y))

    def _on_pc_clicked(self, checked: bool) -> None:
        self._pc_enabled = bool(checked)
        self._pc_btn.setText("PC CTRL: ON" if checked else "PC CTRL: OFF")
        self.pc_control_toggled.emit(self._pc_enabled)

    def _on_pause_clicked(self, checked: bool) -> None:
        self._paused = bool(checked)
        self._pause_btn.setText("RESUME" if checked else "PAUSE")
        self.pause_toggled.emit(self._paused)

    # ── Mouse drag so user can reposition the floating HUD freely ─────────────
    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:
        self._drag_offset = None
        event.accept()

    # ── Thread-safe Slots ─────────────────────────────────────────────────────
    def _update_frame(self, frame_bgr: object) -> None:
        if frame_bgr is None or not isinstance(frame_bgr, np.ndarray):
            return
        try:
            rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
            h, w, ch = rgb.shape
            bytes_per_line = ch * w
            qimg = QImage(rgb.data, w, h, bytes_per_line, QImage.Format.Format_RGB888)
            pix = QPixmap.fromImage(qimg).scaled(
                self._CAM_W,
                self._CAM_H,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.FastTransformation,
            )
            self._cam_lbl.setPixmap(pix)
        except Exception:
            pass

    def _update_telemetry(self, data: dict) -> None:
        if not isinstance(data, dict):
            return

        err = data.get("error")
        if err:
            self._state_lbl.setText("CAMERA ERROR")
            self._state_lbl.setStyleSheet(f"color: {_Palette.RED};")
            self._action_lbl.setText(str(err)[:44])
            self._dot_lbl.setStyleSheet(f"color: {_Palette.RED};")
            return

        engine = str(data.get("engine", "AI"))
        self._engine_lbl.setText(engine)

        fps = float(data.get("fps", 0.0))
        self._fps_lbl.setText(f"{fps:4.1f} FPS")

        label = str(data.get("gesture_label", "TRACKING"))
        is_pinching = bool(data.get("is_pinching", False))
        cycle_count = int(data.get("cycle_count", 0))
        cycle_prog = float(data.get("cycle_progress", 0.0))
        hand_ok = bool(data.get("hand_detected", False))

        self._state_lbl.setText(label)
        if is_pinching:
            self._state_lbl.setStyleSheet(f"color: {_Palette.AMBER};")
            self._dot_lbl.setStyleSheet(f"color: {_Palette.AMBER};")
        elif cycle_count >= 1:
            self._state_lbl.setStyleSheet(f"color: {_Palette.RED};")
            self._dot_lbl.setStyleSheet(f"color: {_Palette.RED};")
        elif hand_ok:
            self._state_lbl.setStyleSheet(f"color: {_Palette.PRI};")
            self._dot_lbl.setStyleSheet(f"color: {_Palette.PRI};")
        else:
            self._state_lbl.setStyleSheet(f"color: {_Palette.TEXT_DIM};")
            self._dot_lbl.setStyleSheet(f"color: {_Palette.PRI_DIM};")

