"""Accept incoming Discord calls without switching desktop or stealing focus.

This plugin uses Windows UI Automation's Invoke pattern.  It does not send mouse
clicks or foreground Discord, so it can work while the user is on another app or
virtual desktop.  Discord must already be running and showing an incoming-call
control accessible to Windows.
"""

import re
import csv
import subprocess
import time


PLUGIN = {
    "name": "discord_call_acceptor",
    "description": (
        "Accept an incoming Discord voice or video call without switching the "
        "foreground app or virtual desktop. Say accept Discord call."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": "accept (default) or status",
            },
        },
    },
}


# Discord wording changes between versions and call types. These patterns are
# deliberately strict enough that we never invoke a generic button such as Send.
ACCEPT_LABELS = re.compile(r"^(accept(\s+(call|voice call|video call))?|join(\s+(call|voice call|video call))?)$", re.I)


def _discord_running():
    return bool(_discord_pids())


def _discord_pids():
    try:
        output = subprocess.check_output(
            ["tasklist", "/FO", "CSV", "/NH", "/FI", "IMAGENAME eq Discord.exe"],
            stderr=subprocess.DEVNULL,
            text=True,
        )
        return {
            int(row[1]) for row in csv.reader(output.splitlines())
            if len(row) > 1 and row[0].casefold() == "discord.exe"
        }
    except Exception:
        return set()


def _find_accept_button(auto):
    """Find an enabled Discord call-accept control, never activating its window."""
    desktop = auto.GetRootControl()
    discord_pids = _discord_pids()
    candidates = []
    # Search all visible Discord windows. UI Automation reaches windows located
    # on another Windows virtual desktop without bringing them to the foreground.
    for window in desktop.GetChildren():
        if window.ProcessId not in discord_pids:
            continue
        try:
            for control in window.GetDescendants(maxDepth=12):
                label = (control.Name or "").strip()
                if (
                    control.ControlTypeName == "ButtonControl"
                    and control.IsEnabled
                    and ACCEPT_LABELS.fullmatch(label)
                ):
                    candidates.append(control)
        except Exception:
            # A window can vanish while Discord redraws its incoming-call UI.
            continue
    return candidates[0] if candidates else None


def _accept():
    if not _discord_running():
        return "Discord is not running. Open and sign in to Discord first."
    try:
        import uiautomation as auto
    except ImportError:
        return "The Discord call plugin needs Windows UI Automation. Install it with: pip install uiautomation"

    try:
        auto.SetGlobalSearchTimeout(1)
        # Discord sometimes needs a moment to expose the incoming-call button.
        for _ in range(3):
            button = _find_accept_button(auto)
            if button:
                # InvokePattern activates the control without a mouse click,
                # foreground-window change, or virtual-desktop switch.
                button.GetInvokePattern().Invoke()
                return "Accepted the incoming Discord call in the background."
            time.sleep(0.35)
        return (
            "No incoming Discord call was found. Keep Discord running and make "
            "sure its incoming-call window or notification is visible."
        )
    except Exception as exc:
        return f"Discord call acceptor error ({type(exc).__name__}): {exc}"


def run(parameters=None, **kwargs):
    params = parameters or {}
    action = str(params.get("action", "accept")).strip().casefold() or "accept"
    if action == "status":
        return "Discord is running." if _discord_running() else "Discord is not running."
    if action != "accept":
        return "Unsupported action. Use accept or status."
    return _accept()
