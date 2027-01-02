"""
core/emergency_dialogs.py — PyQt6 Dialogs for Owner-Approved Emergency Access & Gmail OTP

Dialogs:
  • EmergencySetupDialog   — First-time setup popup (password + owner phone + owner Gmail)
  • GmailSetupDialog       — One-time Gmail setup popup (if password/phone exist without Gmail)
  • EmergencyAccessDialog  — Password -> WhatsApp notice + Gmail 6-digit OTP -> Owner decision
  • ChangePasswordDialog   — Reset via Earlier Password OR Phone Number -> 6-digit Gmail OTP required
  • ChangePhoneDialog      — Change owner phone number (current password + 6-digit Gmail OTP)
  • ChangeGmailDialog      — Change memorized owner Gmail (current password + 6-digit Gmail OTP)
  • NotificationConfigDialog — Configure Twilio WhatsApp/SMS, ntfy.sh, and Gmail SMTP App Password
"""
from __future__ import annotations

import platform
import time

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)

from core.emergency_access import (
    ApprovalRequest,
    change_owner_gmail_with_otp,
    change_owner_phone,
    change_owner_phone_with_otp,
    change_password_with_otp,
    emergency_manager,
    get_owner_gmail,
    get_owner_phone,
    is_gmail_configured,
    is_password_configured,
    load_config,
    mask_email,
    mask_phone,
    save_smtp_config,
    send_gmail_otp,
    set_initial_credentials,
    set_owner_gmail,
    verify_gmail_otp,
    verify_owner_identity_for_reset,
    verify_password,
)

_OS = platform.system()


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


def _base_stylesheet() -> str:
    return f"""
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
            border-radius: 5px;
            padding: 7px 10px;
        }}
        QLineEdit:focus {{
            border-color: {_C.PRI};
        }}
        QPushButton {{
            background: {_C.PANEL2};
            color: {_C.PRI};
            border: 1px solid {_C.BORDER_B};
            border-radius: 5px;
            padding: 7px 14px;
        }}
        QPushButton:hover {{
            background: #102a38;
            border-color: {_C.PRI};
        }}
        QPushButton:disabled {{
            color: #4f6b78;
            border-color: #1a3240;
            background: #0a141c;
        }}
    """


def _make_pw_row(placeholder: str) -> tuple[QHBoxLayout, QLineEdit]:
    row = QHBoxLayout()
    row.setSpacing(6)
    inp = QLineEdit()
    inp.setEchoMode(QLineEdit.EchoMode.Password)
    inp.setPlaceholderText(placeholder)
    inp.setFont(_mono(9))
    toggle = QPushButton("SHOW")
    toggle.setCheckable(True)
    toggle.setFixedWidth(56)
    toggle.setFont(_mono(7, bold=True))
    toggle.setCursor(Qt.CursorShape.PointingHandCursor)
    toggle.toggled.connect(
        lambda on: (
            inp.setEchoMode(QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password),
            toggle.setText("HIDE" if on else "SHOW"),
        )
    )
    row.addWidget(inp, stretch=1)
    row.addWidget(toggle)
    return row, inp


def _primary_btn_style(border_color: str = _C.PRI, bg: str = "#0d303c") -> str:
    return (
        f"background: {bg}; color: {_C.WHITE}; border: 1px solid {border_color}; "
        f"border-radius: 5px; padding: 7px 16px;"
    )


# ─────────────────────────────────────────────────────────────────────────────
# 1. First-Time Setup Popup (Password + Phone + Memorized Gmail)
# ─────────────────────────────────────────────────────────────────────────────

class EmergencySetupDialog(QDialog):
    """Shown ONCE on first launch to set emergency password, phone, and owner Gmail."""

    setup_completed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("FIRST-TIME SECURITY SETUP")
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setFixedWidth(470)
        self.setStyleSheet(_base_stylesheet())

        v = QVBoxLayout(self)
        v.setContentsMargins(18, 16, 18, 16)
        v.setSpacing(9)

        title = QLabel("🛡  SET EMERGENCY PASSWORD & GMAIL")
        title.setFont(_display(12))
        title.setStyleSheet(f"color: {_C.PRI};")
        v.addWidget(title)

        hint = QLabel(
            "One-time setup (memorized forever — will NOT pop up again):\n"
            "• Your Voice ID stays strictly owner-only.\n"
            "• Emergency Access, Change Password & Change Gmail ALL require a "
            "one-time 6-digit OTP sent strictly to this memorized Gmail."
        )
        hint.setWordWrap(True)
        hint.setFont(_mono(7))
        hint.setStyleSheet(f"color: {_C.TEXT_DIM};")
        v.addWidget(hint)

        lbl_pw = QLabel("NEW EMERGENCY PASSWORD")
        lbl_pw.setFont(_mono(7, bold=True))
        lbl_pw.setStyleSheet(f"color: {_C.PRI};")
        v.addWidget(lbl_pw)
        pw_row, self._pw_inp = _make_pw_row("Create password (min 4 chars)")
        v.addLayout(pw_row)

        lbl_cf = QLabel("CONFIRM PASSWORD")
        lbl_cf.setFont(_mono(7, bold=True))
        lbl_cf.setStyleSheet(f"color: {_C.PRI};")
        v.addWidget(lbl_cf)
        cf_row, self._cf_inp = _make_pw_row("Re-enter password")
        v.addLayout(cf_row)

        lbl_ph = QLabel("OWNER WHATSAPP / SMS PHONE NUMBER")
        lbl_ph.setFont(_mono(7, bold=True))
        lbl_ph.setStyleSheet(f"color: {_C.PRI};")
        v.addWidget(lbl_ph)
        self._phone_inp = QLineEdit(get_owner_phone())
        self._phone_inp.setPlaceholderText("With country code, e.g. +919876543210")
        self._phone_inp.setFont(_mono(9))
        v.addWidget(self._phone_inp)

        lbl_gm = QLabel("OWNER GMAIL (FOR ONE-TIME 6-DIGIT OTP)")
        lbl_gm.setFont(_mono(7, bold=True))
        lbl_gm.setStyleSheet(f"color: {_C.PRI};")
        v.addWidget(lbl_gm)
        self._gmail_inp = QLineEdit(get_owner_gmail())
        self._gmail_inp.setPlaceholderText("e.g. yourname@gmail.com")
        self._gmail_inp.setFont(_mono(9))
        v.addWidget(self._gmail_inp)

        self._status = QLabel("")
        self._status.setWordWrap(True)
        self._status.setFont(_mono(7, bold=True))
        v.addWidget(self._status)

        btn_row = QHBoxLayout()
        skip_btn = QPushButton("LATER")
        skip_btn.setFont(_mono(8, bold=True))
        skip_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        skip_btn.clicked.connect(self.reject)
        btn_row.addWidget(skip_btn)
        btn_row.addStretch()

        save_btn = QPushButton("SAVE & MEMORIZE")
        save_btn.setFont(_mono(8, bold=True))
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.setStyleSheet(_primary_btn_style(_C.ACC, "#0a3328"))
        save_btn.clicked.connect(self._save)
        btn_row.addWidget(save_btn)
        v.addLayout(btn_row)

    def _save(self) -> None:
        pw = self._pw_inp.text().strip()
        cf = self._cf_inp.text().strip()
        phone = self._phone_inp.text().strip()
        gmail = self._gmail_inp.text().strip()
        if pw != cf:
            self._status.setStyleSheet(f"color: {_C.RED};")
            self._status.setText("Passwords do not match.")
            return
        if not gmail:
            self._status.setStyleSheet(f"color: {_C.RED};")
            self._status.setText("Please enter your Gmail address for one-time OTP security.")
            return
        ok, msg = set_initial_credentials(pw, phone, owner_gmail=gmail)
        if not ok:
            self._status.setStyleSheet(f"color: {_C.RED};")
            self._status.setText(msg)
            return
        self._status.setStyleSheet(f"color: {_C.ACC};")
        self._status.setText(msg)
        self.setup_completed.emit()
        self.accept()


# ─────────────────────────────────────────────────────────────────────────────
# 2. One-Time Gmail Setup Popup (when password/phone already saved)
# ─────────────────────────────────────────────────────────────────────────────

class GmailSetupDialog(QDialog):
    """One-time popup asking for the owner Gmail to memorize for all OTP codes."""

    gmail_saved = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("FIRST-TIME GMAIL SETUP (OTP)")
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setFixedWidth(450)
        self.setStyleSheet(_base_stylesheet())

        v = QVBoxLayout(self)
        v.setContentsMargins(18, 16, 18, 16)
        v.setSpacing(10)

        title = QLabel("✉  SET OWNER GMAIL FOR OTP")
        title.setFont(_display(12))
        title.setStyleSheet(f"color: {_C.PRI};")
        v.addWidget(title)

        hint = QLabel(
            "Enter your Gmail once to memorize it for ULTRAVIS security.\n"
            "• All 6-digit one-time OTPs (password reset & emergency access) "
            "will be sent strictly to this Gmail.\n"
            "• This popup will NOT appear again once saved."
        )
        hint.setWordWrap(True)
        hint.setFont(_mono(7))
        hint.setStyleSheet(f"color: {_C.TEXT_DIM};")
        v.addWidget(hint)

        self._gmail_inp = QLineEdit(get_owner_gmail())
        self._gmail_inp.setPlaceholderText("e.g. yourname@gmail.com")
        self._gmail_inp.setFont(_mono(9))
        self._gmail_inp.returnPressed.connect(self._save)
        v.addWidget(self._gmail_inp)

        self._status = QLabel("")
        self._status.setWordWrap(True)
        self._status.setFont(_mono(7, bold=True))
        v.addWidget(self._status)

        row = QHBoxLayout()
        skip = QPushButton("LATER")
        skip.setFont(_mono(8, bold=True))
        skip.clicked.connect(self.reject)
        row.addWidget(skip)
        row.addStretch()
        save_btn = QPushButton("SAVE & MEMORIZE")
        save_btn.setFont(_mono(8, bold=True))
        save_btn.setStyleSheet(_primary_btn_style(_C.ACC, "#0a3328"))
        save_btn.clicked.connect(self._save)
        row.addWidget(save_btn)
        v.addLayout(row)

    def _save(self) -> None:
        ok, msg = set_owner_gmail(self._gmail_inp.text().strip())
        if not ok:
            self._status.setStyleSheet(f"color: {_C.RED};")
            self._status.setText(msg)
            return
        self.gmail_saved.emit()
        self.accept()


# ─────────────────────────────────────────────────────────────────────────────
# 3. Emergency Access Dialog (Password -> WhatsApp Notice + Gmail 6-Digit OTP)
# ─────────────────────────────────────────────────────────────────────────────

class EmergencyAccessDialog(QDialog):
    """Requests Emergency Access (no voice control) pending owner approval / Gmail OTP."""

    _decision_sig = pyqtSignal(object, bool, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("EMERGENCY ACCESS — NO VOICE CONTROL")
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setFixedWidth(490)
        self.setStyleSheet(_base_stylesheet())

        self._active_req: ApprovalRequest | None = None
        self._decision_sig.connect(self._on_decision_ui)

        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(1000)
        self._tick_timer.timeout.connect(self._on_tick)

        v = QVBoxLayout(self)
        v.setContentsMargins(18, 16, 18, 16)
        v.setSpacing(9)

        title = QLabel("🛡  EMERGENCY ACCESS")
        title.setFont(_display(12))
        title.setStyleSheet(f"color: {_C.AMBER};")
        v.addWidget(title)

        hint = QLabel(
            "Enter the owner's Emergency Password to request temporary access.\n"
            "• Voice controls stay DISABLED (only safe Tactical Command actions work).\n"
            "• A one-time 6-digit OTP will be sent strictly to the memorized owner Gmail."
        )
        hint.setWordWrap(True)
        hint.setFont(_mono(7))
        hint.setStyleSheet(f"color: {_C.TEXT_DIM};")
        v.addWidget(hint)

        owner_gmail = get_owner_gmail()
        self._phone_lbl = QLabel(
            f"MEMORIZED GMAIL: {mask_email(owner_gmail)}" if owner_gmail else "GMAIL: NOT SET"
        )
        self._phone_lbl.setFont(_mono(7, bold=True))
        self._phone_lbl.setStyleSheet(f"color: {_C.PRI};")
        v.addWidget(self._phone_lbl)

        pw_row, self._pw_inp = _make_pw_row("Enter emergency password")
        self._pw_inp.returnPressed.connect(self._submit_password)
        v.addLayout(pw_row)

        self._submit_btn = QPushButton("✉  SEND 6-DIGIT OTP TO OWNER GMAIL")
        self._submit_btn.setFont(_mono(8, bold=True))
        self._submit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._submit_btn.setStyleSheet(_primary_btn_style(_C.AMBER, "#30220a"))
        self._submit_btn.clicked.connect(self._submit_password)
        v.addWidget(self._submit_btn)

        # Pending confirmation panel (+ optional 6-digit Gmail OTP unlock)
        self._pending_box = QFrame()
        self._pending_box.setStyleSheet(
            f"QFrame {{ background: {_C.PANEL}; border: 1px solid {_C.AMBER}; border-radius: 6px; }}"
        )
        pv = QVBoxLayout(self._pending_box)
        pv.setContentsMargins(12, 10, 12, 10)
        pv.setSpacing(6)
        self._code_lbl = QLabel("REQUEST CODE: ----")
        self._code_lbl.setFont(_display(11))
        self._code_lbl.setStyleSheet(f"color: {_C.AMBER}; border: none;")
        pv.addWidget(self._code_lbl)

        self._wait_lbl = QLabel("Enter the 6-digit one-time OTP sent to the memorized owner Gmail…")
        self._wait_lbl.setWordWrap(True)
        self._wait_lbl.setFont(_mono(7))
        self._wait_lbl.setStyleSheet(f"color: {_C.TEXT}; border: none;")
        pv.addWidget(self._wait_lbl)

        otp_row = QHBoxLayout()
        self._otp_inp = QLineEdit()
        self._otp_inp.setPlaceholderText("Enter 6-digit Gmail OTP")
        self._otp_inp.setMaxLength(6)
        self._otp_inp.setFont(_mono(9, bold=True))
        self._otp_btn = QPushButton("VERIFY OTP")
        self._otp_btn.setFont(_mono(7, bold=True))
        self._otp_btn.setStyleSheet(_primary_btn_style(_C.ACC, "#0a3328"))
        self._otp_btn.clicked.connect(self._verify_otp_unlock)
        otp_row.addWidget(self._otp_inp, stretch=1)
        otp_row.addWidget(self._otp_btn)
        pv.addLayout(otp_row)

        self._timer_lbl = QLabel("Time remaining: 03:00")
        self._timer_lbl.setFont(_mono(7, bold=True))
        self._timer_lbl.setStyleSheet(f"color: {_C.PRI}; border: none;")
        pv.addWidget(self._timer_lbl)

        self._pending_box.hide()
        v.addWidget(self._pending_box)

        self._status = QLabel("")
        self._status.setWordWrap(True)
        self._status.setFont(_mono(7, bold=True))
        v.addWidget(self._status)

        bottom = QHBoxLayout()
        cfg_btn = QPushButton("⚙ GMAIL OTP SETUP")
        cfg_btn.setFont(_mono(7, bold=True))
        cfg_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        cfg_btn.clicked.connect(self._open_notif_setup)
        bottom.addWidget(cfg_btn)
        bottom.addStretch()
        self._close_btn = QPushButton("CLOSE")
        self._close_btn.setFont(_mono(8, bold=True))
        self._close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._close_btn.clicked.connect(self._on_close_clicked)
        bottom.addWidget(self._close_btn)
        v.addLayout(bottom)

        if not is_password_configured():
            self._submit_btn.setEnabled(False)
            self._status.setStyleSheet(f"color: {_C.RED};")
            self._status.setText("Emergency password is not set yet. Open setup first.")
        elif emergency_manager.is_denied_locked:
            self._show_lockout_state()
            self._tick_timer.start()

    def _show_lockout_state(self) -> None:
        rem = emergency_manager.denied_remaining_seconds()
        mins, secs = divmod(rem, 60)
        self._submit_btn.setEnabled(False)
        self._pw_inp.setEnabled(False)
        self._status.setStyleSheet(f"color: {_C.RED};")
        self._status.setText(
            f"DENIED BY OWNER — System locked in OFFLINE / STANDBY mode ({mins:02d}:{secs:02d} left)."
        )

    def _submit_password(self) -> None:
        pw = self._pw_inp.text()
        if not pw.strip():
            self._status.setStyleSheet(f"color: {_C.RED};")
            self._status.setText("Please enter the emergency password.")
            return

        self._submit_btn.setEnabled(False)
        self._pw_inp.setEnabled(False)
        self._status.setStyleSheet(f"color: {_C.AMBER};")
        self._status.setText("Verifying password and sending 6-digit OTP to memorized Gmail...")

        def _on_decision(req: ApprovalRequest, sms_ok: bool, sms_detail: str) -> None:
            self._decision_sig.emit(req, sms_ok, sms_detail)

        ok, req, msg = emergency_manager.start_request(pw, on_decision=_on_decision)
        if not ok or req is None:
            if emergency_manager.is_denied_locked:
                self._show_lockout_state()
                self._tick_timer.start()
            else:
                self._submit_btn.setEnabled(True)
                self._pw_inp.setEnabled(True)
                self._status.setStyleSheet(f"color: {_C.RED};")
                self._status.setText(msg)
            return

        self._active_req = req
        self._code_lbl.setText("6-DIGIT GMAIL OTP REQUIRED")
        self._wait_lbl.setText(
            f"A one-time 6-digit OTP has been sent strictly to {mask_email(get_owner_gmail())}.\n"
            f"Enter it below to unlock Emergency Access (voice controls stay locked)."
        )
        self._pending_box.show()
        self._status.setStyleSheet(f"color: {_C.AMBER};")
        self._status.setText(msg)
        self._tick_timer.start()
        self.adjustSize()

    def _verify_otp_unlock(self) -> None:
        if self._active_req is None:
            return
        ok, msg = verify_gmail_otp("emergency_access", self._otp_inp.text().strip())
        if not ok:
            self._status.setStyleSheet(f"color: {_C.RED};")
            self._status.setText(msg)
            return
        emergency_manager.resolve_request(
            self._active_req.request_id,
            "approved",
            source="gmail_otp",
            on_decision=lambda r, s, d: self._decision_sig.emit(r, s, d),
        )

    def _open_notif_setup(self) -> None:
        dlg = NotificationConfigDialog(self)
        dlg.exec()

    def _on_tick(self) -> None:
        if emergency_manager.is_denied_locked:
            self._show_lockout_state()
            return
        if self._active_req and self._active_req.status == "pending":
            rem = max(0, int(round(self._active_req.expires_at - time.time())))
            mins, secs = divmod(rem, 60)
            self._timer_lbl.setText(f"Time remaining: {mins:02d}:{secs:02d}")
            return

    def _on_decision_ui(self, req: ApprovalRequest, sms_ok: bool, sms_detail: str) -> None:
        self._tick_timer.stop()
        sms_note = f"\nSMS: {sms_detail}" if sms_detail else ""
        if req.status == "approved":
            self._pending_box.hide()
            self._status.setStyleSheet(f"color: {_C.ACC};")
            self._status.setText(
                f"APPROVED — Emergency Access active (VOICE CONTROLS LOCKED).{sms_note}"
            )
            self.accept()
        elif req.status == "denied":
            self._pending_box.hide()
            self._show_lockout_state()
            if sms_detail:
                self._status.setText(self._status.text() + sms_note)
            self._tick_timer.start()
        else:
            self._pending_box.hide()
            self._submit_btn.setEnabled(True)
            self._pw_inp.setEnabled(True)
            self._status.setStyleSheet(f"color: {_C.RED};")
            self._status.setText(
                f"Request timed out with NO approval — staying in OFFLINE / STANDBY mode.{sms_note}"
            )

    def _on_close_clicked(self) -> None:
        if self._active_req and self._active_req.status == "pending":
            emergency_manager.cancel_pending()
        self._tick_timer.stop()
        self.reject()


# ─────────────────────────────────────────────────────────────────────────────
# 4. Change / Reset Password Dialog (Password OR Phone -> 6-Digit Gmail OTP!)
# ─────────────────────────────────────────────────────────────────────────────

class ChangePasswordDialog(QDialog):
    """Change or reset the emergency password strictly AFTER verifying a 6-digit Gmail OTP."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("CHANGE / RESET EMERGENCY PASSWORD")
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setFixedWidth(470)
        self.setStyleSheet(_base_stylesheet())
        self._otp_sent = False

        v = QVBoxLayout(self)
        v.setContentsMargins(18, 16, 18, 16)
        v.setSpacing(9)

        title = QLabel("🔐  CHANGE / RESET PASSWORD")
        title.setFont(_display(12))
        title.setStyleSheet(f"color: {_C.PRI};")
        v.addWidget(title)

        gm = get_owner_gmail()
        gm_txt = mask_email(gm) if gm else "NOT SET — configure in Settings -> Change Gmail"
        hint = QLabel(
            "Enter your Earlier Password OR Registered Phone Number (if you forgot it).\n"
            f"A ONE-TIME 6-digit OTP will be sent strictly to: {gm_txt}"
        )
        hint.setWordWrap(True)
        hint.setFont(_mono(7))
        hint.setStyleSheet(f"color: {_C.TEXT_DIM};")
        v.addWidget(hint)

        lbl_id = QLabel("PASSWORD / PHONE NUMBER")
        lbl_id.setFont(_mono(7, bold=True))
        lbl_id.setStyleSheet(f"color: {_C.PRI};")
        v.addWidget(lbl_id)
        id_row, self._id_inp = _make_pw_row("Earlier password OR registered phone number")
        v.addLayout(id_row)

        self._send_otp_btn = QPushButton("✉  SEND 6-DIGIT OTP TO MEMORIZED GMAIL")
        self._send_otp_btn.setFont(_mono(8, bold=True))
        self._send_otp_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._send_otp_btn.setStyleSheet(_primary_btn_style(_C.AMBER, "#30220a"))
        self._send_otp_btn.clicked.connect(self._send_otp)
        v.addWidget(self._send_otp_btn)

        # OTP + New Password fields (enabled once identity verified & OTP sent)
        lbl_otp = QLabel("ONE-TIME 6-DIGIT GMAIL OTP")
        lbl_otp.setFont(_mono(7, bold=True))
        lbl_otp.setStyleSheet(f"color: {_C.PRI};")
        v.addWidget(lbl_otp)
        self._otp_inp = QLineEdit()
        self._otp_inp.setPlaceholderText("Enter 6-digit OTP from Gmail")
        self._otp_inp.setMaxLength(6)
        self._otp_inp.setFont(_mono(9, bold=True))
        self._otp_inp.setEnabled(False)
        v.addWidget(self._otp_inp)

        lbl_new = QLabel("NEW PASSWORD")
        lbl_new.setFont(_mono(7, bold=True))
        lbl_new.setStyleSheet(f"color: {_C.PRI};")
        v.addWidget(lbl_new)
        new_row, self._new_inp = _make_pw_row("Enter new password (min 4 chars)")
        self._new_inp.setEnabled(False)
        v.addLayout(new_row)

        lbl_cf = QLabel("CONFIRM NEW PASSWORD")
        lbl_cf.setFont(_mono(7, bold=True))
        lbl_cf.setStyleSheet(f"color: {_C.PRI};")
        v.addWidget(lbl_cf)
        cf_row, self._cf_inp = _make_pw_row("Re-enter new password")
        self._cf_inp.setEnabled(False)
        v.addLayout(cf_row)

        self._status = QLabel("")
        self._status.setWordWrap(True)
        self._status.setFont(_mono(7, bold=True))
        v.addWidget(self._status)

        row = QHBoxLayout()
        cfg_btn = QPushButton("⚙ GMAIL SMTP")
        cfg_btn.setFont(_mono(7, bold=True))
        cfg_btn.clicked.connect(lambda: NotificationConfigDialog(self).exec())
        row.addWidget(cfg_btn)
        row.addStretch()
        cancel_btn = QPushButton("CANCEL")
        cancel_btn.setFont(_mono(8, bold=True))
        cancel_btn.clicked.connect(self.reject)
        row.addWidget(cancel_btn)

        self._save_btn = QPushButton("VERIFY OTP & UPDATE")
        self._save_btn.setFont(_mono(8, bold=True))
        self._save_btn.setStyleSheet(_primary_btn_style(_C.ACC, "#0a3328"))
        self._save_btn.setEnabled(False)
        self._save_btn.clicked.connect(self._save)
        row.addWidget(self._save_btn)
        v.addLayout(row)

    def _send_otp(self) -> None:
        if not is_gmail_configured():
            self._status.setStyleSheet(f"color: {_C.RED};")
            self._status.setText("No owner Gmail saved yet. Open Settings -> Change Gmail first.")
            return
        ok_id, method = verify_owner_identity_for_reset(self._id_inp.text())
        if not ok_id:
            self._status.setStyleSheet(f"color: {_C.RED};")
            self._status.setText(method)
            return
        self._status.setStyleSheet(f"color: {_C.AMBER};")
        self._status.setText(f"Identity verified via {method}. Sending 6-digit OTP to Gmail...")
        ok_s, msg_s = send_gmail_otp(
            purpose="password_reset",
            detail=f"Password reset verified via {method}.",
        )
        if not ok_s:
            self._status.setStyleSheet(f"color: {_C.RED};")
            self._status.setText(msg_s)
            return
        self._otp_sent = True
        self._otp_inp.setEnabled(True)
        self._new_inp.setEnabled(True)
        self._cf_inp.setEnabled(True)
        self._save_btn.setEnabled(True)
        self._status.setStyleSheet(f"color: {_C.ACC};")
        self._status.setText(msg_s + " Enter the 6-digit OTP and your new password.")

    def _save(self) -> None:
        if not self._otp_sent:
            self._status.setStyleSheet(f"color: {_C.RED};")
            self._status.setText("Send and verify the 6-digit Gmail OTP first.")
            return
        new_pw = self._new_inp.text().strip()
        cf_pw = self._cf_inp.text().strip()
        if new_pw != cf_pw:
            self._status.setStyleSheet(f"color: {_C.RED};")
            self._status.setText("New passwords do not match.")
            return
        ok, msg = change_password_with_otp(self._otp_inp.text().strip(), new_pw)
        if not ok:
            self._status.setStyleSheet(f"color: {_C.RED};")
            self._status.setText(msg)
            return
        self._status.setStyleSheet(f"color: {_C.ACC};")
        self._status.setText(msg)
        self.accept()


# ─────────────────────────────────────────────────────────────────────────────
# 5. Change Phone Number Dialog
# ─────────────────────────────────────────────────────────────────────────────

class ChangePhoneDialog(QDialog):
    """Update the owner's WhatsApp / SMS confirmation phone number strictly
    AFTER verifying the current password and a 6-digit OTP sent to Gmail."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("CHANGE OWNER PHONE NUMBER")
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setFixedWidth(460)
        self.setStyleSheet(_base_stylesheet())
        self._otp_sent = False

        v = QVBoxLayout(self)
        v.setContentsMargins(18, 16, 18, 16)
        v.setSpacing(9)

        title = QLabel("📱  CHANGE PHONE NUMBER")
        title.setFont(_display(12))
        title.setStyleSheet(f"color: {_C.PRI};")
        v.addWidget(title)

        cur_phone = get_owner_phone()
        cur_txt = f"Current phone: {mask_phone(cur_phone)}" if cur_phone else "Current phone: Not set"
        gm = get_owner_gmail()
        gm_txt = mask_email(gm) if gm else "NOT SET — configure in Settings -> Change Gmail"
        hint = QLabel(
            f"{cur_txt}\n"
            f"Verify your current password, then enter the ONE-TIME 6-digit OTP "
            f"sent to your memorized Gmail ({gm_txt}) before updating."
        )
        hint.setWordWrap(True)
        hint.setFont(_mono(7))
        hint.setStyleSheet(f"color: {_C.TEXT_DIM};")
        v.addWidget(hint)

        lbl_pw = QLabel("CURRENT PASSWORD")
        lbl_pw.setFont(_mono(7, bold=True))
        lbl_pw.setStyleSheet(f"color: {_C.PRI};")
        v.addWidget(lbl_pw)
        pw_row, self._pw_inp = _make_pw_row("Enter current password")
        v.addLayout(pw_row)

        self._send_btn = QPushButton("✉  SEND 6-DIGIT OTP TO MEMORIZED GMAIL")
        self._send_btn.setFont(_mono(8, bold=True))
        self._send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._send_btn.setStyleSheet(_primary_btn_style(_C.AMBER, "#30220a"))
        self._send_btn.clicked.connect(self._send_otp)
        v.addWidget(self._send_btn)

        lbl_otp = QLabel("ONE-TIME 6-DIGIT GMAIL OTP")
        lbl_otp.setFont(_mono(7, bold=True))
        lbl_otp.setStyleSheet(f"color: {_C.PRI};")
        v.addWidget(lbl_otp)
        self._otp_inp = QLineEdit()
        self._otp_inp.setPlaceholderText("Enter 6-digit OTP from Gmail")
        self._otp_inp.setMaxLength(6)
        self._otp_inp.setFont(_mono(9, bold=True))
        self._otp_inp.setEnabled(False)
        v.addWidget(self._otp_inp)

        lbl_ph = QLabel("NEW WHATSAPP / SMS PHONE NUMBER")
        lbl_ph.setFont(_mono(7, bold=True))
        lbl_ph.setStyleSheet(f"color: {_C.PRI};")
        v.addWidget(lbl_ph)
        self._phone_inp = QLineEdit()
        self._phone_inp.setPlaceholderText("With country code, e.g. +919876543210")
        self._phone_inp.setFont(_mono(9))
        self._phone_inp.setEnabled(False)
        v.addWidget(self._phone_inp)

        self._status = QLabel("")
        self._status.setWordWrap(True)
        self._status.setFont(_mono(7, bold=True))
        v.addWidget(self._status)

        row = QHBoxLayout()
        cfg_btn = QPushButton("⚙ GMAIL OTP SETUP")
        cfg_btn.setFont(_mono(7, bold=True))
        cfg_btn.clicked.connect(lambda: NotificationConfigDialog(self).exec())
        row.addWidget(cfg_btn)
        row.addStretch()
        cancel_btn = QPushButton("CANCEL")
        cancel_btn.setFont(_mono(8, bold=True))
        cancel_btn.clicked.connect(self.reject)
        row.addWidget(cancel_btn)

        self._save_btn = QPushButton("VERIFY OTP & UPDATE")
        self._save_btn.setFont(_mono(8, bold=True))
        self._save_btn.setStyleSheet(_primary_btn_style(_C.ACC, "#0a3328"))
        self._save_btn.setEnabled(False)
        self._save_btn.clicked.connect(self._save)
        row.addWidget(self._save_btn)
        v.addLayout(row)

    def _send_otp(self) -> None:
        if not is_gmail_configured():
            self._status.setStyleSheet(f"color: {_C.RED};")
            self._status.setText("No owner Gmail saved yet. Open Settings -> Change Gmail first.")
            return
        if is_password_configured() and not verify_password(self._pw_inp.text()):
            self._status.setStyleSheet(f"color: {_C.RED};")
            self._status.setText("Current password is incorrect.")
            return
        ok, msg = send_gmail_otp(
            purpose="change_phone",
            detail="Request to change the owner WhatsApp / SMS phone number.",
        )
        if not ok:
            self._status.setStyleSheet(f"color: {_C.RED};")
            self._status.setText(msg)
            return
        self._otp_sent = True
        self._otp_inp.setEnabled(True)
        self._phone_inp.setEnabled(True)
        self._save_btn.setEnabled(True)
        self._status.setStyleSheet(f"color: {_C.ACC};")
        self._status.setText(msg + " Enter the 6-digit OTP and your new phone number.")

    def _save(self) -> None:
        if not self._otp_sent:
            self._status.setStyleSheet(f"color: {_C.RED};")
            self._status.setText("Send and verify the 6-digit Gmail OTP first.")
            return
        ok, msg = change_owner_phone_with_otp(
            self._otp_inp.text().strip(),
            self._phone_inp.text().strip(),
        )
        if not ok:
            self._status.setStyleSheet(f"color: {_C.RED};")
            self._status.setText(msg)
            return
        self._status.setStyleSheet(f"color: {_C.ACC};")
        self._status.setText(msg)
        self.accept()


# ─────────────────────────────────────────────────────────────────────────────
# 6. Change Gmail Dialog
# ─────────────────────────────────────────────────────────────────────────────

class ChangeGmailDialog(QDialog):
    """Update the memorized owner Gmail strictly AFTER verifying a 6-digit OTP
    sent to the CURRENT memorized owner Gmail."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("CHANGE OWNER GMAIL")
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setFixedWidth(460)
        self.setStyleSheet(_base_stylesheet())
        self._otp_sent = False

        v = QVBoxLayout(self)
        v.setContentsMargins(18, 16, 18, 16)
        v.setSpacing(9)

        title = QLabel("✉  CHANGE GMAIL")
        title.setFont(_display(12))
        title.setStyleSheet(f"color: {_C.PRI};")
        v.addWidget(title)

        cur = get_owner_gmail()
        cur_txt = f"Current Gmail: {mask_email(cur)}" if cur else "Current Gmail: Not set"
        hint = QLabel(
            f"{cur_txt}\nVerify your current password, then enter the ONE-TIME 6-digit OTP "
            "sent to your CURRENT Gmail before updating."
        )
        hint.setWordWrap(True)
        hint.setFont(_mono(7))
        hint.setStyleSheet(f"color: {_C.TEXT_DIM};")
        v.addWidget(hint)

        lbl_pw = QLabel("CURRENT PASSWORD")
        lbl_pw.setFont(_mono(7, bold=True))
        lbl_pw.setStyleSheet(f"color: {_C.PRI};")
        v.addWidget(lbl_pw)
        pw_row, self._pw_inp = _make_pw_row("Enter current password")
        v.addLayout(pw_row)

        self._send_btn = QPushButton("✉  SEND 6-DIGIT OTP TO CURRENT GMAIL")
        self._send_btn.setFont(_mono(8, bold=True))
        self._send_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._send_btn.setStyleSheet(_primary_btn_style(_C.AMBER, "#30220a"))
        self._send_btn.clicked.connect(self._send_otp)
        v.addWidget(self._send_btn)

        lbl_otp = QLabel("ONE-TIME 6-DIGIT GMAIL OTP")
        lbl_otp.setFont(_mono(7, bold=True))
        lbl_otp.setStyleSheet(f"color: {_C.PRI};")
        v.addWidget(lbl_otp)
        self._otp_inp = QLineEdit()
        self._otp_inp.setPlaceholderText("Enter 6-digit OTP from current Gmail")
        self._otp_inp.setMaxLength(6)
        self._otp_inp.setFont(_mono(9, bold=True))
        self._otp_inp.setEnabled(False)
        v.addWidget(self._otp_inp)

        lbl_gm = QLabel("NEW OWNER GMAIL")
        lbl_gm.setFont(_mono(7, bold=True))
        lbl_gm.setStyleSheet(f"color: {_C.PRI};")
        v.addWidget(lbl_gm)
        self._gmail_inp = QLineEdit()
        self._gmail_inp.setPlaceholderText("e.g. yourname@gmail.com")
        self._gmail_inp.setFont(_mono(9))
        self._gmail_inp.setEnabled(False)
        v.addWidget(self._gmail_inp)

        self._status = QLabel("")
        self._status.setWordWrap(True)
        self._status.setFont(_mono(7, bold=True))
        v.addWidget(self._status)

        row = QHBoxLayout()
        cfg_btn = QPushButton("⚙ GMAIL OTP SETUP")
        cfg_btn.setFont(_mono(7, bold=True))
        cfg_btn.clicked.connect(lambda: NotificationConfigDialog(self).exec())
        row.addWidget(cfg_btn)
        row.addStretch()
        cancel_btn = QPushButton("CANCEL")
        cancel_btn.setFont(_mono(8, bold=True))
        cancel_btn.clicked.connect(self.reject)
        row.addWidget(cancel_btn)

        self._save_btn = QPushButton("VERIFY OTP & UPDATE")
        self._save_btn.setFont(_mono(8, bold=True))
        self._save_btn.setStyleSheet(_primary_btn_style(_C.ACC, "#0a3328"))
        self._save_btn.setEnabled(False)
        self._save_btn.clicked.connect(self._save)
        row.addWidget(self._save_btn)
        v.addLayout(row)

    def _send_otp(self) -> None:
        if is_password_configured() and not verify_password(self._pw_inp.text()):
            self._status.setStyleSheet(f"color: {_C.RED};")
            self._status.setText("Current password is incorrect.")
            return
        ok, msg = send_gmail_otp(
            purpose="change_gmail",
            detail="Request to change the memorized owner Gmail.",
        )
        if not ok:
            self._status.setStyleSheet(f"color: {_C.RED};")
            self._status.setText(msg)
            return
        self._otp_sent = True
        self._otp_inp.setEnabled(True)
        self._gmail_inp.setEnabled(True)
        self._save_btn.setEnabled(True)
        self._status.setStyleSheet(f"color: {_C.ACC};")
        self._status.setText(msg + " Enter the 6-digit OTP and your new Gmail.")

    def _save(self) -> None:
        if not self._otp_sent:
            self._status.setStyleSheet(f"color: {_C.RED};")
            self._status.setText("Send and verify the 6-digit OTP first.")
            return
        ok, msg = change_owner_gmail_with_otp(
            self._otp_inp.text().strip(),
            self._gmail_inp.text().strip(),
        )
        if not ok:
            self._status.setStyleSheet(f"color: {_C.RED};")
            self._status.setText(msg)
            return
        self._status.setStyleSheet(f"color: {_C.ACC};")
        self._status.setText(msg)
        self.accept()


# ─────────────────────────────────────────────────────────────────────────────
# 7. Gmail OTP SMTP Setup Dialog
# ─────────────────────────────────────────────────────────────────────────────

class NotificationConfigDialog(QDialog):
    """Configure Gmail SMTP App Password for sending one-time 6-digit OTPs."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("GMAIL OTP SETUP")
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setFixedWidth(460)
        self.setStyleSheet(_base_stylesheet())

        cfg = load_config()
        v = QVBoxLayout(self)
        v.setContentsMargins(18, 16, 18, 16)
        v.setSpacing(8)

        title = QLabel("⚙  GMAIL OTP SETUP")
        title.setFont(_display(12))
        title.setStyleSheet(f"color: {_C.PRI};")
        v.addWidget(title)

        hint = QLabel(
            "Enter your Gmail App Password (16 characters from Google Account → Security → "
            "App passwords). All one-time 6-digit OTPs for Emergency Access, Change Password, "
            "and Change Gmail will be emailed strictly to your memorized Gmail."
        )
        hint.setWordWrap(True)
        hint.setFont(_mono(7))
        hint.setStyleSheet(f"color: {_C.TEXT_DIM};")
        v.addWidget(hint)

        lbl_pw = QLabel("CURRENT EMERGENCY PASSWORD (REQUIRED TO SAVE)")
        lbl_pw.setFont(_mono(7, bold=True))
        lbl_pw.setStyleSheet(f"color: {_C.AMBER};")
        v.addWidget(lbl_pw)
        pw_row, self._pw_inp = _make_pw_row("Enter current password")
        v.addLayout(pw_row)

        def _field(label: str, val: str, placeholder: str, secret: bool = False) -> QLineEdit:
            lbl = QLabel(label)
            lbl.setFont(_mono(7, bold=True))
            lbl.setStyleSheet(f"color: {_C.PRI};")
            v.addWidget(lbl)
            inp = QLineEdit(val)
            inp.setPlaceholderText(placeholder)
            inp.setFont(_mono(8))
            if secret:
                inp.setEchoMode(QLineEdit.EchoMode.Password)
            v.addWidget(inp)
            return inp

        self._smtp_email = _field("GMAIL SENDER ADDRESS", str(cfg.get("smtp_email") or get_owner_gmail()), "yourname@gmail.com")
        self._smtp_pw = _field("GMAIL APP PASSWORD (16 CHARS)", str(cfg.get("smtp_app_password") or ""), "xxxx xxxx xxxx xxxx", secret=True)

        self._status = QLabel("")
        self._status.setWordWrap(True)
        self._status.setFont(_mono(7, bold=True))
        v.addWidget(self._status)

        row = QHBoxLayout()
        row.addStretch()
        cancel_btn = QPushButton("CANCEL")
        cancel_btn.setFont(_mono(8, bold=True))
        cancel_btn.clicked.connect(self.reject)
        row.addWidget(cancel_btn)

        save_btn = QPushButton("SAVE GMAIL SETUP")
        save_btn.setFont(_mono(8, bold=True))
        save_btn.setStyleSheet(_primary_btn_style(_C.ACC, "#0a3328"))
        save_btn.clicked.connect(self._save)
        row.addWidget(save_btn)
        v.addLayout(row)

    def _save(self) -> None:
        if is_password_configured() and not verify_password(self._pw_inp.text()):
            self._status.setStyleSheet(f"color: {_C.RED};")
            self._status.setText("Current password is incorrect.")
            return
        save_smtp_config(
            smtp_email=self._smtp_email.text().strip(),
            smtp_app_password=self._smtp_pw.text().strip(),
        )
        self._status.setStyleSheet(f"color: {_C.ACC};")
        self._status.setText("Gmail OTP settings saved.")
        self.accept()
