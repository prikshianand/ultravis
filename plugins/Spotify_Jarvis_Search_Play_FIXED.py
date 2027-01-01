import asyncio
import json
import os
import re
import subprocess
import time
import urllib.parse
import urllib.request

from plugins import _media_history

PLUGIN = {
    "name": "spotify_controller",
    "description": (
        "Spotify and Windows media controller. Searches in the Spotify desktop app and plays the top result "
        "in the BACKGROUND without switching browser tabs, foreground apps, or stealing focus. "
        "Also controls pause/play/next/previous/shuffle/loop/volume, and reports the currently playing song "
        "('now_playing'), the previously played song ('previous_song'), or recent song history ('history'). "
        "NEVER use browser_control or switch tabs/windows to play a song on Spotify."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": (
                    "One of: play_query, pause, play, play-pause, next, previous, shuffle, loop, "
                    "volume, now_playing, previous_song, history"
                ),
            },
            "query": {"type": "STRING", "description": "Song title; include artist for accurate matching, e.g. 'Blinding Lights The Weeknd'"},
            "content_type": {"type": "STRING", "description": "track (default), playlist, album, artist"},
            "value": {"type": "STRING", "description": "volume 0-100; shuffle on/off/toggle; loop none/track/playlist"}
        },
        "required": ["action"]
    }
}

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}


def _is_spotify_running():
    try:
        out = subprocess.check_output(["tasklist", "/FI", "IMAGENAME eq Spotify.exe"],
                                     stderr=subprocess.DEVNULL, text=True)
        return "Spotify.exe" in out
    except Exception:
        return False


def _find_spotify_exe() -> str | None:
    local = os.environ.get("LOCALAPPDATA", "")
    roaming = os.environ.get("APPDATA", "")
    for exe in (
        os.path.join(roaming, "Spotify", "Spotify.exe"),
        os.path.join(local, "Programs", "Spotify", "Spotify.exe"),
        os.path.join(local, "Spotify", "Spotify.exe"),
    ):
        if os.path.isfile(exe):
            return exe
    return None


def _ensure_spotify_running():
    """Start only the Spotify Windows executable minimized/inactive; never steal focus."""
    if _is_spotify_running():
        return True
    exe = _find_spotify_exe()
    if exe:
        try:
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 7  # SW_SHOWMINNOACTIVE — start without activating/switching tabs
            subprocess.Popen(
                [exe, "--minimized"],
                startupinfo=si,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            for _ in range(30):
                time.sleep(.5)
                if _is_spotify_running():
                    return True
        except Exception:
            pass
    # Store app: launch its Start-menu app entry minimized/inactive.
    try:
        subprocess.Popen(
            ["powershell", "-NoProfile", "-Command",
             "Start-Process -WindowStyle Minimized 'shell:AppsFolder\\SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify'"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        for _ in range(30):
            time.sleep(.5)
            if _is_spotify_running():
                return True
    except Exception:
        pass
    return False


def _request(url, timeout=8):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return response.read().decode("utf-8", errors="replace")


def _spotify_pids() -> set[int]:
    import csv
    pids: set[int] = set()
    try:
        out = subprocess.check_output(
            ["tasklist", "/FO", "CSV", "/NH", "/FI", "IMAGENAME eq Spotify.exe"],
            stderr=subprocess.DEVNULL, text=True, timeout=5,
        )
        for row in csv.reader(out.splitlines()):
            if len(row) > 1 and row[0].casefold() == "spotify.exe":
                try:
                    pids.add(int(row[1]))
                except ValueError:
                    pass
    except Exception:
        pass
    return pids


def _get_spotify_window(desktop):
    pids = _spotify_pids()
    if not pids:
        return None
    try:
        windows = desktop.windows(top_level_only=True, visible_only=False)
    except Exception:
        return None
    best = None
    best_area = 0
    for w in windows:
        try:
            if w.process_id() not in pids:
                continue
            r = w.rectangle()
            area = max(0, r.width()) * max(0, r.height())
            if area > best_area:
                best = w
                best_area = area
        except Exception:
            continue
    return best


def _invoke_btn_background(btn) -> bool:
    """Invoke a Spotify UIA button without moving the mouse or stealing focus."""
    try:
        btn.invoke()
        return True
    except Exception:
        pass
    try:
        legacy = btn.iface_legacy_iaccessible
        if legacy is not None:
            legacy.DoDefaultAction()
            return True
    except Exception:
        pass
    return False


def _set_value_background(edit_ctrl, text: str) -> bool:
    """Set Spotify search input value via UIA ValuePattern (no focus steal)."""
    try:
        vp = edit_ctrl.iface_value
        if vp is not None:
            vp.SetValue(text)
            return True
    except Exception:
        pass
    try:
        edit_ctrl.set_edit_text(text)
        return True
    except Exception:
        pass
    return False


def _find_search_edit(win):
    try:
        edits = win.descendants(control_type="Edit")
    except Exception:
        return None
    for ed in edits:
        try:
            name = (ed.window_text() or "").casefold()
            aid = (ed.element_info.automation_id or "").casefold()
            if "search" in name or "what do you want to play" in name or "search" in aid:
                return ed
        except Exception:
            continue
    return edits[0] if edits else None


def _is_generic_transport_play(label_cf: str) -> bool:
    """Exclude bottom-bar transport controls like 'Play' / 'Pause' / 'Previous'."""
    return label_cf in ("play", "pause", "play/pause", "resume", "previous", "next")


def _find_result_play_button(win, query: str):
    """Find the best Play button matching the query in Spotify search results."""
    tokens = [t for t in re.findall(r"[a-z0-9]+", query.casefold()) if len(t) >= 2]
    try:
        buttons = win.descendants(control_type="Button")
    except Exception:
        return None

    scored = []
    for btn in buttons:
        try:
            if not btn.is_enabled():
                continue
            label = (btn.window_text() or "").strip()
            if not label:
                try:
                    label = (btn.element_info.name or "").strip()
                except Exception:
                    pass
            lcf = label.casefold()
            if not lcf.startswith("play") or _is_generic_transport_play(lcf):
                continue
            # Prefer buttons whose label mentions query words (e.g. "Play Kali Hoodie by Bohemia")
            score = sum(1 for t in tokens if t in lcf)
            if "top result" in lcf:
                score += 2
            scored.append((score, len(label), label, btn))
        except Exception:
            continue

    if not scored:
        return None
    scored.sort(key=lambda item: (item[0], -item[1]), reverse=True)
    return scored[0][2], scored[0][3]


def _restore_foreground(hwnd: int):
    if not hwnd:
        return
    try:
        import ctypes
        user32 = ctypes.windll.user32
        if user32.GetForegroundWindow() != hwnd:
            user32.SetForegroundWindow(hwnd)
    except Exception:
        pass


def _clean_spotify_query(query: str) -> str:
    """Normalize search text so 'Kali+Hoody' or extra whitespace always becomes 'Kali Hoody'."""
    return " ".join(re.sub(r"[+]+", " ", str(query or "")).split())


def _navigate_spotify_search_bg(query: str, prev_hwnd: int):
    """Ask Spotify to open a search view via --uri without keeping focus away from user's tab."""
    exe = _find_spotify_exe()
    clean_q = _clean_spotify_query(query)
    uri = f"spotify:search:{urllib.parse.quote(clean_q, safe='')}"
    try:
        if exe:
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 7  # SW_SHOWMINNOACTIVE
            subprocess.Popen(
                [exe, f"--uri={uri}"],
                startupinfo=si,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        else:
            os.startfile(uri)
    except Exception:
        pass
    # Immediately guard the user's active window/tab so Spotify doesn't steal focus
    for _ in range(6):
        time.sleep(0.12)
        _restore_foreground(prev_hwnd)


def _spotify_search_and_play(query):
    """
    Search and play in Spotify desktop app completely in the BACKGROUND:
      - Never calls win.activate() or win.restore()
      - Never uses pyautogui keyboard shortcuts or mouse clicks
      - Never switches your browser or active tab
    """
    import ctypes
    user32 = ctypes.windll.user32
    prev_hwnd = user32.GetForegroundWindow()

    if not _ensure_spotify_running():
        return "Spotify Windows app could not be launched. Open the Spotify app once and retry."
    _restore_foreground(prev_hwnd)

    try:
        import pythoncom
    except ImportError:
        pythoncom = None

    try:
        from pywinauto import Desktop
    except ImportError:
        return "Spotify background playback requires pywinauto. Install it with: pip install pywinauto"

    com_inited = False
    try:
        if pythoncom is not None:
            pythoncom.CoInitialize()
            com_inited = True

        desktop = Desktop(backend="uia")
        win = _get_spotify_window(desktop)

        used_bg_value = False
        if win is not None:
            search_edit = _find_search_edit(win)
            if search_edit is not None and _set_value_background(search_edit, query):
                used_bg_value = True

        # Fallback: trigger spotify:search:<query> while restoring user's foreground window
        if not used_bg_value:
            _navigate_spotify_search_bg(query, prev_hwnd)
            win = _get_spotify_window(desktop)

        # Wait briefly and poll for the matching Play button in the background
        played_label = None
        for _ in range(10):
            time.sleep(0.45)
            _restore_foreground(prev_hwnd)
            win = win or _get_spotify_window(desktop)
            if win is None:
                continue
            found = _find_result_play_button(win, query)
            if found:
                label, btn = found
                if _invoke_btn_background(btn):
                    played_label = label
                    break

        _restore_foreground(prev_hwnd)
        time.sleep(0.9)

        if played_label:
            try:
                status = _media_history.format_now_playing(prefer_spotify=True)
                return f"Playing '{query}' on Spotify in the background ({played_label}) without switching your tab. {status}"
            except Exception:
                return f"Playing '{query}' on Spotify in the background ({played_label}) without switching your tab."

        # If Spotify opened the search page in background but didn't expose a Play button label yet,
        # report honestly instead of claiming playback started.
        return (
            f"Searched '{query}' in Spotify in the background without switching your tab, "
            f"but could not find a background Play button to start it automatically."
        )
    except Exception as exc:
        _restore_foreground(prev_hwnd)
        return f"Spotify background play error ({type(exc).__name__}): {exc}"
    finally:
        if com_inited and pythoncom is not None:
            try:
                pythoncom.CoUninitialize()
            except Exception:
                pass


async def _find_spotify_session():
    MediaManager, _ = _media_history._import_smtc()
    if MediaManager is None:
        return None
    manager = await MediaManager.request_async()
    sessions = manager.get_sessions()
    for session in sessions:
        app_id = (session.source_app_user_model_id or "").lower()
        if "spotify" in app_id:
            return session
    return None


async def _smtc_spotify_control(action, value=""):
    session = await _find_spotify_session()
    if not session:
        return "Spotify media session not found. Start playback in Spotify once, then retry."

    if action == "play":
        await session.try_play_async(); return "Resumed Spotify."
    if action == "pause":
        await session.try_pause_async(); return "Paused Spotify."
    if action == "play-pause":
        await session.try_toggle_play_pause_async(); return "Toggled Spotify playback."
    if action == "next":
        await session.try_skip_next_async()
        await asyncio.sleep(0.35)
        props = await session.try_get_media_properties_async()
        if props and props.title and not _media_history.is_ad_or_placeholder(props.title, props.artist or ""):
            _media_history.record_song(props.title, props.artist or "", props.album_title or "", "Spotify", "PLAYING")
            artist = f" by {props.artist}" if props.artist else ""
            return f"Skipped to next track: '{props.title}'{artist}."
        return "Skipped to next track."
    if action == "previous":
        await session.try_skip_previous_async()
        await asyncio.sleep(0.35)
        props = await session.try_get_media_properties_async()
        if props and props.title and not _media_history.is_ad_or_placeholder(props.title, props.artist or ""):
            _media_history.record_song(props.title, props.artist or "", props.album_title or "", "Spotify", "PLAYING")
            artist = f" by {props.artist}" if props.artist else ""
            return f"Went to previous track: '{props.title}'{artist}."
        return "Went to previous track."
    if action == "shuffle":
        current = bool(session.get_playback_info().is_shuffle_active)
        target = True if value.lower() == "on" else False if value.lower() == "off" else not current
        await session.try_change_shuffle_active_async(target)
        return f"Shuffle {'on' if target else 'off'}."
    if action == "loop":
        try:
            from winrt.windows.media import MediaPlaybackAutoRepeatMode
        except ImportError:
            try:
                from winsdk.windows.media import MediaPlaybackAutoRepeatMode
            except ImportError:
                return "Loop mode control requires the 'winrt-Windows.Media' package."
        modes = {"none": MediaPlaybackAutoRepeatMode.NONE,
                 "track": MediaPlaybackAutoRepeatMode.TRACK,
                 "playlist": MediaPlaybackAutoRepeatMode.LIST}
        mode = modes.get(value.lower(), MediaPlaybackAutoRepeatMode.TRACK)
        await session.try_change_auto_repeat_mode_async(mode)
        return f"Repeat set to {value or 'track'}."
    if action == "now_playing":
        props = await session.try_get_media_properties_async()
        status = session.get_playback_info().playback_status.name
        title = (props.title or "").strip() if props else ""
        artist = (props.artist or props.album_artist or "").strip() if props else ""
        album = (props.album_title or "").strip() if props else ""
        if _media_history.is_ad_or_placeholder(title, artist):
            last = _media_history.get_previous_song()
            if last:
                return (
                    f"Spotify [{status}] is showing an ad or placeholder ({title!r}). "
                    f"Last real song played: '{last.get('title', '')}'"
                    + (f" by {last.get('artist')}" if last.get("artist") else "")
                    + "."
                )
            return f"Spotify [{status}] is showing an ad or placeholder ({title!r}), not a song."
        _media_history.record_song(title, artist, album, "Spotify", status)
        artist_part = f" by {artist}" if artist else ""
        return f"Spotify [{status}]: '{title}'{artist_part}."
    return f"Unsupported action: {action}"


def _set_spotify_app_volume(level_pct):
    from pycaw.pycaw import AudioUtilities
    scalar = max(0.0, min(1.0, level_pct / 100.0))
    found = False
    for session in AudioUtilities.GetAllSessions():
        if session.Process and session.Process.name().lower() == "spotify.exe":
            session.SimpleAudioVolume.SetMasterVolume(scalar, None)
            found = True
    return found


def _play_uri(uri):
    """Launch the Spotify URI in the native Windows Spotify app."""
    _ensure_spotify_running()
    # os.startfile invokes Windows' registered spotify: protocol handler.
    os.startfile(uri)
    # Allow the desktop client to process the URI before requesting Play.
    time.sleep(3.0)
    try:
        _media_history.run_async(_smtc_spotify_control("play"))
    except Exception:
        pass


def run(parameters=None, **kwargs):
    params = parameters or {}
    action = str(params.get("action", "")).strip().lower()
    query = _clean_spotify_query(str(params.get("query", "")))
    content_type = str(params.get("content_type", "track")).strip().lower()
    value = str(params.get("value", "")).strip()

    try:
        if action in ("now_playing", "current", "current_song", "what_is_playing", "status", "song"):
            return _media_history.format_now_playing(prefer_spotify=True)

        if action in ("previous_song", "prev_song", "last_played", "last_song", "previously_played"):
            return _media_history.format_previous_song(prefer_spotify=True)

        if action in ("history", "recent", "recent_songs", "song_history"):
            return _media_history.format_song_history(limit=5)

        if action == "play_query":
            if not query:
                return "Please say the song name."
            return _spotify_search_and_play(query)

        if action == "volume":
            if not value:
                return "Provide Spotify volume 0-100."
            level = int(float(value.replace("%", "")))
            level = max(0, min(100, level))
            return f"Spotify volume set to {level}%." if _set_spotify_app_volume(level) else "Spotify audio session not found."
        return _media_history.run_async(_smtc_spotify_control(action, value))
    except Exception as exc:
        return f"Spotify controller error ({type(exc).__name__}): {exc}"
