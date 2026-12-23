"""
actions/gesture_control.py — Voice / AI tool for ULTRAVIS Adaptive Gesture Control & Live HUD.

Auto-discovered by core/action_loader.py via the module-level TOOL dict.
Allows commands like:
  - "turn on gesture control" / "open live gesture hud"
  - "close gesture hud" / "stop gestures"
  - "calibrate hand gestures"
  - "show desktop"
"""

from __future__ import annotations


def gesture_control_action(
    parameters: dict,
    player=None,
    speak=None,
    response=None,
    session_memory=None,
) -> str:
    mode = str((parameters or {}).get("mode", "on")).strip().lower()

    if player is None:
        return "Gesture HUD control requires the desktop UI to be running."

    try:
        if mode in ("on", "start", "enable", "open", "show"):
            if hasattr(player, "set_gestures_enabled"):
                player.set_gestures_enabled(True)
                return (
                    "Adaptive gesture control and live HUD are now active. "
                    "Pinch to drag the current window, open and close your hand once to show the desktop, "
                    "and open and close your hand twice to close the HUD and gestures."
                )
            return "Gesture toggle is not available on this UI window."

        if mode in ("off", "stop", "disable", "close", "hide"):
            if hasattr(player, "set_gestures_enabled"):
                player.set_gestures_enabled(False)
                return "Adaptive gesture control and the live gesture HUD have been closed."
            return "Gesture toggle is not available on this UI window."

        if mode in ("calibrate", "cal"):
            if hasattr(player, "calibrate_gestures"):
                player.calibrate_gestures()
                return "Adaptive gesture calibration started. Slowly open and close your hand for two seconds."
            return "Calibration is not available right now."

        if mode in ("status", "info"):
            active = bool(getattr(player, "_gesture_tracker", None) and player._gesture_tracker.is_running)
            if active:
                engine = player._gesture_tracker.engine_name
                return f"Adaptive gesture control is ON using {engine}. Live HUD is active."
            return "Adaptive gesture control is currently OFF."

        return f"Unknown gesture control mode '{mode}'. Use 'on', 'off', 'calibrate', or 'status'."
    except Exception as e:
        return f"Failed to control gestures: {e}"


TOOL = {
    "name": "gesture_control",
    "description": (
        "Control the camera-based adaptive PC hand gesture system and its live floating HUD. "
        "Supports pinch-to-drag current window, open-and-close hand once to show main desktop, "
        "and open-and-close hand twice to close the live HUD and gestures."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "mode": {
                "type": "STRING",
                "description": "Action to perform: 'on' (start gestures & live HUD), 'off' (close HUD & stop), 'calibrate' (run adaptive calibration), or 'status'.",
                "enum": ["on", "off", "calibrate", "status"],
            }
        },
        "required": ["mode"],
    },
    "handler": gesture_control_action,
}
