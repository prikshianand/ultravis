"""Fail-fast asset verification for ULTRAVIS Windows packaging."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

REQUIRED_FILES = [
    ("main.py", 1024),
    ("ui.py", 1024),
    ("core/prompt.txt", 128),
    ("core/face_model.obj", 4096),
    ("core/chief_logo.png", 1024),
    ("dashboard/static/app.html", 256),
    ("dashboard/static/login.html", 128),
    ("config/api_keys.example.json", 64),
]

REQUIRED_DIRS = [
    "actions",
    "plugins",
    "core",
    "memory",
    "dashboard/static",
]


def ensure_icon() -> Path:
    ico = ROOT / "config" / "jarvis.ico"
    if ico.exists() and ico.stat().st_size >= 512:
        return ico
    # Generate arc-reactor / ULTRAVIS icon if missing
    sys.path.insert(0, str(ROOT))
    from ui import MainWindow
    ico.parent.mkdir(parents=True, exist_ok=True)
    if not MainWindow._build_jarvis_icon(ico) or not ico.exists():
        raise RuntimeError(f"Failed to generate required icon at {ico}")
    return ico


def main() -> int:
    errors: list[str] = []

    for rel in REQUIRED_DIRS:
        p = ROOT / rel
        if not p.is_dir():
            errors.append(f"Missing required directory: {rel}")

    for rel, min_size in REQUIRED_FILES:
        p = ROOT / rel
        if not p.is_file():
            errors.append(f"Missing required asset: {rel}")
        elif p.stat().st_size < min_size:
            errors.append(
                f"Asset too small/truncated ({p.stat().st_size} < {min_size} bytes): {rel}"
            )

    try:
        ico = ensure_icon()
        print(f"[verify_assets] Icon verified: {ico.relative_to(ROOT)} ({ico.stat().st_size} bytes)")
    except Exception as exc:
        errors.append(str(exc))

    if errors:
        for err in errors:
            print(f"[verify_assets] ERROR: {err}", file=sys.stderr)
        return 1

    print(f"[verify_assets] All {len(REQUIRED_FILES)} assets and {len(REQUIRED_DIRS)} directories verified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
