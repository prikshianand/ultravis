"""Shared Windows SMTC query & persistent song history helper for plugins."""
from __future__ import annotations

import asyncio
import concurrent.futures
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

_LOCK = threading.Lock()
_MAX_HISTORY = 50
_HISTORY_PATH = Path(__file__).resolve().parent.parent / "memory" / "song_history.json"

_AD_PATTERNS = (
    "listen to music, ad-free",
    "advertisement",
    "spotify free",
    "spotify",
)


def _import_smtc():
    """Return (MediaManager, PlaybackStatus) using winrt (Py 3.12+) or winsdk fallback."""
    try:
        from winrt.windows.media.control import (
            GlobalSystemMediaTransportControlsSessionManager as MediaManager,
            GlobalSystemMediaTransportControlsSessionPlaybackStatus as PlaybackStatus,
        )
        return MediaManager, PlaybackStatus
    except ImportError:
        try:
            from winsdk.windows.media.control import (
                GlobalSystemMediaTransportControlsSessionManager as MediaManager,
                GlobalSystemMediaTransportControlsSessionPlaybackStatus as PlaybackStatus,
            )
            return MediaManager, PlaybackStatus
        except ImportError:
            return None, None


def _get_spotify_window_title_fallback() -> dict[str, Any] | None:
    """Zero-dependency Windows fallback using Spotify's window title ('Artist - Song')."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        titles: list[tuple[str, str]] = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _enum_cb(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.strip()
            if not title:
                return True
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            proc_name = ""
            hproc = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
            if hproc:
                try:
                    pbuf = ctypes.create_unicode_buffer(260)
                    plen = wintypes.DWORD(260)
                    if kernel32.QueryFullProcessImageNameW(hproc, 0, pbuf, ctypes.byref(plen)):
                        proc_name = os.path.basename(pbuf.value).lower()
                finally:
                    kernel32.CloseHandle(hproc)
            if proc_name == "spotify.exe":
                titles.append((proc_name, title))
            return True

        user32.EnumWindows(_enum_cb, 0)
        for _, win_title in titles:
            if win_title.lower() in ("spotify", "spotify free", "spotify premium"):
                continue
            if " - " in win_title:
                artist, song = win_title.split(" - ", 1)
                return {
                    "app_id": "Spotify.exe",
                    "source": "Spotify",
                    "status": "PLAYING",
                    "title": song.strip(),
                    "artist": artist.strip(),
                    "album": "",
                    "is_spotify": True,
                    "is_ad": is_ad_or_placeholder(song.strip(), artist.strip()),
                }
            return {
                "app_id": "Spotify.exe",
                "source": "Spotify",
                "status": "PLAYING",
                "title": win_title,
                "artist": "",
                "album": "",
                "is_spotify": True,
                "is_ad": is_ad_or_placeholder(win_title, ""),
            }
    except Exception:
        pass
    return None


def run_async(coro):
    """Run an async coroutine safely even if called from inside a running event loop."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def format_source(app_id: str) -> str:
    raw = (app_id or "").strip()
    if not raw:
        return "System"
    low = raw.lower()
    known = (
        ("spotify", "Spotify"),
        ("chrome", "Chrome"),
        ("msedge", "Edge"),
        ("edge", "Edge"),
        ("firefox", "Firefox"),
        ("brave", "Brave"),
        ("opera", "Opera"),
        ("vlc", "VLC"),
        ("music.ui", "Media Player"),
        ("groove", "Media Player"),
        ("applemusic", "Apple Music"),
        ("itunes", "iTunes"),
        ("foobar", "foobar2000"),
        ("aimp", "AIMP"),
        ("winamp", "Winamp"),
        ("tidal", "TIDAL"),
        ("youtube", "YouTube"),
        ("soundcloud", "SoundCloud"),
        ("amazon", "Amazon Music"),
        ("deezer", "Deezer"),
    )
    for key, label in known:
        if key in low:
            return label
    base = raw.split("!")[-1].split("\\")[-1]
    if base.lower().endswith(".exe"):
        base = base[:-4]
    base = re.sub(r"[^A-Za-z0-9 ]+", " ", base).strip()
    return base or "System"


def is_ad_or_placeholder(title: str, artist: str = "") -> bool:
    t = (title or "").strip().lower()
    a = (artist or "").strip().lower()
    if not t:
        return True
    if t in _AD_PATTERNS:
        return True
    if "listen to music, ad-free" in t or t == "advertisement":
        return True
    if a == "spotify" and t in ("spotify", "advertisement", "listen to music, ad-free."):
        return True
    return False


def _track_key(title: str, artist: str) -> tuple[str, str]:
    return ((title or "").strip().lower(), (artist or "").strip().lower())


def load_history() -> list[dict[str, Any]]:
    with _LOCK:
        try:
            if not _HISTORY_PATH.is_file():
                return []
            data = json.loads(_HISTORY_PATH.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return [item for item in data if isinstance(item, dict) and item.get("title")]
        except Exception:
            pass
    return []


def record_song(
    title: str,
    artist: str = "",
    album: str = "",
    source: str = "System",
    status: str = "PLAYING",
) -> bool:
    """Append a real song to memory/song_history.json if it differs from the latest entry."""
    clean_title = (title or "").strip()
    clean_artist = (artist or "").strip()
    clean_album = (album or "").strip()
    clean_source = (source or "System").strip()

    if is_ad_or_placeholder(clean_title, clean_artist):
        return False

    new_key = _track_key(clean_title, clean_artist)
    now_iso = time.strftime("%Y-%m-%d %H:%M:%S")

    with _LOCK:
        try:
            items: list[dict[str, Any]] = []
            if _HISTORY_PATH.is_file():
                raw = json.loads(_HISTORY_PATH.read_text(encoding="utf-8"))
                if isinstance(raw, list):
                    items = [x for x in raw if isinstance(x, dict) and x.get("title")]

            if items:
                last = items[-1]
                if _track_key(last.get("title", ""), last.get("artist", "")) == new_key:
                    return False

            items.append(
                {
                    "title": clean_title,
                    "artist": clean_artist,
                    "album": clean_album,
                    "source": clean_source,
                    "status": (status or "PLAYING").upper(),
                    "timestamp": now_iso,
                }
            )
            if len(items) > _MAX_HISTORY:
                items = items[-_MAX_HISTORY:]

            _HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = _HISTORY_PATH.with_suffix(".tmp")
            tmp_path.write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp_path, _HISTORY_PATH)
            return True
        except Exception:
            return False


def _status_name(pb, PlaybackStatus) -> str:
    try:
        st = pb.playback_status if pb else None
        if st is None:
            return "STANDBY"
        if st == PlaybackStatus.PLAYING:
            return "PLAYING"
        if st == PlaybackStatus.PAUSED:
            return "PAUSED"
        if st == PlaybackStatus.STOPPED:
            return "STOPPED"
        name = getattr(st, "name", "")
        return name.upper() if name else str(st).split(".")[-1].upper()
    except Exception:
        return "STANDBY"


async def _get_live_media_async(prefer_spotify: bool = False) -> dict[str, Any] | None:
    MediaManager, PlaybackStatus = _import_smtc()
    if MediaManager is None:
        return _get_spotify_window_title_fallback()
    manager = await MediaManager.request_async()
    sessions = list(manager.get_sessions() or [])
    if not sessions:
        return _get_spotify_window_title_fallback()

    async def _describe(sess):
        app_id = ""
        try:
            app_id = sess.source_app_user_model_id or ""
        except Exception:
            pass
        status = "STANDBY"
        try:
            status = _status_name(sess.get_playback_info(), PlaybackStatus)
        except Exception:
            pass
        title = artist = album = ""
        try:
            props = await sess.try_get_media_properties_async()
            if props is not None:
                title = (props.title or "").strip()
                artist = (props.artist or props.album_artist or "").strip()
                album = (props.album_title or "").strip()
        except Exception:
            pass
        return {
            "app_id": app_id,
            "source": format_source(app_id),
            "status": status,
            "title": title,
            "artist": artist,
            "album": album,
            "is_spotify": "spotify" in app_id.lower(),
            "is_ad": is_ad_or_placeholder(title, artist),
        }

    infos = [await _describe(s) for s in sessions]
    cur_app_id = ""
    try:
        cur = manager.get_current_session()
        if cur is not None:
            cur_app_id = cur.source_app_user_model_id or ""
    except Exception:
        pass

    def _score(info: dict[str, Any]) -> tuple[int, int, int, int]:
        is_playing = 1 if info["status"] == "PLAYING" else 0
        not_ad = 0 if info["is_ad"] else 1
        spotify_pref = 1 if (prefer_spotify and info["is_spotify"]) else 0
        is_current = 1 if (cur_app_id and info["app_id"] == cur_app_id) else 0
        # Prefer actively playing real songs, then Spotify if requested, then current session.
        if prefer_spotify:
            return (is_playing, not_ad, spotify_pref, is_current)
        return (is_playing, not_ad, is_current, spotify_pref)

    best = max(infos, key=_score)
    return best


def get_live_media(prefer_spotify: bool = False) -> dict[str, Any] | None:
    """Query Windows SMTC for the active/current media session and record real songs."""
    info = run_async(_get_live_media_async(prefer_spotify=prefer_spotify))
    if info and not info.get("is_ad"):
        record_song(
            title=info.get("title", ""),
            artist=info.get("artist", ""),
            album=info.get("album", ""),
            source=info.get("source", "System"),
            status=info.get("status", "PLAYING"),
        )
    return info


def get_previous_song(current_title: str = "", current_artist: str = "") -> dict[str, Any] | None:
    """Return the most recently played song before the current one."""
    history = load_history()
    if not history:
        return None
    cur_key = _track_key(current_title, current_artist) if (current_title or "").strip() else None
    for entry in reversed(history):
        if cur_key is not None and _track_key(entry.get("title", ""), entry.get("artist", "")) == cur_key:
            continue
        return entry
    return None


def _fmt_track(title: str, artist: str = "") -> str:
    t = (title or "").strip()
    a = (artist or "").strip()
    if t and a:
        return f"'{t}' by {a}"
    return f"'{t}'" if t else "Unknown track"


def format_now_playing(prefer_spotify: bool = False) -> str:
    """Return a concise description of what is currently playing (or paused)."""
    try:
        info = get_live_media(prefer_spotify=prefer_spotify)
    except Exception as exc:
        return f"Could not read current media session ({type(exc).__name__}): {exc}"

    if not info:
        last = get_previous_song()
        if last:
            return (
                "No media is currently playing. "
                f"The last played song was {_fmt_track(last.get('title', ''), last.get('artist', ''))} "
                f"on {last.get('source', 'System')}."
            )
        return "No media is currently playing."

    source = info.get("source", "System")
    status = info.get("status", "STANDBY")
    title = info.get("title", "")
    artist = info.get("artist", "")

    if info.get("is_ad"):
        last = get_previous_song()
        if last:
            return (
                f"{source} is currently showing an ad or placeholder ({title!r}) [{status}]. "
                f"The last real song played was {_fmt_track(last.get('title', ''), last.get('artist', ''))} "
                f"on {last.get('source', source)}."
            )
        return f"{source} is currently showing an ad or placeholder ({title!r}) [{status}], not a song."

    verb = "Currently playing" if status == "PLAYING" else f"Currently {status.lower()}"
    return f"{verb} on {source}: {_fmt_track(title, artist)}."


def format_previous_song(prefer_spotify: bool = False) -> str:
    """Return the name of the previously played song."""
    cur_title = ""
    cur_artist = ""
    cur_is_ad = False
    try:
        info = get_live_media(prefer_spotify=prefer_spotify)
        if info:
            cur_is_ad = bool(info.get("is_ad"))
            if not cur_is_ad:
                cur_title = info.get("title", "")
                cur_artist = info.get("artist", "")
    except Exception:
        pass

    prev = get_previous_song(current_title=cur_title, current_artist=cur_artist)
    if not prev:
        if cur_title:
            return (
                f"No earlier song is recorded yet. "
                f"The current track is {_fmt_track(cur_title, cur_artist)}."
            )
        return (
            "No previously played song has been recorded yet. "
            "Once a song plays while Ultravis is running, I will remember it."
        )

    when = prev.get("timestamp", "")
    when_suffix = f" at {when}" if when else ""
    src = prev.get("source", "System")
    return f"The previously played song was {_fmt_track(prev.get('title', ''), prev.get('artist', ''))} on {src}{when_suffix}."


def format_song_history(limit: int = 5) -> str:
    """Return a short list of recently played songs (newest first)."""
    # Refresh with live song first if available.
    try:
        get_live_media(prefer_spotify=False)
    except Exception:
        pass
    history = load_history()
    if not history:
        return "No song history has been recorded yet."
    recent = list(reversed(history[-max(1, min(20, int(limit))):]))
    lines = [
        f"{i}. {_fmt_track(item.get('title', ''), item.get('artist', ''))} ({item.get('source', 'System')})"
        for i, item in enumerate(recent, 1)
    ]
    return "Recently played songs: " + "; ".join(lines) + "."
