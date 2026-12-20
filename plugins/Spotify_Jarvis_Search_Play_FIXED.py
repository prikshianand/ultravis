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
        "Spotify and Windows media controller. Searches in the Spotify desktop app and plays the top result, "
        "controls pause/play/next/previous/shuffle/loop/volume, and reports the currently playing song "
        "('now_playing'), the previously played song ('previous_song'), or recent song history ('history')."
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


def _ensure_spotify_running():
    """Start only the Spotify Windows executable; never use a browser/protocol fallback."""
    if _is_spotify_running():
        return True
    local = os.environ.get("LOCALAPPDATA", "")
    roaming = os.environ.get("APPDATA", "")
    candidates = [
        os.path.join(roaming, "Spotify", "Spotify.exe"),
        os.path.join(local, "Programs", "Spotify", "Spotify.exe"),
        os.path.join(local, "Spotify", "Spotify.exe"),
    ]
    for exe in candidates:
        if os.path.isfile(exe):
            try:
                subprocess.Popen([exe], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                for _ in range(30):
                    time.sleep(.5)
                    if _is_spotify_running():
                        return True
            except Exception:
                pass
    # Store app: launch its Start-menu app entry via PowerShell Start-Process (not web URL).
    try:
        subprocess.Popen(
            ["powershell", "-NoProfile", "-Command",
             "Start-Process 'shell:AppsFolder\\SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify'"],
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


def _spotify_search_and_play(query):
    """
    Search and play in Spotify desktop UI. Uses keyboard navigation:
    Ctrl+L -> query -> Enter -> wait -> focus results -> select first track -> Enter.
    """
    import pyautogui
    if not _ensure_spotify_running():
        return "Spotify Windows app could not be launched. Open the Spotify app once and retry."

    try:
        import pygetwindow as gw
        windows = [w for w in gw.getAllWindows()
                   if "spotify" in (w.title or "").lower() and w.width > 250 and w.height > 250]
        if windows:
            win = windows[0]
            if win.isMinimized:
                win.restore()
            win.activate()
            time.sleep(.7)
    except Exception:
        pass

    # Avoid typing into Jarvis/another app if Spotify cannot be foregrounded.
    time.sleep(.8)
    pyautogui.hotkey("ctrl", "l")
    time.sleep(.35)
    pyautogui.hotkey("ctrl", "a")
    pyautogui.write(query, interval=.035)
    pyautogui.press("enter")
    time.sleep(5.5)  # wait for Spotify search results to render

    # Navigate into results and activate the first result; Spotify's Enter
    # activates a focused row/card. The earlier code pressed Enter without
    # selecting a track reliably.
    pyautogui.press("tab")
    time.sleep(.25)
    pyautogui.press("down")
    time.sleep(.25)
    pyautogui.press("enter")
    time.sleep(1.2)
    # If the focused result opened its page rather than playing, Space toggles playback.
    pyautogui.press("space")
    time.sleep(.8)

    # Confirm through Windows media session if possible.
    try:
        status = _media_history.format_now_playing(prefer_spotify=True)
        return f"Spotify search submitted. Playback check: {status}"
    except Exception:
        return f"Search submitted for {query!r}; check Spotify desktop playback."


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
    query = str(params.get("query", "")).strip()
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
