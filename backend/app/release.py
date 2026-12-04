"""Which code is running, and whether it may start (audit 2026-12-02, T-5; WS4b of the P0 plan).

info(): the release this backend runs, for the startup log and /api/health. A release folder made by ops/deploy.ps1
carries RELEASE.json (id, git sha, dirty flag, when and from where it was built); a development checkout asks git.

database_problem(): outside a development checkout (a release, or a data folder named by HEER_DATA_DIR) a missing or
empty database file means the data folder is wrong. The backend then refuses to start instead of creating an empty
database and running on it (no leads, no settings, no history).
"""
from __future__ import annotations

import os
import subprocess
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any

from .config import BASE_DIR, PATHS, RELEASE

STARTED_AT = datetime.now(timezone.utc)


def _git(*args: str) -> str | None:
    try:
        r = subprocess.run(["git", *args], cwd=BASE_DIR, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


@lru_cache
def info() -> dict[str, Any]:
    """kind: "release" (a folder made by ops/deploy.ps1), "checkout" (a git working copy) or "unknown"."""
    if RELEASE:
        return {"kind": "release", "id": str(RELEASE.get("id") or BASE_DIR.parent.name),
                "sha": str(RELEASE.get("sha") or "") or None, "dirty": bool(RELEASE.get("dirty")),
                "built_at": RELEASE.get("built_at"), "source": RELEASE.get("source"),
                "content": str(RELEASE.get("content_sha256") or "") or None}  # (ops/deploy.ps1: all its files)
    sha = _git("rev-parse", "HEAD")
    if not sha:
        return {"kind": "unknown", "id": "unknown", "sha": None, "dirty": None, "built_at": None,
                "source": str(BASE_DIR.parent), "content": None}
    status = _git("status", "--porcelain", "--untracked-files=no")
    dirty = None if status is None else bool(status)
    return {"kind": "checkout", "id": sha[:12] + ("-dirty" if dirty else ""), "sha": sha, "dirty": dirty,
            "built_at": None, "source": str(BASE_DIR.parent), "content": None}


def strict() -> bool:
    """A release, or a data folder named from outside: the database must already be there."""
    return bool(RELEASE) or PATHS["data_dir_from"] == "env"


def database_problem(db_path: str | None) -> str | None:
    """Why the backend must not start on this database file, or None."""
    if not strict() or not db_path or db_path == ":memory:":
        return None
    path = Path(db_path)
    if not path.is_file():
        return f"the database file {path} does not exist"
    if path.stat().st_size == 0:
        return f"the database file {path} is empty"
    return None


def startup_lines(db_path: str | None) -> list[str]:
    """What the log says first: the release, and every path it runs with (and where each one came from)."""
    r = info()
    sha = (r["sha"] or "unknown")[:12]
    dirty = ", DIRTY: uncommitted changes" if r["dirty"] else ""
    env_file = PATHS["env_file"]
    return [
        f"release {r['id']} ({r['kind']}; git {sha}{dirty}); code {BASE_DIR}",
        f"data folder {PATHS['data_dir']} (from {PATHS['data_dir_from']}); database {db_path}; env file {env_file} "
        f"(from {PATHS['env_file_from']}{'' if env_file.is_file() else ', NOT FOUND: no keys'})"
        + ("; started by the supervisor" if supervised() else ""),
    ]


def supervised() -> bool:
    """Started by ops/heer-supervisor.ps1, which starts it again after it stops (a restart for an update needs that)."""
    return os.environ.get("HEER_SUPERVISED") == "1"


def health() -> dict[str, Any]:
    r = info()
    return {"release": r["id"], "kind": r["kind"], "sha": r["sha"], "dirty": r["dirty"],
            "started_at": STARTED_AT.isoformat(timespec="seconds").replace("+00:00", "Z"), "supervised": supervised()}
