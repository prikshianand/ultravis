"""
core/gesture_tracker.py — ULTRAVIS Adaptive Camera Gesture & PC Control Engine

Capabilities:
1. **Adaptive Hand Tracking** (MediaPipe 21-landmark AI when installed, with a
   full OpenCV adaptive skin+motion+convex-hull fallback for Python 3.13+):
   - Auto-calibrates hand scale, lighting tolerance, and openness range.
   - Smooths cursor/drag coordinates with exponential moving average (EMA).
2. **Select Window (1 finger swipe → shake) + Pinch to Drag**:
   - Move only the index finger from left to right, then shake it left-right.
     This selects the window you see now and brings it to the front.
   - Thumb + Index pinch then grabs that selected window (restores it if
     maximized) and drags it smoothly across the screen in real time.
3. **Finger Cursor Control**:
   - The index finger moves the PC mouse cursor in real time, with smoothing
     and a wide comfort zone so the whole screen is easy to reach.
4. **Open & Close Hand (1×) → Show Main Desktop**:
   - One OPEN → CLOSED transition triggers Windows Show Desktop (Win+D) after
     a short disambiguation countdown so the HUD can show live progress.
4. **Open & Close Hand (2×) → Close Live HUD & Stop Gestures**:
   - Two OPEN → CLOSED transitions within the adaptive window cancel the
     desktop toggle, emit ``on_close_hud``, and shut down gesture tracking.
5. **Existing Ultravis HUD Gestures Preserved**:
   - Full-hand fast swipe (`left` / `right` / `up` / `down`) switches HUD mode.
   - Hand hover pans the 3D holographic avatar gaze.
   - Pinch / pointer coordinates drive floating HUD news cards.
"""

from __future__ import annotations

import collections
import ctypes
import os
import math
import platform
import sys
import threading
import time
from typing import Callable, Optional

import cv2
import numpy as np

# Optional MediaPipe hand AI (Tasks API, 21 landmarks)
try:
    import mediapipe as mp
    from mediapipe.tasks.python import vision as _mp_vision
    _HAVE_MEDIAPIPE = True
except Exception:
    try:
        import mediapipe as mp
    except Exception:
        mp = None
    _mp_vision = None
    _HAVE_MEDIAPIPE = False

# Optional Windows API imports for native window dragging & Show Desktop
_IS_WINDOWS = platform.system() == "Windows"
try:
    if _IS_WINDOWS:
        import win32con
        import win32gui
        import win32api
        _HAVE_WIN32 = True
    else:
        win32con = win32gui = win32api = None
        _HAVE_WIN32 = False
except Exception:
    win32con = win32gui = win32api = None
    _HAVE_WIN32 = False


# MediaPipe hand bone connections for HUD skeleton rendering
_HAND_CONNECTIONS = (
    (0, 1), (1, 2), (2, 3), (3, 4),        # Thumb
    (0, 5), (5, 6), (6, 7), (7, 8),        # Index
    (5, 9), (9, 10), (10, 11), (11, 12),   # Middle
    (9, 13), (13, 14), (14, 15), (15, 16), # Ring
    (13, 17), (17, 18), (18, 19), (19, 20),# Pinky
    (0, 17),
)


# ─────────────────────────────────────────────────────────────────────────────
# Face detector (OpenCV Haar, bundled with opencv-python)
#
# The skin-colour fallback also sees a face as "hand". A face box is detected
# first and cut out of the hand mask, so only the real hand is tracked.
# ─────────────────────────────────────────────────────────────────────────────

_FACE_CASCADE = None
_FACE_CASCADE_FAILED = False


def _face_cascade():
    global _FACE_CASCADE, _FACE_CASCADE_FAILED
    if _FACE_CASCADE is not None or _FACE_CASCADE_FAILED:
        return _FACE_CASCADE
    try:
        path = cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
        det = cv2.CascadeClassifier(path)
        if det.empty():
            _FACE_CASCADE_FAILED = True
            return None
        _FACE_CASCADE = det
    except Exception:
        _FACE_CASCADE_FAILED = True
        _FACE_CASCADE = None
    return _FACE_CASCADE


# ─────────────────────────────────────────────────────────────────────────────
# Windows PC Control Helper
# ─────────────────────────────────────────────────────────────────────────────

class PCWindowController:
    """Handles dragging the active PC window and toggling the main desktop."""

    _SWP_NOSIZE = 0x0001
    _SWP_NOZORDER = 0x0004
    _SWP_NOACTIVATE = 0x0010
    _VK_LWIN = 0x5B
    _VK_D = 0x44
    _KEYEVENTF_KEYUP = 0x0002

    def __init__(self, exclude_titles: tuple[str, ...] = (
        "ULTRAVIS LIVE GESTURE HUD",
    )):
        # Only the floating HUD is skipped. The main ULTRAVIS window must be
        # draggable with the pinch gesture, like any other window.
        self.exclude_titles = tuple(t.lower() for t in exclude_titles)
        self.exclude_hwnds: set[int] = set()
        self.enabled: bool = True

        # Window picked by the 1-finger swipe + shake gesture.
        self.selected_hwnd: Optional[int] = None

        self._dragging_hwnd: Optional[int] = None
        self._dragging_title: str = ""
        self._start_win_x: int = 0
        self._start_win_y: int = 0
        self._start_hand_x: float = 0.0
        self._start_hand_y: float = 0.0
        self._screen_w, self._screen_h = self._get_screen_size()
        # Moderate gain for controlled, accurate dragging.
        self.drag_gain: float = 1.65

        # Mouse cursor control state
        self._cursor_x: Optional[float] = None
        self._cursor_y: Optional[float] = None

        # Prevent accidental rapid double desktop toggles
        self._last_desktop_time: float = 0.0

    @staticmethod
    def _get_screen_size() -> tuple[int, int]:
        if _IS_WINDOWS:
            try:
                user32 = ctypes.windll.user32
                w = int(user32.GetSystemMetrics(0))
                h = int(user32.GetSystemMetrics(1))
                if w > 0 and h > 0:
                    return w, h
            except Exception:
                pass
        return 1920, 1080

    @property
    def is_dragging(self) -> bool:
        return self._dragging_hwnd is not None

    @property
    def active_window_title(self) -> str:
        if self._dragging_title:
            return self._dragging_title
        hwnd = self._pick_target_window()
        if not hwnd:
            return "Desktop"
        return self._get_title(hwnd) or "Untitled Window"

    def set_excluded_hwnd(self, hwnd: Optional[int]) -> None:
        self.exclude_hwnds.clear()
        if hwnd:
            self.exclude_hwnds.add(int(hwnd))

    def add_excluded_hwnd(self, hwnd: Optional[int]) -> None:
        """Add one more window (for example the main ULTRAVIS window)."""
        if hwnd:
            self.exclude_hwnds.add(int(hwnd))

    def _is_excluded(self, hwnd: int) -> bool:
        if not hwnd:
            return True
        if int(hwnd) in self.exclude_hwnds:
            return True
        title = self._get_title(hwnd).lower()
        if any(ex in title for ex in self.exclude_titles):
            return True
        # Skip desktop shell / taskbar windows
        if _HAVE_WIN32:
            try:
                cls_name = win32gui.GetClassName(hwnd)
                if cls_name in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
                    return True
            except Exception:
                pass
        return False

    @staticmethod
    def _get_title(hwnd: int) -> str:
        if not _HAVE_WIN32 or not hwnd:
            return ""
        try:
            return (win32gui.GetWindowText(hwnd) or "").strip()
        except Exception:
            return ""

    def _pick_target_window(self) -> Optional[int]:
        if not _HAVE_WIN32:
            return None
        # The window picked by the select gesture always wins.
        sel = self.selected_hwnd
        if sel:
            try:
                if (win32gui.IsWindow(sel) and win32gui.IsWindowVisible(sel)
                        and not self._is_excluded(sel)):
                    return sel
            except Exception:
                pass
            self.selected_hwnd = None
        # Next: the window under the finger cursor. This is the window the
        # user points at, so the pinch drags that one.
        under = self._window_at_cursor()
        if under and not self._is_excluded(under):
            try:
                if win32gui.IsWindowVisible(under):
                    return under
            except Exception:
                pass
        try:
            fg = win32gui.GetForegroundWindow()
            if fg and win32gui.IsWindowVisible(fg) and not self._is_excluded(fg):
                return fg
            # Walk Z-order to find the topmost normal visible window
            found: list[int] = []

            def _enum_cb(hwnd, _):
                if found:
                    return False
                try:
                    if not win32gui.IsWindowVisible(hwnd):
                        return True
                    if win32gui.IsIconic(hwnd):
                        return True
                    if self._is_excluded(hwnd):
                        return True
                    title = self._get_title(hwnd)
                    if not title:
                        return True
                    rect = win32gui.GetWindowRect(hwnd)
                    if (rect[2] - rect[0]) < 120 or (rect[3] - rect[1]) < 80:
                        return True
                    found.append(hwnd)
                    return False
                except Exception:
                    return True

            win32gui.EnumWindows(_enum_cb, None)
            return found[0] if found else None
        except Exception:
            return None

    def _collect_windows(self) -> list[int]:
        """Visible normal top-level windows, front first."""
        if not _HAVE_WIN32:
            return []
        found: list[int] = []

        def _enum_cb(hwnd, _):
            try:
                if not win32gui.IsWindowVisible(hwnd):
                    return True
                if win32gui.IsIconic(hwnd):
                    return True
                if self._is_excluded(hwnd):
                    return True
                if not self._get_title(hwnd):
                    return True
                rect = win32gui.GetWindowRect(hwnd)
                if (rect[2] - rect[0]) < 200 or (rect[3] - rect[1]) < 120:
                    return True
                found.append(hwnd)
            except Exception:
                pass
            return True

        try:
            win32gui.EnumWindows(_enum_cb, None)
        except Exception:
            return found
        return found

    def _activate_window(self, hwnd: int) -> bool:
        if not _HAVE_WIN32 or not hwnd:
            return False
        try:
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            hwnd = int(hwnd)
            if win32gui.IsIconic(hwnd):
                win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            fg = win32gui.GetForegroundWindow()
            cur_tid = kernel32.GetCurrentThreadId()
            fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
            target_tid = user32.GetWindowThreadProcessId(hwnd, None)
            attached_fg = False
            attached_tgt = False
            try:
                if fg_tid and fg_tid != cur_tid:
                    attached_fg = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
                if target_tid and target_tid != cur_tid and target_tid != fg_tid:
                    attached_tgt = bool(user32.AttachThreadInput(cur_tid, target_tid, True))
                user32.BringWindowToTop(hwnd)
                user32.SetForegroundWindow(hwnd)
            finally:
                if attached_fg:
                    user32.AttachThreadInput(cur_tid, fg_tid, False)
                if attached_tgt:
                    user32.AttachThreadInput(cur_tid, target_tid, False)
            return True
        except Exception:
            try:
                ctypes.windll.user32.SetForegroundWindow(int(hwnd))
                return True
            except Exception:
                return False

    @staticmethod
    def _window_at_cursor() -> Optional[int]:
        """Top-level window under the mouse cursor, or None."""
        if not _HAVE_WIN32:
            return None
        try:
            user32 = ctypes.windll.user32
            pt = win32api.GetCursorPos()
            # Use native pywin32 WindowFromPoint (expects a POINT tuple safely on 64-bit Windows)
            hwnd = win32gui.WindowFromPoint((int(pt[0]), int(pt[1])))
            if not hwnd:
                return None
            # Walk up to the real top-level window (not a child control).
            root = user32.GetAncestor(int(hwnd), 2)  # GA_ROOT
            return int(root or hwnd)
        except Exception:
            return None

    def select_window(self) -> Optional[str]:
        """Select the window under the finger cursor and bring it to the front.

        Windows with no title (or the HUD) are skipped; then the window in
        front is used.
        """
        if not self.enabled:
            return None
        target = self._window_at_cursor()
        if target and self._is_excluded(target):
            target = None
        if target:
            try:
                if win32gui.IsIconic(target):
                    win32gui.ShowWindow(target, win32con.SW_RESTORE)
            except Exception:
                pass
        if not target:
            windows = self._collect_windows()
            if not windows:
                return None
            target = windows[0]
        self.selected_hwnd = int(target)
        self._activate_window(target)
        return self._get_title(target) or "Window"

    def begin_drag(self, norm_x: float, norm_y: float) -> Optional[str]:
        if not self.enabled or not _HAVE_WIN32:
            return None
        hwnd = self._pick_target_window()
        if not hwnd:
            return None
        try:
            # Refresh screen metrics in case resolution changed
            self._screen_w, self._screen_h = self._get_screen_size()
            # Bring the target forward, so the pinch drags the window the user
            # sees now, not an older window behind it.
            self._activate_window(hwnd)
            self.selected_hwnd = int(hwnd)
            # Restore if maximized so it can be dragged freely.
            # pywin32 has no IsZoomed helper, so ask Windows directly.
            try:
                zoomed = bool(ctypes.windll.user32.IsZoomed(int(hwnd)))
            except Exception:
                zoomed = False
            if zoomed:
                win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
                time.sleep(0.02)
            left, top, _right, _bottom = win32gui.GetWindowRect(hwnd)
            self._dragging_hwnd = hwnd
            self._dragging_title = self._get_title(hwnd) or "Active Window"
            self._start_win_x = int(left)
            self._start_win_y = int(top)
            self._start_hand_x = float(norm_x)
            self._start_hand_y = float(norm_y)
            return self._dragging_title
        except Exception:
            self.end_drag()
            return None

    def update_drag(self, norm_x: float, norm_y: float) -> bool:
        if not self.enabled or not _HAVE_WIN32 or not self._dragging_hwnd:
            return False
        hwnd = self._dragging_hwnd
        try:
            if not win32gui.IsWindow(hwnd):
                self.end_drag()
                return False
            dx = (float(norm_x) - self._start_hand_x) * self._screen_w * self.drag_gain
            dy = (float(norm_y) - self._start_hand_y) * self._screen_h * self.drag_gain
            new_x = int(round(self._start_win_x + dx))
            new_y = int(round(self._start_win_y + dy))
            # Clamp softly so window title bar never gets lost off-screen
            new_x = max(-int(self._screen_w * 0.65), min(self._screen_w - 140, new_x))
            new_y = max(0, min(self._screen_h - 60, new_y))
            ctypes.windll.user32.SetWindowPos(
                hwnd,
                0,
                new_x,
                new_y,
                0,
                0,
                self._SWP_NOSIZE | self._SWP_NOZORDER | self._SWP_NOACTIVATE,
            )
            return True
        except Exception:
            self.end_drag()
            return False

    def end_drag(self) -> None:
        self._dragging_hwnd = None
        self._dragging_title = ""

    def move_cursor(self, norm_x: float, norm_y: float) -> bool:
        """Move the PC mouse cursor from the finger position.

        Only the middle part of the camera view is used, so the user does not
        have to reach the frame edge to reach the screen edge. This makes the
        pointer fast and sensitive.
        """
        if not self.enabled or not _IS_WINDOWS:
            return False
        try:
            nx = (float(norm_x) - 0.18) / 0.64
            ny = (float(norm_y) - 0.18) / 0.64
            nx = max(0.0, min(1.0, nx))
            ny = max(0.0, min(1.0, ny))
            tx = nx * max(1, self._screen_w - 1)
            ty = ny * max(1, self._screen_h - 1)
            if self._cursor_x is None or self._cursor_y is None:
                self._cursor_x, self._cursor_y = tx, ty
            else:
                self._cursor_x += (tx - self._cursor_x) * 0.42
                self._cursor_y += (ty - self._cursor_y) * 0.42
            ctypes.windll.user32.SetCursorPos(
                int(round(self._cursor_x)), int(round(self._cursor_y))
            )
            return True
        except Exception:
            return False

    def show_desktop(self) -> bool:
        """Toggle Windows main desktop (Win+D)."""
        if not self.enabled or not _IS_WINDOWS:
            return False
        now = time.time()
        if now - self._last_desktop_time < 0.7:
            return False
        self._last_desktop_time = now
        try:
            user32 = ctypes.windll.user32
            user32.keybd_event(self._VK_LWIN, 0, 0, 0)
            user32.keybd_event(self._VK_D, 0, 0, 0)
            time.sleep(0.03)
            user32.keybd_event(self._VK_D, 0, self._KEYEVENTF_KEYUP, 0)
            user32.keybd_event(self._VK_LWIN, 0, self._KEYEVENTF_KEYUP, 0)
            return True
        except Exception:
            return False


# ─────────────────────────────────────────────────────────────────────────────
# Hand AI: MediaPipe Tasks hand landmarker (21 points per hand)
# ─────────────────────────────────────────────────────────────────────────────

def _hand_model_path() -> Optional[str]:
    """Path of the bundled hand landmark model, or None."""
    here = os.path.dirname(os.path.abspath(__file__))
    roots = [here, getattr(sys, "_MEIPASS", "")]
    for root in roots:
        if not root:
            continue
        for parts in (("models", "hand_landmarker.task"),
                      ("core", "models", "hand_landmarker.task")):
            path = os.path.join(root, *parts)
            if os.path.isfile(path):
                return path
    return None


def _create_hand_landmarker():
    """Start the hand landmarker in VIDEO mode. Returns None when unavailable."""
    if not _HAVE_MEDIAPIPE or _mp_vision is None:
        return None
    model = _hand_model_path()
    if model is None:
        print("[Gesture] hand_landmarker.task is missing, using OpenCV fallback.")
        return None
    try:
        from mediapipe.tasks.python import BaseOptions

        options = _mp_vision.HandLandmarkerOptions(
            base_options=BaseOptions(model_asset_path=model),
            running_mode=_mp_vision.RunningMode.VIDEO,
            num_hands=1,
            min_hand_detection_confidence=0.35,
            min_hand_presence_confidence=0.35,
            min_tracking_confidence=0.35,
        )
        return _mp_vision.HandLandmarker.create_from_options(options)
    except Exception as exc:
        print(f"[Gesture] Hand AI could not start: {exc}")
        return None


def _hand_metrics(pts) -> dict:
    """Openness, pinch strength and pointer point from 21 hand landmarks."""
    wrist = pts[0]
    mid_mcp = pts[9]
    palm = max(0.04, math.hypot(mid_mcp[0] - wrist[0], mid_mcp[1] - wrist[1]))

    ratios = []
    for tip_i, mcp_i in ((8, 5), (12, 9), (16, 13), (20, 17)):
        d_tip = math.hypot(pts[tip_i][0] - wrist[0], pts[tip_i][1] - wrist[1])
        d_mcp = max(0.03, math.hypot(pts[mcp_i][0] - wrist[0], pts[mcp_i][1] - wrist[1]))
        ratios.append(d_tip / d_mcp)
    avg_ratio = sum(ratios) / len(ratios)

    # Wrist-to-fingertip / wrist-to-knuckle: open hand is far, fist is short.
    openness = max(0.0, min(1.0, (avg_ratio - 1.05) / 0.85))

    thumb = pts[4]
    index = pts[8]
    pinch_ratio = math.hypot(index[0] - thumb[0], index[1] - thumb[1]) / palm
    # Strict touch-only pinch: tips must nearly/actually touch relative to palm size.
    # ~0.16 = touching firmly, ~0.36 = separated (0.0 strength).
    pinch = max(0.0, min(1.0, (0.36 - pinch_ratio) / 0.20))

    # A closed fist also brings thumb and index tips together. Only count a
    # pinch when the index finger is out straight, so a fist stays a fist.
    d_index_tip = math.hypot(index[0] - wrist[0], index[1] - wrist[1])
    d_index_pip = max(0.03, math.hypot(pts[6][0] - wrist[0], pts[6][1] - wrist[1]))
    index_ext = d_index_tip / d_index_pip
    if index_ext < 0.90:
        pinch = 0.0

    # Finger states: True when the finger is straight out. Used for the
    # 1-finger (index only) select gesture.
    ups = []
    for tip_i, pip_i in ((8, 6), (12, 10), (16, 14), (20, 18)):
        d_tip = math.hypot(pts[tip_i][0] - wrist[0], pts[tip_i][1] - wrist[1])
        d_pip = max(0.03, math.hypot(pts[pip_i][0] - wrist[0], pts[pip_i][1] - wrist[1]))
        ups.append(d_tip / d_pip > 1.04)
    index_only = bool(ups[0] and not any(ups[1:]))

    px = (thumb[0] + index[0]) * 0.5
    py = (thumb[1] + index[1]) * 0.5
    return {
        "openness": openness,
        "pinch": pinch,
        "px": px,
        "py": py,
        "cx": mid_mcp[0],
        "cy": mid_mcp[1],
        "index_only": index_only,
        "index_x": index[0],
        "index_y": index[1],
    }


# ─────────────────────────────────────────────────────────────────────────────
# Adaptive Gesture State Machine (testable independently of camera)
# ─────────────────────────────────────────────────────────────────────────────

class AdaptiveGestureStateMachine:
    """
    Turns continuous normalized signals (openness, pinch_strength, hand_detected)
    into adaptive, debounced PC control events:
      - Pinch start / move / end (to drag the active window)
      - Single open -> close hand  (to show main desktop)
      - Double open -> close hand  (to close live HUD and stop gestures)
    """

    def __init__(
        self,
        double_cycle_window: float = 1.65,
        confirm_frames: int = 3,
    ):
        self.double_cycle_window = float(double_cycle_window)
        self.confirm_frames = max(1, int(confirm_frames))

        # Adaptive openness bounds (dynamically refined during use)
        self._obs_min_open: float = 0.25
        self._obs_max_open: float = 0.85
        self._calibrating: bool = False
        self._cal_end_time: float = 0.0
        self._cal_samples: list[float] = []

        # Hysteresis thresholds (computed adaptively)
        self.open_thresh: float = 0.62
        self.close_thresh: float = 0.36
        # Touch-only pinch thresholds (lower sensitivity against false drags)
        self.pinch_enter: float = 0.72
        self.pinch_exit: float = 0.42

        # Smoothed signals
        self.smooth_openness: float = 0.5
        self.smooth_pinch: float = 0.0
        self.smooth_px: Optional[float] = None
        self.smooth_py: Optional[float] = None

        # Hand pose state ("UNKNOWN" | "OPEN" | "CLOSED")
        self.hand_pose: str = "UNKNOWN"
        self._pose_candidate: str = "UNKNOWN"
        self._pose_frames: int = 0

        # Pinch state
        self.is_pinching: bool = False
        self._pinch_frames: int = 0

        # Open->Close cycle tracking
        self._cycle_count: int = 0
        self._last_cycle_time: float = 0.0
        self._cycle_deadline: float = 0.0
        self._last_action_label: str = "READY"
        self._last_action_time: float = 0.0

    def start_calibration(self, duration: float = 1.8) -> None:
        self._calibrating = True
        self._cal_end_time = time.time() + max(0.5, duration)
        self._cal_samples.clear()
        self._last_action_label = "ADAPTIVE CALIBRATION..."
        self._last_action_time = time.time()

    @property
    def is_calibrating(self) -> bool:
        return self._calibrating

    def reset(self) -> None:
        self.hand_pose = "UNKNOWN"
        self._pose_candidate = "UNKNOWN"
        self._pose_frames = 0
        self.is_pinching = False
        self._pinch_frames = 0
        self._cycle_count = 0
        self._cycle_deadline = 0.0
        self.smooth_px = None
        self.smooth_py = None

    def _update_adaptive_thresholds(self, openness: float, now: float) -> None:
        if self._calibrating:
            self._cal_samples.append(openness)
            if now >= self._cal_end_time:
                self._calibrating = False
                if len(self._cal_samples) >= 8:
                    lo = float(np.percentile(self._cal_samples, 15))
                    hi = float(np.percentile(self._cal_samples, 85))
                    if hi - lo >= 0.18:
                        self._obs_min_open = max(0.05, min(0.45, lo))
                        self._obs_max_open = min(0.98, max(0.58, hi))
                self._recompute_thresholds()
                self._last_action_label = "CALIBRATED"
                self._last_action_time = now
            return

        # Slow online adaptation (never lets thresholds collapse)
        if openness < self._obs_min_open:
            self._obs_min_open = max(0.05, self._obs_min_open * 0.90 + openness * 0.10)
        elif openness > self._obs_max_open:
            self._obs_max_open = min(0.98, self._obs_max_open * 0.90 + openness * 0.10)
        self._recompute_thresholds()

    def _recompute_thresholds(self) -> None:
        span = max(0.32, self._obs_max_open - self._obs_min_open)
        self.close_thresh = max(0.20, min(0.44, self._obs_min_open + span * 0.28))
        self.open_thresh = max(self.close_thresh + 0.18, min(0.76, self._obs_min_open + span * 0.68))

    def step(
        self,
        now: float,
        hand_detected: bool,
        openness: float,
        pinch_strength: float,
        px: float,
        py: float,
    ) -> dict:
        """
        Advance the state machine by one frame.
        Returns a dict containing events:
          - ``pinch_event``: None | "start" | "move" | "end"
          - ``desktop_triggered``: bool
          - ``close_hud_triggered``: bool
          - ``gesture_label``: str
          - ``cycle_count``: int
          - ``cycle_progress``: float (0..1 remaining time before 1x fires)
          - ``smooth_px``, ``smooth_py``: float
        """
        events = {
            "pinch_event": None,
            "desktop_triggered": False,
            "close_hud_triggered": False,
            "gesture_label": "NO HAND",
            "cycle_count": self._cycle_count,
            "cycle_progress": 0.0,
            "smooth_px": px,
            "smooth_py": py,
            "openness": self.smooth_openness,
            "pinch_strength": self.smooth_pinch,
            "calibrating": self._calibrating,
            "last_action": self._last_action_label if (now - self._last_action_time < 2.2) else "",
        }

        # Check pending single OPEN->CLOSE timeout (triggers Show Desktop)
        if self._cycle_count == 1 and self._cycle_deadline > 0.0:
            remaining = self._cycle_deadline - now
            if remaining <= 0.0:
                # Timeout: forget the half cycle. Nothing else happens.
                self._cycle_count = 0
                self._cycle_deadline = 0.0
            else:
                events["cycle_progress"] = max(0.0, min(1.0, remaining / self.double_cycle_window))
                events["cycle_count"] = 1

        if not hand_detected:
            if self.is_pinching:
                self.is_pinching = False
                events["pinch_event"] = "end"
            self.smooth_px = None
            self.smooth_py = None
            self._pinch_frames = 0
            self.smooth_pinch *= 0.72
            self.smooth_openness = self.smooth_openness * 0.85 + 0.5 * 0.15
            self._pose_candidate = "UNKNOWN"
            self._pose_frames = 0
            events["openness"] = self.smooth_openness
            events["pinch_strength"] = self.smooth_pinch
            if self._cycle_count == 1:
                events["gesture_label"] = "CYCLE 1/2 — REPEAT TO EXIT"
            return events

        # Smooth signals adaptively
        openness = max(0.0, min(1.0, float(openness)))
        pinch_strength = max(0.0, min(1.0, float(pinch_strength)))
        self.smooth_openness = self.smooth_openness * 0.55 + openness * 0.45
        self.smooth_pinch = self.smooth_pinch * 0.45 + pinch_strength * 0.55

        self._update_adaptive_thresholds(self.smooth_openness, now)

        # Smooth pointer coords (adaptive gain: slower for small jitters, faster for large moves)
        if self.smooth_px is None or self.smooth_py is None:
            self.smooth_px, self.smooth_py = float(px), float(py)
        else:
            dist = math.hypot(px - self.smooth_px, py - self.smooth_py)
            alpha = 0.25 if dist < 0.015 else (0.58 if dist > 0.06 else 0.40)
            self.smooth_px += (px - self.smooth_px) * alpha
            self.smooth_py += (py - self.smooth_py) * alpha

        events["smooth_px"] = self.smooth_px
        events["smooth_py"] = self.smooth_py
        events["openness"] = self.smooth_openness
        events["pinch_strength"] = self.smooth_pinch

        # ── Pinch hysteresis (for dragging active window) ──────────────────────
        if not self.is_pinching:
            if self.smooth_pinch >= self.pinch_enter:
                self._pinch_frames += 1
                if self._pinch_frames >= self.confirm_frames:
                    self.is_pinching = True
                    events["pinch_event"] = "start"
                    # Cancel any half-open cycle if user started pinching to drag
                    if self._cycle_count == 1:
                        self._cycle_count = 0
                        self._cycle_deadline = 0.0
                    self._last_action_label = "PINCH GRAB"
                    self._last_action_time = now
            else:
                self._pinch_frames = 0
        else:
            if self.smooth_pinch <= self.pinch_exit:
                self._pinch_frames = 0
                self.is_pinching = False
                events["pinch_event"] = "end"
                self._last_action_label = "WINDOW RELEASED"
                self._last_action_time = now
            else:
                events["pinch_event"] = "move"

        if self.is_pinching:
            events["gesture_label"] = "PINCH DRAG"
            events["cycle_count"] = self._cycle_count
            events["last_action"] = self._last_action_label
            return events

        # ── OPEN ↔ CLOSED hysteresis state machine ─────────────────────────────
        target_pose = self.hand_pose
        if self.smooth_openness >= self.open_thresh:
            target_pose = "OPEN"
        elif self.smooth_openness <= self.close_thresh:
            target_pose = "CLOSED"

        if target_pose != self.hand_pose and target_pose in ("OPEN", "CLOSED"):
            if target_pose == self._pose_candidate:
                self._pose_frames += 1
            else:
                self._pose_candidate = target_pose
                self._pose_frames = 1

            if self._pose_frames >= self.confirm_frames:
                prev_pose = self.hand_pose
                self.hand_pose = target_pose
                self._pose_frames = 0

                if prev_pose == "OPEN" and target_pose == "CLOSED":
                    # Completed one OPEN → CLOSE hand gesture!
                    if self._cycle_count == 1 and now <= self._cycle_deadline:
                        # Second OPEN → CLOSE within window => CLOSE HUD & GESTURES
                        self._cycle_count = 0
                        self._cycle_deadline = 0.0
                        events["close_hud_triggered"] = True
                        events["cycle_count"] = 2
                        events["cycle_progress"] = 0.0
                        self._last_action_label = "2× CYCLE → CLOSING HUD"
                        self._last_action_time = now
                    else:
                        # First OPEN → CLOSE => wait briefly to distinguish 1x vs 2x
                        self._cycle_count = 1
                        self._last_cycle_time = now
                        self._cycle_deadline = now + self.double_cycle_window
                        events["cycle_count"] = 1
                        events["cycle_progress"] = 1.0
                        self._last_action_label = "CYCLE 1/2 — REPEAT TO CLOSE"
                        self._last_action_time = now
        else:
            self._pose_frames = 0

        if self._calibrating:
            events["gesture_label"] = "ADAPTIVE CAL"
        elif self._cycle_count == 1:
            events["gesture_label"] = "CYCLE 1/2 • REPEAT TO CLOSE"
        elif self.hand_pose == "OPEN":
            events["gesture_label"] = "OPEN HAND"
        elif self.hand_pose == "CLOSED":
            events["gesture_label"] = "CLOSED FIST"
        else:
            events["gesture_label"] = "TRACKING"

        events["cycle_count"] = self._cycle_count
        events["last_action"] = self._last_action_label if (now - self._last_action_time < 2.2) else ""
        return events


class WindowSelectGesture:
    """One index finger: move the cursor, then shake to select the window.

    Steps:
      1. Show only the index finger. Its movement moves the PC cursor.
      2. Put the cursor on the window or tab you want.
      3. Shake the finger left-right in the same place.
    ``update()`` returns True one time, when the shake is complete.

    A wide, steady move of the cursor does not count as a shake. The shake
    must stay in a small area and change direction three times.
    """

    def __init__(self):
        self.history = 0.85        # seconds of finger history used
        self.min_amp = 0.015       # width of one back-and-forth move
        self.reversals_needed = 3
        self.max_spread = 0.36     # allow slight drift when shaking over a new window
        self.min_span = 0.24       # the shake needs some time
        self.cooldown = 0.65       # short cooldown so switching windows feels instant

        self._samples: collections.deque = collections.deque(maxlen=120)
        self.hint = ""
        self.last_select_time = -10.0

    def reset(self) -> None:
        self._samples.clear()
        self.hint = ""

    def _count_reversals(self, xs) -> int:
        reversals = 0
        direction = 0
        extreme = xs[0]
        for v in xs:
            if direction == 0:
                if v - extreme >= self.min_amp:
                    direction = 1
                    extreme = v
                elif extreme - v >= self.min_amp:
                    direction = -1
                    extreme = v
            elif direction > 0:
                if v > extreme:
                    extreme = v
                elif extreme - v >= self.min_amp:
                    direction = -1
                    extreme = v
                    reversals += 1
            else:
                if v < extreme:
                    extreme = v
                elif v - extreme >= self.min_amp:
                    direction = 1
                    extreme = v
                    reversals += 1
        return reversals

    def update(self, now: float, active: bool, x: float) -> bool:
        while self._samples and now - self._samples[0][0] > self.history:
            self._samples.popleft()

        if not active:
            self.hint = ""
            return False

        # If the user just jumped far away to point at a different window,
        # start a fresh shake window at the new location instead of letting
        # the travel distance poison spread().
        if self._samples and abs(float(x) - self._samples[-1][1]) > 0.14:
            self._samples.clear()

        self._samples.append((float(now), float(x)))

        if len(self._samples) < 7:
            self.hint = "1 FINGER → SHAKE TO SELECT"
            return False

        # Trim oldest points if they exceed max_spread so moving onto a new
        # window and immediately shaking still registers cleanly.
        while len(self._samples) > 7:
            xs_chk = [v for _, v in self._samples]
            if (max(xs_chk) - min(xs_chk)) <= self.max_spread:
                break
            self._samples.popleft()

        xs = [v for _, v in self._samples]
        span = float(now) - self._samples[0][0]
        spread = max(xs) - min(xs)
        if span < self.min_span or spread > self.max_spread:
            self.hint = "1 FINGER → SHAKE TO SELECT"
            return False

        reversals = self._count_reversals(xs)
        if reversals >= self.reversals_needed and (now - self.last_select_time) > self.cooldown:
            self._samples.clear()
            self.last_select_time = float(now)
            self.hint = "WINDOW SELECTED"
            return True

        self.hint = "SHAKE TO SELECT WINDOW" if reversals >= 1 else "1 FINGER → SHAKE TO SELECT"
        return False


# ─────────────────────────────────────────────────────────────────────────────
# Camera selection helpers
# ─────────────────────────────────────────────────────────────────────────────

def _frame_is_usable(frame: np.ndarray) -> bool:
    """True when a frame holds a real camera picture.

    Only empty frames and pure random-noise frames (a virtual camera with no
    source) are rejected. A dark picture is still a picture.
    """
    try:
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
        if gray.size == 0:
            return False
        std = float(gray.std())
        if std < 20.0:
            return True
        dx = np.abs(np.diff(gray.astype(np.float32), axis=1)).mean()
        dy = np.abs(np.diff(gray.astype(np.float32), axis=0)).mean()
        neighbor_diff = 0.5 * (float(dx) + float(dy))
        return neighbor_diff <= 0.75 * std
    except Exception:
        return False


def _camera_backends() -> list:
    backends = []
    if _IS_WINDOWS:
        for name in ("CAP_DSHOW", "CAP_MSMF"):
            if hasattr(cv2, name):
                backends.append(getattr(cv2, name))
    backends.append(cv2.CAP_ANY)
    return backends


def _open_index(index: int, backend: int) -> Optional[cv2.VideoCapture]:
    try:
        cap = cv2.VideoCapture(index, backend)
        if cap is None or not cap.isOpened():
            if cap is not None:
                cap.release()
            return None
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
        cap.set(cv2.CAP_PROP_FPS, 30)
        return cap
    except Exception:
        return None


def _camera_score(cap: cv2.VideoCapture, warmup: int = 10) -> float:
    """Read some frames and return an image-detail score. -1 = no frame at all."""
    frames = 0
    best = 0.0
    for _ in range(warmup):
        try:
            ret, frame = cap.read()
        except Exception:
            break
        if ret and frame is not None and frame.size > 0:
            frames += 1
            if _frame_is_usable(frame):
                gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
                best = max(best, float(gray.std()))
    if frames == 0:
        return -1.0
    return best


def select_camera(preferred: int = 0, max_index: int = 5):
    """Return (index, backend, score) of the best working camera.

    A camera that opens and sends frames is accepted, even in a dark room.
    Noise-only virtual cameras are skipped when a real camera is available.
    Returns None when no camera sends a frame.
    """
    order = []
    if preferred is not None and 0 <= preferred < max_index:
        order.append(preferred)
    order.extend(i for i in range(max_index) if i not in order)

    for backend in _camera_backends():
        best = None
        for idx in order:
            cap = _open_index(idx, backend)
            if cap is None:
                continue
            score = _camera_score(cap)
            cap.release()
            if score < 0.0:
                continue
            if best is None or score > best[2]:
                best = (idx, backend, score)
            if score > 25.0:
                return best
        if best is not None:
            return best
    return None


def select_camera_index(preferred: int = 0, max_index: int = 5) -> int:
    """Backward compatible helper: only the camera number."""
    picked = select_camera(preferred, max_index)
    if picked is None:
        return preferred if preferred is not None and preferred >= 0 else 0
    return int(picked[0])


# ─────────────────────────────────────────────────────────────────────────────
# Main Gesture Tracker Worker
# ─────────────────────────────────────────────────────────────────────────────

class GestureTracker:
    """
    Camera-powered adaptive gesture tracker with live AI HUD frame annotations,
    native PC window dragging, desktop toggle, and 2× open/close shutdown.
    """

    def __init__(
        self,
        camera_index: int = 0,
        on_swipe: Optional[Callable[[str], None]] = None,
        on_pan: Optional[Callable[[float, float], None]] = None,
        on_finger_pointer: Optional[Callable[[float, float, str], None]] = None,
        on_frame: Optional[Callable[[np.ndarray], None]] = None,
        on_telemetry: Optional[Callable[[dict], None]] = None,
        on_close_hud: Optional[Callable[[], None]] = None,
        on_desktop_toggle: Optional[Callable[[], None]] = None,
        on_window_drag: Optional[Callable[[str, bool], None]] = None,
        on_window_select: Optional[Callable[[str], None]] = None,
        enable_pc_control: bool = True,
    ):
        self.camera_index = camera_index
        self.on_swipe = on_swipe
        self.on_pan = on_pan
        self.on_finger_pointer = on_finger_pointer
        self.on_frame = on_frame
        self.on_telemetry = on_telemetry
        self.on_close_hud = on_close_hud
        self.on_desktop_toggle = on_desktop_toggle
        self.on_window_drag = on_window_drag
        self.on_window_select = on_window_select

        self.pc_controller = PCWindowController()
        self.select_gesture = WindowSelectGesture()
        self.pc_controller.enabled = bool(enable_pc_control)

        self.state_machine = AdaptiveGestureStateMachine()

        self._running = False
        self._paused = False
        self._thread: Optional[threading.Thread] = None
        self._cap: Optional[cv2.VideoCapture] = None

        # Swipe tracking state
        self._last_x: Optional[float] = None
        self._last_y: Optional[float] = None
        self._last_pos_time: float = 0.0
        self._last_swipe_time: float = 0.0
        self._swipe_cooldown: float = 0.35

        # FPS counter
        self._fps_times: collections.deque[float] = collections.deque(maxlen=20)
        self._engine_name: str = "MEDIAPIPE AI" if _HAVE_MEDIAPIPE else "OPENCV ADAPTIVE CV"
        self._error_message: str = ""

        # Adaptive lighting helper for fallback mode
        self._clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def is_paused(self) -> bool:
        return self._paused

    @property
    def engine_name(self) -> str:
        return self._engine_name

    @property
    def last_error(self) -> str:
        return self._error_message

    def set_paused(self, paused: bool) -> None:
        self._paused = bool(paused)
        if self._paused:
            self.pc_controller.end_drag()

    def set_pc_control_enabled(self, enabled: bool) -> None:
        self.pc_controller.enabled = bool(enabled)
        if not enabled:
            self.pc_controller.end_drag()

    def set_excluded_hwnd(self, hwnd: Optional[int]) -> None:
        self.pc_controller.set_excluded_hwnd(hwnd)

    def add_excluded_hwnd(self, hwnd: Optional[int]) -> None:
        self.pc_controller.add_excluded_hwnd(hwnd)

    def calibrate(self) -> None:
        self.state_machine.start_calibration(1.8)

    def start(self) -> bool:
        if self._running:
            return True
        self._error_message = ""
        self._paused = False
        self.state_machine.reset()
        self._running = True
        self._thread = threading.Thread(
            target=self._worker_loop,
            daemon=True,
            name="ultravis-gesture-tracker",
        )
        self._thread.start()
        return True

    def stop(self) -> None:
        self._running = False
        self.pc_controller.end_drag()
        if self._thread and self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout=1.2)
        self._thread = None
        if self._cap:
            try:
                self._cap.release()
            except Exception:
                pass
            self._cap = None

    def _open_camera(self) -> Optional[cv2.VideoCapture]:
        # Pick a camera that really sends frames. Virtual cameras that only
        # show noise are skipped when a real camera exists.
        picked = select_camera(self.camera_index)
        if picked is not None:
            idx, backend, _score = picked
            if idx != self.camera_index:
                print(f"[Gesture] Camera index {self.camera_index} is not usable. "
                      f"Using camera index {idx}.")
            self.camera_index = idx
            cap = _open_index(idx, backend)
            if cap is not None:
                return cap

        # Last resort: any camera that opens, so the HUD never dies.
        for backend in _camera_backends():
            for idx in [self.camera_index] + [i for i in range(5) if i != self.camera_index]:
                cap = _open_index(idx, backend)
                if cap is not None:
                    print(f"[Gesture] Using camera index {idx} (no frame check).")
                    self.camera_index = idx
                    return cap
        return None

    def _worker_loop(self) -> None:
        try:
            self._cap = self._open_camera()
            if self._cap is None:
                self._error_message = f"Could not open a usable camera (index {self.camera_index})."
                self._emit_telemetry({
                    "engine": self._engine_name,
                    "fps": 0.0,
                    "gesture_label": "CAMERA ERROR",
                    "hand_detected": False,
                    "error": self._error_message,
                    "pc_control": self.pc_controller.enabled,
                })
                self._running = False
                return

            detector = _create_hand_landmarker()
            if detector is not None:
                self._engine_name = "MEDIAPIPE AI"
                try:
                    self._mediapipe_loop(detector)
                finally:
                    try:
                        detector.close()
                    except Exception:
                        pass
            else:
                self._engine_name = "OPENCV ADAPTIVE CV"
                self._opencv_adaptive_loop()
        except Exception as e:
            self._error_message = str(e)
            print(f"[Gesture] Worker error: {e}")
            self._emit_telemetry({
                "engine": self._engine_name,
                "fps": 0.0,
                "gesture_label": "CAMERA ERROR",
                "hand_detected": False,
                "error": self._error_message,
                "pc_control": self.pc_controller.enabled,
            })
        finally:
            self.pc_controller.end_drag()
            if self._cap:
                try:
                    self._cap.release()
                except Exception:
                    pass
                self._cap = None
            self._running = False

    def _compute_fps(self, now: float) -> float:
        self._fps_times.append(now)
        if len(self._fps_times) < 2:
            return 0.0
        dt = self._fps_times[-1] - self._fps_times[0]
        return (len(self._fps_times) - 1) / dt if dt > 1e-4 else 0.0

    def _emit_telemetry(self, payload: dict) -> None:
        if self.on_telemetry:
            try:
                self.on_telemetry(payload)
            except Exception:
                pass

    def _update_cursor(self, hand_detected: bool, cx: float, cy: float) -> None:
        """Finger position moves the PC mouse cursor."""
        if not hand_detected or self._paused or not self.pc_controller.enabled:
            return
        self.pc_controller.move_cursor(cx, cy)

    def _update_select_gesture(
        self,
        now: float,
        ev: dict,
        hand_detected: bool,
        index_only: bool,
        index_x: float,
    ) -> bool:
        """Index finger swipe → shake → select the current window."""
        active = bool(
            hand_detected
            and index_only
            and not self.pc_controller.is_dragging
            and ev.get("pinch_event") is None
        )
        fired = self.select_gesture.update(now, active, index_x)
        ev["select_triggered"] = fired
        if fired:
            ev["gesture_label"] = "SELECT WINDOW"
        elif self.select_gesture.hint and ev.get("gesture_label") not in (
            "PINCH DRAG",
            "NO HAND",
            "PAUSED",
        ):
            ev["gesture_label"] = self.select_gesture.hint
        return fired

    def _dispatch_events(self, now: float, ev: dict, hand_detected: bool, curr_x: float, curr_y: float, allow_swipe: bool) -> None:
        if self._paused:
            ev["gesture_label"] = "PAUSED"
            ev["pinch_event"] = None
            return

        # 1. Pinch → drag current foreground PC window + Ultravis news pointer
        p_ev = ev["pinch_event"]
        sx, sy = ev["smooth_px"], ev["smooth_py"]
        if p_ev == "start":
            title = self.pc_controller.begin_drag(sx, sy)
            if title and self.on_window_drag:
                try:
                    self.on_window_drag(title, True)
                except Exception:
                    pass
            if self.on_finger_pointer:
                try:
                    self.on_finger_pointer(sx, sy, "pick")
                except Exception:
                    pass
        elif p_ev == "move":
            self.pc_controller.update_drag(sx, sy)
            if self.on_finger_pointer:
                try:
                    self.on_finger_pointer(sx, sy, "pick")
                except Exception:
                    pass
        elif p_ev == "end":
            was_dragging = self.pc_controller.is_dragging
            self.pc_controller.end_drag()
            if was_dragging and self.on_window_drag:
                try:
                    self.on_window_drag("", False)
                except Exception:
                    pass
            if self.on_finger_pointer:
                try:
                    self.on_finger_pointer(sx, sy, "release")
                except Exception:
                    pass

        # 1b. Index swipe → shake → select the current window
        if ev.get("select_triggered"):
            title = self.pc_controller.select_window()
            if title:
                ev["last_action"] = f"SELECTED: {title}"
                if self.on_window_select:
                    try:
                        self.on_window_select(title)
                    except Exception:
                        pass

        # 2. Single OPEN→CLOSE → Show Main Desktop (Win+D)
        if ev["desktop_triggered"]:
            self.pc_controller.show_desktop()
            if self.on_desktop_toggle:
                try:
                    self.on_desktop_toggle()
                except Exception:
                    pass

        # 3. Double OPEN→CLOSE → Close Live HUD & Stop Gestures
        if ev["close_hud_triggered"]:
            self._running = False
            self.pc_controller.end_drag()
            if self.on_close_hud:
                try:
                    self.on_close_hud()
                except Exception:
                    pass
            return

        # 4. Existing full-hand swipe to switch HUD face/core
        if hand_detected and allow_swipe and not self.pc_controller.is_dragging:
            if self._last_x is not None and self._last_y is not None:
                dt = now - self._last_pos_time
                if 0.015 < dt < 0.35:
                    vel_x = (curr_x - self._last_x) / dt
                    vel_y = (curr_y - self._last_y) / dt
                    if now - self._last_swipe_time > self._swipe_cooldown:
                        if abs(vel_x) > 1.15 and abs(vel_x) > abs(vel_y) * 1.20:
                            direction = "right" if vel_x > 0 else "left"
                            self._last_swipe_time = now
                            if self.on_swipe:
                                try:
                                    self.on_swipe(direction)
                                except Exception:
                                    pass
                        elif abs(vel_y) > 1.25 and abs(vel_y) > abs(vel_x) * 1.20:
                            direction = "down" if vel_y > 0 else "up"
                            self._last_swipe_time = now
                            if self.on_swipe:
                                try:
                                    self.on_swipe(direction)
                                except Exception:
                                    pass

        # 5. Smooth avatar glance pan
        if hand_detected and self.on_pan and not self.pc_controller.is_dragging:
            try:
                pan_x = (curr_x - 0.5) * 2.0
                pan_y = (curr_y - 0.5) * 2.0
                self.on_pan(pan_x, pan_y)
            except Exception:
                pass

        if hand_detected:
            self._last_x = curr_x
            self._last_y = curr_y
            self._last_pos_time = now
        else:
            self._last_x = None
            self._last_y = None

    # ── HUD Frame Overlay Helpers ─────────────────────────────────────────────
    def _draw_hud_reticles(self, frame: np.ndarray, ev: dict, fps: float) -> None:
        h, w = frame.shape[:2]
        is_pinch = self.state_machine.is_pinching
        color = (0, 200, 255) if is_pinch else (20, 255, 57)  # Amber-gold on pinch, neon green otherwise
        if ev.get("cycle_count") == 1:
            color = (0, 180, 255)

        # Corner tactical brackets
        bl = 20
        th = 2
        for (x0, y0, dx, dy) in (
            (8, 8, bl, bl),
            (w - 8, 8, -bl, bl),
            (8, h - 8, bl, -bl),
            (w - 8, h - 8, -bl, -bl),
        ):
            cv2.line(frame, (x0, y0), (x0 + dx, y0), color, th, cv2.LINE_AA)
            cv2.line(frame, (x0, y0), (x0, y0 + dy), color, th, cv2.LINE_AA)

        # Top status pill
        label = str(ev.get("gesture_label", "TRACKING"))
        fps_txt = f"{fps:4.1f} FPS"
        cv2.rectangle(frame, (14, 14), (245, 42), (4, 18, 4), -1)
        cv2.rectangle(frame, (14, 14), (245, 42), color, 1)
        cv2.putText(frame, label[:22], (22, 33), cv2.FONT_HERSHEY_SIMPLEX, 0.52, color, 1, cv2.LINE_AA)
        cv2.putText(frame, fps_txt, (w - 92, 32), cv2.FONT_HERSHEY_SIMPLEX, 0.48, (145, 222, 131), 1, cv2.LINE_AA)

        # Countdown bar during CYCLE 1/2
        prog = float(ev.get("cycle_progress", 0.0))
        if prog > 0.0:
            bar_w = int((w - 28) * prog)
            cv2.rectangle(frame, (14, h - 18), (w - 14, h - 10), (12, 36, 8), -1)
            cv2.rectangle(frame, (14, h - 18), (14 + bar_w, h - 10), (0, 200, 255), -1)

    # ── MEDIAPIPE 21-LANDMARK AI LOOP ─────────────────────────────────────────
    def _mediapipe_loop(self, detector) -> None:
        last_ts = 0
        while self._running:
            ret, frame = self._cap.read()
            if not ret or frame is None:
                time.sleep(0.025)
                continue

            frame = cv2.flip(frame, 1)
            h, w = frame.shape[:2]
            now = time.time()

            hand_detected = False
            openness = 0.0
            pinch_strength = 0.0
            curr_x, curr_y = 0.5, 0.5
            px, py = 0.5, 0.5
            allow_swipe = False
            index_only = False
            index_x = 0.5
            index_y = 0.5
            pts = None

            ts = int(now * 1000)
            if ts <= last_ts:
                ts = last_ts + 1
            last_ts = ts
            try:
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
                result = detector.detect_for_video(image, ts)
                if getattr(result, "hand_landmarks", None):
                    pts = [(float(lm.x), float(lm.y)) for lm in result.hand_landmarks[0]]
            except Exception:
                pts = None

            if pts is not None and len(pts) >= 21:
                hand_detected = True
                m = _hand_metrics(pts)
                openness = m["openness"]
                pinch_strength = m["pinch"]
                px, py = m["px"], m["py"]
                curr_x, curr_y = m["cx"], m["cy"]
                index_only = bool(m.get("index_only", False))
                index_x = float(m.get("index_x", px))
                index_y = float(m.get("index_y", py))
                allow_swipe = openness > 0.72

                # Draw AI hand skeleton
                pix = [(int(x * w), int(y * h)) for x, y in pts]
                bone_col = (0, 200, 255) if self.state_machine.is_pinching else (30, 255, 65)
                for a, b in _HAND_CONNECTIONS:
                    cv2.line(frame, pix[a], pix[b], bone_col, 2, cv2.LINE_AA)
                for i, pt in enumerate(pix):
                    r = 5 if i in (4, 8, 12, 16, 20) else 3
                    cv2.circle(frame, pt, r, (240, 255, 240), -1, cv2.LINE_AA)
                    cv2.circle(frame, pt, r + 1, bone_col, 1, cv2.LINE_AA)

                # Pinch vector and lock ring between thumb and index tip
                p_pt = (int(px * w), int(py * h))
                cv2.line(frame, pix[4], pix[8], (0, 220, 255), 2, cv2.LINE_AA)
                ring_r = int(12 + (1.0 - pinch_strength) * 18)
                cv2.circle(
                    frame, p_pt, ring_r,
                    (0, 220, 255) if pinch_strength >= 0.72 else (140, 220, 140),
                    2, cv2.LINE_AA,
                )

            ev = self.state_machine.step(now, hand_detected, openness, pinch_strength, px, py)
            self._update_select_gesture(now, ev, hand_detected, index_only, index_x)
            # Index finger moves the PC cursor; a folded hand uses the palm.
            self._update_cursor(
                hand_detected,
                index_x if index_only else curr_x,
                index_y if index_only else curr_y,
            )
            self._dispatch_events(now, ev, hand_detected, curr_x, curr_y, allow_swipe)

            fps = self._compute_fps(now)
            self._draw_hud_reticles(frame, ev, fps)

            self._emit_telemetry({
                "engine": self._engine_name,
                "fps": fps,
                "hand_detected": hand_detected,
                "openness": ev["openness"],
                "pinch_strength": ev["pinch_strength"],
                "gesture_label": ev["gesture_label"],
                "cycle_count": ev["cycle_count"],
                "cycle_progress": ev["cycle_progress"],
                "is_pinching": self.state_machine.is_pinching,
                "dragging_window": self.pc_controller.active_window_title if self.pc_controller.is_dragging else "",
                "active_window": self.pc_controller.active_window_title,
                "calibrating": ev["calibrating"],
                "last_action": ev["last_action"],
                "pc_control": self.pc_controller.enabled,
                "paused": self._paused,
            })

            if self.on_frame:
                try:
                    self.on_frame(frame)
                except Exception:
                    pass

            time.sleep(0.008)

    # ── OPENCV ADAPTIVE SKIN + MOTION + CONVEX HULL FALLBACK ──────────────────
    def _build_adaptive_hand_mask(self, frame: np.ndarray, bg_sub: cv2.BackgroundSubtractor) -> np.ndarray:
        """Fuse adaptive YCrCb/HSV skin mask with motion foreground mask."""
        # Contrast-stabilize luminance slightly for dim/bright rooms
        ycrcb = cv2.cvtColor(frame, cv2.COLOR_BGR2YCrCb)
        y_ch, cr_ch, cb_ch = cv2.split(ycrcb)
        y_norm = self._clahe.apply(y_ch)
        ycrcb_eq = cv2.merge((y_norm, cr_ch, cb_ch))

        skin_ycrcb = cv2.inRange(ycrcb_eq, np.array([40, 130, 75]), np.array([255, 178, 132]))
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
        skin_hsv = cv2.inRange(hsv, np.array([0, 28, 45]), np.array([26, 200, 255]))
        skin_mask = cv2.bitwise_and(skin_ycrcb, skin_hsv)

        # Motion mask helps separate hand from static skin-toned walls/furniture
        gray = cv2.GaussianBlur(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (15, 15), 0)
        motion_mask = bg_sub.apply(gray)

        # Prefer skin+motion, but retain skin regions when the user holds a steady pinch
        fused = cv2.bitwise_or(
            cv2.bitwise_and(skin_mask, cv2.dilate(motion_mask, np.ones((9, 9), np.uint8))),
            skin_mask,
        )

        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
        fused = cv2.morphologyEx(fused, cv2.MORPH_OPEN, kernel, iterations=1)
        fused = cv2.morphologyEx(fused, cv2.MORPH_CLOSE, kernel, iterations=2)
        return fused

    def _opencv_adaptive_loop(self) -> None:
        bg_sub = cv2.createBackgroundSubtractorMOG2(history=40, varThreshold=32, detectShadows=False)
        pinch_hold_frames = 0
        face_det = _face_cascade()
        face_box = None
        frame_no = 0

        while self._running:
            ret, frame = self._cap.read()
            if not ret or frame is None:
                time.sleep(0.025)
                continue

            frame = cv2.flip(frame, 1)
            h, w = frame.shape[:2]
            now = time.time()

            frame_no += 1
            if face_det is not None and frame_no % 5 == 1:
                try:
                    small = cv2.resize(
                        cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (0, 0), fx=0.5, fy=0.5
                    )
                    faces = face_det.detectMultiScale(
                        small, scaleFactor=1.15, minNeighbors=5, minSize=(36, 36)
                    )
                    face_box = max(faces, key=lambda f: int(f[2]) * int(f[3])) if len(faces) else None
                except Exception:
                    face_box = None

            mask = self._build_adaptive_hand_mask(frame, bg_sub)
            if face_box is not None:
                fx, fy, fw, fh = (int(v * 2) for v in face_box)
                mx, my = int(fw * 0.30), int(fh * 0.35)
                x0, y0 = max(0, fx - mx), max(0, fy - my)
                x1, y1 = min(w, fx + fw + mx), min(h, fy + fh + my)
                mask[y0:y1, x0:x1] = 0
            contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            min_area = max(3200, int(w * h * 0.015))
            valid_cnts = [c for c in contours if cv2.contourArea(c) > min_area]

            hand_detected = False
            openness = 0.0
            pinch_strength = 0.0
            curr_x, curr_y = 0.5, 0.5
            px, py = 0.5, 0.5
            allow_swipe = False
            index_only = False
            index_x = 0.5

            if valid_cnts:
                c = max(valid_cnts, key=cv2.contourArea)
                area = cv2.contourArea(c)
                hull_pts = cv2.convexHull(c)
                hull_area = max(1.0, cv2.contourArea(hull_pts))
                solidity = area / hull_area  # Open hand ~0.50-0.72, Closed fist ~0.82-0.96

                bx, by, bw, bh = cv2.boundingRect(c)
                m = cv2.moments(c)
                if m["m00"] > 0:
                    cx = m["m10"] / m["m00"]
                    cy = m["m01"] / m["m00"]
                else:
                    cx = bx + bw * 0.5
                    cy = by + bh * 0.5

                curr_x = cx / w
                curr_y = cy / h
                hand_detected = True

                # Count deep convexity defects (valleys between extended fingers)
                finger_valleys = 0
                defect_points: list[tuple[int, int]] = []
                tip_points: list[tuple[int, int]] = []
                try:
                    hull_idx = cv2.convexHull(c, returnPoints=False)
                    if hull_idx is not None and len(hull_idx) > 3:
                        defects = cv2.convexityDefects(c, hull_idx)
                        if defects is not None:
                            for i in range(defects.shape[0]):
                                s, e, f, d = defects[i, 0]
                                start = tuple(c[s][0])
                                end = tuple(c[e][0])
                                far = tuple(c[f][0])
                                depth = d / 256.0
                                if depth < max(14.0, bh * 0.10):
                                    continue
                                a = math.hypot(end[0] - start[0], end[1] - start[1])
                                b_len = math.hypot(far[0] - start[0], far[1] - start[1])
                                c_len = math.hypot(end[0] - far[0], end[1] - far[1])
                                if b_len * c_len <= 1e-4:
                                    continue
                                cos_ang = max(-1.0, min(1.0, (b_len * b_len + c_len * c_len - a * a) / (2.0 * b_len * c_len)))
                                angle_deg = math.degrees(math.acos(cos_ang))
                                if angle_deg < 85.0:
                                    finger_valleys += 1
                                    defect_points.append(far)
                                    tip_points.append(start)
                                    tip_points.append(end)
                except Exception:
                    pass

                # Openness score fuses solidity (very reliable!) + finger valley count
                open_from_solidity = max(0.0, min(1.0, (0.90 - solidity) / 0.34))
                open_from_valleys = max(0.0, min(1.0, finger_valleys / 4.0))
                openness = open_from_solidity * 0.58 + open_from_valleys * 0.42
                allow_swipe = openness > 0.68

                # Pinch detection in OpenCV fallback:
                # 1–2 narrow finger valleys in mid-solidity band held steady indicates pinch
                # (keeps open palm and tight closed fist cleanly separated!)
                if finger_valleys in (1, 2) and 0.70 <= solidity <= 0.84:
                    pinch_hold_frames = min(10, pinch_hold_frames + 1)
                elif self.state_machine.is_pinching and 0.64 <= solidity <= 0.88:
                    pinch_hold_frames = max(4, pinch_hold_frames)
                else:
                    pinch_hold_frames = max(0, pinch_hold_frames - 2)

                pinch_strength = max(0.0, min(1.0, pinch_hold_frames / 6.0))
                if defect_points:
                    # Anchor pinch reticle near topmost valley/tip cluster
                    top_pt = min(defect_points, key=lambda p: p[1])
                    px, py = top_pt[0] / w, top_pt[1] / h
                else:
                    px, py = curr_x, curr_y

                # Draw adaptive contour + convex hull + AI keypoints
                draw_col = (0, 200, 255) if self.state_machine.is_pinching else (30, 255, 65)
                cv2.drawContours(frame, [hull_pts], -1, draw_col, 2, cv2.LINE_AA)
                cv2.drawContours(frame, [c], -1, (14, 150, 35), 1, cv2.LINE_AA)
                cv2.rectangle(frame, (bx, by), (bx + bw, by + bh), (18, 95, 24), 1)
                for dp in defect_points:
                    cv2.circle(frame, dp, 4, (0, 210, 255), -1, cv2.LINE_AA)
                for tp in tip_points[:8]:
                    cv2.circle(frame, tp, 5, (235, 255, 235), -1, cv2.LINE_AA)
                    cv2.circle(frame, tp, 7, draw_col, 1, cv2.LINE_AA)

                # Centroid crosshair
                icx, icy = int(cx), int(cy)
                cv2.drawMarker(frame, (icx, icy), draw_col, cv2.MARKER_CROSS, 18, 1, cv2.LINE_AA)
                cv2.putText(
                    frame,
                    f"V:{finger_valleys} S:{solidity:.2f}",
                    (bx, max(54, by - 6)),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.44,
                    (180, 255, 180),
                    1,
                    cv2.LINE_AA,
                )
            else:
                pinch_hold_frames = 0

            ev = self.state_machine.step(now, hand_detected, openness, pinch_strength, px, py)
            self._update_select_gesture(now, ev, hand_detected, index_only, index_x)
            self._update_cursor(hand_detected, curr_x, curr_y)
            self._dispatch_events(now, ev, hand_detected, curr_x, curr_y, allow_swipe)

            fps = self._compute_fps(now)
            self._draw_hud_reticles(frame, ev, fps)

            self._emit_telemetry({
                "engine": self._engine_name,
                "fps": fps,
                "hand_detected": hand_detected,
                "openness": ev["openness"],
                "pinch_strength": ev["pinch_strength"],
                "gesture_label": ev["gesture_label"],
                "cycle_count": ev["cycle_count"],
                "cycle_progress": ev["cycle_progress"],
                "is_pinching": self.state_machine.is_pinching,
                "dragging_window": self.pc_controller.active_window_title if self.pc_controller.is_dragging else "",
                "active_window": self.pc_controller.active_window_title,
                "calibrating": ev["calibrating"],
                "last_action": ev["last_action"],
                "pc_control": self.pc_controller.enabled,
                "paused": self._paused,
            })

            if self.on_frame:
                try:
                    self.on_frame(frame)
                except Exception:
                    pass

            time.sleep(0.016)
