"""Windows virtual desktop controller plugin for UltraVis/Jarvis.

Examples:
  "Hey UltraVis, switch to desktop 2"
  "Hey UltraVis, change my desktop to Work"

Windows does not publish a stable public API for selecting a desktop by name.
This plugin reads the names Windows stores for virtual desktops and performs the
same Win+Ctrl+Left/Right shortcuts a user would use.  Aliases can be added when
Windows does not expose a particular desktop name on a system.
"""

import ctypes
import asyncio
import json
import os
import re
import subprocess
import time
import urllib.parse
import winreg
from pathlib import Path


PLUGIN = {
    "name": "virtual_desktop_controller",
    "description": (
        "Switch Windows virtual desktops (e.g. 'desktop 2', 'standard desktop', 'gaming desktop') "
        "OR switch focus to an open desktop app window (e.g. 'Discord', 'WhatsApp', 'GitHub Desktop'). "
        "Use switch with desktop_number or desktop_name. Use list to see named desktops detected by Windows. "
        "Use set_alias to save a spoken name for a desktop number."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": "switch (default), list, set_alias, launch_app, or spotify_play",
            },
            "desktop_number": {
                "type": "STRING",
                "description": "Target desktop number, starting with 1",
            },
            "desktop_name": {
                "type": "STRING",
                "description": "Windows desktop name or a saved alias, e.g. Work",
            },
            "alias": {
                "type": "STRING",
                "description": "Name to save when action is set_alias",
            },
            "app": {
                "type": "STRING",
                "description": "App to launch: spotify, chrome, edge, notepad, or a full .exe path",
            },
            "query": {
                "type": "STRING",
                "description": "Song/search query for spotify_play (optional)",
            },
        },
    },
}


VK_CONTROL = 0x11
VK_LWIN = 0x5B
VK_LEFT = 0x25
VK_RIGHT = 0x27
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
MAX_DESKTOPS_TO_REWIND = 12
ALIASES_FILE = Path(__file__).with_name("virtual_desktop_aliases.json")
VDA_DLL = Path(__file__).with_name("VirtualDesktopAccessor.dll")

# Friendly names deliberately map only to local Windows executables.
APP_PATHS = {
    "spotify": [
        Path(os.environ.get("APPDATA", "")) / "Spotify" / "Spotify.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Spotify" / "Spotify.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Spotify" / "Spotify.exe",
    ],
    "notepad": [Path(os.environ.get("WINDIR", r"C:\\Windows")) / "System32" / "notepad.exe"],
    "chrome": [Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "Application" / "chrome.exe",
               Path(os.environ.get("PROGRAMFILES", "")) / "Google" / "Chrome" / "Application" / "chrome.exe",
               Path(os.environ.get("PROGRAMFILES(X86)", "")) / "Google" / "Chrome" / "Application" / "chrome.exe"],
    "discord": [Path(os.environ.get("LOCALAPPDATA", "")) / "Discord" / "Update.exe"],
    "edge": [Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
             Path(os.environ.get("PROGRAMFILES(X86)", "")) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
             Path(os.environ.get("PROGRAMFILES", "")) / "Microsoft" / "Edge" / "Application" / "msedge.exe"],
}
APP_ALIASES = {
    "google": "chrome", "google chrome": "chrome", "chrome browser": "chrome",
    "microsoft edge": "edge", "edge browser": "edge", "spotify music": "spotify",
    "discord app": "discord", "windows notepad": "notepad",
}


def _key_event(key, key_up=False, extended=False):
    """Send one virtual-key event; arrow & Win keys need KEYEVENTF_EXTENDEDKEY on Windows 11."""
    flags = (KEYEVENTF_EXTENDEDKEY if extended else 0) | (KEYEVENTF_KEYUP if key_up else 0)
    ctypes.windll.user32.keybd_event(key, 0, flags, 0)


def _desktop_shortcut(direction):
    """Send Win+Ctrl+Left or Win+Ctrl+Right exactly as a user would."""
    arrow = VK_LEFT if direction == "left" else VK_RIGHT
    _key_event(VK_LWIN, extended=True)
    _key_event(VK_CONTROL)
    time.sleep(0.015)
    _key_event(arrow, extended=True)
    time.sleep(0.02)
    _key_event(arrow, key_up=True, extended=True)
    time.sleep(0.015)
    _key_event(VK_CONTROL, key_up=True)
    _key_event(VK_LWIN, key_up=True, extended=True)
    time.sleep(0.18)


def _load_aliases():
    try:
        data = json.loads(ALIASES_FILE.read_text(encoding="utf-8"))
        return {str(k).casefold(): int(v) for k, v in data.items() if int(v) > 0}
    except (OSError, ValueError, TypeError):
        return {}


def _save_alias(alias, number):
    aliases = _load_aliases()
    aliases[alias.casefold()] = number
    ALIASES_FILE.write_text(json.dumps(aliases, indent=2, sort_keys=True), encoding="utf-8")


def _helper_desktop_names():
    """Ask the optional helper for names in the actual virtual-desktop order."""
    if not VDA_DLL.is_file():
        return {}
    try:
        dll = ctypes.WinDLL(str(VDA_DLL))
        count = dll.GetDesktopCount
        count.restype = ctypes.c_int
        get_name = dll.GetDesktopName
        get_name.argtypes = (ctypes.c_int, ctypes.c_void_p, ctypes.c_size_t)
        get_name.restype = ctypes.c_int
        result = {}
        for index in range(count()):
            buffer = ctypes.create_string_buffer(1024)
            if get_name(index, buffer, len(buffer)) >= 0:
                name = buffer.value.decode("utf-8", errors="replace").strip()
                if name:
                    result[name.casefold()] = index + 1
        return result
    except (AttributeError, OSError):
        return {}


def _windows_desktop_order():
    """Return active virtual desktop GUID strings in exact Windows 10/11 order."""
    import uuid
    root = r"Software\Microsoft\Windows\CurrentVersion\Explorer\VirtualDesktops"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, root) as key:
            raw, _ = winreg.QueryValueEx(key, "VirtualDesktopIDs")
        if isinstance(raw, (bytes, bytearray)) and len(raw) >= 16:
            return [
                "{" + str(uuid.UUID(bytes_le=bytes(raw[i:i + 16]))).upper() + "}"
                for i in range(0, len(raw) - (len(raw) % 16), 16)
            ]
    except OSError:
        pass
    return []


def _windows_desktop_names():
    """Return active named desktops in their exact Windows 10/11 order.

    Windows 11 stores the display name under `Name` (older builds used `DesktopName`),
    and the active desktop order is stored as 16-byte GUIDs in `VirtualDesktopIDs`.
    """
    helper_names = _helper_desktop_names()
    if helper_names:
        return helper_names
    try:
        root = r"Software\Microsoft\Windows\CurrentVersion\Explorer\VirtualDesktops\Desktops"
        names = {}
        order = _windows_desktop_order()
        if order:
            for idx, guid in enumerate(order, start=1):
                try:
                    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, f"{root}\\{guid}") as desktop_key:
                        name = ""
                        for val_name in ("Name", "DesktopName"):
                            try:
                                v, _ = winreg.QueryValueEx(desktop_key, val_name)
                                if str(v).strip():
                                    name = str(v).strip()
                                    break
                            except OSError:
                                continue
                    if name:
                        names[name.casefold()] = idx
                except OSError:
                    continue
            return names

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, root) as desktops_key:
            index = 0
            while True:
                try:
                    guid = winreg.EnumKey(desktops_key, index)
                    index += 1
                except OSError:
                    break
                try:
                    with winreg.OpenKey(desktops_key, guid) as desktop_key:
                        name = ""
                        for val_name in ("Name", "DesktopName"):
                            try:
                                v, _ = winreg.QueryValueEx(desktop_key, val_name)
                                if str(v).strip():
                                    name = str(v).strip()
                                    break
                            except OSError:
                                continue
                    if name:
                        names[name.casefold()] = index
                except OSError:
                    pass
        return names
    except (ImportError, OSError):
        return {}


def _focus_window_by_name(name):
    """Bring an open desktop app window matching `name` (e.g. Discord, WhatsApp, GitHub Desktop) to the front."""
    needle = str(name or "").strip().casefold()
    if not needle:
        return None
    alias_tokens = {
        "discord": ("discord",),
        "whatsapp": ("whatsapp",),
        "github desktop": ("github desktop", "github"),
        "github": ("github desktop", "github"),
        "spotify": ("spotify",),
        "chrome": ("google chrome", "chrome"),
        "edge": ("microsoft edge", "edge"),
        "vscode": ("visual studio code",),
        "vs code": ("visual studio code",),
    }
    tokens = alias_tokens.get(needle, (needle,))
    user32 = ctypes.windll.user32
    SW_RESTORE = 9

    matches = []
    callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def visit(hwnd, _):
        if not user32.IsWindowVisible(hwnd) or user32.GetParent(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        tcf = title.casefold()
        if any(tok in tcf for tok in tokens):
            matches.append((int(hwnd), title))
        return True

    user32.EnumWindows(callback_type(visit), 0)
    if not matches:
        return None

    hwnd, title = matches[0]
    try:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        # Allow SetForegroundWindow reliably from a background thread
        user32.keybd_event(0x12, 0, 0, 0)  # Alt down
        user32.SetForegroundWindow(hwnd)
        user32.keybd_event(0x12, 0, KEYEVENTF_KEYUP, 0)  # Alt up
        return title
    except Exception:
        return None


def _parse_number(value):
    match = re.search(r"\d+", str(value or ""))
    if not match:
        return None
    number = int(match.group())
    return number if number > 0 else None


def _resolve_target(params):
    number = _parse_number(params.get("desktop_number"))
    if number:
        return number, None

    requested_name = str(params.get("desktop_name") or "").strip()
    if not requested_name:
        return None, "Say a desktop number or name, for example 'desktop 2' or 'Work'."

    key = requested_name.casefold()
    aliases = _load_aliases()
    if key in aliases:
        return aliases[key], None
    for a_name, a_num in aliases.items():
        if key in a_name or a_name in key:
            return a_num, None
    windows_names = _windows_desktop_names()
    if key in windows_names:
        return windows_names[key], None
    for d_name, d_num in windows_names.items():
        if key in d_name or d_name in key:
            return d_num, None
    return None, f"No desktop named '{requested_name}' was found. Use action 'list' or save it with set_alias."


def _switch_to(number):
    # There is no supported Windows API to query the active desktop ordinal.
    # Rewind to the first desktop (extra Left presses are harmless), then move
    # right to the requested desktop. This works without extra packages or DLLs.
    for _ in range(MAX_DESKTOPS_TO_REWIND):
        _desktop_shortcut("left")
    for _ in range(number - 1):
        _desktop_shortcut("right")


def _list_desktops():
    aliases = _load_aliases()
    names = _windows_desktop_names()
    visible = [f"{name}: desktop {number}" for name, number in sorted(names.items(), key=lambda item: item[1])]
    saved = [f"{name}: desktop {number}" for name, number in sorted(aliases.items())]
    if not visible and not saved:
        return "No named desktops were detected. You can still say 'desktop 2', or save one with set_alias."
    sections = []
    if visible:
        sections.append("Windows names: " + ", ".join(visible))
    if saved:
        sections.append("Saved aliases: " + ", ".join(saved))
    return ". ".join(sections) + "."


def _vda_move_window(hwnd, desktop_number):
    """Move an HWND using VirtualDesktopAccessor, whose desktop numbers are zero-based."""
    if not VDA_DLL.is_file():
        return False, "VirtualDesktopAccessor.dll is missing beside this plugin."
    try:
        dll = ctypes.WinDLL(str(VDA_DLL))
        move = dll.MoveWindowToDesktopNumber
        move.argtypes = (ctypes.c_void_p, ctypes.c_int)
        move.restype = ctypes.c_int
        get_desktop = dll.GetWindowDesktopNumber
        get_desktop.argtypes = (ctypes.c_void_p,)
        get_desktop.restype = ctypes.c_int
        result = move(ctypes.c_void_p(hwnd), desktop_number - 1)
        if result < 0:
            return False, "The desktop helper rejected the window move."
        actual_desktop = get_desktop(ctypes.c_void_p(hwnd))
        if actual_desktop != desktop_number - 1:
            return False, f"The window remained on desktop {actual_desktop + 1}."
        return True, ""
    except (AttributeError, OSError) as exc:
        return False, f"Could not load the virtual-desktop helper: {exc}"


def _top_level_windows_for_pid(pid):
    """Find visible, top-level window handles belonging to a process."""
    found = []
    user32 = ctypes.windll.user32
    callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def visit(hwnd, _):
        window_pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(window_pid))
        if window_pid.value == pid and user32.IsWindowVisible(hwnd) and not user32.GetParent(hwnd):
            found.append(int(hwnd))
        return True

    user32.EnumWindows(callback_type(visit), 0)
    return found


def _top_level_windows_with_title(text):
    """Fallback for single-instance apps, whose second launch exits immediately."""
    found = []
    needle = text.casefold()
    user32 = ctypes.windll.user32
    callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def visit(hwnd, _):
        length = user32.GetWindowTextLengthW(hwnd)
        title = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, title, length + 1)
        if user32.IsWindowVisible(hwnd) and needle in title.value.casefold() and not user32.GetParent(hwnd):
            found.append(int(hwnd))
        return True

    user32.EnumWindows(callback_type(visit), 0)
    return found


def _find_executable(app):
    requested = str(app or "").strip().strip('"')
    if not requested:
        return None
    direct = Path(requested)
    if direct.is_file() and direct.suffix.lower() == ".exe":
        return direct
    key = APP_ALIASES.get(requested.casefold(), requested.casefold())
    for candidate in APP_PATHS.get(key, []):
        if candidate.is_file():
            return candidate

    # Most traditional Windows programs register their installed executable
    # here, including apps installed only for the signed-in user.
    executable_names = {
        "chrome": ["chrome.exe"], "edge": ["msedge.exe"],
        "spotify": ["spotify.exe"], "discord": ["discord.exe"],
        "notepad": ["notepad.exe"],
    }.get(key, [key if key.endswith(".exe") else key + ".exe"])
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for executable_name in executable_names:
            try:
                registry_path = rf"Software\Microsoft\Windows\CurrentVersion\App Paths\{executable_name}"
                with winreg.OpenKey(root, registry_path) as registry_key:
                    value, _ = winreg.QueryValueEx(registry_key, None)
                # App Paths defaults may include arguments; retain only the EXE.
                match = re.search(r'"([^\"]+\.exe)"|([^\s]+\.exe)', str(value), re.I)
                if match:
                    candidate = Path(match.group(1) or match.group(2))
                    if candidate.is_file():
                        return candidate
            except OSError:
                continue
    return None


def _launch_in_background(app, desktop_number):
    app_key = APP_ALIASES.get(str(app or "").strip().casefold(), str(app or "").strip().casefold())
    exe = _find_executable(app)
    if not VDA_DLL.is_file():
        return ("To open an app on another desktop without switching your screen, put "
                "VirtualDesktopAccessor.dll beside this plugin, then retry.")

    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = 6  # SW_MINIMIZE: prevent a new app from taking focus.
    if exe:
        # Discord's Update.exe requires this argument to start the installed app.
        command = [str(exe)] + (["--processStart", "Discord.exe"] if app_key == "discord" and exe.name.casefold() == "update.exe" else [])
        process = subprocess.Popen(command, startupinfo=startup,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        label = exe.stem
        title_hint = "discord" if app_key == "discord" else exe.stem
    elif app_key == "spotify":
        # Microsoft Store Spotify has no ordinary Spotify.exe path. Launch its
        # registered Windows app entry, then locate and move its window.
        process = subprocess.Popen(
            ["powershell", "-NoProfile", "-Command",
             "Start-Process 'shell:AppsFolder\\SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify'"],
            startupinfo=startup, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        label, title_hint = "Spotify", "spotify"
    else:
        return (f"I could not find {app!r}. Say Google/Chrome, Edge, Spotify, Discord, Notepad, "
                "or provide the full path to its .exe file.")
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        windows = _top_level_windows_for_pid(process.pid)
        if not windows and time.monotonic() + 9 > deadline:
            windows = _top_level_windows_with_title(title_hint)
        if windows:
            moved, reason = _vda_move_window(windows[0], desktop_number)
            if moved:
                # The process started minimized so it could not steal focus on
                # the current desktop. Now that it is on the target desktop,
                # reveal it there without activating it.
                ctypes.windll.user32.ShowWindowAsync(ctypes.c_void_p(windows[0]), 4)  # SW_SHOWNOACTIVATE
                return f"Opened {label} in the background on desktop {desktop_number}."
            return f"{label} started, but could not be moved: {reason}"
        time.sleep(0.15)
    return (f"{label} started, but its window was not ready to move. "
            "If it was already open, close it once and retry.")


async def _spotify_play(query=""):
    """Control Spotify through the Windows global media session; never focus Spotify."""
    from winsdk.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as MediaManager
    manager = await MediaManager.request_async()
    for session in manager.get_sessions():
        if "spotify" in (session.source_app_user_model_id or "").casefold():
            if query:
                clean_q = " ".join(str(query).replace("+", " ").split())
                # Spotify receives the URI without activating its window in this plugin.
                os.startfile("spotify:search:" + urllib.parse.quote(clean_q, safe=""))
                await asyncio.sleep(2.0)
            await session.try_play_async()
            return "Spotify playback started in the background."
    return "Spotify's media session is not ready yet. Wait a moment and ask again."


def run(parameters=None, **kwargs):
    params = parameters or {}
    action = str(params.get("action", "switch")).strip().lower() or "switch"
    try:
        if action == "list":
            return _list_desktops()

        if action == "set_alias":
            alias = str(params.get("alias") or params.get("desktop_name") or "").strip()
            number = _parse_number(params.get("desktop_number"))
            if not alias or not number:
                return "For set_alias, provide alias and desktop_number; for example alias 'work' and desktop_number 2."
            _save_alias(alias, number)
            return f"Saved desktop alias '{alias}' for desktop {number}."

        if action in {"launch_app", "spotify_play"}:
            number, error = _resolve_target(params)
            if error:
                return error
            app = "spotify" if action == "spotify_play" else params.get("app")
            result = _launch_in_background(app, number)
            if action == "spotify_play" and result.startswith("Opened Spotify"):
                # Spotify needs a short moment to register its media session.
                time.sleep(1.5)
                try:
                    playback = asyncio.run(_spotify_play(str(params.get("query") or "").strip()))
                    return result + " " + playback
                except Exception as exc:
                    return result + f" Spotify started, but playback control failed ({type(exc).__name__}): {exc}"
            return result

        if action != "switch":
            return "Unsupported action. Use switch, list, set_alias, launch_app, or spotify_play."

        number, error = _resolve_target(params)
        if error:
            requested_name = str(params.get("desktop_name") or params.get("app") or "").strip()
            if requested_name:
                focused = _focus_window_by_name(requested_name)
                if focused:
                    return f"Switched to '{focused}'."
            return error
        _switch_to(number)
        return f"Switched to desktop {number}."
    except Exception as exc:
        return f"Virtual desktop controller error ({type(exc).__name__}): {exc}"
