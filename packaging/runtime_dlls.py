"""Collect and check the Microsoft C runtime DLLs that a clean Windows PC lacks.

PyInstaller bundles Python, but not the Visual C++ runtime that CPython, numpy,
OpenCV and PyQt6 link against. On a PC without the "Microsoft Visual C++
2015-2022 Redistributable" the frozen app stops at start with
"VCRUNTIME140.dll was not found". Windows 7 also lacks the Universal CRT
(api-ms-win-crt-*.dll).

Copying these files next to ULTRAVIS.exe removes both errors, needs no
administrator rights and no separate installer on the target PC.
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

# Needed by the Python DLL and by the compiled extensions. Missing any of these
# stops the frozen app before any of our code runs.
REQUIRED = (
    "vcruntime140.dll",
    "vcruntime140_1.dll",
    "msvcp140.dll",
)

# Linked by some extensions only; copied when the build machine has them.
OPTIONAL = (
    "msvcp140_1.dll",
    "msvcp140_2.dll",
    "concrt140.dll",
    "vcomp140.dll",
)

# Universal CRT. Present in Windows 10/11, missing on Windows 7 and 8.
UCRT_PREFIX = "api-ms-win-crt"
UCRT_EXTRA = ("ucrtbase.dll",)


def _candidate_dirs() -> list[Path]:
    dirs = [Path(sys.base_prefix), Path(sys.base_prefix) / "DLLs"]
    system_root = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    dirs.append(system_root / "System32")
    out: list[Path] = []
    for d in dirs:
        if d.is_dir() and d not in out:
            out.append(d)
    return out


def _find(name: str) -> Path | None:
    for d in _candidate_dirs():
        p = d / name
        if p.is_file():
            return p
    return None


def collect() -> tuple[list[Path], list[str]]:
    """Return (files found, required names not found) on the build machine."""
    found: list[Path] = []
    missing: list[str] = []

    for name in REQUIRED + OPTIONAL:
        p = _find(name)
        if p is not None:
            found.append(p)
        elif name in REQUIRED:
            missing.append(name)

    for d in _candidate_dirs():
        for ucrt in sorted(d.glob(f"{UCRT_PREFIX}*.dll")) + [
            d / n for n in UCRT_EXTRA
        ]:
            if ucrt.is_file() and ucrt not in found:
                found.append(ucrt)

    return found, missing


def copy_into(dest: Path) -> tuple[list[str], list[str]]:
    """Copy the runtime DLLs next to the frozen executable.

    Returns (copied names, missing required names).
    """
    dest.mkdir(parents=True, exist_ok=True)
    files, missing = collect()
    copied: list[str] = []
    for src in files:
        target = dest / src.name
        try:
            if not target.is_file() or target.stat().st_size != src.stat().st_size:
                shutil.copy2(src, target)
            copied.append(src.name)
        except OSError as exc:
            print(f"[runtime_dlls] WARNING: could not copy {src.name}: {exc}",
                  file=sys.stderr)
    return copied, missing


def verify(dest: Path) -> list[str]:
    """Return the required DLL names that are not in *dest*."""
    return [n for n in REQUIRED if not (dest / n).is_file()]
