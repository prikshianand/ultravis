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
    # Common games whose .exe names differ from their spoken titles
    "red dead redemption 2": ("rdr2.exe", "playrdr2.exe", "rdr2"),
    "red dead 2":   ("rdr2.exe", "playrdr2.exe", "rdr2"),
    "rdr2":         ("rdr2.exe", "playrdr2.exe", "rdr2"),
    "rdr 2":        ("rdr2.exe", "playrdr2.exe", "rdr2"),
    "gta 5":        ("gta5.exe", "playgtav.exe", "gta5"),
    "gta v":        ("gta5.exe", "playgtav.exe", "gta5"),
    "grand theft auto 5": ("gta5.exe", "playgtav.exe", "gta5"),
    "euro truck simulator 2": ("eurotrucks2.exe", "eurotrucks2"),
    "ets2":         ("eurotrucks2.exe", "eurotrucks2"),
    "assetto corsa": ("acs.exe", "assetto corsa"),
    "valorant":     ("valorant-win64-shipping.exe", "valorant.exe", "valorant"),
    "cs2":          ("cs2.exe",),
    "counter strike 2": ("cs2.exe",),
    "fortnite":     ("fortniteclient-win64-shipping.exe", "fortnite"),
    "roblox":       ("robloxplayerbeta.exe", "roblox"),
    "epic games":   ("epicgameslauncher.exe", "epicgameslauncher"),
    "american truck simulator": ("amtrucks.exe", "amtrucks"),
    "ats":          ("amtrucks.exe", "amtrucks"),
    "minecraft":    ("javaw.exe", "minecraft.windows.exe", "minecraftlauncher.exe", "minecraft"),
    "pubg":         ("tslgame.exe", "pubg"),
    "forza":        ("forzahorizon5.exe", "forzahorizon4.exe", "forzahorizon"),
    "cyberpunk":    ("cyberpunk2077.exe", "cyberpunk"),
    "elden ring":   ("eldenring.exe", "eldenring"),
    "witcher 3":    ("witcher3.exe", "witcher"),
    "god of war":   ("gow.exe", "gowr.exe", "god of war"),
    "spiderman":    ("spider-man.exe", "spiderman"),
    "spider-man":   ("spider-man.exe", "spiderman"),
    "fifa":         ("fifa23.exe", "fc24.exe", "fc25.exe", "fifa"),
    "fc 24":        ("fc24.exe",),
    "fc 25":        ("fc25.exe",),
    "beamng":       ("beamng.drive.x64.exe", "beamng.drive.exe", "beamng"),
    "call of duty": ("cod.exe", "modernwarfare.exe", "warzone"),
    "warzone":      ("cod.exe", "warzone"),
    "rocket league": ("rocketleague.exe", "rocketleague"),
    "apex legends": ("r5apex.exe", "apex"),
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


def _find_pids_by_window_title(target: str) -> set[int]:
    """On Windows, find PIDs of any visible window whose title matches `target`.

    Handles games and apps whose executable names don't match their spoken title
    (e.g. 'Red Dead Redemption 2' -> RDR2.exe).
    """
    pids: set[int] = set()
    if _OS != "Windows":
        return pids
    needle = (target or "").strip().lower()
    if not needle:
        return pids
    tokens = [t for t in needle.split() if len(t) >= 2]
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32

        @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
        def _enum_cb(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            wlow = (buf.value or "").strip().lower()
            if not wlow:
                return True
            if needle in wlow or (tokens and all(t in wlow for t in tokens)):
                pid = wintypes.DWORD(0)
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if pid.value > 4:
                    pids.add(int(pid.value))
            return True

        user32.EnumWindows(_enum_cb, 0)
    except Exception:
        pass
    return pids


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

    # Fallback: match by visible window title on Windows (catches any game/app
    # whose executable name is abbreviated, e.g. RDR2.exe for "Red Dead Redemption 2")
    if not matched and _OS == "Windows":
        for pid in _find_pids_by_window_title(target):
            if pid in seen_pids:
                continue
            try:
                proc = psutil.Process(pid)
                pname = (proc.name() or "").strip().lower()
                if pname in ("explorer.exe", "csrss.exe", "wininit.exe", "services.exe", "lsass.exe", "python.exe", "pythonw.exe"):
                    continue
                matched.append(proc)
                seen_pids.add(pid)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue

    # Fallback: match by executable path folder (catches games installed in named folders,
    # e.g. C:\Games\Euro Truck Simulator 2\bin\win_x64\eurotrucks2.exe or any unknown game)
    if not matched:
        path_tokens = [t for t in low_target.split() if len(t) >= 3]
        for proc in psutil.process_iter(["pid", "name", "exe"]):
            try:
                pid = int(proc.info["pid"])
                if pid in seen_pids or pid <= 4:
                    continue
                pname = (proc.info.get("name") or "").strip().lower()
                if not pname or pname in (
                    "explorer.exe", "csrss.exe", "wininit.exe", "services.exe",
                    "lsass.exe", "python.exe", "pythonw.exe", "svchost.exe",
                    "ultravis.exe", "spidervis.exe",
                ):
                    continue
                exe_path = (proc.info.get("exe") or "").strip().lower()
                if not exe_path:
                    continue
                if low_target in exe_path or (len(path_tokens) >= 2 and all(t in exe_path for t in path_tokens)):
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
        "Close a specific application or game by name (e.g. 'Red Dead Redemption 2', 'GTA 5', "
        "'Spotify', 'Discord', 'Chrome', 'Notepad') in the background by ending its process — "
        "NEVER touches or closes the user's currently active tab or window, and NEVER opens another app. "
        "ALWAYS use this tool when the user asks to close a named app or game."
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
