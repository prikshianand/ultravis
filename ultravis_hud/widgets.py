"""Custom QPainter widgets for the ULTRAVIS Tactical Command Center HUD."""
from __future__ import annotations

import math
import platform
import random
import threading
from pathlib import Path

from PyQt6.QtCore import QLineF, QObject, QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QDragEnterEvent,
    QDropEvent,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PyQt6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from theme import CYAN_PALETTE, Palette, display_font, mono_font, qcol


def _draw_corner_brackets(p: QPainter, r: QRectF, col: QColor, size: float = 7.0, width: float = 1.5) -> None:
    p.save()
    p.setPen(QPen(col, width))
    p.drawLine(QPointF(r.left(), r.top() + size), QPointF(r.left(), r.top()))
    p.drawLine(QPointF(r.left(), r.top()), QPointF(r.left() + size, r.top()))
    p.drawLine(QPointF(r.right() - size, r.top()), QPointF(r.right(), r.top()))
    p.drawLine(QPointF(r.right(), r.top()), QPointF(r.right(), r.top() + size))
    p.drawLine(QPointF(r.left(), r.bottom() - size), QPointF(r.left(), r.bottom()))
    p.drawLine(QPointF(r.left(), r.bottom()), QPointF(r.left() + size, r.bottom()))
    p.drawLine(QPointF(r.right() - size, r.bottom()), QPointF(r.right(), r.bottom()))
    p.drawLine(QPointF(r.right(), r.bottom()), QPointF(r.right(), r.bottom() - size))
    p.restore()


# ─────────────────────────────────────────────────────────────────────────────
# 1. Tactical Coordinate Grid Background
# ─────────────────────────────────────────────────────────────────────────────
class TacticalBackground(QWidget):
    """Deep slate-navy canvas overlaid with a subtle cyan coordinate grid."""

    def __init__(self, palette: Palette = CYAN_PALETTE, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("RootCanvas")
        self._pal = palette

    def set_palette_theme(self, pal: Palette) -> None:
        self._pal = pal
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        if not p.isActive():
            return
        pal = self._pal
        W, H = self.width(), self.height()
        p.fillRect(self.rect(), qcol(pal.bg))

        # Subtle radial atmospheric glow behind the center orbital core
        rg = QRadialGradient(W * 0.5, H * 0.44, max(W, H) * 0.52)
        rg.setColorAt(0.0, qcol(pal.pri_glow, 90))
        rg.setColorAt(0.55, qcol(pal.pri_glow, 22))
        rg.setColorAt(1.0, qcol(pal.dark, 110))
        p.fillRect(self.rect(), QBrush(rg))

        # Subtle coordinate grid
        p.setPen(QPen(qcol(pal.grid, 195), 1))
        step = 36
        for x in range(0, W, step):
            p.drawLine(x, 0, x, H)
        for y in range(0, H, step):
            p.drawLine(0, y, W, y)

        # Slightly brighter major grid lines
        p.setPen(QPen(qcol(pal.pri_dim, 34), 1))
        mstep = step * 3
        for x in range(0, W, mstep):
            p.drawLine(x, 0, x, H)
        for y in range(0, H, mstep):
            p.drawLine(0, y, W, y)
        p.end()


# ─────────────────────────────────────────────────────────────────────────────
# 2. Semicircular Analog Needle Gauge (Hardware Telemetry 2x2 Grid)
# ─────────────────────────────────────────────────────────────────────────────
class SemiCircularGauge(QWidget):
    """Animated semicircular analog needle gauge with glowing arc & tick marks."""

    def __init__(self, label: str, accent_role: str = "pri", palette: Palette = CYAN_PALETTE, parent=None) -> None:
        super().__init__(parent)
        self._label = label
        self._accent_role = accent_role  # "pri" | "sec"
        self._pal = palette
        self._target = 0.0
        self._current = 0.0
        self._readout = "0% • PASS"
        self.setMinimumSize(100, 76)

        self._anim = QTimer(self)
        self._anim.setInterval(16)
        self._anim.timeout.connect(self._tick)
        self._anim.start()

    def set_palette_theme(self, pal: Palette) -> None:
        self._pal = pal
        self.update()

    def set_reading(self, pct: float, readout: str) -> None:
        self._target = max(0.0, min(100.0, float(pct)))
        self._readout = readout
        self.update()

    def _tick(self) -> None:
        diff = self._target - self._current
        if abs(diff) > 0.15:
            self._current += diff * 0.14
            self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pal = self._pal
        accent = pal.sec if self._accent_role == "sec" else pal.pri
        if self._current > 85:
            accent = pal.danger
        elif self._current > 68:
            accent = pal.warn

        W, H = self.width(), self.height()
        R = min(W * 0.38, H * 0.40)
        cx = W * 0.5
        cy = H * 0.58
        arc_rect = QRectF(cx - R, cy - R, R * 2.0, R * 2.0)

        # Track arc (180° semicircle)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(qcol(pal.bar_bg, 220), 6.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(arc_rect, 180 * 16, -180 * 16)

        # Active glowing arc
        span = -180.0 * (self._current / 100.0)
        if abs(span) > 0.8:
            p.setPen(QPen(qcol(accent, 65), 11.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawArc(arc_rect, 180 * 16, int(span * 16))
            p.setPen(QPen(qcol(accent, 245), 5.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawArc(arc_rect, 180 * 16, int(span * 16))

        # Fine tick marks around semicircle
        for i in range(11):
            ang = math.radians(180.0 - i * 18.0)
            is_maj = (i % 2 == 0)
            r1 = R - (9.5 if is_maj else 6.8)
            r2 = R - 3.0
            tc = accent if (i * 10.0 <= self._current) else pal.border_hi
            p.setPen(QPen(qcol(tc, 210 if is_maj else 130), 1.3 if is_maj else 0.9))
            p.drawLine(
                QPointF(cx + math.cos(ang) * r1, cy - math.sin(ang) * r1),
                QPointF(cx + math.cos(ang) * r2, cy - math.sin(ang) * r2),
            )

        # Animated analog needle
        n_ang = math.radians(180.0 - 180.0 * (self._current / 100.0))
        nx = cx + math.cos(n_ang) * (R - 11.0)
        ny = cy - math.sin(n_ang) * (R - 11.0)
        p.setPen(QPen(qcol(pal.text_bright, 235), 1.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(cx, cy), QPointF(nx, ny))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(qcol(accent, 240)))
        p.drawEllipse(QPointF(cx, cy), 3.6, 3.6)

        # Center gauge title
        p.setFont(display_font(8, bold=True, spacing=0.9))
        p.setPen(QPen(qcol(pal.text_dim), 1))
        p.drawText(QRectF(cx - R, cy - R * 0.52, R * 2.0, 16), Qt.AlignmentFlag.AlignCenter, self._label)

        # Bottom live readout (e.g., "7% • PASS")
        p.setFont(mono_font(7, bold=True))
        p.setPen(QPen(qcol(pal.text_bright), 1))
        p.drawText(QRectF(2, cy + 6, W - 4, 14), Qt.AlignmentFlag.AlignCenter, self._readout)
        p.end()


# ─────────────────────────────────────────────────────────────────────────────
# 2b. Simple Horizontal Metric Bar (NET & TEMP — old UI simple form)
# ─────────────────────────────────────────────────────────────────────────────
class SimpleMetricBar(QWidget):
    """Clean, simple horizontal telemetry bar matching the classic UI style."""

    def __init__(self, label: str, accent_role: str = "pri", palette: Palette = CYAN_PALETTE, parent=None) -> None:
        super().__init__(parent)
        self._label = label
        self._accent_role = accent_role
        self._pal = palette
        self._pct = 0.0
        self._text = "--"
        self.setFixedHeight(26)

    def set_palette_theme(self, pal: Palette) -> None:
        self._pal = pal
        self.update()

    def set_reading(self, pct: float, text: str) -> None:
        self._pct = max(0.0, min(100.0, float(pct)))
        self._text = text
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pal = self._pal
        col = pal.sec if self._accent_role == "sec" else pal.pri
        if self._pct > 85:
            col = pal.danger
        elif self._pct > 68:
            col = pal.warn

        W = self.width()
        p.setFont(mono_font(7, bold=True))
        p.setPen(QPen(qcol(pal.text_dim), 1))
        p.drawText(QRectF(2, 0, W * 0.45, 14), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._label)
        p.setPen(QPen(qcol(pal.text_bright), 1))
        p.drawText(QRectF(W * 0.35, 0, W * 0.65 - 2, 14), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, self._text)

        track = QRectF(2, 15, max(10.0, W - 4), 6)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(qcol(pal.bar_bg, 230)))
        p.drawRoundedRect(track, 3.5, 3.5)

        fill_w = max(0.0, track.width() * (self._pct / 100.0))
        if fill_w > 1.0:
            p.setBrush(QBrush(qcol(col, 230)))
            p.drawRoundedRect(QRectF(track.left(), track.top(), fill_w, track.height()), 3.5, 3.5)
        p.end()


# ─────────────────────────────────────────────────────────────────────────────
# 3. 3D Concentric Orbital Core Widget (60 FPS)
# ─────────────────────────────────────────────────────────────────────────────
class OrbitalCoreWidget(QWidget):
    """60 FPS glowing 3D orbital gyroscope with mission banner & standby shatter."""

    def __init__(self, palette: Palette = CYAN_PALETTE, parent=None) -> None:
        super().__init__(parent)
        self._pal = palette
        self._phase = 0.0
        self._breath = 0.0
        self._speed = 1.0
        self._title_break = 0.0  # 0.0 = intact, 1.0 = completely shattered
        self._state = "LISTENING"
        self._spider_mode = False
        self._voice_verified = True
        self._pulse = 0.0
        self._interrupt_flash = 0.0
        self._image: QPixmap | None = None
        self._close_rect: QRectF | None = None
        # Live voice meter: mic level (user) and AI speech animation
        self._mic_level = 0.0
        self._level = 0.0
        self._speak = False
        self._speak_phase = 0.0
        self._chief_logo: QPixmap | None = None
        _logo_path = Path(__file__).resolve().parent / "chief_logo.png"
        if _logo_path.exists():
            _pm = QPixmap(str(_logo_path))
            if not _pm.isNull():
                self._chief_logo = _pm

        self._timer = QTimer(self)
        self._timer.setInterval(16)  # ~60 FPS
        self._timer.timeout.connect(self._step)
        self._timer.start()

    def set_palette_theme(self, pal: Palette) -> None:
        self._pal = pal
        self._spider_mode = pal.is_spider
        self.update()

    def set_state(self, state: str) -> None:
        self._state = state.upper()
        self.update()

    def set_spider_mode(self, enabled: bool) -> None:
        self._spider_mode = bool(enabled)
        self.update()

    def trigger_interrupt(self) -> None:
        self._interrupt_flash = 1.0
        self.update()

    def trigger_pulse(self, amount: float = 0.85) -> None:
        self._pulse = max(self._pulse, min(1.0, amount))

    def set_level(self, level: float) -> None:
        """Live microphone level (0..1). Drives the vibrating dots."""
        self._mic_level = max(0.0, min(1.0, float(level)))

    def set_speaking(self, speaking: bool) -> None:
        """True while ULTRAVIS speaks a reply. Drives the vibrating dots."""
        self._speak = bool(speaking)
        if not speaking:
            self._speak_phase = 0.0

    def set_image(self, path: str) -> bool:
        """Show an uploaded photo in the centre, where ULTRAVIS is written."""
        pm = QPixmap(str(path))
        if pm.isNull():
            return False
        self._image = pm
        self.update()
        return True

    def clear_image(self) -> None:
        self._image = None
        self._close_rect = None
        self.update()

    def mousePressEvent(self, event) -> None:
        if self._image is not None and self._close_rect is not None:
            pos = event.position()
            if self._close_rect.contains(pos):
                self.clear_image()
                return
        super().mousePressEvent(event)

    def _step(self) -> None:
        dt = 0.016
        in_standby = self._state in ("STANDBY", "SLEEPING")
        target_spd = 0.0 if in_standby else (1.45 if self._state == "PROCESSING" else 1.0)
        self._speed += (target_spd - self._speed) * 0.08
        if in_standby and self._speed < 0.04:
            self._speed = 0.0          # rings come to a full stop in STANDBY
        self._phase += dt * self._speed
        self._breath += dt * (1.2 if in_standby else 2.6)
        self._pulse = max(0.0, self._pulse - dt * 1.8)
        self._interrupt_flash = max(0.0, self._interrupt_flash - dt * 1.4)

        # Voice dots: follow the mic, or animate on their own while AI speaks
        if in_standby:
            target_lvl = 0.0
        elif self._speak:
            self._speak_phase += dt * 9.0
            wob = (
                0.48
                + 0.30 * math.sin(self._speak_phase * 1.7)
                + 0.18 * math.sin(self._speak_phase * 3.1 + 1.2)
                + 0.08 * math.sin(self._speak_phase * 5.3 + 0.4)
            )
            target_lvl = max(0.15, min(1.0, wob))
        else:
            target_lvl = self._mic_level
        self._level += (target_lvl - self._level) * (0.42 if self._speak else 0.24)

        # Smooth shatter/break in standby, smooth reassembly when active
        if in_standby:
            self._title_break = min(1.0, self._title_break + dt * 0.95)
        else:
            self._title_break = max(0.0, self._title_break - dt * 2.2)

        self.update()

    def _draw_spider_emblem(self, p: QPainter, cx: float, cy: float, s: float) -> None:
        path = QPainterPath()

        def sym_poly(pts_right):
            for side in (1.0, -1.0):
                p0 = pts_right[0]
                path.moveTo(cx + side * p0[0] * s, cy + p0[1] * s)
                for x, y in pts_right[1:]:
                    path.lineTo(cx + side * x * s, cy + y * s)
                path.closeSubpath()

        body = [(0.0, -0.34), (0.09, -0.22), (0.11, -0.12), (0.05, -0.04), (0.16, 0.10), (0.17, 0.28), (0.0, 0.66)]
        path.moveTo(cx, cy - 0.34 * s)
        for x, y in body[1:]:
            path.lineTo(cx + x * s, cy + y * s)
        for x, y in reversed(body[1:-1]):
            path.lineTo(cx - x * s, cy + y * s)
        path.closeSubpath()

        sym_poly([(0.04, -0.29), (0.09, -0.45), (0.05, -0.50), (0.015, -0.34)])
        sym_poly([(0.08, -0.20), (0.25, -0.36), (0.28, -0.62), (0.14, -0.84), (0.21, -0.60), (0.16, -0.40), (0.05, -0.25)])
        sym_poly([(0.11, -0.14), (0.37, -0.34), (0.49, -0.64), (0.40, -0.92), (0.57, -0.62), (0.44, -0.27), (0.14, -0.09)])
        sym_poly([(0.13, -0.05), (0.48, 0.03), (0.64, 0.34), (0.45, 0.76), (0.55, 0.34), (0.40, 0.10), (0.12, 0.02)])
        sym_poly([(0.14, 0.04), (0.34, 0.22), (0.39, 0.54), (0.20, 0.90), (0.31, 0.52), (0.25, 0.27), (0.11, 0.12)])

        grad = QLinearGradient(cx - s * 0.4, cy - s * 0.85, cx + s * 0.4, cy + s * 0.85)
        grad.setColorAt(0.0, QColor("#FF2A4A"))
        grad.setColorAt(0.5, QColor("#CC0018"))
        grad.setColorAt(1.0, QColor("#6B000E"))
        p.save()
        p.setBrush(QBrush(grad))
        p.setPen(QPen(QColor(255, 85, 110, 190), 1.0))
        p.drawPath(path)
        p.restore()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pal = self._pal
        W, H = self.width(), self.height()
        cx = W * 0.5
        cy = H * 0.54
        R = max(72.0, min(W * 0.36, H * 0.37))

        pri_col = qcol(pal.danger) if self._interrupt_flash > 0.15 else qcol(pal.pri)
        sec_col = qcol(pal.warn) if self._interrupt_flash > 0.15 else qcol(pal.sec)
        breath_val = 0.5 + 0.5 * math.sin(self._breath)
        lift = 1.0 + 0.14 * breath_val + 0.28 * self._pulse
        t = self._phase

        # ── Top HUD Mission Banner ───────────────────────────────────────────
        bw = min(W - 44.0, max(290.0, R * 1.95))
        bh = 34.0
        by = max(8.0, cy - R * 1.24 - bh * 0.5)
        brect = QRectF(cx - bw * 0.5, by, bw, bh)
        p.save()
        p.setBrush(QBrush(qcol(pal.card_bg, 225)))
        p.setPen(QPen(qcol(pal.pri, 185), 1.2))
        p.drawRoundedRect(brect, 7.0, 7.0)
        _draw_corner_brackets(p, brect.adjusted(-4, -3, 4, 3), qcol(pal.pri, 235), size=7.5, width=1.6)
        p.setFont(display_font(10, bold=True, spacing=1.5))
        p.setPen(QPen(qcol(pal.text_bright), 1))
        p.drawText(brect, Qt.AlignmentFlag.AlignCenter, "MAIN MISSION  ·  SATISFY THE PILOT!")
        p.restore()

        # ── Radial Energy Core Glow ──────────────────────────────────────────
        p.setPen(Qt.PenStyle.NoPen)
        for rad_m, alpha_m, c in ((1.05, 36, pri_col), (0.72, 62, sec_col), (0.48, 125, pri_col)):
            gr = R * rad_m * (0.96 + 0.05 * lift)
            g = QRadialGradient(cx, cy, gr)
            cc = QColor(c); cc.setAlpha(int(min(255, alpha_m * lift)))
            c0 = QColor(c); c0.setAlpha(0)
            g.setColorAt(0.0, cc)
            g.setColorAt(0.6, QColor(c.red(), c.green(), c.blue(), int(alpha_m * 0.35)))
            g.setColorAt(1.0, c0)
            p.setBrush(QBrush(g))
            p.drawEllipse(QRectF(cx - gr, cy - gr, gr * 2, gr * 2))

        # ── Outer Calibration Bezel & Rotating Dashed Radar Ticks ────────────
        p.setBrush(Qt.BrushStyle.NoBrush)
        outer_r = R * 1.02
        p.setPen(QPen(QColor(pri_col.red(), pri_col.green(), pri_col.blue(), 110), 1.1))
        p.drawEllipse(QPointF(cx, cy), outer_r, outer_r)

        ticks = []
        for i in range(72):
            ang = math.radians(i * 5.0 + t * 8.0)
            is_maj = (i % 6 == 0)
            r1 = outer_r - (12.0 if is_maj else 6.5)
            ticks.append(QLineF(
                cx + math.cos(ang) * r1, cy + math.sin(ang) * r1,
                cx + math.cos(ang) * outer_r, cy + math.sin(ang) * outer_r,
            ))
        p.setPen(QPen(QColor(pri_col.red(), pri_col.green(), pri_col.blue(), 145), 1.2))
        p.drawLines(ticks)

        # ── Rotating Concentric Orbital Rings (same look as the old UI) ──────
        # Arc segments and small dots turn continuously while the app is
        # active. In STANDBY the speed is 0, so the rings hold still.
        p.setBrush(Qt.BrushStyle.NoBrush)
        ring_specs = (
            # radius, colour, width, alpha, spin (deg/s), arcs (start°, span°)
            (0.95, pri_col, 1.8, 185, 24.0, ((0, 250), (285, 55))),
            (0.88, sec_col, 1.5, 165, -36.0, ((20, 110), (165, 95), (290, 140))),
            (0.80, pri_col, 1.3, 155, 48.0, ((0, 75), (100, 60), (185, 105), (315, 85))),
            (0.70, sec_col, 1.1, 135, -62.0, ((10, 70), (110, 100), (240, 95))),
        )
        ring_dots: list[tuple[float, float, float, QColor]] = []
        for rr, col, wid, al, spin, arcs in ring_specs:
            rad = R * rr
            rc = QColor(col)
            rc.setAlpha(int(al * 0.32))
            p.setPen(QPen(rc, 1.0))
            p.drawEllipse(QPointF(cx, cy), rad, rad)
            rc.setAlpha(al)
            p.setPen(QPen(rc, wid))
            rot = t * spin
            for start, span in arcs:
                a0 = int(round(((start + rot) % 360.0) * 16.0))
                p.drawArc(
                    QRectF(cx - rad, cy - rad, rad * 2, rad * 2),
                    a0,
                    int(round(span * 16.0)),
                )
                # Small marker dots at the two ends of each arc
                for end_deg in (start + rot, start + span + rot):
                    ea = math.radians(end_deg)
                    ring_dots.append((
                        cx + math.cos(ea) * rad,
                        cy - math.sin(ea) * rad,
                        2.0 if rr > 0.85 else 1.6,
                        QColor(col),
                    ))
        p.setPen(Qt.PenStyle.NoPen)
        for dx, dy, dr, dc in ring_dots:
            dc = QColor(dc)
            dc.setAlpha(220)
            p.setBrush(QBrush(dc))
            p.drawEllipse(QPointF(dx, dy), dr, dr)

        # ── Vibrating Voice Dots (under the rings) ───────────────────────────
        # They jump with your microphone level and with ULTRAVIS speech, so
        # you can see if voice is going in or coming out. Still in STANDBY.
        lvl = 0.0 if self._state in ("STANDBY", "SLEEPING") else self._level
        n_dots = 31
        band_y = cy + R * 1.10
        half_w = R * 0.62
        vcol = QColor(sec_col if self._speak else pri_col)
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(n_dots):
            fx = (i / (n_dots - 1)) * 2.0 - 1.0          # -1 .. 1
            env = 0.35 + 0.65 * math.cos(fx * math.pi * 0.5) ** 2
            wave = abs(math.sin(i * 0.9 + t * 6.0)) * 0.45 + 0.55
            amp = lvl * env * wave
            dx = cx + fx * half_w
            dy = band_y - amp * R * 0.075
            dr = 1.5 + amp * 3.4
            dc = QColor(vcol)
            dc.setAlpha(int(90 + 165 * min(1.0, amp + 0.15)))
            p.setBrush(QBrush(dc))
            p.drawEllipse(QPointF(dx, dy), dr, dr)

        # ── Inner Luminous Energy Sphere ─────────────────────────────────────
        sph_r = R * 0.56
        sg = QRadialGradient(cx - sph_r * 0.2, cy - sph_r * 0.2, sph_r * 1.15)
        sg.setColorAt(0.0, QColor(pri_col.red(), pri_col.green(), pri_col.blue(), 140))
        sg.setColorAt(0.65, QColor(sec_col.red(), sec_col.green(), sec_col.blue(), 65))
        sg.setColorAt(1.0, qcol(pal.bg, 220))
        p.setBrush(QBrush(sg))
        p.setPen(QPen(QColor(pri_col.red(), pri_col.green(), pri_col.blue(), 220), 2.0))
        p.drawEllipse(QPointF(cx, cy), sph_r, sph_r)

        # ── Center Identity: ULTRAVIS or SPIDER[logo]VIS + Standby Shatter ───
        brk = self._title_break
        ease = 1.0 - (1.0 - brk) ** 3
        fade = max(0.0, 1.0 - brk ** 1.35)
        inner = sph_r * 0.88

        if self._image is not None and not self._image.isNull():
            # Centred where the name sits, capped by the widget size.
            side = max(90.0, min(R * 1.45, W - 90.0, H - 130.0))
            irect = QRectF(cx - side * 0.5, cy - side * 0.5, side, side)
            p.save()
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.setPen(QPen(qcol(pal.pri, 200), 1.4))
            p.setBrush(QBrush(qcol(pal.card_bg, 238)))
            p.drawRoundedRect(irect, 12.0, 12.0)
            inner_side = int(max(10.0, side - 14.0))
            pm = self._image.scaled(
                inner_side,
                inner_side,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            p.drawPixmap(
                int(cx - pm.width() * 0.5),
                int(cy - pm.height() * 0.5),
                pm,
            )
            p.restore()
            self._close_rect = QRectF(irect.right() - 26.0, irect.top() + 6.0, 20.0, 20.0)
            p.setPen(QPen(qcol(pal.pri), 1.2))
            p.setBrush(QBrush(qcol(pal.dark, 235)))
            p.drawEllipse(self._close_rect)
            p.setFont(mono_font(8, bold=True))
            p.setPen(QPen(qcol(pal.text_bright), 1))
            p.drawText(self._close_rect, Qt.AlignmentFlag.AlignCenter, "×")

        if self._image is None and brk < 1.0:
            if self._spider_mode:
                left_txt, right_txt = "SPIDER", "VIS"
                fsz = max(11, int(min(R * 0.145, 24)))
                p.setFont(display_font(fsz, bold=True, spacing=1.6))
                fm = p.fontMetrics()
                wl = fm.horizontalAdvance(left_txt)
                wr = fm.horizontalAdvance(right_txt)
                lsz = max(fsz * 1.55, 26.0)
                gap = 5.0
                tw = wl + gap + lsz + gap + wr
                sx = cx - tw * 0.5
                lcx = sx + wl + gap + lsz * 0.5

                # Spider emblem between texts
                p.save()
                if brk > 0.001:
                    p.translate(lcx, cy - 8.0)
                    sc = 1.0 + 0.35 * ease
                    p.scale(sc, sc)
                    p.rotate(math.sin(brk * math.pi * 1.2) * 38.0)
                    p.translate(-lcx, -(cy - 8.0))
                    p.setOpacity(fade)
                self._draw_spider_emblem(p, lcx, cy - 8.0, lsz * 0.58)
                p.restore()

                chars: list[tuple[str, float, float, int]] = []
                cur = sx
                for i, ch in enumerate(left_txt):
                    cw = fm.horizontalAdvance(ch)
                    chars.append((ch, cur + cw * 0.5, cw, i))
                    cur += cw
                cur = lcx + lsz * 0.5 + gap
                for j, ch in enumerate(right_txt):
                    cw = fm.horizontalAdvance(ch)
                    chars.append((ch, cur + cw * 0.5, cw, len(left_txt) + 1 + j))
                    cur += cw
                mid = (len(left_txt) + len(right_txt)) * 0.5
            else:
                name = "ULTRAVIS"
                fsz = max(12, int(min(R * 0.175, 28)))
                p.setFont(display_font(fsz, bold=True, spacing=2.2))
                fm = p.fontMetrics()
                tw = sum(fm.horizontalAdvance(ch) for ch in name)
                cur = cx - tw * 0.5
                chars = []
                for i, ch in enumerate(name):
                    cw = fm.horizontalAdvance(ch)
                    chars.append((ch, cur + cw * 0.5, cw, i))
                    cur += cw
                mid = (len(name) - 1) * 0.5

            if brk <= 0.001:
                p.setPen(QPen(qcol(pal.text_bright, 250), 1))
                for ch, ch_x, cw, _ in chars:
                    p.drawText(QRectF(ch_x - cw, cy - fsz * 1.25, cw * 2, fsz * 1.8),
                               Qt.AlignmentFlag.AlignCenter, ch)
            else:
                for ch, ch_x, cw, idx in chars:
                    rel = idx - mid
                    seed = (idx + 1) * 2.399963
                    ang = math.atan2(math.sin(seed * 3.7), rel * 0.55 + math.cos(seed) * 0.45)
                    spread = inner * (0.55 + 0.45 * abs(math.sin(seed * 1.9)))
                    dx = math.cos(ang) * spread * ease + rel * R * 0.06 * ease
                    dy = (math.sin(ang) * spread * 0.8 + R * 0.09) * ease
                    rot = math.sin(seed * 2.3) * 52.0 * ease
                    p.save()
                    p.translate(ch_x + dx, cy - 8.0 + dy)
                    p.rotate(rot)
                    p.setPen(QPen(QColor(pri_col.red(), pri_col.green(), pri_col.blue(), int(245 * fade)), 1))
                    p.drawText(QRectF(-cw * 1.2, -fsz * 0.9, cw * 2.4, fsz * 1.8),
                               Qt.AlignmentFlag.AlignCenter, ch)
                    p.restore()
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QBrush(QColor(pri_col.red(), pri_col.green(), pri_col.blue(), int(220 * fade))))
                    for s_i in range(3):
                        sa = seed + s_i * 2.1 + 0.5
                        sd = spread * (0.45 + 0.35 * s_i) * ease
                        sx_p = ch_x + dx * 0.65 + math.cos(sa) * sd * 0.5
                        sy_p = cy - 8.0 + dy * 0.65 + math.sin(sa) * sd * 0.5
                        sz = max(1.2, (3.2 - s_i * 0.6) * (1.0 - brk * 0.55))
                        p.drawRect(QRectF(sx_p - sz * 0.5, sy_p - sz * 0.5, sz, sz))

        # ── Status Pill Badge & Voice ID Verified Sub-Label ──────────────────
        pill_col = qcol(pal.warn) if self._state in ("STANDBY", "SLEEPING") else (
            qcol(pal.danger) if self._state == "MUTED" else qcol(pal.pri)
        )
        pill_rect = QRectF(cx - 58.0, cy + sph_r * 0.28, 116.0, 22.0)
        p.setBrush(QBrush(qcol(pal.dark, 215)))
        p.setPen(QPen(pill_col, 1.2))
        p.drawRoundedRect(pill_rect, 11.0, 11.0)
        p.setFont(mono_font(7, bold=True))
        p.setPen(QPen(pill_col, 1))
        p.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, f"●  {self._state}")

        p.setFont(mono_font(6, bold=True))
        p.setPen(QPen(qcol(pal.text_dim, 220), 1))
        sub = "VOICE ID VERIFIED" if self._voice_verified else "VOICE ID UNLOCKED"
        p.drawText(QRectF(cx - 90.0, pill_rect.bottom() + 4.0, 180.0, 14.0), Qt.AlignmentFlag.AlignCenter, sub)

        # ── Chief Brand Mark (bottom-right, like the old UI) ─────────────────
        if self._chief_logo is not None and not self._chief_logo.isNull():
            lh = max(36.0, min(82.0, H * 0.12))
            lw = lh * self._chief_logo.width() / max(1, self._chief_logo.height())
            lx = W - lw - 18.0
            ly = H - lh - 26.0
            p.save()
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.setOpacity(0.95)
            pm = self._chief_logo.scaled(
                int(lw),
                int(lh),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            p.drawPixmap(int(lx), int(ly), pm)
            p.restore()
            p.setFont(display_font(max(7, int(lh * 0.2)), bold=True, spacing=1.2))
            p.setPen(QPen(qcol(pal.text_bright, 230), 1))
            p.drawText(
                QRectF(lx - 24.0, ly + lh + 2.0, lw + 48.0, 18.0),
                Qt.AlignmentFlag.AlignCenter,
                "CHIEF",
            )
        p.end()


# ─────────────────────────────────────────────────────────────────────────────
# 4. Single Smooth Glowing Cyan Spline Line Chart (Network Throughput)
# ─────────────────────────────────────────────────────────────────────────────
class NetworkSplineChart(QWidget):
    """Single smooth glowing cyan spline line chart with vertical gradient fill."""

    def __init__(self, palette: Palette = CYAN_PALETTE, parent=None) -> None:
        super().__init__(parent)
        self._pal = palette
        self._samples: list[float] = [
            18, 22, 16, 26, 38, 62, 54, 41, 35, 44, 52, 48, 36, 42, 58, 49, 44, 56
        ]
        self._in_mbs = 4.2
        self._kbs = 1350.0
        self.setMinimumHeight(92)

    def set_palette_theme(self, pal: Palette) -> None:
        self._pal = pal
        self.update()

    def push_sample(self, down_kbs: float, up_kbs: float) -> None:
        tot_kbs = max(0.0, down_kbs + up_kbs)
        self._kbs = tot_kbs
        self._in_mbs = down_kbs / 1024.0
        # Normalize for visually smooth chart while scaling to real peaks
        val = max(2.0, tot_kbs)
        self._samples = (self._samples + [val])[-20:]
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pal = self._pal
        W, H = self.width(), self.height()
        graph = QRectF(4, 6, W - 8, max(36.0, H - 30.0))

        # Subtle gridlines
        for frac in (0.25, 0.5, 0.75, 1.0):
            gy = graph.bottom() - graph.height() * frac
            p.setPen(QPen(qcol(pal.border, 120), 1, Qt.PenStyle.DotLine))
            p.drawLine(QPointF(graph.left(), gy), QPointF(graph.right(), gy))
        p.setPen(QPen(qcol(pal.border_hi, 140), 1))
        p.drawLine(QPointF(graph.left(), graph.bottom()), QPointF(graph.right(), graph.bottom()))

        peak = max(100.0, max(self._samples) * 1.25)
        pts = [
            QPointF(
                graph.left() + (i / max(1, len(self._samples) - 1)) * graph.width(),
                graph.bottom() - min(1.0, v / peak) * (graph.height() - 6.0),
            )
            for i, v in enumerate(self._samples)
        ]

        line = QPainterPath()
        fill = QPainterPath()
        if pts:
            line.moveTo(pts[0])
            fill.moveTo(QPointF(pts[0].x(), graph.bottom()))
            fill.lineTo(pts[0])
            for i in range(1, len(pts)):
                prev, cur = pts[i - 1], pts[i]
                mx = (prev.x() + cur.x()) * 0.5
                line.cubicTo(mx, prev.y(), mx, cur.y(), cur.x(), cur.y())
                fill.cubicTo(mx, prev.y(), mx, cur.y(), cur.x(), cur.y())
            fill.lineTo(QPointF(pts[-1].x(), graph.bottom()))
            fill.closeSubpath()

        # Vertical cyan gradient fill beneath single spline curve
        fg = QLinearGradient(0, graph.top(), 0, graph.bottom())
        fg.setColorAt(0.0, qcol(pal.pri, 130))
        fg.setColorAt(0.65, qcol(pal.pri_dim, 35))
        fg.setColorAt(1.0, qcol(pal.pri, 2))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(fg))
        p.drawPath(fill)

        # Glowing outer stroke + crisp inner spline
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(qcol(pal.pri, 68), 5.0))
        p.drawPath(line)
        p.setPen(QPen(qcol(pal.pri, 250), 2.0))
        p.drawPath(line)

        # Footer stats
        fy = graph.bottom() + 6.0
        p.setFont(mono_font(7, bold=True))
        p.setPen(QPen(qcol(pal.pri), 1))
        p.drawText(QRectF(4, fy, W * 0.62, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   f"● INBOUND: {self._in_mbs:.2f} MB/s   {self._kbs:.0f} K/s")
        p.setPen(QPen(qcol(pal.sec), 1))
        p.drawText(QRectF(W * 0.55, fy, W * 0.45 - 4, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                   "● LIVE THROUGHPUT")
        p.end()


# ─────────────────────────────────────────────────────────────────────────────
# 5. Interactive Firewall & Network Topology Node Mesh
# ─────────────────────────────────────────────────────────────────────────────
class TopologyMeshWidget(QWidget):
    """Interactive dot-and-line network node mesh with IP labels & status bar."""

    def __init__(self, palette: Palette = CYAN_PALETTE, parent=None) -> None:
        super().__init__(parent)
        self._pal = palette
        self._listen_ports = 61
        self._hover_idx = -1
        self.setMouseTracking(True)
        self.setMinimumHeight(104)
        self._nodes = [
            (0.24, 0.24, "127.0.0.1"),
            (0.64, 0.22, "104.21.84.100"),
            (0.18, 0.50, "162.159.36.1"),
            (0.45, 0.44, ""),
            (0.70, 0.50, "2006:4700:20::"),
            (0.28, 0.72, "8.229.71.211"),
            (0.55, 0.68, ""),
        ]
        self._edges = [
            (0, 1), (0, 2), (0, 3), (1, 3), (1, 4), (2, 3), (2, 5), (3, 4), (3, 5), (3, 6), (4, 6), (5, 6),
        ]

    def set_palette_theme(self, pal: Palette) -> None:
        self._pal = pal
        self.update()

    def set_listen_ports(self, count: int) -> None:
        self._listen_ports = max(0, int(count))
        self.update()

    def mouseMoveEvent(self, event) -> None:
        W, H = self.width(), self.height() - 28.0
        pos = event.position()
        hit = -1
        for i, (nx, ny, _lbl) in enumerate(self._nodes):
            dx = pos.x() - nx * W
            dy = pos.y() - ny * H
            if dx * dx + dy * dy <= 16.0 * 16.0:
                hit = i
                break
        if hit != self._hover_idx:
            self._hover_idx = hit
            self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pal = self._pal
        W, H = self.width(), self.height() - 28.0

        pts = [QPointF(nx * W, ny * H) for nx, ny, _ in self._nodes]

        # Mesh edges
        for a, b in self._edges:
            hot = self._hover_idx in (a, b)
            p.setPen(QPen(qcol(pal.pri if hot else pal.pri_dim, 220 if hot else 120), 1.6 if hot else 1.0))
            p.drawLine(pts[a], pts[b])

        # Nodes & IP labels
        p.setFont(mono_font(6, bold=True))
        for i, (pt, (nx, _ny, lbl)) in enumerate(zip(pts, self._nodes)):
            is_hub = (i == 3) or (i == self._hover_idx)
            glow_r = 12.0 if is_hub else 8.0
            g = QRadialGradient(pt, glow_r)
            g.setColorAt(0.0, qcol(pal.pri, 180 if is_hub else 110))
            g.setColorAt(1.0, qcol(pal.pri, 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(g))
            p.drawEllipse(pt, glow_r, glow_r)

            p.setBrush(QBrush(qcol(pal.text_bright if is_hub else pal.pri, 245)))
            p.drawEllipse(pt, 4.2 if is_hub else 3.0, 4.2 if is_hub else 3.0)

            if lbl:
                p.setPen(QPen(qcol(pal.text_bright if i == self._hover_idx else pal.text_dim), 1))
                if nx < 0.5:
                    p.drawText(QRectF(pt.x() - 92, pt.y() - 7, 84, 14),
                               Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, lbl)
                else:
                    p.drawText(QRectF(pt.x() + 9, pt.y() - 7, 94, 14),
                               Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, lbl)

        # Bottom emerald firewall status bar
        bar = QRectF(2, self.height() - 24, W - 4, 22)
        p.setBrush(QBrush(qcol(pal.sec_dim, 120)))
        p.setPen(QPen(qcol(pal.sec, 190), 1.0))
        p.drawRoundedRect(bar, 5.0, 5.0)
        p.setFont(mono_font(6, bold=True))
        p.setPen(QPen(qcol(pal.sec), 1))
        p.drawText(bar, Qt.AlignmentFlag.AlignCenter,
                   f"⛨  FIREWALL: {self._listen_ports} LISTEN • 0 THREATS • KERNEL ARMORED")
        p.end()


# ─────────────────────────────────────────────────────────────────────────────
# 6. Spatial Tracking Wireframe Radar Reticle
# ─────────────────────────────────────────────────────────────────────────────
class RadarReticle(QWidget):
    """Mini wireframe globe/radar reticle with smooth rotating sweep line."""

    def __init__(self, palette: Palette = CYAN_PALETTE, parent=None) -> None:
        super().__init__(parent)
        self._pal = palette
        self._angle = 0.0
        self.setFixedSize(76, 76)
        self._tmr = QTimer(self)
        self._tmr.setInterval(40)
        self._tmr.timeout.connect(self._step)
        self._tmr.start()

    def set_palette_theme(self, pal: Palette) -> None:
        self._pal = pal
        self.update()

    def _step(self) -> None:
        self._angle = (self._angle + 4.0) % 360.0
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pal = self._pal
        cx, cy = self.width() * 0.5, self.height() * 0.5
        R = min(self.width(), self.height()) * 0.44

        p.setBrush(Qt.BrushStyle.NoBrush)
        for frac in (1.0, 0.68, 0.36):
            p.setPen(QPen(qcol(pal.pri_dim, 175 if frac == 1.0 else 115), 1.0))
            p.drawEllipse(QPointF(cx, cy), R * frac, R * frac)

        # Tilted longitude/latitude wireframe ellipses
        p.save()
        p.translate(cx, cy)
        p.rotate(-22.0)
        p.setPen(QPen(qcol(pal.pri, 105), 0.9))
        p.drawEllipse(QRectF(-R * 0.48, -R, R * 0.96, R * 2))
        p.drawEllipse(QRectF(-R, -R * 0.38, R * 2, R * 0.76))
        p.restore()

        # Crosshair + sweeping radar arm
        p.setPen(QPen(qcol(pal.pri_dim, 120), 0.9))
        p.drawLine(QPointF(cx - R, cy), QPointF(cx + R, cy))
        p.drawLine(QPointF(cx, cy - R), QPointF(cx, cy + R))
        rad = math.radians(self._angle)
        p.setPen(QPen(qcol(pal.pri, 240), 1.7))
        p.drawLine(QPointF(cx, cy), QPointF(cx + math.cos(rad) * R, cy + math.sin(rad) * R))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(qcol(pal.sec, 235)))
        p.drawEllipse(QPointF(cx + R * 0.32, cy - R * 0.25), 2.5, 2.5)
        p.end()


# ─────────────────────────────────────────────────────────────────────────────
# 7. Data Uplink Drag-and-Drop Zone
# ─────────────────────────────────────────────────────────────────────────────
class DataUplinkDropZone(QWidget):
    """Dashed drag-and-drop file ingestion widget supporting QFileDialog."""

    file_ingested = pyqtSignal(str)

    def __init__(self, palette: Palette = CYAN_PALETTE, parent=None) -> None:
        super().__init__(parent)
        self._pal = palette
        self._hover = False
        self._last_file = ""
        self.setAcceptDrops(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(54)

    def set_palette_theme(self, pal: Palette) -> None:
        self._pal = pal
        self.update()

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self._hover = True
            self.update()

    def dragLeaveEvent(self, _event) -> None:
        self._hover = False
        self.update()

    def dropEvent(self, event: QDropEvent) -> None:
        self._hover = False
        urls = event.mimeData().urls()
        if urls:
            path = urls[0].toLocalFile()
            if path:
                self._last_file = Path(path).name
                self.file_ingested.emit(path)
        self.update()

    def mousePressEvent(self, _event) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Ingest File into ULTRAVIS Data Uplink",
            "",
            "Supported Files (*.pdf *.docx *.txt *.png *.jpg *.py *.js *.csv *.mp3 *.wav);;All Files (*.*)",
        )
        if path:
            self._last_file = Path(path).name
            self.file_ingested.emit(path)
            self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        if not p.isActive():
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pal = self._pal
        rect = QRectF(1.5, 1.5, self.width() - 3.0, self.height() - 3.0)
        p.setBrush(QBrush(qcol(pal.pri_glow if self._hover else pal.dark, 185)))
        pen = QPen(qcol(pal.pri if self._hover else pal.border_hi, 220), 1.3, Qt.PenStyle.DashLine)
        p.setPen(pen)
        p.drawRoundedRect(rect, 7.0, 7.0)

        p.setFont(mono_font(7, bold=True))
        p.setPen(QPen(qcol(pal.pri if self._hover or self._last_file else pal.text_bright), 1))
        top_txt = f"↑  STAGED: {self._last_file}" if self._last_file else "↑  DROP FILE OR CLICK TO INGEST"
        p.drawText(QRectF(6, 7, self.width() - 12, 20), Qt.AlignmentFlag.AlignCenter, top_txt)
        p.setFont(mono_font(6))
        p.setPen(QPen(qcol(pal.text_dim), 1))
        p.drawText(QRectF(6, 27, self.width() - 12, 18), Qt.AlignmentFlag.AlignCenter,
                   "PDF • DOCX • IMG • CODE • CSV • AUDIO")
        p.end()


# ─────────────────────────────────────────────────────────────────────────────
# 8. Media Player & Audio Mixer Card Body
# ─────────────────────────────────────────────────────────────────────────────
class MediaPlayerCard(QWidget):
    """Interactive media player controls, volume slider (78%), and mute toggle."""

    action_triggered = pyqtSignal(str)

    def __init__(self, palette: Palette = CYAN_PALETTE, parent=None) -> None:
        super().__init__(parent)
        self._pal = palette
        self._playing = False
        self._muted = False
        self._thumb_bytes: bytes = b""

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        # Track info box
        box = QFrame()
        box.setStyleSheet(
            f"background: {palette.dark}; border: 1px solid {palette.border}; border-radius: 8px;"
        )
        self._box = box
        b_lay = QHBoxLayout(box)
        b_lay.setContentsMargins(8, 8, 8, 8)
        b_lay.setSpacing(10)

        art = QLabel("♪")
        art.setFixedSize(44, 44)
        art.setAlignment(Qt.AlignmentFlag.AlignCenter)
        art.setFont(display_font(18, bold=True))
        art.setStyleSheet(
            f"background: {palette.bar_bg}; color: {palette.text_dim};"
            f"border: 1px solid {palette.border}; border-radius: 6px;"
        )
        self._art = art
        b_lay.addWidget(art)

        info_col = QVBoxLayout()
        info_col.setSpacing(2)
        self._track = QLabel("No media playing")
        self._track.setFont(display_font(8, bold=True, spacing=0.5))
        self._track.setStyleSheet(f"color: {palette.text_bright}; border: none; background: transparent;")
        self._sub = QLabel("Ready")
        self._sub.setFont(mono_font(7))
        self._sub.setStyleSheet(f"color: {palette.text_dim}; border: none; background: transparent;")
        info_col.addWidget(self._track)
        info_col.addWidget(self._sub)

        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(6)
        self._btn_prev = self._mk_btn("⏮", 24)
        self._btn_play = self._mk_btn("▶", 30, circle=True)
        self._btn_next = self._mk_btn("⏭", 24)
        self._btn_rep = self._mk_btn("↻", 22)
        self._btn_shf = self._mk_btn("⇄", 22)

        self._btn_prev.clicked.connect(lambda: self.action_triggered.emit("PREVIOUS"))
        self._btn_play.clicked.connect(self._toggle_play)
        self._btn_next.clicked.connect(lambda: self.action_triggered.emit("NEXT"))
        self._btn_rep.clicked.connect(lambda: self.action_triggered.emit("REPEAT"))
        self._btn_shf.clicked.connect(lambda: self.action_triggered.emit("SHUFFLE"))

        for btn in (self._btn_prev, self._btn_play, self._btn_next, self._btn_rep, self._btn_shf):
            ctrl_row.addWidget(btn)
        ctrl_row.addStretch()
        info_col.addLayout(ctrl_row)
        b_lay.addLayout(info_col, stretch=1)
        root.addWidget(box)

        # Progress bar slider
        self._seek = QSlider(Qt.Orientation.Horizontal)
        self._seek.setRange(0, 100)
        self._seek.setValue(42)
        root.addWidget(self._seek)

        # Volume row + mute switch
        vol_row = QHBoxLayout()
        vol_row.setSpacing(6)
        self._vol_lbl = QLabel("VOLUME: 78%")
        self._vol_lbl.setFont(mono_font(7, bold=True))
        self._vol_lbl.setStyleSheet(f"color: {palette.text_dim}; border: none; background: transparent;")
        self._vol = QSlider(Qt.Orientation.Horizontal)
        self._vol.setRange(0, 100)
        self._vol.setValue(78)
        self._vol.valueChanged.connect(self._on_vol)

        self._mute_btn = QPushButton("MUTE")
        self._mute_btn.setCheckable(True)
        self._mute_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._mute_btn.setFont(mono_font(7, bold=True))
        self._mute_btn.setFixedHeight(22)
        self._mute_btn.clicked.connect(self._toggle_mute)

        vol_row.addWidget(self._vol_lbl)
        vol_row.addWidget(self._vol, stretch=1)
        vol_row.addWidget(self._mute_btn)
        root.addLayout(vol_row)
        self.set_palette_theme(palette)

    def _mk_btn(self, txt: str, sz: int, circle: bool = False) -> QPushButton:
        b = QPushButton(txt)
        b.setFixedSize(sz, sz)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setProperty("is_circle", circle)
        return b

    def set_media_state(self, state: dict) -> None:
        """Take the current track from MediaWatcher: title, artist, art."""
        title = str(state.get("title") or "").strip()
        artist = str(state.get("artist") or "").strip()
        source = str(state.get("source") or "").strip()
        playing = str(state.get("status") or "").upper() == "PLAYING"
        self._playing = playing
        self._btn_play.setText("❚❚" if playing else "▶")
        self._track.setText(title or "No media playing")
        self._track.setToolTip(artist)
        if title:
            bits = [("PLAYING" if playing else "PAUSED")]
            if artist:
                bits.append(artist)
            if source:
                bits.append(source)
            self._sub.setText(" • ".join(bits)[:60])
        else:
            self._sub.setText("Ready")

        thumb = state.get("thumbnail") or b""
        if thumb and thumb != self._thumb_bytes:
            pm = QPixmap()
            if pm.loadFromData(thumb) and not pm.isNull():
                self._thumb_bytes = thumb
                self._art.setText("")
                self._art.setPixmap(
                    pm.scaled(
                        44,
                        44,
                        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )
        elif not thumb and self._thumb_bytes:
            self._thumb_bytes = b""
            self._art.setPixmap(QPixmap())
            self._art.setText("♪")

    def _toggle_play(self) -> None:
        self._playing = not self._playing
        self._btn_play.setText("❚❚" if self._playing else "▶")
        self._track.setText("Playing" if self._playing else "No media playing")
        self._sub.setText("Media active" if self._playing else "Ready")
        self.action_triggered.emit("PLAY" if self._playing else "PAUSE")

    def _on_vol(self, val: int) -> None:
        if not self._muted:
            self._vol_lbl.setText(f"VOLUME: {val}%")

    def _toggle_mute(self) -> None:
        self._muted = self._mute_btn.isChecked()
        self._vol_lbl.setText("VOLUME: MUTE" if self._muted else f"VOLUME: {self._vol.value()}%")
        self.set_palette_theme(self._pal)
        self.action_triggered.emit("MUTE ON" if self._muted else "MUTE OFF")

    def set_palette_theme(self, pal: Palette) -> None:
        self._pal = pal
        self._box.setStyleSheet(
            f"background: {pal.dark}; border: 1px solid {pal.border}; border-radius: 8px;"
        )
        self._art.setStyleSheet(
            f"background: {pal.bar_bg}; color: {pal.pri};"
            f"border: 1px solid {pal.border}; border-radius: 6px;"
        )
        self._track.setStyleSheet(f"color: {pal.text_bright}; border: none; background: transparent;")
        self._sub.setStyleSheet(f"color: {pal.text_dim}; border: none; background: transparent;")
        self._vol_lbl.setStyleSheet(f"color: {pal.text_dim}; border: none; background: transparent;")
        for b in (self._btn_prev, self._btn_next, self._btn_rep, self._btn_shf):
            b.setStyleSheet(
                f"QPushButton {{ background: transparent; color: {pal.text_dim}; border: none; font-size: 12px; }}"
                f"QPushButton:hover {{ color: {pal.pri}; }}"
            )
        self._btn_play.setStyleSheet(
            f"QPushButton {{ background: {pal.pri}; color: {pal.dark}; border: none; border-radius: 15px; font-weight: bold; }}"
            f"QPushButton:hover {{ background: {pal.text_bright}; }}"
        )
        if self._muted:
            self._mute_btn.setStyleSheet(
                f"background: rgba(78, 14, 28, 0.90); color: {pal.danger};"
                f"border: 1px solid {pal.danger}; border-radius: 11px; padding: 0 9px;"
            )
        else:
            self._mute_btn.setStyleSheet(
                f"background: rgba(0, 56, 40, 0.55); color: {pal.sec};"
                f"border: 1px solid {pal.sec}; border-radius: 11px; padding: 0 9px;"
            )


# ─────────────────────────────────────────────────────────────────────────────
# 9. Settings Drawer Overlay (Triggered by Gear Icon)
# ─────────────────────────────────────────────────────────────────────────────
class SettingsDrawer(QFrame):
    """Sleek overlay modal/drawer housing secondary HUD toggles."""

    option_toggled = pyqtSignal(str, bool)
    fullscreen_requested = pyqtSignal()

    def __init__(self, palette: Palette = CYAN_PALETTE, parent=None) -> None:
        super().__init__(parent)
        self._pal = palette
        self.setObjectName("HudCard")
        self.setFixedWidth(290)
        self.hide()

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        hdr = QHBoxLayout()
        title = QLabel("⚙  SYSTEM SETTINGS")
        title.setFont(display_font(10, bold=True, spacing=1.2))
        title.setStyleSheet(f"color: {palette.pri}; border: none; background: transparent;")
        self._title = title
        close_btn = QPushButton("✕")
        close_btn.setObjectName("IconBtn")
        close_btn.setFixedSize(26, 26)
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.hide)
        hdr.addWidget(title)
        hdr.addStretch()
        hdr.addWidget(close_btn)
        lay.addLayout(hdr)

        self._checks: dict[str, QCheckBox] = {}
        options = [
            ("Remote Control", False),
            ("Auto-Start", True),
            ("Wake Word", True),
            ("Audio Devices", True),
            ("Plugins", True),
            ("Memory Vault", True),
            ("Spider Mode (SPIDERVIS)", False),
        ]
        for label, default in options:
            cb = QCheckBox(label)
            cb.setChecked(default)
            cb.setFont(mono_font(8, bold=True))
            cb.setCursor(Qt.CursorShape.PointingHandCursor)
            cb.toggled.connect(lambda checked, k=label: self.option_toggled.emit(k, checked))
            lay.addWidget(cb)
            self._checks[label] = cb

        fs_btn = QPushButton("⛶  FULLSCREEN [F11]")
        fs_btn.setObjectName("ActiveCyanPill")
        fs_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        fs_btn.setFont(mono_font(8, bold=True))
        fs_btn.clicked.connect(self.fullscreen_requested.emit)
        lay.addWidget(fs_btn)
        self.set_palette_theme(palette)

    def set_spider_checked(self, enabled: bool) -> None:
        cb = self._checks.get("Spider Mode (SPIDERVIS)")
        if cb is not None:
            cb.blockSignals(True)
            cb.setChecked(enabled)
            cb.blockSignals(False)

    def set_palette_theme(self, pal: Palette) -> None:
        self._pal = pal
        self.setStyleSheet(
            f"QFrame#HudCard {{ background: {pal.card_bg}; border: 1px solid {pal.pri}; border-radius: 10px; }}"
        )
        self._title.setStyleSheet(f"color: {pal.pri}; border: none; background: transparent;")
        for cb in self._checks.values():
            cb.setStyleSheet(f"QCheckBox {{ color: {pal.text}; spacing: 8px; background: transparent; }}")


# ─────────────────────────────────────────────────────────────────────────────
# 10. Live Media Watcher (Windows SMTC + audio mixer fallback)
# ─────────────────────────────────────────────────────────────────────────────
class MediaWatcher(QObject):
    """Reports the song or video that is playing right now.

    Windows SMTC is the best source: it carries the title, the artist and the
    cover art. Not every player publishes there, so if SMTC has no title the
    watcher reads the Windows audio mixer and the app window title instead.
    """

    state_changed = pyqtSignal(dict)

    # Apps that play music or video. Games and virtual sound devices keep an
    # audio session open too, and they are not what the user is listening to.
    _MEDIA_APPS = (
        "spotify", "chrome", "msedge", "firefox", "brave", "opera", "vivaldi",
        "music.ui", "groove", "vlc", "wmplayer", "itunes", "applemusic",
        "tidal", "deezer", "winamp", "foobar", "aimp", "potplayer", "mpv",
        "discord",
    )
    _VK = {"PLAY": 0xB3, "PAUSE": 0xB3, "NEXT": 0xB0, "PREVIOUS": 0xB1}

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        import queue
        self._q: "queue.Queue[str]" = queue.Queue()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last: dict = {}

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="ultravis-media")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._q.put("")

    def send(self, action: str) -> None:
        if action:
            self._q.put(action)

    def _run(self) -> None:
        import asyncio
        try:
            asyncio.run(self._loop())
        except Exception:
            pass

    # ── fallback helpers ────────────────────────────────────────────────────
    @staticmethod
    def _window_title_for_pid(pid: int) -> str:
        if platform.system() != "Windows" or not pid:
            return ""
        try:
            import win32gui
            import win32process
        except Exception:
            return ""
        titles: list[str] = []

        def _cb(hwnd, _):
            try:
                if not win32gui.IsWindowVisible(hwnd):
                    return
                text = win32gui.GetWindowText(hwnd) or ""
                if not text:
                    return
                _, wp = win32process.GetWindowThreadProcessId(hwnd)
                if wp == pid:
                    titles.append(text)
            except Exception:
                pass

        try:
            win32gui.EnumWindows(_cb, None)
        except Exception:
            return ""
        for text in titles:
            if text.strip():
                return text.strip()
        return ""

    @staticmethod
    def _clean_title(title: str, app: str = "") -> str:
        t = (title or "").strip()
        if not t:
            return ""
        app_keys = (
            "chrome", "edge", "firefox", "brave", "opera", "vivaldi",
            "spotify", "vlc", "media player", "youtube", "soundcloud",
            "discord", "tidal", "deezer", "amazon music", "apple music",
            "itunes", "netflix", "twitch",
        )
        for sep in (" - ", " \u2014 ", " | "):
            parts = [p.strip() for p in t.split(sep) if p.strip()]
            while len(parts) > 1 and any(k in parts[-1].lower() for k in app_keys):
                parts.pop()
            if parts:
                t = parts[0]
        low = (app or "").lower().replace(".exe", "").strip()
        if low and t.lower() == low:
            return ""
        return t[:120]

    @classmethod
    def _source_name(cls, raw: str) -> str:
        low = (raw or "").lower()
        for key, label in (
            ("spotify", "SPOTIFY"), ("chrome", "CHROME"), ("msedge", "EDGE"),
            ("edge", "EDGE"), ("firefox", "FIREFOX"), ("brave", "BRAVE"),
            ("opera", "OPERA"), ("vlc", "VLC"), ("discord", "DISCORD"),
            ("music.ui", "MEDIA PLAYER"), ("groove", "MEDIA PLAYER"),
            ("tidal", "TIDAL"), ("deezer", "DEEZER"), ("itunes", "ITUNES"),
        ):
            if key in low:
                return label
        base = (raw or "").split(".")[0].strip()
        return (base[:14] or "SYSTEM").upper()

    def _audio_fallback(self) -> dict:
        try:
            from pycaw.pycaw import AudioUtilities
        except Exception:
            return {}
        try:
            sessions = list(AudioUtilities.GetAllSessions() or [])
        except Exception:
            return {}
        best = None
        for sess in sessions:
            proc = getattr(sess, "Process", None)
            if proc is None:
                continue
            try:
                name = str(proc.name() or "")
            except Exception:
                continue
            low = name.lower()
            if not low or not any(k in low for k in self._MEDIA_APPS):
                continue
            try:
                if int(getattr(sess, "State", 0) or 0) != 1:
                    continue
                vol = sess.SimpleAudioVolume
                if vol is None or bool(vol.GetMute()) or float(vol.GetMasterVolume()) <= 0.0:
                    continue
            except Exception:
                continue
            try:
                pid = int(sess.ProcessId or 0)
            except Exception:
                pid = 0
            title = self._clean_title(self._window_title_for_pid(pid), name)
            if not title:
                continue
            best = (name, title)
            break
        if best is None:
            return {}
        name, title = best
        src = self._source_name(name)
        return {
            "status": "PLAYING",
            "title": title,
            "artist": src,
            "album": "",
            "source": src,
            "position": 0.0,
            "duration": 0.0,
            "thumbnail": b"",
        }

    @staticmethod
    def _secs(td) -> float:
        try:
            return max(0.0, float(td.total_seconds())) if td is not None else 0.0
        except Exception:
            return 0.0

    # ── main loop ───────────────────────────────────────────────────────────
    async def _loop(self) -> None:
        import asyncio
        import queue
        import time

        mgr = None
        Manager = Status = None
        try:
            from winrt.windows.media.control import (
                GlobalSystemMediaTransportControlsSessionManager as Manager,
                GlobalSystemMediaTransportControlsSessionPlaybackStatus as Status,
            )
        except Exception:
            Manager = Status = None

        def pick():
            if mgr is None:
                return None
            try:
                sessions = list(mgr.get_sessions() or [])
            except Exception:
                sessions = []
            for s in sessions:
                try:
                    pb = s.get_playback_info()
                    if pb and Status is not None and pb.playback_status == Status.PLAYING:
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

        async def do_action(action: str) -> None:
            handled = False
            sess = pick()
            if sess is not None:
                try:
                    if action in ("PLAY", "PAUSE", "TOGGLE"):
                        handled = bool(await sess.try_toggle_play_pause_async())
                    elif action == "NEXT":
                        handled = bool(await sess.try_skip_next_async())
                    elif action in ("PREVIOUS", "PREV"):
                        handled = bool(await sess.try_skip_previous_async())
                except Exception:
                    handled = False
            if not handled:
                vk = self._VK.get(action)
                if vk is not None:
                    try:
                        import ctypes
                        u32 = ctypes.windll.user32
                        u32.keybd_event(vk, 0, 1, 0)
                        u32.keybd_event(vk, 0, 3, 0)
                    except Exception:
                        pass

        last_thumb_key = None
        last_thumb = b""

        async def thumb_bytes(props) -> bytes:
            try:
                ref = getattr(props, "thumbnail", None)
                if ref is None:
                    return b""
                from winrt.windows.storage.streams import DataReader
                stream = await ref.open_read_async()
                size = int(getattr(stream, "size", 0) or 0)
                if size <= 0 or size > 4 * 1024 * 1024:
                    return b""
                reader = DataReader(stream)
                loaded = int(await reader.load_async(size))
                if loaded <= 0:
                    return b""
                data = bytearray(loaded)
                reader.read_bytes(data)
                return bytes(data)
            except Exception:
                return b""

        while not self._stop.is_set():
            while True:
                try:
                    cmd = self._q.get_nowait()
                except queue.Empty:
                    break
                if not cmd:
                    continue
                await do_action(cmd)

            if Manager is not None and mgr is None:
                try:
                    mgr = await Manager.request_async()
                except Exception:
                    mgr = None

            snap = {
                "status": "STANDBY", "title": "", "artist": "", "album": "",
                "source": "SYSTEM", "position": 0.0, "duration": 0.0,
                "thumbnail": b"",
            }
            sess = pick()
            if sess is not None:
                try:
                    pb = sess.get_playback_info()
                    st = pb.playback_status if pb else None
                    if Status is not None and st == Status.PLAYING:
                        snap["status"] = "PLAYING"
                    elif Status is not None and st == Status.PAUSED:
                        snap["status"] = "PAUSED"
                except Exception:
                    pass
                try:
                    snap["source"] = self._source_name(sess.source_app_user_model_id)
                except Exception:
                    pass
                try:
                    props = await sess.try_get_media_properties_async()
                    if props is not None:
                        snap["title"] = (props.title or "").strip()
                        snap["artist"] = (props.artist or props.album_artist or "").strip()
                        snap["album"] = (props.album_title or "").strip()
                        if snap["title"]:
                            key = (snap["source"], snap["title"], snap["artist"])
                            if key != last_thumb_key:
                                last_thumb_key = key
                                last_thumb = await thumb_bytes(props)
                            snap["thumbnail"] = last_thumb
                except Exception:
                    pass
                try:
                    tl = sess.get_timeline_properties()
                    if tl is not None:
                        snap["position"] = self._secs(tl.position)
                        snap["duration"] = self._secs(tl.end_time)
                except Exception:
                    pass

            if not snap["title"]:
                fb = self._audio_fallback()
                if fb:
                    snap.update(fb)

            if snap != self._last:
                self._last = dict(snap)
                self.state_changed.emit(dict(snap))

            for _ in range(8):
                if self._stop.is_set() or not self._q.empty():
                    break
                await asyncio.sleep(0.1)
