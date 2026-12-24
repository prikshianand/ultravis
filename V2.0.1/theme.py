"""Theme palettes, font helpers, and QSS builders for ULTRAVIS Tactical HUD."""
from __future__ import annotations

import platform
from dataclasses import dataclass

from PyQt6.QtGui import QColor, QFont

_OS = platform.system()


@dataclass(frozen=True)
class Palette:
    bg: str
    grid: str
    card_bg: str
    card_rgba: str
    border: str
    border_hi: str
    pri: str          # Primary accent (Electric Cyan / Neon Red in Spidervis)
    pri_dim: str
    pri_glow: str
    sec: str          # Healthy / Online (Emerald Mint)
    sec_dim: str
    warn: str         # Standby / Warning (Amber)
    danger: str       # Interrupt (Crimson Coral)
    text: str
    text_dim: str
    text_bright: str
    dark: str
    bar_bg: str
    is_spider: bool = False


CYAN_PALETTE = Palette(
    bg="#081018",
    grid="#0E1F2D",
    card_bg="#0C1824",
    card_rgba="rgba(12, 24, 36, 0.85)",
    border="#16384A",
    border_hi="#00A8C6",
    pri="#00F0FF",
    pri_dim="#0B7B8F",
    pri_glow="#092938",
    sec="#00E699",
    sec_dim="#0A5C44",
    warn="#F59E0B",
    danger="#FF3B5C",
    text="#C8E6F2",
    text_dim="#8FB8CC",
    text_bright="#F2FBFF",
    dark="#050B11",
    bar_bg="#0F2436",
    is_spider=False,
)

SPIDER_PALETTE = Palette(
    bg="#0B0305",
    grid="#26080F",
    card_bg="#140408",
    card_rgba="rgba(20, 4, 8, 0.88)",
    border="#520A19",
    border_hi="#FF1A47",
    pri="#FF073A",
    pri_dim="#9E0423",
    pri_glow="#33050F",
    sec="#FF2452",
    sec_dim="#6E0A20",
    warn="#FF6B35",
    danger="#FF1744",
    text="#FFD6DE",
    text_dim="#C47485",
    text_bright="#FFF0F3",
    dark="#060103",
    bar_bg="#26060D",
    is_spider=True,
)


def qcol(hex_str: str, alpha: int = 255) -> QColor:
    c = QColor(hex_str)
    c.setAlpha(max(0, min(255, int(alpha))))
    return c


def display_font(size: int, bold: bool = True, spacing: float = 1.0) -> QFont:
    family = "Bahnschrift" if _OS == "Windows" else "Segoe UI"
    f = QFont(family, size, QFont.Weight.Bold if bold else QFont.Weight.DemiBold)
    f.setStyleHint(QFont.StyleHint.SansSerif)
    if spacing:
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing)
    return f


def mono_font(size: int, bold: bool = False) -> QFont:
    family = "Consolas" if _OS == "Windows" else "Courier New"
    f = QFont(family, size, QFont.Weight.Bold if bold else QFont.Weight.Normal)
    f.setStyleHint(QFont.StyleHint.Monospace)
    f.setFixedPitch(True)
    return f


def build_qss(pal: Palette) -> str:
    """Return global QSS matching the translucent tactical card aesthetic."""
    return f"""
        QMainWindow, QWidget#RootCanvas {{
            background-color: {pal.bg};
            color: {pal.text};
        }}
        QFrame#HudCard {{
            background-color: {pal.card_rgba};
            border: 1px solid {pal.border};
            border-radius: 10px;
        }}
        QLabel#CardHeader {{
            color: {pal.text_dim};
            background: transparent;
            border: none;
            font-weight: bold;
            letter-spacing: 1px;
        }}
        QScrollArea {{
            background: transparent;
            border: none;
        }}
        QScrollBar:vertical {{
            background: transparent;
            width: 5px;
            margin: 2px;
        }}
        QScrollBar::handle:vertical {{
            background: {pal.border_hi};
            border-radius: 2px;
            min-height: 24px;
        }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
            height: 0px;
        }}
        QLineEdit#CmdInput {{
            background-color: {pal.dark};
            color: {pal.text_bright};
            border: 1px solid {pal.border};
            border-radius: 6px;
            padding: 6px 12px;
        }}
        QLineEdit#CmdInput:focus {{
            border: 1px solid {pal.pri};
        }}
        QTextEdit#TerminalLog {{
            background-color: {pal.dark};
            color: {pal.text};
            border: 1px solid {pal.border};
            border-radius: 6px;
            padding: 6px 8px;
        }}
        QSlider::groove:horizontal {{
            background: {pal.bar_bg};
            height: 5px;
            border-radius: 2px;
        }}
        QSlider::sub-page:horizontal {{
            background: {pal.pri};
            height: 5px;
            border-radius: 2px;
        }}
        QSlider::handle:horizontal {{
            background: {pal.text_bright};
            border: 2px solid {pal.pri};
            width: 12px;
            height: 12px;
            margin: -5px 0;
            border-radius: 7px;
        }}
        QPushButton#HeaderPill {{
            background-color: {pal.card_rgba};
            color: {pal.text};
            border: 1px solid {pal.border};
            border-radius: 7px;
            padding: 4px 11px;
        }}
        QPushButton#HeaderPill:hover {{
            border-color: {pal.pri};
            color: {pal.text_bright};
            background-color: {pal.pri_glow};
        }}
        QPushButton#DangerPill {{
            background-color: rgba(45, 10, 18, 0.90);
            color: {pal.danger};
            border: 1px solid {pal.danger};
            border-radius: 7px;
            padding: 4px 11px;
        }}
        QPushButton#DangerPill:hover {{
            background-color: rgba(78, 14, 28, 0.95);
            color: #FF8AA0;
        }}
        QPushButton#ActiveCyanPill {{
            background-color: {pal.pri_glow};
            color: {pal.pri};
            border: 1px solid {pal.pri};
            border-radius: 7px;
            padding: 4px 11px;
        }}
        QPushButton#ActiveSecPill {{
            background-color: rgba(0, 56, 40, 0.55);
            color: {pal.sec};
            border: 1px solid {pal.sec};
            border-radius: 7px;
            padding: 4px 11px;
        }}
        QPushButton#WarnPill {{
            background-color: rgba(58, 38, 8, 0.65);
            color: {pal.warn};
            border: 1px solid {pal.warn};
            border-radius: 7px;
            padding: 4px 11px;
        }}
        QPushButton#IconBtn {{
            background-color: {pal.card_rgba};
            color: {pal.text_dim};
            border: 1px solid {pal.border};
            border-radius: 7px;
        }}
        QPushButton#IconBtn:hover {{
            color: {pal.pri};
            border-color: {pal.pri};
            background-color: {pal.pri_glow};
        }}
    """
