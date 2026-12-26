"""
core/emergency_dialogs.py — PyQt6 Dialogs for Owner-Approved Emergency Access

Dialogs:
  • EmergencySetupDialog   — First-time setup popup (password + owner phone)
  • EmergencyAccessDialog  — Enter emergency password -> send WhatsApp notice -> wait for owner decision
  • ChangePasswordDialog   — Change emergency password (requires earlier password first)
  • ChangePhoneDialog      — Change owner phone number (requires current password)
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
    change_owner_phone,
    change_password,
    emergency_manager,
    get_owner_phone,
    is_password_configured,
    load_config,
    mask_phone,
    save_notification_config,
    set_initial_credentials,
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
# 1. First-Time Setup Popup (Password + Owner Phone)
# ─────────────────────────────────────────────────────────────────────────────

class EmergencySetupDialog(QDialog):
    """Automatically shown ONCE on first launch to set the emergency password & phone."""

    setup_completed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("FIRST-TIME EMERGENCY PASSWORD SETUP")
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setFixedWidth(460)
        self.setStyleSheet(_base_stylesheet())

        v = QVBoxLayout(self)
        v.setContentsMargins(18, 16, 18, 16)
        v.setSpacing(10)

        title = QLabel("🛡  SET EMERGENCY PASSWORD")
        title.setFont(_display(12))
        title.setStyleSheet(f"color: {_C.PRI};")
        v.addWidget(title)

        hint = QLabel(
            "Create a one-time Emergency Access password and enter your phone number.\n"
            "• Your Voice ID remains strictly owner-only.\n"
            "• Anyone who enters this password later can ONLY unlock non-voice controls "
            "AFTER you approve the confirmation sent to your WhatsApp.\n"
            "• This popup will NOT appear again once saved."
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
        self._phone_inp = QLineEdit()
        self._phone_inp.setPlaceholderText("With country code, e.g. +919876543210")
        self._phone_inp.setFont(_mono(9))
        existing_phone = get_owner_phone()
        if existing_phone:
            self._phone_inp.setText(existing_phone)
        v.addWidget(self._phone_inp)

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
        if pw != cf:
            self._status.setStyleSheet(f"color: {_C.RED};")
            self._status.setText("Passwords do not match.")
            return
        ok, msg = set_initial_credentials(pw, phone)
        if not ok:
            self._status.setStyleSheet(f"color: {_C.RED};")
            self._status.setText(msg)
            return
        self._status.setStyleSheet(f"color: {_C.ACC};")
        self._status.setText(msg)
        self.setup_completed.emit()
        self.accept()


# ─────────────────────────────────────────────────────────────────────────────
# 2. Emergency Access Dialog (Password -> WhatsApp Confirmation -> Decision)
# ─────────────────────────────────────────────────────────────────────────────

class EmergencyAccessDialog(QDialog):
    """Allows a guest/family member to request Emergency Access (no voice control).

    Always stays locked until the owner approves via WhatsApp / remote reply.
    """

    _decision_sig = pyqtSignal(object, bool, str)  # (ApprovalRequest, sms_ok, sms_detail)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("EMERGENCY ACCESS — NO VOICE CONTROL")
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setFixedWidth(480)
        self.setStyleSheet(_base_stylesheet())

        self._active_req: ApprovalRequest | None = None
        self._decision_sig.connect(self._on_decision_ui)

        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(1000)
        self._tick_timer.timeout.connect(self._on_tick)

        v = QVBoxLayout(self)
        v.setContentsMargins(18, 16, 18, 16)
        v.setSpacing(10)

        title = QLabel("🛡  EMERGENCY ACCESS")
        title.setFont(_display(12))
        title.setStyleSheet(f"color: {_C.AMBER};")
        v.addWidget(title)

        hint = QLabel(
            "Enter the owner's Emergency Password to request temporary access.\n"
            "• Voice controls stay DISABLED (only Tactical Command & app features work).\n"
            "• Entering the password does NOT unlock immediately — a confirmation "
            "notice is sent to the owner's WhatsApp and ULTRAVIS waits for approval."
        )
        hint.setWordWrap(True)
        hint.setFont(_mono(7))
        hint.setStyleSheet(f"color: {_C.TEXT_DIM};")
        v.addWidget(hint)

        owner_phone = get_owner_phone()
        self._phone_lbl = QLabel(
            f"OWNER PHONE: {mask_phone(owner_phone)}" if owner_phone else "OWNER PHONE: NOT SET"
        )
        self._phone_lbl.setFont(_mono(7, bold=True))
        self._phone_lbl.setStyleSheet(f"color: {_C.PRI};")
        v.addWidget(self._phone_lbl)

        pw_row, self._pw_inp = _make_pw_row("Enter emergency password")
        self._pw_inp.returnPressed.connect(self._submit_password)
        v.addLayout(pw_row)

        self._submit_btn = QPushButton("REQUEST OWNER APPROVAL VIA WHATSAPP")
        self._submit_btn.setFont(_mono(8, bold=True))
        self._submit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._submit_btn.setStyleSheet(_primary_btn_style(_C.AMBER, "#30220a"))
        self._submit_btn.clicked.connect(self._submit_password)
        v.addWidget(self._submit_btn)

        # Pending confirmation panel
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

        self._wait_lbl = QLabel("Waiting for owner confirmation on WhatsApp…")
        self._wait_lbl.setWordWrap(True)
        self._wait_lbl.setFont(_mono(7))
        self._wait_lbl.setStyleSheet(f"color: {_C.TEXT}; border: none;")
        pv.addWidget(self._wait_lbl)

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
        cfg_btn = QPushButton("⚙ WHATSAPP / SMS SETUP")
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

        # Reflect existing state on open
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
        self._status.setText("Verifying password and sending WhatsApp confirmation...")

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
        self._code_lbl.setText(f"REQUEST CODE: {req.code}")
        extra_note = ""
        if req.delivery_channel == "whatsapp_desktop":
            extra_note = (
                "\nNote: Sent via WhatsApp Desktop. For automatic out-of-town "
                "YES/NO reply detection & carrier SMS, click 'WHATSAPP / SMS SETUP'."
            )
            # Release always-on-top so WhatsApp Desktop can come to foreground cleanly
            self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, False)
            self.show()
        self._wait_lbl.setText(
            f"Confirmation sent to {mask_phone(req.owner_phone)} ({req.delivery_channel}).\n"
            f"System remains LOCKED until the owner replies YES {req.code} or NO {req.code}.{extra_note}"
        )
        self._pending_box.show()
        self._status.setStyleSheet(f"color: {_C.AMBER};")
        self._status.setText(msg)
        self._tick_timer.start()
        self.adjustSize()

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
        if not emergency_manager.is_denied_locked and not self._active_req:
            self._submit_btn.setEnabled(True)
            self._pw_inp.setEnabled(True)
            self._status.setText("")
            self._tick_timer.stop()

    def _on_decision_ui(self, req: ApprovalRequest, sms_ok: bool, sms_detail: str) -> None:
        self._tick_timer.stop()
        sms_note = f"\nSMS: {sms_detail}" if sms_detail else ""
        if req.status == "approved":
            self._pending_box.hide()
            self._status.setStyleSheet(f"color: {_C.ACC};")
            self._status.setText(
                f"APPROVED BY OWNER — Emergency Access active (VOICE CONTROLS LOCKED).{sms_note}"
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
# 3. Change Password Dialog (requires earlier password first)
# ─────────────────────────────────────────────────────────────────────────────

class ChangePasswordDialog(QDialog):
    """Change the emergency password after verifying the earlier password."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("CHANGE EMERGENCY PASSWORD")
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setFixedWidth(440)
        self.setStyleSheet(_base_stylesheet())

        v = QVBoxLayout(self)
        v.setContentsMargins(18, 16, 18, 16)
        v.setSpacing(10)

        title = QLabel("🔐  CHANGE PASSWORD")
        title.setFont(_display(12))
        title.setStyleSheet(f"color: {_C.PRI};")
        v.addWidget(title)

        hint = QLabel("Enter your earlier (current) password first, then enter your new password.")
        hint.setWordWrap(True)
        hint.setFont(_mono(7))
        hint.setStyleSheet(f"color: {_C.TEXT_DIM};")
        v.addWidget(hint)

        lbl_old = QLabel("CURRENT (EARLIER) PASSWORD")
        lbl_old.setFont(_mono(7, bold=True))
        lbl_old.setStyleSheet(f"color: {_C.PRI};")
        v.addWidget(lbl_old)
        old_row, self._old_inp = _make_pw_row("Enter current password")
        v.addLayout(old_row)

        lbl_new = QLabel("NEW PASSWORD")
        lbl_new.setFont(_mono(7, bold=True))
        lbl_new.setStyleSheet(f"color: {_C.PRI};")
        v.addWidget(lbl_new)
        new_row, self._new_inp = _make_pw_row("Enter new password (min 4 chars)")
        v.addLayout(new_row)

        lbl_cf = QLabel("CONFIRM NEW PASSWORD")
        lbl_cf.setFont(_mono(7, bold=True))
        lbl_cf.setStyleSheet(f"color: {_C.PRI};")
        v.addWidget(lbl_cf)
        cf_row, self._cf_inp = _make_pw_row("Re-enter new password")
        v.addLayout(cf_row)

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

        save_btn = QPushButton("UPDATE PASSWORD")
        save_btn.setFont(_mono(8, bold=True))
        save_btn.setStyleSheet(_primary_btn_style(_C.ACC, "#0a3328"))
        save_btn.clicked.connect(self._save)
        row.addWidget(save_btn)
        v.addLayout(row)

    def _save(self) -> None:
        old_pw = self._old_inp.text()
        new_pw = self._new_inp.text().strip()
        cf_pw = self._cf_inp.text().strip()
        if new_pw != cf_pw:
            self._status.setStyleSheet(f"color: {_C.RED};")
            self._status.setText("New passwords do not match.")
            return
        ok, msg = change_password(old_pw, new_pw)
        if not ok:
            self._status.setStyleSheet(f"color: {_C.RED};")
            self._status.setText(msg)
            return
        self._status.setStyleSheet(f"color: {_C.ACC};")
        self._status.setText(msg)
        self.accept()


# ─────────────────────────────────────────────────────────────────────────────
# 4. Change Phone Number Dialog
# ─────────────────────────────────────────────────────────────────────────────

class ChangePhoneDialog(QDialog):
    """Update the owner's WhatsApp / SMS confirmation phone number."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("CHANGE OWNER PHONE NUMBER")
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setFixedWidth(440)
        self.setStyleSheet(_base_stylesheet())

        v = QVBoxLayout(self)
        v.setContentsMargins(18, 16, 18, 16)
        v.setSpacing(10)

        title = QLabel("📱  CHANGE PHONE NUMBER")
        title.setFont(_display(12))
        title.setStyleSheet(f"color: {_C.PRI};")
        v.addWidget(title)

        cur_phone = get_owner_phone()
        cur_txt = f"Current phone: {mask_phone(cur_phone)}" if cur_phone else "Current phone: Not set"
        hint = QLabel(f"{cur_txt}\nEnter your current password to update the owner WhatsApp / SMS number.")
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

        lbl_ph = QLabel("NEW WHATSAPP / SMS PHONE NUMBER")
        lbl_ph.setFont(_mono(7, bold=True))
        lbl_ph.setStyleSheet(f"color: {_C.PRI};")
        v.addWidget(lbl_ph)
        self._phone_inp = QLineEdit()
        self._phone_inp.setPlaceholderText("With country code, e.g. +919876543210")
        self._phone_inp.setFont(_mono(9))
        v.addWidget(self._phone_inp)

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

        save_btn = QPushButton("UPDATE PHONE")
        save_btn.setFont(_mono(8, bold=True))
        save_btn.setStyleSheet(_primary_btn_style(_C.ACC, "#0a3328"))
        save_btn.clicked.connect(self._save)
        row.addWidget(save_btn)
        v.addLayout(row)

    def _save(self) -> None:
        pw = self._pw_inp.text()
        phone = self._phone_inp.text().strip()
        ok, msg = change_owner_phone(phone, current_password=pw, require_password=True)
        if not ok:
            self._status.setStyleSheet(f"color: {_C.RED};")
            self._status.setText(msg)
            return
        self._status.setStyleSheet(f"color: {_C.ACC};")
        self._status.setText(msg)
        self.accept()


# ─────────────────────────────────────────────────────────────────────────────
# 5. WhatsApp / SMS / Push Delivery Setup Dialog
# ─────────────────────────────────────────────────────────────────────────────

class NotificationConfigDialog(QDialog):
    """Configure Twilio WhatsApp/SMS API or free ntfy.sh 2-way approval."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("WHATSAPP / SMS DELIVERY SETUP")
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setFixedWidth(480)
        self.setStyleSheet(_base_stylesheet())

        cfg = load_config()
        v = QVBoxLayout(self)
        v.setContentsMargins(18, 16, 18, 16)
        v.setSpacing(8)

        title = QLabel("⚙  WHATSAPP / SMS SETUP")
        title.setFont(_display(12))
        title.setStyleSheet(f"color: {_C.PRI};")
        v.addWidget(title)

        hint = QLabel(
            "Configure automatic two-way owner approvals from anywhere:\n"
            "• Option A (WhatsApp + SMS): Enter your Twilio credentials below so "
            "Ultravis sends real WhatsApp messages, reads your YES/NO reply, and sends SMS.\n"
            "• Option B (Free 1-tap Approve/Deny): Enter a private ntfy.sh topic name "
            "and subscribe to it in the free ntfy phone app."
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

        self._sid = _field("TWILIO ACCOUNT SID", str(cfg.get("twilio_account_sid") or ""), "ACxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx")
        self._tok = _field("TWILIO AUTH TOKEN", str(cfg.get("twilio_auth_token") or ""), "Auth token", secret=True)
        self._wa_from = _field("TWILIO WHATSAPP FROM", str(cfg.get("twilio_whatsapp_from") or ""), "whatsapp:+14155238886")
        self._sms_from = _field("TWILIO SMS FROM", str(cfg.get("twilio_sms_from") or ""), "+1XXXXXXXXXX")
        self._ntfy = _field("NTFY.SH PRIVATE TOPIC (OPTIONAL FREE 2-WAY)", str(cfg.get("ntfy_topic") or ""), "e.g. ultravis-prikshit-98234")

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

        save_btn = QPushButton("SAVE DELIVERY SETTINGS")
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
        save_notification_config(
            twilio_sid=self._sid.text().strip(),
            twilio_token=self._tok.text().strip(),
            twilio_whatsapp_from=self._wa_from.text().strip(),
            twilio_sms_from=self._sms_from.text().strip(),
            ntfy_topic=self._ntfy.text().strip(),
        )
        self._status.setStyleSheet(f"color: {_C.ACC};")
        self._status.setText("Delivery settings saved.")
        self.accept()
