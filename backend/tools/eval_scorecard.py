r"""The call quality scorecard (SUPER S3-1) on a COPY of a database. Free: no key is read, nothing is sent.

Prints one block per release (real and test calls apart), every number with the number of calls it rests on, and
NOT MEASURED where no stored record supports it. Never prints a name, a number or a transcript.

  .venv/Scripts/python.exe tools/eval_scorecard.py --db "D:\GP3 Voice Agent\backend\data\voice_agent.db"
  ... --json out.json        (the whole scorecard, per call too: call ids and uuids only)
  ... --from 2026-11-01 --to 2026-12-05   (IST days the calls were created; default: every call)
"""
from __future__ import annotations

import argparse
import contextlib
import json
import logging
import os
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]


def _fmt(cell: dict) -> str:
    v = cell["value"]
    return v if isinstance(v, str) else f"{v} (of {cell['calls']} calls)"


def report(out: dict) -> str:
    lines = []
    nm = out["not_measured"]
    for g in out["groups"]:
        lines.append(f"\n== release {g['release']} | {g['kind']} calls: {g['calls']} (connected {g['connected']})")
        for section in ("turn_taking", "conversation", "sales", "reliability", "cost"):
            lines.append(f"  {section}: " + "; ".join(f"{k} {_fmt(c)}" for k, c in g[section].items()))
        for name, q in g["latency"].items():
            vals = ", ".join(f"{k} {q[k]}" + ("" if q[k] == nm else " ms") for k in ("p50", "p95", "p99"))
            lines.append(f"  latency {name}: {vals} over {q['n']} replies")
        lines.append("  rates: " + "; ".join(f"{k} {v}" for k, v in g["rates"].items()))
    return "\n".join(lines)


def run(from_: str | None, to: str | None, json_out: Path | None) -> int:
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    from app.db import Base, SessionLocal, engine
    from app.main import _add_columns
    from app.models import ACTIVE_CALL_STATUSES, Call
    from app.services import scorecard
    from app.services.reporting import parse_range

    Base.metadata.create_all(engine)
    _add_columns()  # (an older database gets the newer columns, in the copy only)
    with SessionLocal() as db:
        q = select(Call).options(selectinload(Call.lead)).where(Call.status.not_in(ACTIVE_CALL_STATUSES))
        if from_ or to:
            rng = parse_range(from_, to, strict=True)
            q = q.where(Call.created_at >= rng.start_utc, Call.created_at < rng.end_utc)
        calls = list(db.scalars(q.order_by(Call.id)))
        out = scorecard.build(db, calls)
    print(f"{len(calls)} finished calls scored")
    print(report(out))
    if json_out:
        json_out.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\nwritten: {json_out}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Call quality scorecard (SUPER S3-1) on a copy of a database")
    ap.add_argument("--db", type=Path, required=True, help="the database file (only read, through a copy)")
    ap.add_argument("--from", dest="from_", help="YYYY-MM-DD, IST")
    ap.add_argument("--to", help="YYYY-MM-DD, IST")
    ap.add_argument("--json", type=Path, help="write the whole scorecard here")
    args = ap.parse_args()
    work = Path(tempfile.mkdtemp(prefix="heer-scorecard-"))
    try:
        with contextlib.closing(sqlite3.connect(f"file:{args.db.as_posix()}?mode=ro", uri=True)) as src, \
                contextlib.closing(sqlite3.connect(work / "voice_agent.db")) as dst:
            src.backup(dst)
        os.environ.update(HEER_DATA_DIR=str(work), HEER_ENV_FILE=os.devnull, RECORDINGS_DIR=str(work / "recordings"))
        sys.path.insert(0, str(BACKEND))
        try:
            return run(args.from_, args.to, args.json)
        finally:
            with contextlib.suppress(Exception):
                from app.db import engine

                engine.dispose()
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
