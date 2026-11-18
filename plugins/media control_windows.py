import pyautogui
from pycaw.pycaw import AudioUtilities

PLUGIN = {
    "name": "media_control",
    "description": "Controls Windows media playback (play/pause, next, previous, stop) and system volume.",
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": "One of: 'play_pause', 'next', 'prev', 'stop', 'mute', 'set_volume'."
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
    action = parameters.get("action", "")
    volume_level = parameters.get("volume_level")

    try:
        if action == "play_pause":
            pyautogui.press("playpause")
            return "Toggled media playback."
        elif action == "next":
            pyautogui.press("nexttrack")
            return "Skipped to next track."
        elif action == "prev":
            pyautogui.press("prevtrack")
            return "Returned to previous track."
        elif action == "stop":
            pyautogui.press("stop")
            return "Stopped media playback."
        elif action == "mute":
            pyautogui.press("volumemute")
            return "Toggled system audio mute."
        elif action == "set_volume" and volume_level is not None:
            level = max(0, min(100, int(volume_level)))
            device = AudioUtilities.GetSpeakers()
            device.EndpointVolume.SetMasterVolumeLevelScalar(level / 100.0, None)
            return f"System volume set to {level}%."
        return f"Unknown media action: {action}"
    except Exception as e:
        return f"Windows audio/media error: {e}"