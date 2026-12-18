"""Stage runtime directories, portable docs, and build-meta.json alongside ULTRAVIS.exe."""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST_DIR = ROOT / "dist" / "ULTRAVIS"

PORTABLE_README = """ULTRAVIS Portable Edition (Windows x64)
========================================

1. Extract this entire folder anywhere (Desktop, D:\\ULTRAVIS, or a USB drive).
2. Double-click ULTRAVIS.exe to launch directly into the live tactical HUD.
3. All configuration and memory remain self-contained inside this folder:
   - config\\api_keys.json   (optional: set gemini_api_key for live Gemini voice uplink)
   - memory\\long_term.json (created automatically when memory entries are saved)
   - build-meta.json        (build provenance: commit SHA, run ID, timestamp)
4. You may also supply the key via the GEMINI_API_KEY environment variable.
"""


def _copy_tree(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(
        src,
        dst,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", "api_keys.json", "certs", "long_term.json", "*.db"),
    )


def main() -> int:
    exe = DIST_DIR / "ULTRAVIS.exe"
    if not exe.is_file():
        print(f"[stage_dist] ERROR: Missing frozen executable: {exe}", file=sys.stderr)
        return 1

    # Stage runtime-discovered directories next to ULTRAVIS.exe so BASE_DIR lookups
    # work identically to source runs, without ever copying personal secrets.
    for rel in ("actions", "plugins"):
        src = ROOT / rel
        if src.is_dir():
            _copy_tree(src, DIST_DIR / rel)

    cfg_dst = DIST_DIR / "config"
    cfg_dst.mkdir(parents=True, exist_ok=True)
    (DIST_DIR / "memory").mkdir(parents=True, exist_ok=True)
    for fname in ("jarvis.ico", "api_keys.example.json"):
        src_f = ROOT / "config" / fname
        if src_f.is_file():
            shutil.copy2(src_f, cfg_dst / fname)

    # Ensure personal secrets are never shipped in the portable or installer bundle
    for secret in (
        cfg_dst / "api_keys.json",
        DIST_DIR / "memory" / "long_term.json",
    ):
        if secret.exists():
            secret.unlink()

    meta_src = ROOT / "build-meta.json"
    if not meta_src.is_file():
        print(f"[stage_dist] ERROR: Missing {meta_src}", file=sys.stderr)
        return 1
    shutil.copy2(meta_src, DIST_DIR / "build-meta.json")
    (DIST_DIR / "PORTABLE_README.txt").write_text(PORTABLE_README, encoding="utf-8")

    # Verify core bundled assets exist either next to exe or in _internal
    internal = DIST_DIR / "_internal"
    for rel in ("core/face_model.obj", "core/prompt.txt", "dashboard/static/app.html"):
        if not ((DIST_DIR / rel).is_file() or (internal / rel).is_file()):
            print(f"[stage_dist] ERROR: Bundled asset missing from dist: {rel}", file=sys.stderr)
            return 1

    print(f"[stage_dist] Staged ULTRAVIS portable & installer distribution at {DIST_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
