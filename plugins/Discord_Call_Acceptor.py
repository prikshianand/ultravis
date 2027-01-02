"""Accept or decline incoming Discord calls in the background without stealing focus.

Uses Windows UI Automation via pywinauto (with InvokePattern and
LegacyIAccessible.DoDefaultAction fallback) so it works without switching
your browser, active tab, foreground app, or virtual desktop.

After invoking the button, this plugin verifies that the incoming-call control
actually disappeared before reporting success — so it will never claim a call
was accepted while it is still ringing.
"""

from __future__ import annotations

import csv
import re
import subprocess
import time


PLUGIN = {
    "name": "discord_call_acceptor",
    "description": (
        "Accept or decline an INCOMING ringing Discord voice or video call in the background "
        "WITHOUT switching the browser, active tab, foreground window, or virtual desktop. "
        "Trigger phrases: 'accept Discord call', 'answer Discord call', 'pick up Discord call', "
        "'decline Discord call', 'reject Discord call'. "
        "For an ONGOING call or VC (mute, unmute, turn camera on/off, deafen, leave/end/cut VC), "
        "use active_call_controller instead. "
        "NEVER use browser_control or switch windows/tabs to answer a call. "
        "Only tell the user the call was accepted if this tool explicitly reports success."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": "accept (default) | decline | status",
            },
        },
    },
}


# Strict patterns so we never accidentally invoke unrelated buttons (e.g. Send / Join Server).
ACCEPT_LABELS = re.compile(
    r"^(accept(\s+(call|voice\s+call|video\s+call))?"
    r"|answer(\s+(call|voice\s+call|video\s+call))?"
    r"|join(\s+(call|voice|voice\s+call|video\s+call))?"
    r"|pick\s*up(\s+call)?)$",
    re.I,
)

DECLINE_LABELS = re.compile(
    r"^(decline(\s+(call|voice\s+call|video\s+call))?"
    r"|reject(\s+(call|voice\s+call|video\s+call))?"
    r"|ignore(\s+call)?|dismiss)$",
    re.I,
)

DISCORD_EXE_NAMES = {"discord.exe", "discordcanary.exe", "discordptb.exe"}
BROWSER_EXE_NAMES = {
    "chrome.exe", "msedge.exe", "brave.exe",
    "firefox.exe", "opera.exe", "opera_gx.exe", "vivaldi.exe",
}
TOAST_EXE_NAMES = {
    "shellexperiencehost.exe", "startmenuexperiencehost.exe",
    "searchhost.exe", "explorer.exe",
}


def _get_pids_by_name(names: set[str]) -> set[int]:
    pids: set[int] = set()
    try:
        output = subprocess.check_output(
            ["tasklist", "/FO", "CSV", "/NH"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
        )
        target = {n.casefold() for n in names}
        for row in csv.reader(output.splitlines()):
            if len(row) > 1 and row[0].casefold() in target:
                try:
                    pids.add(int(row[1]))
                except ValueError:
                    pass
    except Exception:
        pass
    return pids


def _discord_running() -> bool:
    return bool(_get_pids_by_name(DISCORD_EXE_NAMES))


def _window_text_contains(win, keyword: str) -> bool:
    try:
        title = (win.window_text() or "").casefold()
        if keyword in title:
            return True
    except Exception:
        pass
    return False


def _candidate_windows(desktop, discord_pids: set[int], browser_pids: set[int], toast_pids: set[int]):
    """Yield (source_tag, window) for Discord app, Windows toasts, and Discord browser windows."""
    try:
        windows = desktop.windows(top_level_only=True, visible_only=False)
    except Exception:
        windows = []

    discord_wins = []
    toast_wins = []
    browser_wins = []

    for win in windows:
        try:
            pid = win.process_id()
            title = (win.window_text() or "").strip()
            title_cf = title.casefold()
        except Exception:
            continue

        if pid in discord_pids:
            discord_wins.append(("desktop", win))
        elif pid in toast_pids and (
            "notification" in title_cf or "discord" in title_cf
        ):
            toast_wins.append(("toast", win))
        elif pid in browser_pids and "discord" in title_cf:
            browser_wins.append(("browser", win))

    # Prefer desktop app → toast notification → browser window showing Discord
    yield from discord_wins
    yield from toast_wins
    yield from browser_wins


def _is_toast_for_app(win, keyword: str) -> bool:
    """Confirm a generic Windows toast popup actually belongs to Discord."""
    if _window_text_contains(win, keyword):
        return True
    try:
        for txt in win.descendants(control_type="Text"):
            if keyword in (txt.window_text() or "").casefold():
                return True
    except Exception:
        pass
    return False


def _find_call_buttons(desktop, label_re: re.Pattern, discord_pids: set[int],
                       browser_pids: set[int], toast_pids: set[int]):
    """Find enabled matching Button controls without activating any window."""
    matches = []
    for source, win in _candidate_windows(desktop, discord_pids, browser_pids, toast_pids):
        if source == "toast" and not _is_toast_for_app(win, "discord"):
            continue
        try:
            buttons = win.descendants(control_type="Button")
        except Exception:
            continue
        for btn in buttons:
            try:
                if not btn.is_enabled():
                    continue
                name = (btn.window_text() or "").strip()
                if not name:
                    try:
                        name = (btn.element_info.name or "").strip()
                    except Exception:
                        pass
                if label_re.fullmatch(name):
                    matches.append((source, name, btn))
            except Exception:
                continue
        if matches:
            return matches
    return matches


def _button_still_active(btn) -> bool:
    """Return True if the call-accept button still exists and is enabled."""
    try:
        return bool(btn.exists(timeout=0.1) and btn.is_enabled())
    except Exception:
        return False


def _invoke_background(btn) -> tuple[bool, str]:
    """Trigger a button in the background using InvokePattern then LegacyIAccessible."""
    methods_tried = []

    # Method 1: Standard UIA InvokePattern
    try:
        btn.invoke()
        methods_tried.append("invoke")
        time.sleep(0.45)
        if not _button_still_active(btn):
            return True, "InvokePattern"
    except Exception:
        pass

    # Method 2: LegacyIAccessiblePattern.DoDefaultAction (often works better in Electron/Chromium)
    try:
        legacy = btn.iface_legacy_iaccessible
        if legacy is not None:
            legacy.DoDefaultAction()
            methods_tried.append("legacy_default_action")
            time.sleep(0.45)
            if not _button_still_active(btn):
                return True, "LegacyIAccessible"
    except Exception:
        pass

    if methods_tried:
        return False, f"triggered via {'+'.join(methods_tried)}, but the button is still active"
    return False, "no background UI Automation invoke pattern was available on the button"


def _perform(action: str) -> str:
    label_re = ACCEPT_LABELS if action == "accept" else DECLINE_LABELS
    verb = "Accepted" if action == "accept" else "Declined"

    discord_pids = _get_pids_by_name(DISCORD_EXE_NAMES)
    browser_pids = _get_pids_by_name(BROWSER_EXE_NAMES)
    toast_pids = _get_pids_by_name(TOAST_EXE_NAMES)

    if not discord_pids and not browser_pids:
        return "Discord is not running and no browser is open."

    try:
        import pythoncom
    except ImportError:
        pythoncom = None

    try:
        from pywinauto import Desktop
    except ImportError:
        return (
            "Discord call acceptor needs pywinauto. "
            "Install it with: pip install pywinauto"
        )

    com_inited = False
    try:
        if pythoncom is not None:
            pythoncom.CoInitialize()
            com_inited = True

        desktop = Desktop(backend="uia")

        # Retry briefly while Discord finishes rendering the incoming-call UI.
        last_detail = ""
        for _ in range(3):
            matches = _find_call_buttons(desktop, label_re, discord_pids, browser_pids, toast_pids)
            if matches:
                source, name, btn = matches[0]
                ok, method = _invoke_background(btn)
                if ok:
                    return (
                        f"{verb} the incoming Discord call ({source}: '{name}' via {method}) "
                        f"without switching your window or tab."
                    )
                # Double-check whether the call button disappeared on re-scan
                recheck = _find_call_buttons(desktop, label_re, discord_pids, browser_pids, toast_pids)
                if not recheck:
                    return (
                        f"{verb} the incoming Discord call ({source}: '{name}') "
                        f"without switching your window or tab."
                    )
                last_detail = method
            time.sleep(0.35)

        if last_detail:
            return (
                f"FAILED: Found the Discord call button, {last_detail}. "
                f"The call may still be ringing — I did NOT switch your window or tab."
            )

        if not discord_pids:
            return (
                "No incoming Discord call button was found in any open Discord browser tab "
                "or notification, and the Discord desktop app is not running."
            )

        return (
            "No incoming Discord call button was found in Discord, notifications, "
            "or browser windows. Make sure a call is currently ringing."
        )
    except Exception as exc:
        return f"Discord call acceptor error ({type(exc).__name__}): {exc}"
    finally:
        if com_inited and pythoncom is not None:
            try:
                pythoncom.CoUninitialize()
            except Exception:
                pass


def run(parameters=None, player=None, **kwargs) -> str:
    params = parameters or {}
    action = str(params.get("action", "accept")).strip().casefold() or "accept"
    if action == "status":
        return "Discord is running." if _discord_running() else "Discord is not running."
    if action in ("reject", "ignore", "dismiss"):
        action = "decline"
    if action not in ("accept", "decline"):
        return "Unsupported action. Use accept, decline, or status."
    result = _perform(action)
    if player:
        try:
            player.write_log(f"SYS: {result}")
        except Exception:
            pass
    return result
