"""
core/voice_box.py — Popup "VOICE RECOGNITION BOX" for PC-Bound Voice Enrollment & Testing

Automatically opens when Ultravis is run on a PC that does not yet have a voiceprint
bound to that machine ID. Guides the user through:
  1. Entering their name (optional)
  2. Recording 3 short voice samples (3.5s each)
  3. Running a live voice verification test to confirm only their voice passes
  4. Saving the machine-bound voiceprint and activating strict speaker gating
"""
from __future__ import annotations

import platform
import threading
import time
from typing import Optional

import numpy as np
from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QSlider,
    QVBoxLayout,
)

from core.speaker_verify import (
    SAMPLE_RATE,
    active_engine_name,
    clear_voiceprint,
    default_threshold_for_engine,
    enroll_from_samples,
    is_enrolled_for_this_pc,
    load_voice_profile,
    save_voice_profile,
    short_machine_id,
    verify_sample,
)

try:
    import sounddevice as sd
    _HAVE_SD = True
except Exception:
    sd = None
    _HAVE_SD = False


_OS = platform.system()

_PHRASES = (
    "“Hey Ultravis, register my personal voice on this computer.”",
    "“Only my voice should control this assistant and unlock my PC.”",
    "“Confirm my voice signature and ignore anyone standing beside me.”",
)
_SAMPLE_SECONDS = 3.5
_TEST_SECONDS = 3.0


class _C:
    BG = "#081018"
    PANEL = "#0a1622"
    PANEL2 = "#0c1824"
    BORDER = "#16384A"
    BORDER_B = "#00b8cc"
    PRI = "#00F0FF"
    ACC = "#00E699"
    AMBER = "#f59e0b"
    RED = "#FF3B5C"
    TEXT = "#dcf4fa"
    TEXT_DIM = "#8FB8CC"
    WHITE = "#f0fbff"
    BAR_BG = "#0d2230"


def _mono(size: int, bold: bool = False) -> QFont:
    fam = "Consolas" if _OS == "Windows" else "Courier New"
    f = QFont(fam, size, QFont.Weight.Bold if bold else QFont.Weight.Normal)
    f.setStyleHint(QFont.StyleHint.Monospace)
    return f


def _display(size: int) -> QFont:
    fam = "Bahnschrift" if _OS == "Windows" else "Segoe UI"
    f = QFont(fam, size, QFont.Weight.Bold)
    f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.2)
    return f


class VoiceRecognitionBox(QDialog):
    """Modal/non-modal popup dialog for PC-bound voice enrollment & testing."""

    # Signals emitted from background recording/scoring threads
    _level_sig = pyqtSignal(int)                 # mic RMS 0..100
    _sample_done_sig = pyqtSignal(int, object)   # (sample_idx, np.ndarray | None)
    _enroll_done_sig = pyqtSignal(bool, str)     # (ok, message)
    _test_done_sig = pyqtSignal(bool, float, str)# (matched, score, message)
    _progress_sig = pyqtSignal(int)              # recording progress 0..100

    # Emitted whenever a voiceprint is saved/activated so main app can reload live
    voiceprint_updated = pyqtSignal()
    # Emitted when a voice verification test passes (True) or fails/skips (False)
    voice_verified_changed = pyqtSignal(bool)

    def __init__(self, parent=None, first_run: bool = False, test_only: bool = False):
        super().__init__(parent)
        self.setWindowTitle("VOICE TEST" if test_only else "VOICE RECOGNITION BOX")
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setFixedWidth(480)
        self._first_run = bool(first_run)
        self._is_enrolled = is_enrolled_for_this_pc()
        self._test_only = bool(test_only and self._is_enrolled)
        self._verified_ok = False
        self._engine = active_engine_name()
        self._samples: list[np.ndarray] = []
        self._recording = False
        self._default_thr = default_threshold_for_engine(self._engine)

        self._build_ui()

        self._level_sig.connect(self._mic_bar.setValue)
        self._progress_sig.connect(self._rec_bar.setValue)
        self._sample_done_sig.connect(self._on_sample_done)
        self._enroll_done_sig.connect(self._on_enroll_done)
        self._test_done_sig.connect(self._on_test_done)

        self._refresh_state()

    def _build_ui(self) -> None:
        self.setStyleSheet(f"""
            QDialog {{
                background: {_C.BG};
                border: 1px solid {_C.PRI};
            }}
            QLabel {{
                color: {_C.TEXT};
                background: transparent;
            }}
            QLineEdit {{
                background: {_C.PANEL2};
                color: {_C.WHITE};
                border: 1px solid {_C.BORDER_B};
                border-radius: 3px;
                padding: 5px 8px;
            }}
            QProgressBar {{
                background: {_C.BAR_BG};
                border: 1px solid {_C.BORDER};
                border-radius: 2px;
                height: 10px;
                color: transparent;
            }}
            QProgressBar::chunk {{
                background: {_C.PRI};
                border-radius: 1px;
            }}
            QPushButton {{
                background: {_C.PANEL2};
                color: {_C.PRI};
                border: 1px solid {_C.BORDER_B};
                border-radius: 3px;
                padding: 7px 12px;
            }}
            QPushButton:hover {{
                background: #0d2b0d;
                border-color: {_C.PRI};
            }}
            QPushButton:disabled {{
                color: {_C.TEXT_DIM};
                border-color: {_C.BORDER};
                background: {_C.PANEL};
            }}
            QSlider::groove:horizontal {{
                background: {_C.BAR_BG};
                height: 6px;
                border-radius: 3px;
            }}
            QSlider::handle:horizontal {{
                background: {_C.PRI};
                width: 14px;
                margin: -4px 0;
                border-radius: 7px;
            }}
        """)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)

        # Header
        hdr = QHBoxLayout()
        title = QLabel("◈  VOICE RECOGNITION BOX")
        title.setFont(_display(13))
        title.setStyleSheet(f"color: {_C.WHITE};")
        hdr.addWidget(title)
        hdr.addStretch()

        pc_badge = QLabel(f"PC ID: {short_machine_id()}")
        pc_badge.setFont(_mono(7, bold=True))
        pc_badge.setStyleSheet(
            f"color: {_C.ACC}; background: {_C.PANEL2}; "
            f"border: 1px solid {_C.BORDER_B}; border-radius: 3px; padding: 2px 6px;"
        )
        hdr.addWidget(pc_badge)
        root.addLayout(hdr)

        # Intro notice
        if self._test_only:
            intro_txt = (
                "Voiceprint memorized on this PC — run a quick Voice Test only to unlock full mode. "
                "If your voice does not match, Ultravis & Spidervis stay in Offline / Standby mode."
            )
        elif self._first_run:
            intro_txt = (
                "New PC detected — take this quick voice setup once so Ultravis memorizes YOUR voice only. "
                "Anyone standing beside you will be ignored."
            )
        else:
            intro_txt = (
                "Your voiceprint is memorized on this PC. Click TEST VOICE to verify, or RESET to re-enroll."
            )
        intro = QLabel(intro_txt)
        intro.setWordWrap(True)
        intro.setFont(_mono(8))
        intro.setStyleSheet(f"color: {_C.TEXT_DIM};")
        root.addWidget(intro)

        # Owner Name + Engine badge
        name_row = QHBoxLayout()
        nl = QLabel("OWNER NAME:")
        nl.setFont(_mono(8, bold=True))
        nl.setStyleSheet(f"color: {_C.PRI};")
        name_row.addWidget(nl)

        self._name_input = QLineEdit()
        self._name_input.setFont(_mono(9))
        self._name_input.setPlaceholderText("Enter your name (e.g., Prikshit)")
        profile = load_voice_profile() if self._is_enrolled else None
        if profile and profile.get("owner_name"):
            self._name_input.setText(str(profile.get("owner_name")))
        name_row.addWidget(self._name_input)

        eng_lbl = QLabel("RESEMBLYZER AI" if self._engine == "resemblyzer" else "SPECTRAL MFCC")
        eng_lbl.setFont(_mono(7, bold=True))
        eng_lbl.setStyleSheet(
            f"color: {_C.AMBER}; background: {_C.PANEL2}; "
            f"border: 1px solid {_C.BORDER}; border-radius: 3px; padding: 3px 6px;"
        )
        name_row.addWidget(eng_lbl)
        root.addLayout(name_row)

        # Prompt Box
        box = QFrame()
        box.setStyleSheet(
            f"background: {_C.PANEL}; border: 1px solid {_C.BORDER_B}; border-radius: 4px;"
        )
        box_lay = QVBoxLayout(box)
        box_lay.setContentsMargins(14, 12, 14, 12)
        box_lay.setSpacing(8)

        self._step_lbl = QLabel("STEP 1 OF 3 — READ ALOUD:")
        self._step_lbl.setFont(_mono(8, bold=True))
        self._step_lbl.setMinimumHeight(18)
        self._step_lbl.setStyleSheet(f"color: {_C.ACC}; border: none;")
        box_lay.addWidget(self._step_lbl)

        self._phrase_lbl = QLabel(_PHRASES[0])
        self._phrase_lbl.setWordWrap(True)
        self._phrase_lbl.setMinimumHeight(28)
        self._phrase_lbl.setFont(_display(10))
        self._phrase_lbl.setStyleSheet(f"color: {_C.WHITE}; border: none;")
        box_lay.addWidget(self._phrase_lbl)

        self._sample_dots = QLabel("○ Sample 1     ○ Sample 2     ○ Sample 3")
        self._sample_dots.setFont(_mono(8))
        self._sample_dots.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._sample_dots.setStyleSheet(f"color: {_C.TEXT_DIM}; border: none;")
        box_lay.addWidget(self._sample_dots)
        root.addWidget(box)

        # Live Mic Level + Progress
        mic_row = QHBoxLayout()
        ml = QLabel("MIC LEVEL")
        ml.setFont(_mono(7))
        ml.setFixedWidth(74)
        ml.setStyleSheet(f"color: {_C.TEXT_DIM};")
        mic_row.addWidget(ml)
        self._mic_bar = QProgressBar()
        self._mic_bar.setRange(0, 100)
        mic_row.addWidget(self._mic_bar)
        root.addLayout(mic_row)

        rec_row = QHBoxLayout()
        rl = QLabel("PROGRESS")
        rl.setFont(_mono(7))
        rl.setFixedWidth(74)
        rl.setStyleSheet(f"color: {_C.TEXT_DIM};")
        rec_row.addWidget(rl)
        self._rec_bar = QProgressBar()
        self._rec_bar.setRange(0, 100)
        self._rec_bar.setStyleSheet(
            f"QProgressBar::chunk {{ background: {_C.AMBER}; border-radius: 1px; }}"
        )
        rec_row.addWidget(self._rec_bar)
        root.addLayout(rec_row)

        # Status / Test Result Banner
        # Match active mic name in status hint on start
        try:
            from memory.config_manager import get_input_device
            _cur_mic = get_input_device() or "System default"
        except Exception:
            _cur_mic = "System default"
        self._status_lbl = QLabel(f"READY — Mic: {_cur_mic}")
        self._status_lbl.setWordWrap(True)
        self._status_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._status_lbl.setFont(_mono(8, bold=True))
        self._status_lbl.setStyleSheet(
            f"color: {_C.PRI}; background: {_C.PANEL2}; "
            f"border: 1px solid {_C.BORDER}; border-radius: 3px; padding: 6px;"
        )
        root.addWidget(self._status_lbl)

        # Match Score Bar (for live verification test)
        score_row = QHBoxLayout()
        sl = QLabel("MATCH")
        sl.setFont(_mono(7))
        sl.setFixedWidth(74)
        sl.setStyleSheet(f"color: {_C.TEXT_DIM};")
        score_row.addWidget(sl)
        self._score_bar = QProgressBar()
        self._score_bar.setRange(0, 100)
        score_row.addWidget(self._score_bar)
        self._score_val = QLabel("—")
        self._score_val.setFont(_mono(8, bold=True))
        self._score_val.setFixedWidth(40)
        self._score_val.setAlignment(Qt.AlignmentFlag.AlignRight)
        score_row.addWidget(self._score_val)
        root.addLayout(score_row)

        # Strictness slider (higher = stricter bystander rejection)
        thr_row = QHBoxLayout()
        tl = QLabel("STRICTNESS")
        tl.setFont(_mono(7))
        tl.setFixedWidth(74)
        tl.setStyleSheet(f"color: {_C.TEXT_DIM};")
        thr_row.addWidget(tl)
        self._thr_slider = QSlider(Qt.Orientation.Horizontal)
        self._thr_slider.setRange(60, 92)
        initial_thr = int(round(self._default_thr * 100))
        if profile and profile.get("threshold"):
            initial_thr = int(round(float(profile["threshold"]) * 100))
        self._thr_slider.setValue(max(60, min(92, initial_thr)))
        self._thr_slider.valueChanged.connect(self._on_thr_changed)
        thr_row.addWidget(self._thr_slider)
        self._thr_val = QLabel(f"{self._thr_slider.value()}%")
        self._thr_val.setFont(_mono(8, bold=True))
        self._thr_val.setFixedWidth(40)
        self._thr_val.setAlignment(Qt.AlignmentFlag.AlignRight)
        thr_row.addWidget(self._thr_val)
        root.addLayout(thr_row)

        # Buttons
        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)

        self._rec_btn = QPushButton("● RECORD SAMPLE 1/3")
        self._rec_btn.setFont(_mono(8, bold=True))
        self._rec_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._rec_btn.clicked.connect(self._start_sample_recording)
        btn_row.addWidget(self._rec_btn, stretch=2)

        self._test_btn = QPushButton("TEST VOICE")
        self._test_btn.setFont(_mono(8, bold=True))
        self._test_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._test_btn.clicked.connect(self._start_voice_test)
        btn_row.addWidget(self._test_btn, stretch=1)

        self._reset_btn = QPushButton("RESET")
        self._reset_btn.setFont(_mono(8, bold=True))
        self._reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._reset_btn.clicked.connect(self._reset_samples)
        btn_row.addWidget(self._reset_btn)
        root.addLayout(btn_row)

        # Bottom Row
        bot = QHBoxLayout()
        self._save_btn = QPushButton("UNLOCK FULL MODE" if self._test_only else "DONE • ACTIVATE LOCK")
        self._save_btn.setFont(_mono(8, bold=True))
        self._save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._save_btn.clicked.connect(self._on_done_clicked)
        bot.addWidget(self._save_btn, stretch=2)

        skip_btn = QPushButton("OFFLINE / STANDBY" if self._test_only else "LATER")
        skip_btn.setFont(_mono(8))
        skip_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        skip_btn.clicked.connect(self._on_offline_clicked)
        bot.addWidget(skip_btn)
        root.addLayout(bot)

    def _on_thr_changed(self, val: int) -> None:
        self._thr_val.setText(f"{val}%")

    def _refresh_state(self) -> None:
        n = len(self._samples)
        dots = []
        for i in range(3):
            if i < n:
                dots.append(f"● Sample {i + 1}")
            else:
                dots.append(f"○ Sample {i + 1}")
        self._sample_dots.setText("     ".join(dots))

        if self._test_only:
            self._sample_dots.hide()
            self._rec_btn.hide()
            self._reset_btn.hide()
            self._step_lbl.setText("VOICE TEST ONLY — SAY:")
            self._phrase_lbl.setText("“Hey Ultravis, verify my voice.”")
            self._test_btn.setText("VERIFY VOICE")
        elif self._is_enrolled and n == 0:
            self._sample_dots.show()
            self._rec_btn.show()
            self._reset_btn.show()
            self._step_lbl.setText("VOICE VERIFICATION — SAY:")
            self._phrase_lbl.setText("“Hey Ultravis, verify my voice.”")
            self._rec_btn.setText("✓ VOICE MEMORIZED")
            self._rec_btn.setEnabled(False)
            self._test_btn.setText("VERIFY VOICE")
        elif n < 3:
            self._sample_dots.show()
            self._rec_btn.show()
            self._reset_btn.show()
            self._step_lbl.setText(f"STEP {n + 1} OF 3 — READ ALOUD:")
            self._phrase_lbl.setText(_PHRASES[n])
            self._rec_btn.setText(f"● RECORD SAMPLE {n + 1}/3")
            self._rec_btn.setEnabled(not self._recording and _HAVE_SD)
            self._test_btn.setText("TEST VOICE")
        else:
            self._sample_dots.show()
            self._rec_btn.show()
            self._reset_btn.show()
            self._step_lbl.setText("ENROLLMENT COMPLETE — VERIFY YOUR VOICE!")
            self._phrase_lbl.setText("Say “Hey Ultravis, verify my voice” and click VERIFY VOICE.")
            self._rec_btn.setText("✓ 3/3 RECORDED")
            self._rec_btn.setEnabled(False)
            self._test_btn.setText("VERIFY VOICE")

        self._test_btn.setEnabled(not self._recording and self._is_enrolled and _HAVE_SD)
        if self._test_only:
            self._save_btn.setEnabled(not self._recording and self._verified_ok)
        else:
            self._save_btn.setEnabled(not self._recording and self._is_enrolled)
        self._reset_btn.setEnabled(not self._recording)

        if not _HAVE_SD:
            self._set_status("Microphone module 'sounddevice' is not available.", _C.RED)

    def _set_status(self, text: str, color: str = _C.PRI) -> None:
        self._status_lbl.setText(text)
        self._status_lbl.setStyleSheet(
            f"color: {color}; background: {_C.PANEL2}; "
            f"border: 1px solid {_C.BORDER}; border-radius: 3px; padding: 6px;"
        )

    def _record_audio_worker(self, duration: float, on_finish) -> None:
        chunks: list[np.ndarray] = []
        total_samples = int(SAMPLE_RATE * duration)
        captured = 0

        def _cb(indata, frames, _time_info, _status):
            nonlocal captured
            arr = np.asarray(indata, dtype=np.float32).reshape(-1).copy()
            chunks.append(arr)
            captured += arr.size
            rms = float(np.sqrt(np.mean(arr * arr))) if arr.size else 0.0
            # Non-linear curve so quieter/distant speech still reads visibly
            level = int(min(100, (max(0.0, rms) ** 0.65) * 280))
            self._level_sig.emit(level)
            self._progress_sig.emit(int(min(100, (captured / max(1, total_samples)) * 100)))

        def _resolve_selected_mic():
            try:
                from memory.config_manager import get_input_device
                from core import audio_devices
                mic_name = get_input_device()
                return audio_devices.resolve(mic_name, "input") if mic_name else None
            except Exception:
                return None

        dev = _resolve_selected_mic()
        try:
            with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", device=dev, callback=_cb):
                deadline = time.monotonic() + duration
                while time.monotonic() < deadline and captured < total_samples:
                    time.sleep(0.05)
            audio = np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)
            self._level_sig.emit(0)
            self._progress_sig.emit(100)
            on_finish(audio)
        except Exception:
            if dev is not None:
                try:
                    chunks.clear()
                    captured = 0
                    with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", device=None, callback=_cb):
                        deadline = time.monotonic() + duration
                        while time.monotonic() < deadline and captured < total_samples:
                            time.sleep(0.05)
                    audio = np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)
                    self._level_sig.emit(0)
                    self._progress_sig.emit(100)
                    on_finish(audio)
                    return
                except Exception:
                    pass
            self._level_sig.emit(0)
            self._progress_sig.emit(0)
            on_finish(None)

    def _start_sample_recording(self) -> None:
        if self._recording or not _HAVE_SD or len(self._samples) >= 3:
            return
        idx = len(self._samples)
        self._recording = True
        self._rec_bar.setValue(0)
        self._set_status(f"RECORDING SAMPLE {idx + 1}/3… Speak clearly!", _C.AMBER)
        self._refresh_state()

        t = threading.Thread(
            target=self._record_audio_worker,
            args=(_SAMPLE_SECONDS, lambda audio: self._sample_done_sig.emit(idx, audio)),
            daemon=True,
        )
        t.start()

    def _on_sample_done(self, idx: int, audio: object) -> None:
        self._recording = False
        if audio is None or not isinstance(audio, np.ndarray) or audio.size < SAMPLE_RATE // 2:
            self._set_status("Could not capture audio. Check your microphone and retry.", _C.RED)
            self._refresh_state()
            return

        self._samples.append(audio)
        if len(self._samples) < 3:
            self._set_status(f"Sample {len(self._samples)}/3 captured! Click RECORD for the next phrase.", _C.PRI)
            self._refresh_state()
            return

        # All 3 samples collected → build & save PC-bound voiceprint!
        self._set_status("Building your PC-bound voiceprint…", _C.AMBER)
        self._refresh_state()
        owner = self._name_input.text().strip() or "Owner"
        thr = self._thr_slider.value() / 100.0
        samples_copy = list(self._samples)

        def _enroll_worker():
            try:
                _vec, profile = enroll_from_samples(
                    samples_copy,
                    owner_name=owner,
                    sr=SAMPLE_RATE,
                    threshold=thr,
                )
                msg = (
                    f"Voiceprint saved for '{profile.get('owner_name', owner)}' on PC {short_machine_id()}! "
                    "Click TEST VOICE to verify."
                )
                self._enroll_done_sig.emit(True, msg)
            except Exception as e:
                self._enroll_done_sig.emit(False, f"Enrollment failed: {e}")

        threading.Thread(target=_enroll_worker, daemon=True).start()

    def _on_enroll_done(self, ok: bool, message: str) -> None:
        if ok:
            self._is_enrolled = True
            self._set_status(message, _C.PRI)
            self.voiceprint_updated.emit()
        else:
            self._samples.clear()
            self._set_status(message, _C.RED)
        self._refresh_state()

    def _start_voice_test(self) -> None:
        if self._recording or not _HAVE_SD or not self._is_enrolled:
            return
        self._recording = True
        self._rec_bar.setValue(0)
        self._set_status("TESTING VOICE… Speak normally for 3 seconds!", _C.AMBER)
        self._refresh_state()

        def _finish(audio):
            if audio is None or not isinstance(audio, np.ndarray) or audio.size < SAMPLE_RATE // 2:
                self._test_done_sig.emit(False, 0.0, "Could not capture test audio.")
                return
            matched, score, msg = verify_sample(audio, sr=SAMPLE_RATE)
            self._test_done_sig.emit(matched, score, msg)

        threading.Thread(
            target=self._record_audio_worker,
            args=(_TEST_SECONDS, _finish),
            daemon=True,
        ).start()

    def _on_test_done(self, matched: bool, score: float, message: str) -> None:
        self._recording = False
        self._verified_ok = bool(matched)
        pct = int(round(max(0.0, min(1.0, score)) * 100))
        self._score_bar.setValue(pct)
        self._score_val.setText(f"{pct}%")
        col = _C.PRI if matched else _C.RED
        self._score_bar.setStyleSheet(
            f"QProgressBar::chunk {{ background: {col}; border-radius: 1px; }}"
        )
        if not matched:
            message = f"{message} Staying in Offline / Standby mode."
        self._set_status(message, col)
        self.voice_verified_changed.emit(bool(matched))
        self._refresh_state()

    def _on_offline_clicked(self) -> None:
        if self._is_enrolled and not self._verified_ok:
            self.voice_verified_changed.emit(False)
        self.reject()

    def reject(self) -> None:
        if self._is_enrolled and not self._verified_ok:
            self.voice_verified_changed.emit(False)
        super().reject()

    def _reset_samples(self) -> None:
        if self._recording:
            return
        self._samples.clear()
        clear_voiceprint()
        self._is_enrolled = False
        self._score_bar.setValue(0)
        self._score_val.setText("—")
        self._rec_bar.setValue(0)
        self._set_status("Voiceprint cleared. Record 3 new samples to re-enroll.", _C.AMBER)
        self._refresh_state()

    def _on_done_clicked(self) -> None:
        # Persist latest owner name & strictness slider
        profile = load_voice_profile()
        if profile and self._is_enrolled:
            save_voice_profile(
                owner_name=self._name_input.text().strip() or str(profile.get("owner_name", "Owner")),
                engine=str(profile.get("engine", self._engine)),
                threshold=self._thr_slider.value() / 100.0,
                sample_count=int(profile.get("sample_count", 3)),
            )
            self.voiceprint_updated.emit()
        if self._verified_ok:
            self.voice_verified_changed.emit(True)
        self.accept()
