from plugins import _media_history

PLUGIN = {
    "name": "media_control",
    "description": (
        "Controls Windows media playback (play/pause, next, previous, stop), system volume, "
        "and reports the name of the currently playing song ('now_playing'), the previously "
        "played song ('previous_song'), or recent song history ('history') across Spotify, "
        "browsers, and any Windows media player."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": (
                    "One of: 'play_pause', 'next', 'prev', 'stop', 'mute', 'set_volume', "
                    "'now_playing', 'previous_song', 'history'."
                ),
            },
            "volume_level": {
                "type": "INTEGER",
                "description": "Target volume percentage (0-100), required only if action is 'set_volume'."
            }
        },
        "required": ["action"]
    }
}

def run(parameters: dict, player=None, session_memory=None) -> str:
    action = str(parameters.get("action", "")).strip().lower()
    volume_level = parameters.get("volume_level")

    try:
        if action in ("now_playing", "current", "current_song", "what_is_playing", "status", "song"):
            return _media_history.format_now_playing(prefer_spotify=False)
        elif action in ("previous_song", "prev_song", "last_played", "last_song", "previously_played"):
            return _media_history.format_previous_song(prefer_spotify=False)
        elif action in ("history", "recent", "recent_songs", "song_history"):
            return _media_history.format_song_history(limit=5)
        elif action == "play_pause":
            import pyautogui
            pyautogui.press("playpause")
            return "Toggled media playback."
        elif action == "next":
            import pyautogui, time
            pyautogui.press("nexttrack")
            time.sleep(0.35)
            info = _media_history.get_live_media(prefer_spotify=False)
            if info and info.get("title") and not info.get("is_ad"):
                artist = f" by {info['artist']}" if info.get("artist") else ""
                return f"Skipped to next track: '{info['title']}'{artist}."
            return "Skipped to next track."
        elif action == "prev":
            import pyautogui, time
            pyautogui.press("prevtrack")
            time.sleep(0.35)
            info = _media_history.get_live_media(prefer_spotify=False)
            if info and info.get("title") and not info.get("is_ad"):
                artist = f" by {info['artist']}" if info.get("artist") else ""
                return f"Returned to previous track: '{info['title']}'{artist}."
            return "Returned to previous track."
        elif action == "stop":
            import pyautogui
            pyautogui.press("stop")
            return "Stopped media playback."
        elif action == "mute":
            import pyautogui
            pyautogui.press("volumemute")
            return "Toggled system audio mute."
        elif action == "set_volume" and volume_level is not None:
            from pycaw.pycaw import AudioUtilities
            level = max(0, min(100, int(volume_level)))
            device = AudioUtilities.GetSpeakers()
            device.EndpointVolume.SetMasterVolumeLevelScalar(level / 100.0, None)
            return f"System volume set to {level}%."
        return f"Unknown media action: {action}"
    except Exception as e:
        return f"Windows audio/media error: {e}"