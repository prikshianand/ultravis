"""
core/media_volume.py — change the volume of the app that plays the song.

This changes only the music app (Spotify, browser, VLC, …). The Windows system
volume and the assistant's own voice stay untouched. Uses pycaw, which is
already a dependency on Windows.
"""
from __future__ import annotations

import sys

_OURS = ("python", "pythonw", "ultravis", "javaw")


def _sessions():
    from pycaw.pycaw import AudioUtilities
    return list(AudioUtilities.GetAllSessions() or [])


def _session_name(session) -> str:
    try:
        proc = getattr(session, "Process", None)
        if proc is None:
            return ""
        return str(proc.name() or "").lower()
    except Exception:
        return ""


def _pick(media_name: str = ""):
    """Best audio session for the song: name match first, then any app but ours."""
    want = (media_name or "").strip().lower()
    fallback = None
    matched = None
    for session in _sessions():
        name = _session_name(session)
        if not name or name.startswith(_OURS):
            continue
        if getattr(session, "SimpleAudioVolume", None) is None:
            continue
        if want and (want in name or name.split(".")[0] in want):
            matched = session
        elif fallback is None:
            fallback = session
    return matched or fallback


def get_volume(media_name: str = "") -> int | None:
    """Current song-app volume in percent (0-100), or None."""
    if sys.platform != "win32":
        return None
    try:
        session = _pick(media_name)
        if session is None:
            return None
        return int(round(float(session.SimpleAudioVolume.GetMasterVolume()) * 100))
    except Exception:
        return None


def set_volume(media_name: str, percent: int) -> bool:
    """Set the song-app volume in percent (0-100). True when applied."""
    if sys.platform != "win32":
        return False
    try:
        session = _pick(media_name)
        if session is None:
            return False
        value = max(0.0, min(1.0, float(percent) / 100.0))
        session.SimpleAudioVolume.SetMasterVolume(value, None)
        return True
    except Exception:
        return False
