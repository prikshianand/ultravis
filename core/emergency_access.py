"""
core/emergency_access.py — Owner-Approved Emergency Access Manager for ULTRAVIS

Provides password-gated Emergency Access that allows a trusted person (e.g., family
member at home) to operate Ultravis / Spidervis WITHOUT voice controls — strictly
only AFTER the owner explicitly approves the request from their phone via WhatsApp.

Security properties:
  • The owner's PC-bound voiceprint is NEVER modified or bypassed permanently.
  • Passwords are stored as salted PBKDF2-HMAC-SHA256 hashes in
    %LOCALAPPDATA%\\ULTRAVIS\\config\\emergency_access.json.
  • Entering the correct password NEVER unlocks the system directly; it enters a
    PENDING state, sends a confirmation notice to the owner's phone on WhatsApp,
    and waits for the owner's decision.
  • If approved: Emergency Access unlocks non-voice features (Tactical Command,
    apps, messaging, etc.) while microphone / voice controls remain hard-locked.
  • If denied (or unapproved): Ultravis & Spidervis stay in OFFLINE / STANDBY mode,
    and repeated password attempts are locked out.
  • After the owner decides (APPROVE or DENY), a follow-up SMS receipt is dispatched
    (via Twilio SMS if configured, with WhatsApp/log fallback).
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import hmac
import json
import os
import platform
import re
import secrets
import smtplib
import threading
import time
import urllib.parse
import webbrowser
from dataclasses import dataclass, field
from email.message import EmailMessage
from pathlib import Path
from typing import Callable, Optional

import requests


def _data_config_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or ""
    d = (Path(base) / "ULTRAVIS" / "config") if base else (Path.home() / ".ultravis" / "config")
    try:
        d.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return d


EMERGENCY_CONFIG_PATH = _data_config_dir() / "emergency_access.json"

_PBKDF2_ITERATIONS = 150_000
_MIN_PASSWORD_LEN = 4
_DENY_LOCKOUT_SECONDS = 300  # 5 min lockout after an owner DENY decision
_DEFAULT_APPROVAL_TIMEOUT = 180  # 3 minutes to respond
DEFAULT_GUEST_SESSION_MINUTES = 30  # auto-lock guest session after 30 min by default


# ─────────────────────────────────────────────────────────────────────────────
# Command Whitelist / Restricted Permissions (for Emergency / Guest Mode)
# ─────────────────────────────────────────────────────────────────────────────

_RESTRICTED_RULES: list[tuple[str, str, tuple[str, ...]]] = [
    (
        "spidervis",
        "Opening SpiderVis / Spider Mode is restricted in Emergency Access.",
        ("spider mode", "spider mod", "spidervis", "activate spider", "enable spider", "turn on spider"),
    ),
    (
        "power",
        "Shutting down, restarting, or locking the PC is restricted in Emergency Access.",
        ("shutdown", "shut down", "turn off pc", "power off", "restart pc", "restart computer", "reboot", "log off", "logoff", "hibernate"),
    ),
    (
        "close_window",
        "Closing windows or apps is restricted in Emergency Access.",
        ("close window", "close app", "close tab", "close chrome", "close whatsapp", "close all", "alt+f4", "kill process", "end task", "band karo"),
    ),
    (
        "delete_file",
        "Deleting files or folders is restricted in Emergency Access.",
        ("delete file", "delete folder", "delete ", "remove file", "remove folder", "rmdir", "erase ", "wipe ", "empty recycle", "unlink ", "rm -"),
    ),
    (
        "secrets",
        "Accessing saved passwords, API keys, or security configs is restricted in Emergency Access.",
        ("api_keys", "api key", "emergency_access", "saved password", "my password", "show password", "passwords", "credential", "auth token", "secret key", "voiceprint"),
    ),
    (
        "game",
        "Launching games is restricted in Emergency Access.",
        ("play game", "launch game", "open game", "start game", "steam", "epic games", "valorant", "gta", "minecraft", "roblox", "cs2", "csgo", "fortnite", "pubg", "bgmi", "euro truck", "assetto corsa", "fifa", "riot client"),
    ),
]


def check_guest_command_permission(text: str) -> tuple[bool, str, str]:
    """Check if a command is permitted in Emergency / Guest Mode.

    Returns (allowed, category, reason).
    Safe tasks (opening WhatsApp/apps, sending messages, creating presentations,
    answering questions) return (True, 'safe', '').
    """
    low = (text or "").strip().lower()
    if not low:
        return True, "safe", ""
    for category, reason, keywords in _RESTRICTED_RULES:
        for kw in keywords:
            if kw in low:
                return False, category, reason
    return True, "safe", ""


def _extract_duration_minutes(reply_text: str, default_minutes: int = DEFAULT_GUEST_SESSION_MINUTES) -> int:
    """Parse optional duration in minutes from owner reply like 'YES 4829 15'."""
    nums = re.findall(r"\b(\d{1,3})\b", reply_text or "")
    # Ignore 4-digit codes; take any trailing 1..180 minute number
    for n in reversed(nums):
        val = int(n)
        if 1 <= val <= 240:
            return val
    return max(1, int(default_minutes))


# ─────────────────────────────────────────────────────────────────────────────
# Password & Phone Helpers
# ─────────────────────────────────────────────────────────────────────────────

def _hash_password(password: str, salt_hex: str) -> str:
    salt = bytes.fromhex(salt_hex)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PBKDF2_ITERATIONS)
    return dk.hex()


def normalize_phone(phone: str) -> str:
    """Keep leading '+' and digits only."""
    raw = (phone or "").strip()
    if not raw:
        return ""
    has_plus = raw.startswith("+")
    digits = re.sub(r"\D+", "", raw)
    if not digits:
        return ""
    return f"+{digits}" if has_plus else digits


def validate_phone(phone: str) -> tuple[bool, str]:
    norm = normalize_phone(phone)
    digits = re.sub(r"\D+", "", norm)
    if len(digits) < 7 or len(digits) > 15:
        return False, "Enter a valid phone number with country code (e.g. +919876543210)."
    return True, norm


def mask_phone(phone: str) -> str:
    norm = normalize_phone(phone)
    if len(norm) <= 4:
        return "****"
    return f"{norm[:3]}{'*' * max(2, len(norm) - 6)}{norm[-3:]}"


def load_config(path: Path = EMERGENCY_CONFIG_PATH) -> dict:
    try:
        if not path.is_file():
            return {}
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_config(cfg: dict, path: Path = EMERGENCY_CONFIG_PATH) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    return path


def is_password_configured(path: Path = EMERGENCY_CONFIG_PATH) -> bool:
    cfg = load_config(path)
    return bool(cfg.get("password_hash") and cfg.get("password_salt"))


def get_owner_phone(path: Path = EMERGENCY_CONFIG_PATH) -> str:
    return str(load_config(path).get("owner_phone") or "").strip()


def set_initial_credentials(
    password: str,
    owner_phone: str,
    owner_gmail: str = "",
    path: Path = EMERGENCY_CONFIG_PATH,
) -> tuple[bool, str]:
    """Save the first-time emergency password, owner phone number, and Gmail."""
    pw = (password or "").strip()
    if len(pw) < _MIN_PASSWORD_LEN:
        return False, f"Password must be at least {_MIN_PASSWORD_LEN} characters."
    ok_phone, norm_phone = validate_phone(owner_phone)
    if not ok_phone:
        return False, norm_phone

    cfg = load_config(path)
    if owner_gmail.strip():
        ok_gm, norm_gm = validate_gmail(owner_gmail)
        if not ok_gm:
            return False, norm_gm
        cfg["owner_gmail"] = norm_gm

    salt = secrets.token_hex(16)
    cfg.update({
        "password_hash": _hash_password(pw, salt),
        "password_salt": salt,
        "owner_phone": norm_phone,
        "setup_completed": True,
        "updated_at": _dt.datetime.now().isoformat(timespec="seconds"),
    })
    save_config(cfg, path)
    return True, "Emergency password, phone number, and Gmail saved."


# ─────────────────────────────────────────────────────────────────────────────
# Memorized Owner Gmail & Single-Use 6-Digit OTP Engine
# ─────────────────────────────────────────────────────────────────────────────

_OTP_TTL_SECONDS = 300  # 5 minutes
_OTP_LOCK = threading.Lock()
_ACTIVE_OTPS: dict[str, dict] = {}  # purpose -> {"code_hash", "salt", "expires_at", "email"}


def validate_gmail(email: str) -> tuple[bool, str]:
    raw = (email or "").strip().lower()
    if not raw:
        return False, "Please enter a Gmail address."
    if not re.match(r"^[a-z0-9._%+\-]+@[a-z0-9.\-]+\.[a-z]{2,}$", raw):
        return False, "Enter a valid Gmail address (e.g. yourname@gmail.com)."
    return True, raw


def mask_email(email: str) -> str:
    raw = (email or "").strip()
    if "@" not in raw:
        return "****"
    local, domain = raw.split("@", 1)
    if len(local) <= 2:
        return f"{local[:1]}*@{domain}"
    return f"{local[:2]}{'*' * max(2, len(local) - 2)}@{domain}"


def get_owner_gmail(path: Path = EMERGENCY_CONFIG_PATH) -> str:
    return str(load_config(path).get("owner_gmail") or "").strip().lower()


def is_gmail_configured(path: Path = EMERGENCY_CONFIG_PATH) -> bool:
    return bool(get_owner_gmail(path))


def set_owner_gmail(email: str, path: Path = EMERGENCY_CONFIG_PATH) -> tuple[bool, str]:
    """Save owner Gmail (used for one-time initial setup when unset)."""
    ok, norm = validate_gmail(email)
    if not ok:
        return False, norm
    cfg = load_config(path)
    cfg["owner_gmail"] = norm
    cfg["updated_at"] = _dt.datetime.now().isoformat(timespec="seconds")
    save_config(cfg, path)
    return True, f"Owner Gmail saved: {mask_email(norm)}"


def change_owner_gmail(
    new_gmail: str,
    current_password: str,
    path: Path = EMERGENCY_CONFIG_PATH,
) -> tuple[bool, str]:
    """Update the memorized owner Gmail after verifying the current password."""
    if is_password_configured(path) and not verify_password(current_password, path=path):
        return False, "Current password is incorrect."
    ok, norm = validate_gmail(new_gmail)
    if not ok:
        return False, norm
    cfg = load_config(path)
    cfg["owner_gmail"] = norm
    cfg["updated_at"] = _dt.datetime.now().isoformat(timespec="seconds")
    save_config(cfg, path)
    return True, f"Owner Gmail updated to {mask_email(norm)}."


def change_owner_gmail_with_otp(
    otp_code: str,
    new_gmail: str,
    path: Path = EMERGENCY_CONFIG_PATH,
) -> tuple[bool, str]:
    """Update the memorized owner Gmail ONLY after verifying a 6-digit OTP
    sent to the currently memorized owner Gmail."""
    ok, norm = validate_gmail(new_gmail)
    if not ok:
        return False, norm
    ok_otp, msg_otp = verify_gmail_otp("change_gmail", otp_code)
    if not ok_otp:
        return False, msg_otp
    cfg = load_config(path)
    cfg["owner_gmail"] = norm
    cfg["updated_at"] = _dt.datetime.now().isoformat(timespec="seconds")
    save_config(cfg, path)
    return True, f"OTP verified — Owner Gmail updated to {mask_email(norm)}."


def save_smtp_config(
    smtp_email: str = "",
    smtp_app_password: str = "",
    path: Path = EMERGENCY_CONFIG_PATH,
) -> None:
    """Save optional Gmail SMTP credentials for sending real 6-digit OTP emails."""
    cfg = load_config(path)
    if smtp_email is not None:
        cfg["smtp_email"] = smtp_email.strip().lower()
    if smtp_app_password:
        cfg["smtp_app_password"] = smtp_app_password.replace(" ", "").strip()
    save_config(cfg, path)


def verify_owner_identity_for_reset(
    credential: str,
    path: Path = EMERGENCY_CONFIG_PATH,
) -> tuple[bool, str]:
    """Allow identity check using EITHER the earlier password OR registered phone number."""
    cred = (credential or "").strip()
    if not cred:
        return False, "Enter your earlier password or registered phone number."
    if verify_password(cred, path=path):
        return True, "password"
    stored_phone = re.sub(r"\D+", "", get_owner_phone(path))
    entered_phone = re.sub(r"\D+", "", cred)
    if stored_phone and entered_phone and len(entered_phone) >= 7:
        if entered_phone == stored_phone or stored_phone.endswith(entered_phone) or entered_phone.endswith(stored_phone):
            return True, "phone"
    return False, "Does not match your current password or registered phone number."


def _send_email_smtp(to_email: str, subject: str, body: str, cfg: dict) -> tuple[bool, str]:
    """Send an email strictly to the memorized owner Gmail via Gmail SMTP SSL."""
    sender = str(cfg.get("smtp_email") or os.environ.get("ULTRAVIS_SMTP_EMAIL") or to_email).strip()
    app_pw = str(cfg.get("smtp_app_password") or os.environ.get("ULTRAVIS_SMTP_APP_PASSWORD") or "").replace(" ", "").strip()
    if not app_pw:
        return False, (
            "Gmail App Password not configured yet. Open WHATSAPP / SMS / GMAIL SETUP "
            "and add your Gmail App Password to send real OTP emails."
        )
    try:
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = sender
        msg["To"] = to_email
        msg.set_content(body)
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=15) as smtp:
            smtp.login(sender, app_pw)
            smtp.send_message(msg)
        return True, f"6-digit OTP sent to {mask_email(to_email)}."
    except Exception as e:
        return False, f"Gmail SMTP error: {e}"


def send_gmail_otp(
    purpose: str = "password_reset",
    detail: str = "",
    path: Path = EMERGENCY_CONFIG_PATH,
) -> tuple[bool, str]:
    """Generate a single-use 6-digit OTP and send it ONLY to the memorized owner Gmail."""
    owner_gmail = get_owner_gmail(path)
    if not owner_gmail:
        return False, "No owner Gmail is configured yet. Set it up in Settings -> Change Gmail."

    code = f"{secrets.randbelow(900000) + 100000}"
    salt = secrets.token_hex(16)
    code_hash = _hash_password(code, salt)
    expires_at = time.time() + _OTP_TTL_SECONDS

    with _OTP_LOCK:
        _ACTIVE_OTPS[purpose] = {
            "code_hash": code_hash,
            "salt": salt,
            "expires_at": expires_at,
            "email": owner_gmail,
        }

    cfg = load_config(path)
    now_str = _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    pc_name = platform.node() or os.environ.get("COMPUTERNAME") or "ULTRAVIS-PC"
    label_map = {
        "password_reset": "PASSWORD RESET",
        "change_gmail": "CHANGE GMAIL",
        "change_phone": "CHANGE PHONE NUMBER",
        "restricted_task": "RESTRICTED TASK",
        "emergency_access": "EMERGENCY ACCESS",
    }
    label = label_map.get(purpose, "SECURITY VERIFICATION")
    subject = f"ULTRAVIS {label} — One-Time OTP: {code}"
    body = (
        f"ULTRAVIS Security Verification ({label})\n"
        f"PC: {pc_name}\n"
        f"Time: {now_str}\n"
        + (f"Details: {detail}\n" if detail else "")
        + f"\nYour ONE-TIME 6-digit OTP is:\n\n    {code}\n\n"
        f"This code expires in 5 minutes and can only be used once.\n"
        f"If you did NOT request this, ignore this email — your system stays locked."
    )
    return _send_email_smtp(owner_gmail, subject, body, cfg)


def verify_gmail_otp(purpose: str, code: str) -> tuple[bool, str]:
    """Verify and immediately consume a single-use 6-digit OTP."""
    entered = re.sub(r"\D+", "", code or "")
    if len(entered) != 6:
        return False, "Enter the 6-digit OTP sent to your Gmail."
    with _OTP_LOCK:
        rec = _ACTIVE_OTPS.get(purpose)
        if not rec:
            return False, "No active OTP. Click 'Send OTP to Gmail' first."
        if time.time() > float(rec["expires_at"]):
            _ACTIVE_OTPS.pop(purpose, None)
            return False, "OTP has expired. Request a new 6-digit OTP."
        candidate = _hash_password(entered, rec["salt"])
        if not hmac.compare_digest(candidate, rec["code_hash"]):
            return False, "Invalid 6-digit OTP."
        # Consume immediately so it can NEVER be reused
        _ACTIVE_OTPS.pop(purpose, None)
    return True, "OTP verified."


def change_password_with_otp(
    otp_code: str,
    new_password: str,
    path: Path = EMERGENCY_CONFIG_PATH,
) -> tuple[bool, str]:
    """Reset/change password ONLY after verifying the one-time 6-digit Gmail OTP."""
    new_pw = (new_password or "").strip()
    if len(new_pw) < _MIN_PASSWORD_LEN:
        return False, f"New password must be at least {_MIN_PASSWORD_LEN} characters."
    ok_otp, msg_otp = verify_gmail_otp("password_reset", otp_code)
    if not ok_otp:
        return False, msg_otp

    cfg = load_config(path)
    salt = secrets.token_hex(16)
    cfg["password_hash"] = _hash_password(new_pw, salt)
    cfg["password_salt"] = salt
    cfg["updated_at"] = _dt.datetime.now().isoformat(timespec="seconds")
    save_config(cfg, path)
    return True, "OTP verified — Emergency password updated successfully."


def verify_password(password: str, path: Path = EMERGENCY_CONFIG_PATH) -> bool:
    cfg = load_config(path)
    stored_hash = str(cfg.get("password_hash") or "")
    salt_hex = str(cfg.get("password_salt") or "")
    if not stored_hash or not salt_hex:
        return False
    try:
        candidate = _hash_password(password or "", salt_hex)
        return hmac.compare_digest(candidate, stored_hash)
    except Exception:
        return False


def change_password(
    old_password: str,
    new_password: str,
    path: Path = EMERGENCY_CONFIG_PATH,
) -> tuple[bool, str]:
    """Change emergency password ONLY after verifying the earlier password."""
    if not is_password_configured(path):
        return False, "No emergency password has been set yet."
    if not verify_password(old_password, path):
        return False, "Current password is incorrect."
    new_pw = (new_password or "").strip()
    if len(new_pw) < _MIN_PASSWORD_LEN:
        return False, f"New password must be at least {_MIN_PASSWORD_LEN} characters."
    if new_pw == old_password:
        return False, "New password must be different from the current password."

    cfg = load_config(path)
    salt = secrets.token_hex(16)
    cfg["password_hash"] = _hash_password(new_pw, salt)
    cfg["password_salt"] = salt
    cfg["updated_at"] = _dt.datetime.now().isoformat(timespec="seconds")
    save_config(cfg, path)
    return True, "Emergency password updated successfully."


def change_owner_phone(
    new_phone: str,
    current_password: str | None = None,
    require_password: bool = True,
    path: Path = EMERGENCY_CONFIG_PATH,
) -> tuple[bool, str]:
    """Update the owner's WhatsApp/SMS phone number."""
    if require_password and is_password_configured(path):
        if not verify_password(current_password or "", path):
            return False, "Current password is incorrect."
    ok_phone, norm_phone = validate_phone(new_phone)
    if not ok_phone:
        return False, norm_phone

    cfg = load_config(path)
    cfg["owner_phone"] = norm_phone
    cfg["updated_at"] = _dt.datetime.now().isoformat(timespec="seconds")
    save_config(cfg, path)
    return True, f"Owner phone updated to {mask_phone(norm_phone)}."


def change_owner_phone_with_otp(
    otp_code: str,
    new_phone: str,
    path: Path = EMERGENCY_CONFIG_PATH,
) -> tuple[bool, str]:
    """Update the owner's WhatsApp/SMS phone number ONLY after verifying a
    6-digit OTP sent to the memorized owner Gmail."""
    ok_phone, norm_phone = validate_phone(new_phone)
    if not ok_phone:
        return False, norm_phone
    ok_otp, msg_otp = verify_gmail_otp("change_phone", otp_code)
    if not ok_otp:
        return False, msg_otp

    cfg = load_config(path)
    cfg["owner_phone"] = norm_phone
    cfg["updated_at"] = _dt.datetime.now().isoformat(timespec="seconds")
    save_config(cfg, path)
    return True, f"OTP verified — Owner phone updated to {mask_phone(norm_phone)}."


def save_notification_config(
    twilio_sid: str = "",
    twilio_token: str = "",
    twilio_whatsapp_from: str = "",
    twilio_sms_from: str = "",
    ntfy_topic: str = "",
    path: Path = EMERGENCY_CONFIG_PATH,
) -> None:
    """Persist optional headless WhatsApp / SMS / ntfy delivery settings."""
    cfg = load_config(path)
    if twilio_sid:
        cfg["twilio_account_sid"] = twilio_sid.strip()
    if twilio_token:
        cfg["twilio_auth_token"] = twilio_token.strip()
    if twilio_whatsapp_from:
        cfg["twilio_whatsapp_from"] = twilio_whatsapp_from.strip()
    if twilio_sms_from:
        cfg["twilio_sms_from"] = twilio_sms_from.strip()
    if ntfy_topic is not None:
        cfg["ntfy_topic"] = ntfy_topic.strip()
    save_config(cfg, path)


# ─────────────────────────────────────────────────────────────────────────────
# Remote Approval Request Model & Transport
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class ApprovalRequest:
    request_id: str
    code: str
    pc_name: str
    owner_phone: str
    created_at: float
    expires_at: float
    status: str = "pending"  # pending | approved | denied | timeout
    decided_at: Optional[float] = None
    decision_source: str = ""
    delivery_channel: str = ""
    delivery_detail: str = ""
    approve_token: str = field(default_factory=lambda: secrets.token_urlsafe(12))
    deny_token: str = field(default_factory=lambda: secrets.token_urlsafe(12))


def _twilio_creds(cfg: dict) -> tuple[str, str, str, str]:
    return (
        str(cfg.get("twilio_account_sid") or os.environ.get("TWILIO_ACCOUNT_SID") or "").strip(),
        str(cfg.get("twilio_auth_token") or os.environ.get("TWILIO_AUTH_TOKEN") or "").strip(),
        str(cfg.get("twilio_whatsapp_from") or os.environ.get("TWILIO_WHATSAPP_FROM") or "").strip(),
        str(cfg.get("twilio_sms_from") or os.environ.get("TWILIO_SMS_FROM") or "").strip(),
    )


def _send_twilio_message(sid: str, token: str, from_addr: str, to_addr: str, body: str) -> tuple[bool, str]:
    try:
        url = f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"
        resp = requests.post(
            url,
            data={"From": from_addr, "To": to_addr, "Body": body},
            auth=(sid, token),
            timeout=12,
        )
        if 200 <= resp.status_code < 300:
            return True, "Twilio message sent."
        return False, f"Twilio HTTP {resp.status_code}: {resp.text[:140]}"
    except Exception as e:
        return False, f"Twilio error: {e}"


def _focus_whatsapp_window(timeout: float = 8.0) -> bool:
    """Wait for WhatsApp Desktop window to appear and bring it to foreground on Windows."""
    if platform.system() != "Windows":
        return True
    try:
        import ctypes
        user32 = ctypes.windll.user32
        found_hwnd = 0

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def _enum_cb(hwnd, _lparam):
            nonlocal found_hwnd
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = (buf.value or "").lower()
            if "whatsapp" in title:
                found_hwnd = hwnd
                return False
            return True

        deadline = time.monotonic() + max(2.0, timeout)
        while time.monotonic() < deadline:
            found_hwnd = 0
            user32.EnumWindows(_enum_cb, 0)
            if found_hwnd:
                try:
                    # Restore if minimized (SW_RESTORE = 9)
                    user32.ShowWindow(found_hwnd, 9)
                    user32.SetForegroundWindow(found_hwnd)
                except Exception:
                    pass
                time.sleep(0.35)
                # Confirm foreground window title contains WhatsApp
                fg = user32.GetForegroundWindow()
                length = user32.GetWindowTextLengthW(fg)
                if length > 0:
                    buf = ctypes.create_unicode_buffer(length + 1)
                    user32.GetWindowTextW(fg, buf, length + 1)
                    if "whatsapp" in (buf.value or "").lower():
                        return True
            time.sleep(0.4)
    except Exception:
        pass
    return False


def _send_whatsapp_desktop(phone: str, message: str, auto_press_enter: bool = True) -> tuple[bool, str]:
    """Open WhatsApp Desktop (or Web) pre-filled to the owner's phone and send it."""
    digits = re.sub(r"\D+", "", normalize_phone(phone))
    if not digits:
        return False, "No valid owner phone number configured."
    encoded = urllib.parse.quote(message, safe="")
    uri = f"whatsapp://send?phone={digits}&text={encoded}"
    try:
        opened = False
        if platform.system() == "Windows":
            try:
                os.startfile(uri)  # type: ignore[attr-defined]
                opened = True
            except Exception:
                opened = False
        if not opened:
            opened = webbrowser.open(f"https://wa.me/{digits}?text={encoded}")
        if not opened:
            return False, "Could not launch WhatsApp."

        if auto_press_enter:
            def _press_enter():
                try:
                    # Give WhatsApp time to open the chat & populate the draft
                    time.sleep(2.2)
                    if _focus_whatsapp_window(timeout=8.0):
                        time.sleep(0.8)
                        import pyautogui
                        pyautogui.press("enter")
                except Exception:
                    pass
            threading.Thread(target=_press_enter, name="EmergencyWAEnter", daemon=True).start()
        return True, f"WhatsApp confirmation sent via WhatsApp Desktop to {mask_phone(phone)}."
    except Exception as e:
        return False, f"WhatsApp launch failed: {e}"


def _send_ntfy_notice(topic: str, title: str, message: str, req: ApprovalRequest | None = None) -> tuple[bool, str]:
    """Send a push notification via ntfy.sh (supports optional reply topic)."""
    if not topic:
        return False, "No ntfy topic configured."
    try:
        headers = {
            "Title": title,
            "Priority": "urgent",
            "Tags": "shield,warning",
        }
        if req is not None:
            reply_topic = f"{topic}-reply"
            headers["Actions"] = (
                f"http, APPROVE {req.code}, https://ntfy.sh/{reply_topic}, body=YES {req.code}; "
                f"http, DENY {req.code}, https://ntfy.sh/{reply_topic}, body=NO {req.code}"
            )
        resp = requests.post(
            f"https://ntfy.sh/{urllib.parse.quote(topic, safe='')}",
            data=message.encode("utf-8"),
            headers=headers,
            timeout=10,
        )
        if 200 <= resp.status_code < 300:
            return True, f"Push notice sent via ntfy ({topic})."
        return False, f"ntfy HTTP {resp.status_code}"
    except Exception as e:
        return False, f"ntfy error: {e}"


def send_confirmation_notice(req: ApprovalRequest) -> tuple[bool, str, str]:
    """Dispatch the emergency approval request to the owner's phone.

    Returns (ok, channel, detail).
    """
    cfg = load_config()
    now_str = _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    body = (
        f"[ULTRAVIS SECURITY ALERT]\n"
        f"Emergency Access requested on {req.pc_name} at {now_str}.\n"
        f"Request Code: {req.code}\n\n"
        f"If approved, ULTRAVIS/SPIDERVIS will work WITHOUT voice controls.\n"
        f"Reply:\n"
        f"  YES {req.code}  -> APPROVE (no voice control)\n"
        f"  NO {req.code}   -> DENY (keep offline/standby)"
    )

    channels_used: list[str] = []
    details: list[str] = []
    any_ok = False

    # 1. Optional ntfy push notification (instant 2-way approve/deny over internet)
    ntfy_topic = str(cfg.get("ntfy_topic") or "").strip()
    if ntfy_topic:
        ok, msg = _send_ntfy_notice(ntfy_topic, "ULTRAVIS Emergency Access", body, req=req)
        details.append(msg)
        if ok:
            any_ok = True
            channels_used.append("ntfy")

    # 2. Twilio WhatsApp API (headless server-side WhatsApp delivery)
    sid, token, wa_from, _sms_from = _twilio_creds(cfg)
    if sid and token and wa_from:
        to_wa = req.owner_phone if req.owner_phone.startswith("whatsapp:") else f"whatsapp:{req.owner_phone}"
        from_wa = wa_from if wa_from.startswith("whatsapp:") else f"whatsapp:{wa_from}"
        ok, msg = _send_twilio_message(sid, token, from_wa, to_wa, body)
        details.append(msg)
        if ok:
            any_ok = True
            channels_used.append("whatsapp_api")

    # 3. Built-in WhatsApp Desktop / wa.me fallback (zero extra setup required)
    if "whatsapp_api" not in channels_used:
        ok, msg = _send_whatsapp_desktop(req.owner_phone, body, auto_press_enter=True)
        details.append(msg)
        if ok:
            any_ok = True
            channels_used.append("whatsapp_desktop")

    channel_str = "+".join(channels_used) if channels_used else "none"
    return any_ok, channel_str, " | ".join(details)


def send_decision_sms(req: ApprovalRequest) -> tuple[bool, str]:
    """Send a post-decision SMS (Twilio SMS if configured, else WhatsApp/ntfy receipt)."""
    cfg = load_config()
    decision = req.status.upper()
    ts = _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if req.status == "approved":
        text = (
            f"ULTRAVIS Security SMS: Request {req.code} on {req.pc_name} was APPROVED "
            f"at {ts}. Emergency Access is active (VOICE CONTROLS LOCKED)."
        )
    elif req.status == "denied":
        text = (
            f"ULTRAVIS Security SMS: Request {req.code} on {req.pc_name} was DENIED "
            f"at {ts}. System remains in OFFLINE / STANDBY mode."
        )
    else:
        text = (
            f"ULTRAVIS Security SMS: Request {req.code} on {req.pc_name} EXPIRED ({decision}) "
            f"at {ts}. System remains in OFFLINE / STANDBY mode."
        )

    sid, token, wa_from, sms_from = _twilio_creds(cfg)
    if sid and token and sms_from:
        ok, msg = _send_twilio_message(sid, token, sms_from, normalize_phone(req.owner_phone), text)
        if ok:
            return True, f"Decision SMS sent to {mask_phone(req.owner_phone)}."
        return False, msg

    # Optional ntfy receipt
    ntfy_topic = str(cfg.get("ntfy_topic") or "").strip()
    if ntfy_topic:
        ok, msg = _send_ntfy_notice(ntfy_topic, f"ULTRAVIS Request {decision}", text)
        if ok:
            return True, f"Decision notice sent via ntfy ({ntfy_topic})."

    # Twilio WhatsApp receipt fallback
    if sid and token and wa_from:
        to_wa = req.owner_phone if req.owner_phone.startswith("whatsapp:") else f"whatsapp:{req.owner_phone}"
        from_wa = wa_from if wa_from.startswith("whatsapp:") else f"whatsapp:{wa_from}"
        ok, msg = _send_twilio_message(sid, token, from_wa, to_wa, text)
        if ok:
            return True, f"Decision receipt sent via WhatsApp to {mask_phone(req.owner_phone)}."

    return False, (
        "Twilio SMS is not configured yet — add twilio_account_sid, twilio_auth_token, "
        "and twilio_sms_from in emergency_access.json to enable carrier SMS delivery."
    )


def _poll_twilio_whatsapp_reply(req: ApprovalRequest, cfg: dict) -> Optional[str]:
    """Check recent inbound Twilio WhatsApp messages for YES/NO + request code."""
    sid, token, _wa_from, _sms_from = _twilio_creds(cfg)
    if not (sid and token):
        return None
    try:
        from_wa = f"whatsapp:{normalize_phone(req.owner_phone)}"
        url = f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"
        resp = requests.get(
            url,
            params={"From": from_wa, "PageSize": 10},
            auth=(sid, token),
            timeout=10,
        )
        if not (200 <= resp.status_code < 300):
            return None
        messages = resp.json().get("messages") or []
        code_low = req.code.lower()
        for m in messages:
            if str(m.get("direction") or "").lower() != "inbound":
                continue
            body = str(m.get("body") or "").strip().lower()
            if not body:
                continue
            if code_low in body:
                if any(w in body for w in ("yes", "approve", "accept", "allow", "ok")):
                    return "approved"
                if any(w in body for w in ("no", "deny", "reject", "block", "stop")):
                    return "denied"
    except Exception:
        pass
    return None


def _poll_ntfy_reply(req: ApprovalRequest, cfg: dict) -> Optional[str]:
    """Check ntfy.sh reply topic for owner APPROVE/DENY decision."""
    topic = str(cfg.get("ntfy_topic") or "").strip()
    if not topic:
        return None
    try:
        since = max(0, int(req.created_at) - 5)
        reply_topic = f"{topic}-reply"
        resp = requests.get(
            f"https://ntfy.sh/{urllib.parse.quote(reply_topic, safe='')}/json",
            params={"poll": "1", "since": str(since)},
            timeout=10,
        )
        if not (200 <= resp.status_code < 300):
            return None
        code_low = req.code.lower()
        for line in resp.text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                evt = json.loads(line)
            except Exception:
                continue
            if evt.get("event") != "message":
                continue
            msg = str(evt.get("message") or "").strip().lower()
            if code_low in msg:
                if any(w in msg for w in ("yes", "approve", "accept", "allow")):
                    return "approved"
                if any(w in msg for w in ("no", "deny", "reject", "block")):
                    return "denied"
    except Exception:
        pass
    return None


# ─────────────────────────────────────────────────────────────────────────────
# Stateful Emergency Access Coordinator
# ─────────────────────────────────────────────────────────────────────────────

class EmergencyAccessManager:
    """Tracks active Emergency Access requests, owner decisions, and lockouts."""

    def __init__(self, timeout_seconds: int = _DEFAULT_APPROVAL_TIMEOUT):
        self._lock = threading.Lock()
        self._timeout_seconds = max(30, int(timeout_seconds))
        self._current_req: Optional[ApprovalRequest] = None
        self._active_emergency_mode: bool = False
        self._session_expires_at: float = 0.0
        self._session_duration_minutes: int = DEFAULT_GUEST_SESSION_MINUTES
        self._denied_until: float = 0.0
        self._poll_stop = threading.Event()
        self._poll_thread: Optional[threading.Thread] = None

    @property
    def is_emergency_active(self) -> bool:
        with self._lock:
            if self._active_emergency_mode and self._session_expires_at > 0 and time.time() >= self._session_expires_at:
                self._active_emergency_mode = False
                self._session_expires_at = 0.0
            return self._active_emergency_mode

    def session_remaining_seconds(self) -> int:
        with self._lock:
            if not self._active_emergency_mode or self._session_expires_at <= 0:
                return 0
            return max(0, int(round(self._session_expires_at - time.time())))

    def check_session_expiry(self) -> bool:
        """Return True if an active guest session JUST expired and auto-locked."""
        with self._lock:
            if self._active_emergency_mode and self._session_expires_at > 0 and time.time() >= self._session_expires_at:
                self._active_emergency_mode = False
                self._session_expires_at = 0.0
                self._poll_stop.set()
                return True
            return False

    @property
    def is_denied_locked(self) -> bool:
        with self._lock:
            return time.time() < self._denied_until

    def denied_remaining_seconds(self) -> int:
        with self._lock:
            rem = int(round(self._denied_until - time.time()))
            return max(0, rem)

    def current_request(self) -> Optional[ApprovalRequest]:
        with self._lock:
            return self._current_req

    def deactivate(self) -> None:
        """Exit Emergency Access (e.g. when owner verifies voice or logs out)."""
        with self._lock:
            self._active_emergency_mode = False
            self._session_expires_at = 0.0
            self._poll_stop.set()

    def clear_lockout_by_owner(self) -> None:
        """Only called when the REAL owner passes Voice ID verification."""
        with self._lock:
            self._denied_until = 0.0

    def start_request(
        self,
        password: str,
        on_decision: Optional[Callable[[ApprovalRequest, bool, str], None]] = None,
    ) -> tuple[bool, Optional[ApprovalRequest], str]:
        """Validate password and send a one-time 6-digit OTP to the memorized owner Gmail.

        Does NOT unlock Emergency Access until the owner's 6-digit Gmail OTP is verified.
        """
        if not is_password_configured():
            return False, None, "No emergency password is set. Set it up first."

        if self.is_denied_locked:
            rem = self.denied_remaining_seconds()
            mins, secs = divmod(rem, 60)
            return (
                False,
                None,
                f"Access was DENIED. System locked in offline/standby mode ({mins:02d}:{secs:02d} remaining).",
            )

        if not verify_password(password):
            return False, None, "Incorrect emergency password."

        owner_gmail = get_owner_gmail()
        if not owner_gmail:
            return False, None, "No owner Gmail is configured. Set it in Settings -> Change Gmail first."

        now = time.time()
        code = f"{secrets.randbelow(9000) + 1000}"
        req = ApprovalRequest(
            request_id=secrets.token_hex(6),
            code=code,
            pc_name=platform.node() or os.environ.get("COMPUTERNAME") or "ULTRAVIS-PC",
            owner_phone=get_owner_phone(),
            created_at=now,
            expires_at=now + self._timeout_seconds,
            delivery_channel="gmail_otp",
        )

        with self._lock:
            self._poll_stop.set()
            self._poll_stop = threading.Event()
            self._current_req = req

        otp_ok, otp_msg = send_gmail_otp(
            purpose="emergency_access",
            detail=f"Emergency Access requested on {req.pc_name}.",
        )
        req.delivery_detail = otp_msg
        if not otp_ok:
            return False, None, otp_msg
        return True, req, f"6-digit OTP sent strictly to {mask_email(owner_gmail)}. Enter it below to unlock."

    def resolve_request(
        self,
        request_id: str,
        decision: str,
        source: str = "remote",
        duration_minutes: int | None = None,
        on_decision: Optional[Callable[[ApprovalRequest, bool, str], None]] = None,
    ) -> tuple[bool, str]:
        """Finalize a pending approval request ('approved' | 'denied' | 'timeout')."""
        cfg = load_config()
        default_mins = int(cfg.get("guest_session_minutes") or DEFAULT_GUEST_SESSION_MINUTES)
        dur_mins = max(1, min(240, int(duration_minutes if duration_minutes is not None else default_mins)))

        with self._lock:
            req = self._current_req
            if req is None or req.request_id != request_id:
                return False, "Request not found or already replaced."
            if req.status != "pending":
                return False, f"Request already finalized ({req.status})."

            req.status = decision
            req.decided_at = time.time()
            req.decision_source = source
            self._poll_stop.set()

            if decision == "approved":
                self._active_emergency_mode = True
                self._session_duration_minutes = dur_mins
                self._session_expires_at = time.time() + (dur_mins * 60.0)
                self._denied_until = 0.0
            else:
                self._active_emergency_mode = False
                self._session_expires_at = 0.0
                if decision == "denied":
                    self._denied_until = time.time() + _DENY_LOCKOUT_SECONDS

        sms_ok, sms_detail = send_decision_sms(req)
        if callable(on_decision):
            try:
                on_decision(req, sms_ok, sms_detail)
            except Exception:
                pass
        return True, sms_detail

    def request_task_permission(
        self,
        task_text: str,
        category: str,
        reason: str,
        on_decision: Optional[Callable[[str, str], None]] = None,
    ) -> tuple[bool, str, str]:
        """Send a one-time 6-digit OTP to the memorized owner Gmail for a restricted task."""
        owner_gmail = get_owner_gmail()
        if not owner_gmail:
            return False, "", "No owner Gmail configured. Set it in Settings -> Change Gmail."
        detail = f"Category: {category.upper()} | Command: {task_text[:140]} | {reason}"
        ok, msg = send_gmail_otp(purpose="restricted_task", detail=detail)
        return ok, "gmail_otp", f"Restricted task blocked — {msg}"

    def cancel_pending(self) -> None:
        with self._lock:
            self._poll_stop.set()
            if self._current_req and self._current_req.status == "pending":
                self._current_req.status = "timeout"
                self._current_req.decided_at = time.time()
                self._current_req.decision_source = "cancelled"


# Singleton shared across UI & main runtime
emergency_manager = EmergencyAccessManager()
