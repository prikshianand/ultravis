"""Generate build-meta.json provenance artifact for ULTRAVIS releases."""
from __future__ import annotations

import argparse
import json
import os
import platform
import sys
from datetime import datetime, timezone
from pathlib import Path


def normalize_version(raw: str) -> str:
    v = (raw or "").strip()
    if v.startswith(("v", "V")) and len(v) > 1 and v[1].isdigit():
        v = v[1:]
    return v or "0.1.0-dev"


def build_metadata(
    version: str,
    commit_sha: str,
    workflow_run_id: str,
    release_source: str,
    ref_name: str,
) -> dict:
    return {
        "app": "ULTRAVIS",
        "protocol": "UV-01",
        "version": normalize_version(version),
        "commit_sha": commit_sha.strip(),
        "workflow_run_id": workflow_run_id.strip(),
        "build_timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "release_source": release_source.strip(),
        "ref_name": ref_name.strip(),
        "runner_os": os.environ.get("RUNNER_OS", platform.system()),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate ULTRAVIS build-meta.json")
    parser.add_argument("--version", default=os.environ.get("ULTRAVIS_VERSION", ""))
    parser.add_argument("--sha", default=os.environ.get("GITHUB_SHA", ""))
    parser.add_argument("--run-id", default=os.environ.get("GITHUB_RUN_ID", ""))
    parser.add_argument(
        "--release-source",
        default=os.environ.get("ULTRAVIS_RELEASE_SOURCE", os.environ.get("GITHUB_REPOSITORY", "")),
    )
    parser.add_argument("--ref-name", default=os.environ.get("GITHUB_REF_NAME", ""))
    parser.add_argument("--output", default="build-meta.json")
    parser.add_argument("--strict", action="store_true", help="Fail if CI provenance fields are empty")
    args = parser.parse_args()

    meta = build_metadata(
        version=args.version,
        commit_sha=args.sha,
        workflow_run_id=args.run_id,
        release_source=args.release_source,
        ref_name=args.ref_name,
    )

    if args.strict:
        missing = [k for k in ("version", "commit_sha", "workflow_run_id", "release_source") if not meta[k]]
        if missing:
            print(f"[build_meta] ERROR: Missing required provenance fields: {', '.join(missing)}", file=sys.stderr)
            return 1

    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(f"[build_meta] Wrote {out} -> {json.dumps(meta)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
