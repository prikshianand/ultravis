"""
actions/get_time.py — Live timezone-aware local date & time for any country/PC.

Reads the host operating system's current local clock and timezone via
`datetime.now().astimezone()`, so it automatically reports the exact right time
whether the app is run in India (IST, UTC+05:30) or any other country/timezone.
"""
from __future__ import annotations

from datetime import datetime


def format_local_time_info() -> str:
    now = datetime.now().astimezone()
    tz_name = now.tzname() or "Local Time"
    offset = now.utcoffset()
    if offset is not None:
        total_min = int(offset.total_seconds() // 60)
        sign = "+" if total_min >= 0 else "-"
        hh, mm = divmod(abs(total_min), 60)
        utc_str = f"UTC{sign}{hh:02d}:{mm:02d}"
    else:
        utc_str = "UTC"
    date_str = now.strftime("%A, %B %d, %Y")
    time_12 = now.strftime("%I:%M:%S %p").lstrip("0")
    time_24 = now.strftime("%H:%M:%S")
    return f"Local time: {time_12} ({time_24}) on {date_str} [{tz_name}, {utc_str}]"


def get_current_time(
    parameters: dict = None,
    response=None,
    player=None,
    session_memory=None,
) -> str:
    info = format_local_time_info()
    print(f"[Time] {info}")
    return info


TOOL = {
    "name": "get_current_time",
    "description": (
        "Get the exact current local time, date, and timezone from this computer's clock "
        "(works automatically in India and in any other country where the app is installed). "
        "ALWAYS call this tool whenever the user asks what time it is, the current time, or today's date."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {},
        "required": [],
    },
    "handler": get_current_time,
}
