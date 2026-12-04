"""How well calls are stamped (roadmap H-C), on a COPY of a database. Free: no key is read, nothing is sent.

Prints counts only, never a name or a number:
- the calls since --since (default: the first stamped call), and how many have no stamp;
- of those that connected (their session ran), how many carry every field of the stamp;
- of those made by the release this tool runs from, how many have a prompt that, rebuilt from their settings revision,
  direction and purpose, gives the saved hash. The roadmap's target is at least 99 %. A call made by another release
  is not compared: that release may word the prompt differently.

  .venv/Scripts/python.exe tools/stamp_check.py --db "D:\\GP3 Voice Agent\\backend\\data\\voice_agent.db"

Exit code 0 when nothing is missing and the target is met, else 1.
"""
from __future__ import annotations

import argparse
import contextlib
import logging
import os
import shutil
import sqlite3
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
TARGET = 0.99


def check(since: str | None) -> int:
    from sqlalchemy import select

    from app import release
    from app.db import Base, SessionLocal, engine
    from app.main import _add_columns
    from app.models import Call
    from app.services import stamp as version_stamp

    Base.metadata.create_all(engine)
    _add_columns()  # (a database from before H-C has no stamp column yet: it gets one, in the copy)
    running = release.info()["id"]
    with SessionLocal() as db:
        rows = db.execute(select(Call.created_at, Call.stamp, Call.metrics).order_by(Call.id)).all()
    first = next((r.created_at for r in rows if isinstance(r.stamp, dict)), None)
    if first is None:
        print(f"No call has a stamp yet ({len(rows)} calls). The release this runs from: {running}")
        return 0
    start = datetime.fromisoformat(since).replace(tzinfo=timezone.utc) if since else first
    recent = [r for r in rows if r.created_at >= start]
    unstamped = [r for r in recent if not isinstance(r.stamp, dict)]
    connected = [r for r in recent if isinstance(r.stamp, dict) and isinstance(r.metrics, dict) and "turns" in r.metrics]
    partial = [r for r in connected if version_stamp.missing(r.stamp)]
    same = [r for r in connected if r.stamp.get("release") == running and r.stamp.get("prompt_sha256")]
    matching = sum(1 for r in same if version_stamp.rebuilt_prompt_hash(r.stamp) == r.stamp["prompt_sha256"])
    releases = sorted({str(r.stamp.get("release")) for r in recent if isinstance(r.stamp, dict)})
    print(f"Calls since {start:%Y-%m-%d %H:%M} UTC: {len(recent)}; without a stamp: {len(unstamped)}")
    print(f"Connected calls: {len(connected)}; missing a stamp field: {len(partial)}")
    print(f"Releases seen: {', '.join(releases)}; this tool runs from {running}")
    share = matching / len(same) if same else None
    print(f"Prompt rebuilt from the settings matches the saved hash: {matching} of {len(same)} calls of this release"
          + (f" ({share:.1%}; target {TARGET:.0%})" if share is not None else ""))
    ok = not unstamped and not partial and (share is None or share >= TARGET)
    print("OK" if ok else "NOT MET")
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="How well calls are stamped (roadmap H-C), on a copy of a database")
    ap.add_argument("--db", type=Path, required=True, help="the database file (only read, through a copy)")
    ap.add_argument("--since", help="YYYY-MM-DD (UTC): count calls from this day (default: the first stamped call)")
    args = ap.parse_args()
    work = Path(tempfile.mkdtemp(prefix="heer-stamp-check-"))
    try:
        with contextlib.closing(sqlite3.connect(f"file:{args.db.as_posix()}?mode=ro", uri=True)) as src, \
                contextlib.closing(sqlite3.connect(work / "voice_agent.db")) as dst:
            src.backup(dst)
        # the copy, and no keys: the app's code reads only the copy and can send nothing; its log (next to the
        # recordings folder) goes into the copy too, never into a live log
        os.environ.update(HEER_DATA_DIR=str(work), HEER_ENV_FILE=os.devnull, RECORDINGS_DIR=str(work / "recordings"))
        sys.path.insert(0, str(BACKEND))
        try:
            return check(args.since)
        finally:
            with contextlib.suppress(Exception):
                from app.db import engine

                engine.dispose()
            # the app's log file is in the copy: closed, or Windows won't let the copy be deleted
            root = logging.getLogger()
            for handler in list(root.handlers):
                with contextlib.suppress(Exception):
                    handler.close()
                root.removeHandler(handler)
    finally:
        for _ in range(15):
            shutil.rmtree(work, ignore_errors=True)
            if not work.exists():
                break
            time.sleep(1)
        print("copy deleted" if not work.exists() else f"COPY NOT DELETED (customer data inside): delete {work}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
