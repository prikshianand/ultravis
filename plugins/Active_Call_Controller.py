"""Control active voice and video calls (VC) across Discord, WhatsApp, Zoom,
Microsoft Teams, Google Meet, Slack, Telegram, Skype, Webex, and any other app.

Detects ongoing calls using BOTH:
  1. Windows CapabilityAccessManager microphone-in-use registry (detects active
     calls even when the app is minimized, hidden, or in the background).
  2. Windows UI Automation (pywinauto) button/toggle scanning across desktop
     call apps and browser call tabs.

Actions:
  • mute / unmute / toggle_mute   — mute or unmute microphone in the active VC
  • camera_on / camera_off / toggle_camera — turn camera/video on or off
  • leave (aliases: end, hangup, cut, disconnect) — leave or cut the active VC
  • deafen / undeafen — deafen or undeafen (Discord)
  • status — list detected active calls and apps currently using the mic

Tries background UI Automation first (InvokePattern / TogglePattern /
LegacyIAccessible.DoDefaultAction). If the app does not expose or respond to
background UIA (common for Electron/UWP apps while minimized or unfocused), it
briefly restores/focuses the call window to either re-scan UIA controls or send
that app's standard call hotkey, then restores the previous window when possible.
"""

from __future__ import annotations

import csv
import ctypes
import re
import subprocess
import time
from typing import Optional

try:
    import winreg
except ImportError:
    winreg = None


PLUGIN = {
    "name": "active_call_controller",
    "description": (
        "Control an ONGOING / ACTIVE voice call or video call (VC) in Discord, WhatsApp, "
        "Zoom, Microsoft Teams, Google Meet, Slack, Telegram, Skype, Webex, or ANY other "
        "app currently in a call. Use this whenever the user asks to: "
        "'mute me', 'mute my mic', 'mute on Discord', 'mute on WhatsApp', 'unmute me', "
        "'turn on camera', 'on the camera', 'start video', 'turn off camera', 'stop video', "
        "'leave the VC', 'cut the VC', 'end the call', 'hang up', 'disconnect from Discord', "
        "'leave the meeting', 'deafen me', 'undeafen me', or 'is there a call/VC going on'. "
        "NEVER tell the user no call/VC is going on without calling this tool first."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": (
                    "One of: mute | unmute | toggle_mute | camera_on | camera_off | "
                    "toggle_camera | leave | deafen | undeafen | status"
                ),
            },
            "app": {
                "type": "STRING",
                "description": (
                    "Optional target app name: auto (default) | discord | whatsapp | "
                    "zoom | teams | meet | slack | telegram | skype | webex | browser"
                ),
            },
        },
        "required": ["action"],
    },
}


# ── App definitions ──────────────────────────────────────────────────────────

APP_SPECS: dict[str, dict] = {
    "discord": {
        "label": "Discord",
        "exes": {"discord.exe", "discordcanary.exe", "discordptb.exe"},
        "keywords": ("discord",),
        "hotkeys": {
            "toggle_mute": ("ctrl", "shift", "m"),
            "deafen": ("ctrl", "shift", "d"),
            "undeafen": ("ctrl", "shift", "d"),
        },
    },
    "whatsapp": {
        "label": "WhatsApp",
        "exes": {"whatsapp.exe", "whatsapp.root.exe"},
        "keywords": ("whatsapp",),
        "hotkeys": {
            "toggle_mute": ("ctrl", "shift", "m"),
            "toggle_camera": ("ctrl", "shift", "v"),
        },
    },
    "zoom": {
        "label": "Zoom",
        "exes": {"zoom.exe", "cpthost.exe"},
        "keywords": ("zoom meeting", "zoom workplace", "zoom"),
        "hotkeys": {
            "toggle_mute": ("alt", "a"),
            "toggle_camera": ("alt", "v"),
        },
    },
    "teams": {
        "label": "Microsoft Teams",
        "exes": {"ms-teams.exe", "teams.exe"},
        "keywords": ("microsoft teams", "teams"),
        "hotkeys": {
            "toggle_mute": ("ctrl", "shift", "m"),
            "toggle_camera": ("ctrl", "shift", "o"),
            "leave": ("ctrl", "shift", "h"),
        },
    },
    "meet": {
        "label": "Google Meet",
        "exes": set(),
        "keywords": ("meet -", "google meet", "meet.google.com"),
        "hotkeys": {
            "toggle_mute": ("ctrl", "d"),
            "toggle_camera": ("ctrl", "e"),
        },
    },
    "slack": {
        "label": "Slack",
        "exes": {"slack.exe"},
        "keywords": ("slack",),
        "hotkeys": {
            "toggle_mute": ("ctrl", "shift", "space"),
        },
    },
    "telegram": {
        "label": "Telegram",
        "exes": {"telegram.exe"},
        "keywords": ("telegram",),
        "hotkeys": {},
    },
    "skype": {
        "label": "Skype",
        "exes": {"skype.exe"},
        "keywords": ("skype",),
        "hotkeys": {
            "toggle_mute": ("ctrl", "m"),
            "toggle_camera": ("ctrl", "shift", "k"),
            "leave": ("ctrl", "shift", "h"),
        },
    },
    "webex": {
        "label": "Webex",
        "exes": {"ciscocollabhost.exe", "webex.exe", "atmgr.exe"},
        "keywords": ("webex",),
        "hotkeys": {
            "toggle_mute": ("ctrl", "m"),
            "toggle_camera": ("ctrl", "shift", "v"),
        },
    },
}

UWP_HOST_EXES = {"applicationframehost.exe"}
BROWSER_EXES = {
    "chrome.exe", "msedge.exe", "brave.exe",
    "firefox.exe", "opera.exe", "opera_gx.exe", "vivaldi.exe",
}
GENERIC_CALL_TITLE_KEYWORDS = (
    "discord", "whatsapp", "google meet", "meet -", "zoom meeting",
    "microsoft teams", "huddle", "voice call", "video call", "jitsi",
    "whereby", "messenger call", "webex", "telegram", "skype", "slack",
)

# ── Button label patterns (UIA) ──────────────────────────────────────────────

# Mute: action puts mic INTO muted state.
MUTE_BTN_RE = re.compile(
    r"^(mute|mute\s+(mic|microphone|audio|call|myself|me)"
    r"|turn\s+off\s+(mic|microphone|audio)"
    r"|disable\s+(mic|microphone)"
    r"|microphone\s+on(\s*[-—,:]\s*click\s+to\s+mute)?)$",
    re.I,
)
UNMUTE_BTN_RE = re.compile(
    r"^(unmute|unmute\s+(mic|microphone|audio|call|myself|me)"
    r"|turn\s+on\s+(mic|microphone|audio)"
    r"|enable\s+(mic|microphone)"
    r"|microphone\s+off(\s*[-—,:]\s*click\s+to\s+unmute)?)$",
    re.I,
)

# Camera / Video
CAMERA_ON_BTN_RE = re.compile(
    r"^(turn\s+on\s+(camera|video|webcam|my\s+camera|my\s+video)"
    r"|start\s+(video|camera|webcam)"
    r"|enable\s+(camera|video|webcam)"
    r"|camera\s+off(\s*[-—,:]\s*click\s+to\s+turn\s+on)?"
    r"|video\s+off"
    r"|share\s+video"
    r"|switch\s+to\s+video\s+call)$",
    re.I,
)
CAMERA_OFF_BTN_RE = re.compile(
    r"^(turn\s+off\s+(camera|video|webcam|my\s+camera|my\s+video)"
    r"|stop\s+(video|camera|webcam)"
    r"|disable\s+(camera|video|webcam)"
    r"|camera\s+on(\s*[-—,:]\s*click\s+to\s+turn\s+off)?"
    r"|video\s+on)$",
    re.I,
)
CAMERA_GENERIC_BTN_RE = re.compile(
    r"^(camera|video|webcam)$",
    re.I,
)

# Leave / Disconnect / End / Cut VC (avoid bare "Leave" so we never leave a server!)
LEAVE_BTN_RE = re.compile(
    r"^(disconnect|disconnect\s+(call|voice|voice\s+channel)?"
    r"|leave\s+(call|voice|voice\s+call|voice\s+channel|video\s+call|meeting|huddle|vc|room)"
    r"|end\s+(call|voice\s+call|video\s+call|meeting)"
    r"|hang\s*up(\s+call)?"
    r"|exit\s+(call|meeting|voice)"
    r"|drop\s+call|cut\s+call|stop\s+call)$",
    re.I,
)

# Discord Deafen / Undeafen
DEAFEN_BTN_RE = re.compile(r"^(deafen|turn\s+off\s+audio|mute\s+output)$", re.I)
UNDEAFEN_BTN_RE = re.compile(r"^(undeafen|turn\s+on\s+audio|unmute\s+output)$", re.I)

# Substring fallback patterns (some Electron/WhatsApp labels include extra context,
# e.g. "Turn On Camera, shortcut..." or "Mute (Ctrl+Shift+M)")
MUTE_LOOSE_RE = re.compile(r"\b(mute\s+microphone|turn\s+off\s+microphone|\bmute\b)", re.I)
UNMUTE_LOOSE_RE = re.compile(r"\b(unmute\s+microphone|turn\s+on\s+microphone|\bunmute\b)", re.I)
CAMERA_ON_LOOSE_RE = re.compile(r"\b(turn\s+on\s+camera|start\s+video|enable\s+camera|turn\s+on\s+video)\b", re.I)
CAMERA_OFF_LOOSE_RE = re.compile(r"\b(turn\s+off\s+camera|stop\s+video|disable\s+camera|turn\s+off\s+video)\b", re.I)
LEAVE_LOOSE_RE = re.compile(r"\b(disconnect|leave\s+call|leave\s+voice|end\s+call|hang\s*up|leave\s+meeting|end\s+meeting|leave\s+huddle)\b", re.I)

CONTROL_TYPES = ("Button", "ToggleButton", "CheckBox", "MenuItem")


# ── Action normalization ─────────────────────────────────────────────────────

def _normalize_action(raw: str) -> str:
    a = (raw or "").strip().casefold().replace("-", "_").replace(" ", "_")
    aliases = {
        "mute_mic": "mute",
        "mute_me": "mute",
        "mute_audio": "mute",
        "mic_off": "mute",
        "turn_off_mic": "mute",
        "unmute_mic": "unmute",
        "unmute_me": "unmute",
        "unmute_audio": "unmute",
        "mic_on": "unmute",
        "turn_on_mic": "unmute",
        "cam_on": "camera_on",
        "on_camera": "camera_on",
        "turn_on_camera": "camera_on",
        "start_video": "camera_on",
        "video_on": "camera_on",
        "enable_camera": "camera_on",
        "cam_off": "camera_off",
        "off_camera": "camera_off",
        "turn_off_camera": "camera_off",
        "stop_video": "camera_off",
        "video_off": "camera_off",
        "disable_camera": "camera_off",
        "toggle_cam": "toggle_camera",
        "toggle_video": "toggle_camera",
        "camera": "toggle_camera",
        "end": "leave",
        "end_call": "leave",
        "hangup": "leave",
        "hang_up": "leave",
        "cut": "leave",
        "cut_vc": "leave",
        "cut_call": "leave",
        "leave_vc": "leave",
        "leave_call": "leave",
        "leave_meeting": "leave",
        "disconnect": "leave",
        "drop": "leave",
        "check": "status",
        "detect": "status",
    }
    if a in aliases:
        return aliases[a]
    # Fallback substring matching in case a natural phrase is passed verbatim.
    if any(k in a for k in ("undeafen", "un_deafen")):
        return "undeafen"
    if "deafen" in a:
        return "deafen"
    if any(k in a for k in ("unmute", "mic_on", "turn_on_mic")):
        return "unmute"
    if any(k in a for k in ("mute", "mic_off", "turn_off_mic")):
        return "mute"
    if any(k in a for k in ("camera_off", "cam_off", "off_camera", "off_the_camera", "turn_off_camera", "stop_video", "video_off", "disable_camera")):
        return "camera_off"
    if any(k in a for k in ("camera_on", "cam_on", "on_camera", "on_the_camera", "turn_on_camera", "start_video", "video_on", "enable_camera")):
        return "camera_on"
    if any(k in a for k in ("leave", "cut", "hang_up", "hangup", "disconnect", "end_call", "end_vc", "drop_call")):
        return "leave"
    return a


def _normalize_app(raw: str) -> str:
    a = (raw or "auto").strip().casefold()
    if not a or a in ("auto", "any", "current", "active"):
        return "auto"
    if "discord" in a:
        return "discord"
    if "whatsapp" in a or a == "wa":
        return "whatsapp"
    if "zoom" in a:
        return "zoom"
    if "teams" in a:
        return "teams"
    if "meet" in a:
        return "meet"
    if "slack" in a:
        return "slack"
    if "telegram" in a:
        return "telegram"
    if "skype" in a:
        return "skype"
    if "webex" in a:
        return "webex"
    if "browser" in a or "chrome" in a or "edge" in a or "brave" in a or "firefox" in a:
        return "browser"
    return a


# ── Process & Active Microphone Detection ────────────────────────────────────

def _get_process_map() -> dict[int, str]:
    """Return {pid: exe_name_lowercase}."""
    result: dict[int, str] = {}
    try:
        output = subprocess.check_output(
            ["tasklist", "/FO", "CSV", "/NH"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
        )
        for row in csv.reader(output.splitlines()):
            if len(row) > 1:
                try:
                    result[int(row[1])] = row[0].strip().casefold()
                except ValueError:
                    pass
    except Exception:
        pass
    return result


def _active_microphone_apps() -> list[str]:
    """Read Windows ConsentStore\\microphone to list apps currently capturing audio.

    An entry with LastUsedTimeStop == 0 (and LastUsedTimeStart > 0) means the
    app has an active microphone stream RIGHT NOW.
    """
    if winreg is None:
        return []
    active: list[str] = []
    base_paths = [
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone",
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone\NonPackaged",
    ]
    for base in base_paths:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, base) as root:
                sub_count = winreg.QueryInfoKey(root)[0]
                for i in range(sub_count):
                    try:
                        sub_name = winreg.EnumKey(root, i)
                        if sub_name == "NonPackaged":
                            continue
                        with winreg.OpenKey(root, sub_name) as sub:
                            start, _ = winreg.QueryValueEx(sub, "LastUsedTimeStart")
                            stop, _ = winreg.QueryValueEx(sub, "LastUsedTimeStop")
                            if start and int(stop) == 0:
                                friendly = _friendly_mic_app(sub_name)
                                if friendly and friendly not in active:
                                    active.append(friendly)
                    except OSError:
                        continue
        except OSError:
            continue
    return active


def _friendly_mic_app(raw_key: str) -> str:
    low = (raw_key or "").casefold()
    # Ignore Ultravis itself (python.exe) unless clearly a call app
    if "discord" in low:
        return "discord"
    if "whatsapp" in low:
        return "whatsapp"
    if "zoom" in low:
        return "zoom"
    if "teams" in low or "msteams" in low:
        return "teams"
    if "slack" in low:
        return "slack"
    if "telegram" in low:
        return "telegram"
    if "skype" in low:
        return "skype"
    if "webex" in low or "ciscocollab" in low:
        return "webex"
    for br in ("chrome.exe", "msedge.exe", "brave.exe", "firefox.exe", "opera.exe", "vivaldi.exe"):
        if br in low:
            return "browser"
    # Extract executable name from NonPackaged key (e.g. C:#Program Files#...#App.exe)
    name = raw_key.split("#")[-1].split("_")[0].strip()
    if name.casefold() in ("python.exe", "pythonw.exe", "ultravis.exe"):
        return ""
    return name or raw_key


# ── Window discovery & classification ────────────────────────────────────────

def _classify_window(exe: str, title: str) -> Optional[str]:
    title_cf = (title or "").casefold()
    for app_key, spec in APP_SPECS.items():
        if exe in spec["exes"]:
            return app_key
    if exe in UWP_HOST_EXES:
        for app_key, spec in APP_SPECS.items():
            if any(kw in title_cf for kw in spec["keywords"]):
                return app_key
    if exe in BROWSER_EXES:
        for app_key, spec in APP_SPECS.items():
            if any(kw in title_cf for kw in spec["keywords"]):
                return app_key
        if any(kw in title_cf for kw in GENERIC_CALL_TITLE_KEYWORDS):
            return "browser"
    return None


def _get_foreground_hwnd() -> int:
    try:
        return int(ctypes.windll.user32.GetForegroundWindow())
    except Exception:
        return 0


def _restore_and_focus(hwnd: int) -> bool:
    if not hwnd:
        return False
    try:
        user32 = ctypes.windll.user32
        # SW_RESTORE = 9 (only if minimized)
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.25)
        return True
    except Exception:
        return False


def _gather_candidate_windows(desktop, target_app: str, mic_apps: list[str], proc_map: dict[int, str]):
    """Return ordered list of (app_key, exe, title, win) candidates."""
    try:
        windows = desktop.windows(top_level_only=True, visible_only=False)
    except Exception:
        return []

    fg_hwnd = _get_foreground_hwnd()
    scored = []
    for win in windows:
        try:
            pid = win.process_id()
            exe = proc_map.get(pid, "")
            title = (win.window_text() or "").strip()
            hwnd = int(win.handle)
        except Exception:
            continue
        if not title and exe not in {e for s in APP_SPECS.values() for e in s["exes"]}:
            continue

        app_key = _classify_window(exe, title)
        if not app_key:
            continue

        if target_app != "auto":
            if target_app == "browser" and exe not in BROWSER_EXES:
                continue
            elif target_app != "browser" and app_key != target_app:
                continue

        # Score: active mic app > foreground > desktop app > browser tab
        score = 0
        if app_key in mic_apps:
            score += 100
        elif exe in BROWSER_EXES and "browser" in mic_apps:
            score += 80
        if hwnd == fg_hwnd:
            score += 50
        if exe not in BROWSER_EXES:
            score += 20
        if any(kw in title.casefold() for kw in ("call", "voice", "video", "meeting", "vc", "huddle")):
            score += 15
        if target_app != "auto":
            score += 40

        scored.append((score, app_key, exe, title, win))

    scored.sort(key=lambda item: item[0], reverse=True)
    return [(app_key, exe, title, win) for _, app_key, exe, title, win in scored]


# ── UIA Control Scanning & Invoking ──────────────────────────────────────────

def _control_name(ctrl) -> str:
    try:
        name = (ctrl.window_text() or "").strip()
        if name:
            return name
    except Exception:
        pass
    try:
        return (ctrl.element_info.name or "").strip()
    except Exception:
        return ""


def _iter_call_controls(win):
    seen = set()
    for ctype in CONTROL_TYPES:
        try:
            items = win.descendants(control_type=ctype)
        except Exception:
            continue
        for ctrl in items:
            try:
                rid = ctrl.element_info.runtime_id
                if rid in seen:
                    continue
                seen.add(rid)
                if not ctrl.is_enabled():
                    continue
                name = _control_name(ctrl)
                if name:
                    yield name, ctrl
            except Exception:
                continue


def _invoke_control(ctrl) -> tuple[bool, str]:
    # 1. InvokePattern
    try:
        ctrl.invoke()
        return True, "InvokePattern"
    except Exception:
        pass
    # 2. TogglePattern
    try:
        toggle = ctrl.iface_toggle
        if toggle is not None:
            toggle.Toggle()
            return True, "TogglePattern"
    except Exception:
        pass
    # 3. LegacyIAccessible.DoDefaultAction
    try:
        legacy = ctrl.iface_legacy_iaccessible
        if legacy is not None:
            legacy.DoDefaultAction()
            return True, "LegacyIAccessible"
    except Exception:
        pass
    return False, ""


def _match_action_control(win, action: str):
    """Find the best matching UIA control for the requested action.

    Returns (status_tag, name, ctrl) where status_tag is:
      • 'act'     — control found that performs the requested action
      • 'already' — control found showing the requested state is ALREADY active
      • None      — nothing matched
    """
    controls = list(_iter_call_controls(win))
    if not controls:
        return None

    # Exclude unrelated "Unmute" / "Mute" when checking opposite state carefully.
    if action == "mute":
        for name, ctrl in controls:
            if MUTE_BTN_RE.fullmatch(name):
                return ("act", name, ctrl)
        for name, ctrl in controls:
            if UNMUTE_BTN_RE.fullmatch(name):
                return ("already", name, ctrl)
        for name, ctrl in controls:
            if UNMUTE_LOOSE_RE.search(name):
                return ("already", name, ctrl)
            if MUTE_LOOSE_RE.search(name) and "deafen" not in name.casefold():
                return ("act", name, ctrl)

    elif action == "unmute":
        for name, ctrl in controls:
            if UNMUTE_BTN_RE.fullmatch(name):
                return ("act", name, ctrl)
        for name, ctrl in controls:
            if MUTE_BTN_RE.fullmatch(name):
                return ("already", name, ctrl)
        for name, ctrl in controls:
            if UNMUTE_LOOSE_RE.search(name):
                return ("act", name, ctrl)
            if MUTE_LOOSE_RE.search(name) and "deafen" not in name.casefold():
                return ("already", name, ctrl)

    elif action == "toggle_mute":
        for name, ctrl in controls:
            if UNMUTE_BTN_RE.fullmatch(name) or MUTE_BTN_RE.fullmatch(name):
                return ("act", name, ctrl)
        for name, ctrl in controls:
            if UNMUTE_LOOSE_RE.search(name) or (MUTE_LOOSE_RE.search(name) and "deafen" not in name.casefold()):
                return ("act", name, ctrl)

    elif action == "camera_on":
        for name, ctrl in controls:
            if CAMERA_ON_BTN_RE.fullmatch(name):
                return ("act", name, ctrl)
        for name, ctrl in controls:
            if CAMERA_OFF_BTN_RE.fullmatch(name):
                return ("already", name, ctrl)
        for name, ctrl in controls:
            if CAMERA_ON_LOOSE_RE.search(name):
                return ("act", name, ctrl)
            if CAMERA_OFF_LOOSE_RE.search(name):
                return ("already", name, ctrl)
        for name, ctrl in controls:
            if CAMERA_GENERIC_BTN_RE.fullmatch(name):
                return ("act", name, ctrl)

    elif action == "camera_off":
        for name, ctrl in controls:
            if CAMERA_OFF_BTN_RE.fullmatch(name):
                return ("act", name, ctrl)
        for name, ctrl in controls:
            if CAMERA_ON_BTN_RE.fullmatch(name):
                return ("already", name, ctrl)
        for name, ctrl in controls:
            if CAMERA_OFF_LOOSE_RE.search(name):
                return ("act", name, ctrl)
            if CAMERA_ON_LOOSE_RE.search(name):
                return ("already", name, ctrl)
        for name, ctrl in controls:
            if CAMERA_GENERIC_BTN_RE.fullmatch(name):
                return ("act", name, ctrl)

    elif action == "toggle_camera":
        for name, ctrl in controls:
            if CAMERA_ON_BTN_RE.fullmatch(name) or CAMERA_OFF_BTN_RE.fullmatch(name):
                return ("act", name, ctrl)
        for name, ctrl in controls:
            if CAMERA_ON_LOOSE_RE.search(name) or CAMERA_OFF_LOOSE_RE.search(name):
                return ("act", name, ctrl)
        for name, ctrl in controls:
            if CAMERA_GENERIC_BTN_RE.fullmatch(name):
                return ("act", name, ctrl)

    elif action == "leave":
        for name, ctrl in controls:
            if LEAVE_BTN_RE.fullmatch(name):
                return ("act", name, ctrl)
        for name, ctrl in controls:
            if LEAVE_LOOSE_RE.search(name):
                return ("act", name, ctrl)

    elif action == "deafen":
        for name, ctrl in controls:
            if DEAFEN_BTN_RE.fullmatch(name):
                return ("act", name, ctrl)
        for name, ctrl in controls:
            if UNDEAFEN_BTN_RE.fullmatch(name):
                return ("already", name, ctrl)

    elif action == "undeafen":
        for name, ctrl in controls:
            if UNDEAFEN_BTN_RE.fullmatch(name):
                return ("act", name, ctrl)
        for name, ctrl in controls:
            if DEAFEN_BTN_RE.fullmatch(name):
                return ("already", name, ctrl)

    return None


def _has_active_call_ui(win) -> list[str]:
    """Return list of active-call indicators found in this window."""
    found = []
    for name, _ctrl in _iter_call_controls(win):
        if LEAVE_BTN_RE.fullmatch(name) or LEAVE_LOOSE_RE.search(name):
            found.append(name)
        elif MUTE_BTN_RE.fullmatch(name) or UNMUTE_BTN_RE.fullmatch(name):
            found.append(name)
        elif CAMERA_ON_BTN_RE.fullmatch(name) or CAMERA_OFF_BTN_RE.fullmatch(name):
            found.append(name)
        if len(found) >= 3:
            break
    return found


def _send_hotkey_fallback(app_key: str, win, action: str) -> tuple[bool, str]:
    spec = APP_SPECS.get(app_key)
    if not spec:
        return False, ""
    hk_map = spec.get("hotkeys", {})
    hk = hk_map.get(action)
    if not hk:
        if action in ("mute", "unmute"):
            hk = hk_map.get("toggle_mute")
        elif action in ("camera_on", "camera_off"):
            hk = hk_map.get("toggle_camera")
    if not hk:
        return False, ""

    try:
        import pyautogui
    except ImportError:
        return False, ""

    prev_hwnd = _get_foreground_hwnd()
    try:
        hwnd = int(win.handle)
    except Exception:
        hwnd = 0
    if not _restore_and_focus(hwnd):
        return False, ""

    try:
        pyautogui.hotkey(*hk)
        time.sleep(0.15)
        if prev_hwnd and prev_hwnd != hwnd:
            _restore_and_focus(prev_hwnd)
        return True, "+".join(k.upper() for k in hk)
    except Exception:
        return False, ""


def _action_label(action: str) -> str:
    return {
        "mute": "Muted microphone",
        "unmute": "Unmuted microphone",
        "toggle_mute": "Toggled microphone mute",
        "camera_on": "Turned camera ON",
        "camera_off": "Turned camera OFF",
        "toggle_camera": "Toggled camera",
        "leave": "Left/ended the call",
        "deafen": "Deafened",
        "undeafen": "Undeafened",
    }.get(action, action)


def _already_label(action: str) -> str:
    return {
        "mute": "Microphone is already muted",
        "unmute": "Microphone is already unmuted",
        "camera_on": "Camera is already ON",
        "camera_off": "Camera is already OFF",
        "deafen": "Already deafened",
        "undeafen": "Already undeafened",
    }.get(action, "Already in that state")


# ── Main execution ───────────────────────────────────────────────────────────

def _perform_status(desktop, target_app: str, mic_apps: list[str], proc_map: dict[int, str]) -> str:
    candidates = _gather_candidate_windows(desktop, target_app, mic_apps, proc_map)
    detected_lines = []

    if mic_apps:
        pretty = ", ".join(APP_SPECS[a]["label"] if a in APP_SPECS else a for a in mic_apps)
        detected_lines.append(f"Microphone currently in use by: {pretty}.")

    for app_key, _exe, title, win in candidates[:6]:
        indicators = _has_active_call_ui(win)
        if indicators:
            label = APP_SPECS[app_key]["label"] if app_key in APP_SPECS else app_key.title()
            detected_lines.append(f"Active call controls found in {label} ('{title}'): {', '.join(indicators)}.")

    if detected_lines:
        return " ".join(detected_lines)
    if candidates:
        names = sorted({APP_SPECS[c[0]]["label"] if c[0] in APP_SPECS else c[0].title() for c in candidates})
        return (
            f"Found open app(s) ({', '.join(names)}), but no active microphone stream or "
            "call controls were visible right now."
        )
    return "No active voice or video call was detected on this PC."


def _perform(action: str, target_app: str) -> str:
    mic_apps = _active_microphone_apps()
    proc_map = _get_process_map()

    try:
        import pythoncom
    except ImportError:
        pythoncom = None

    try:
        from pywinauto import Desktop
    except ImportError:
        return "Active call controller needs pywinauto. Install it with: pip install pywinauto"

    com_inited = False
    try:
        if pythoncom is not None:
            pythoncom.CoInitialize()
            com_inited = True

        desktop = Desktop(backend="uia")

        if action == "status":
            return _perform_status(desktop, target_app, mic_apps, proc_map)

        candidates = _gather_candidate_windows(desktop, target_app, mic_apps, proc_map)
        if not candidates:
            if mic_apps:
                pretty = ", ".join(APP_SPECS[a]["label"] if a in APP_SPECS else a for a in mic_apps)
                return (
                    f"Microphone is active in {pretty}, but no controllable window was found "
                    f"for target '{target_app}'."
                )
            return (
                f"No running call app window was found for '{target_app}' "
                "(checked Discord, WhatsApp, Zoom, Teams, Google Meet, Slack, Telegram, Skype, Webex)."
            )

        # Pass 1: Try background UI Automation without stealing focus.
        for app_key, _exe, title, win in candidates:
            match = _match_action_control(win, action)
            if not match:
                continue
            state_tag, btn_name, ctrl = match
            label = APP_SPECS[app_key]["label"] if app_key in APP_SPECS else title or app_key.title()
            if state_tag == "already":
                return f"{_already_label(action)} in {label} (control: '{btn_name}')."
            ok, method = _invoke_control(ctrl)
            if ok:
                return f"{_action_label(action)} in {label} ({btn_name} via {method})."

        # Pass 2: Focus the top candidate briefly (forces Electron/UWP to expose UIA tree) and re-scan.
        prev_hwnd = _get_foreground_hwnd()
        for app_key, _exe, title, win in candidates[:3]:
            try:
                hwnd = int(win.handle)
            except Exception:
                hwnd = 0
            label = APP_SPECS[app_key]["label"] if app_key in APP_SPECS else title or app_key.title()
            if _restore_and_focus(hwnd):
                match = _match_action_control(win, action)
                if match:
                    state_tag, btn_name, ctrl = match
                    if state_tag == "already":
                        if prev_hwnd and prev_hwnd != hwnd:
                            _restore_and_focus(prev_hwnd)
                        return f"{_already_label(action)} in {label} (control: '{btn_name}')."
                    ok, method = _invoke_control(ctrl)
                    if prev_hwnd and prev_hwnd != hwnd:
                        _restore_and_focus(prev_hwnd)
                    if ok:
                        return f"{_action_label(action)} in {label} ({btn_name} via {method})."
                if prev_hwnd and prev_hwnd != hwnd:
                    _restore_and_focus(prev_hwnd)

        # Pass 3: App-specific keyboard shortcut fallback.
        for app_key, _exe, title, win in candidates[:2]:
            label = APP_SPECS[app_key]["label"] if app_key in APP_SPECS else title or app_key.title()
            ok, hk_str = _send_hotkey_fallback(app_key, win, action)
            if ok:
                return f"{_action_label(action)} in {label} via shortcut {hk_str}."

        found_names = ", ".join(
            sorted({APP_SPECS[c[0]]["label"] if c[0] in APP_SPECS else c[0].title() for c in candidates})
        )
        return (
            f"Detected {found_names}, but could not find a '{action}' control or shortcut. "
            "Make sure the call window is open and visible."
        )
    except Exception as exc:
        return f"Active call controller error ({type(exc).__name__}): {exc}"
    finally:
        if com_inited and pythoncom is not None:
            try:
                pythoncom.CoUninitialize()
            except Exception:
                pass


def run(parameters=None, player=None, **kwargs) -> str:
    params = parameters or {}
    action = _normalize_action(str(params.get("action", "status")))
    target_app = _normalize_app(str(params.get("app", "auto")))
    valid_actions = {
        "mute", "unmute", "toggle_mute",
        "camera_on", "camera_off", "toggle_camera",
        "leave", "deafen", "undeafen", "status",
    }
    if action not in valid_actions:
        return (
            f"Unsupported action '{action}'. Use one of: "
            + ", ".join(sorted(valid_actions))
        )
    result = _perform(action, target_app)
    if player:
        try:
            player.write_log(f"SYS: {result}")
        except Exception:
            pass
    return result
