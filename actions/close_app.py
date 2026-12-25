"""
actions/close_app.py — Close a specific application by name without touching the active tab/window.

Fixes the bug where "close spotify" (or any other app) pressed Alt+F4 on whatever
window happened to be in the foreground instead of closing the target app.
"""
from __future__ import annotations

import platform
import subprocess

import psutil

_OS = platform.system()
_WIN_HIDE = {"creationflags": subprocess.CREATE_NO_WINDOW} if _OS == "Windows" else {}

# Friendly app name -> likely executable / process substrings (lowercase)
_APP_ALIASES: dict[str, tuple[str, ...]] = {
    "spotify":      ("spotify.exe", "spotify"),
    "discord":      ("discord.exe", "discord"),
    "chrome":       ("chrome.exe", "google chrome"),
    "google chrome":("chrome.exe", "google chrome"),
    "edge":         ("msedge.exe", "microsoft edge"),
    "microsoft edge": ("msedge.exe", "microsoft edge"),
    "firefox":      ("firefox.exe", "firefox"),
    "brave":        ("brave.exe", "brave"),
    "opera":        ("opera.exe", "opera"),
    "whatsapp":     ("whatsapp.exe", "whatsapp"),
    "telegram":     ("telegram.exe", "telegram"),
    "vscode":       ("code.exe", "code"),
    "vs code":      ("code.exe", "code"),
    "visual studio code": ("code.exe", "code"),
    "notepad":      ("notepad.exe", "notepad"),
    "calculator":   ("calculatorapp.exe", "calc.exe", "calculator"),
    "calc":         ("calculatorapp.exe", "calc.exe", "calculator"),
    "vlc":          ("vlc.exe", "vlc"),
    "steam":        ("steam.exe", "steam"),
    "obs":          ("obs64.exe", "obs32.exe", "obs"),
    "teams":        ("ms-teams.exe", "teams.exe", "teams"),
    "zoom":         ("zoom.exe", "zoom"),
    "slack":        ("slack.exe", "slack"),
    "word":         ("winword.exe", "word"),
    "excel":        ("excel.exe", "excel"),
    "powerpoint":   ("powerpnt.exe", "powerpoint"),
    "explorer":     ("explorer.exe",),
    "file explorer":("explorer.exe",),
    "settings":     ("systemsettings.exe", "settings"),
    "task manager": ("taskmgr.exe",),
    "paint":        ("mspaint.exe", "paint"),
    "terminal":     ("windowsterminal.exe", "wt.exe", "cmd.exe", "powershell.exe"),
    "powershell":   ("powershell.exe", "pwsh.exe"),
    "cmd":          ("cmd.exe",),
}


def _candidate_tokens(app_name: str) -> tuple[str, ...]:
    low = (app_name or "").strip().lower()
    if not low:
        return ()
    if low in _APP_ALIASES:
        return _APP_ALIASES[low]
    # Check partial alias match (e.g. "close spotify app" -> "spotify")
    for alias, toks in _APP_ALIASES.items():
        if alias in low or low in alias:
            return toks
    compact = low.replace(" ", "")
    out = [low]
    if compact != low:
        out.append(compact)
    if _OS == "Windows" and not compact.endswith(".exe"):
        out.append(f"{compact}.exe")
    return tuple(dict.fromkeys(out))


def close_app_by_name(app_name: str) -> str:
    """Terminate all processes belonging to `app_name` cleanly without pressing Alt+F4."""
    target = (app_name or "").strip()
    if not target:
        return "Please specify which app to close (e.g. 'Spotify', 'Discord', 'Chrome')."

    low_target = target.lower()
    # Safety: never kill the assistant itself via generic match
    if any(k in low_target for k in ("ultravis", "spidervis", "jarvis")):
        return "Use shutdown_jarvis to close ULTRAVIS."

    # Never blindly kill explorer.exe (that removes the Windows taskbar/desktop)
    if low_target in ("explorer", "file explorer"):
        return "Closing File Explorer windows directly by process would restart the taskbar; please close that window manually."

    tokens = _candidate_tokens(target)
    matched: list[psutil.Process] = []
    seen_pids: set[int] = set()

    for proc in psutil.process_iter(["pid", "name"]):
        try:
            pid = int(proc.info["pid"])
            if pid in seen_pids or pid <= 4:
                continue
            pname = (proc.info.get("name") or "").strip().lower()
            if not pname:
                continue
            # Never kill python/ultravis or explorer accidentally
            if pname in ("explorer.exe", "csrss.exe", "wininit.exe", "services.exe", "lsass.exe"):
                continue
            if any(pname == t or pname == f"{t}.exe" or (len(t) >= 4 and t in pname) for t in tokens):
                matched.append(proc)
                seen_pids.add(pid)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    # On macOS, try graceful quit first
    if not matched and _OS == "Darwin":
        try:
            r = subprocess.run(
                ["osascript", "-e", f'tell application "{target}" to quit'],
                capture_output=True, text=True, timeout=5,
            )
            if r.returncode == 0:
                return f"Closed {target}."
        except Exception:
            pass

    if not matched:
        return f"Could not find a running app matching '{target}'. Nothing else was closed."

    # Try graceful terminate first, then force-kill any stubborn leftovers
    closed_names: set[str] = set()
    for p in matched:
        try:
            closed_names.add(p.name())
            p.terminate()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    _gone, alive = psutil.wait_procs(matched, timeout=2.0)
    for p in alive:
        try:
            p.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue

    if _OS == "Windows" and alive:
        for exe in sorted(closed_names):
            if exe.lower().endswith(".exe"):
                try:
                    subprocess.run(
                        ["taskkill", "/F", "/IM", exe, "/T"],
                        capture_output=True, timeout=5, **_WIN_HIDE,
                    )
                except Exception:
                    pass

    return f"Closed {target} ({len(matched)} process(es)) without touching your active tab or window."


def close_app_action(
    parameters: dict = None,
    response=None,
    player=None,
    session_memory=None,
) -> str:
    params = parameters or {}
    app_name = str(params.get("app_name") or params.get("name") or params.get("value") or "").strip()
    if player:
        player.write_log(f"[CloseApp] {app_name}")
    result = close_app_by_name(app_name)
    print(f"[CloseApp] {result}")
    return result


TOOL = {
    "name": "close_app",
    "description": (
        "Close a specific application by name (e.g. 'Spotify', 'Discord', 'Chrome', 'Notepad') "
        "in the background by ending its process — NEVER touches or closes the user's currently active tab or window. "
        "ALWAYS use this tool when the user asks to close a named app."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "app_name": {
                "type": "STRING",
                "description": "The name of the application to close (e.g. 'Spotify', 'Discord', 'Chrome').",
            }
        },
        "required": ["app_name"],
    },
    "handler": close_app_action,
}
