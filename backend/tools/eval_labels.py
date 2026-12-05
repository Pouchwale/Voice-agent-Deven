r"""The team's labels as frozen evaluation sets (SUPER wave 3, W3-2.1). Free: no key is read, nothing is sent anywhere.

freeze: reads the labels from a COPY of the database (the copy is made here; the database itself is only read), keeps
        for every item what all its labellers agree on, and writes one PRIVATE file per kind and split to --out (outside
        the repo: they hold customer lines). Each file is registered in backend/datasets/manifest.json: lines of calls
        95-105 as "seen" (the rules were built on them), every other call as "held_out" with "used_for_tuning": false.
        The STT bench transcripts go to stt-labels.json, the form `tools/stt_bench.py score --labels` reads; that set
        is "seen" (its unlabelled run already decided STT_KEYTERMS).

  .venv/Scripts/python.exe tools/eval_labels.py freeze --db "D:\GP3 Voice Agent\backend\data\voice_agent.db" --out <private folder>
       [--no-register]   (write the files only)
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from datetime import date
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

KIND_NOTES = {
    "reading": "What each customer line asks / tells / pushes back on, ticked by the team on the labelling page "
               "(/review/labels). Read by tools/message_reading_eval.py --lines.",
    "transcript": "What was really said on customer lines speech recognition got wrong (word error rate).",
    "lead": "The right lead priority per call (and the real outcome when known), by the team.",
}


def _copy(db: Path) -> Path:
    tmp = Path(tempfile.mkdtemp(prefix="labels-freeze-")) / "copy.db"
    shutil.copy2(db, tmp)
    return tmp


def export_from(db: Path) -> dict:
    """The agreed labels of a COPY of `db` (services/labels.export)."""
    os.environ["DATABASE_URL"] = "sqlite:///" + _copy(db).as_posix()
    from app.db import Base, SessionLocal, engine
    from app import models  # noqa: F401
    from app.services import labels

    Base.metadata.create_all(engine, tables=[models.TeamLabel.__table__])  # (a database from before the labels)
    with SessionLocal() as s:
        return labels.export(s)


def write_sets(data: dict, out: Path, day: str | None = None) -> list[dict]:
    """One file per kind and split with items; returns what to register."""
    day = day or date.today().isoformat()
    out.mkdir(parents=True, exist_ok=True)
    made = []
    for kind in ("reading", "transcript", "lead"):
        for split in ("held_out", "seen"):
            items = data[kind][split]
            if not items:
                continue
            f = out / f"team-{kind}-{split.replace('_', '-')}-{day}.json"
            f.write_text(json.dumps(items, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            made.append({"name": f.stem, "file": f, "status": split, "items": len(items), "kind": kind,
                         "by": ", ".join(sorted({b for x in items for b in x.get("labelled_by", [])}))})
    if data.get("stt"):
        f = out / f"stt-labels-{day}.json"
        f.write_text(json.dumps(data["stt"], ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        made.append({"name": f"team-stt-labels-{day}", "file": f, "status": "seen", "items": len(data["stt"]),
                     "kind": "stt", "by": "the team (labelling page)"})
    return made


def register(made: list[dict], manifest: Path | None = None) -> list[dict]:
    """Each file as a new set (a name is never reused: a later freeze has a new day or is refused)."""
    from tools import eval_datasets as ds

    manifest = manifest or ds.MANIFEST
    entries = []
    for m in made:
        note = KIND_NOTES.get(m["kind"], "The STT bench lines' real words (tools/stt_bench.py score --labels).")
        if m["status"] == "held_out":
            note += " HELD OUT: only backend/tools/eval_*.py may read it; never used to tune a rule or a prompt."
        e = ds.freeze(m["name"], m["file"], m["by"] or "the team", private=True, items=m["items"], note=note,
                      manifest=manifest, status=m["status"])
        data = json.loads(manifest.read_text(encoding="utf-8"))
        for s in data["sets"]:
            if s["name"] == e["name"]:
                s["used_for_tuning"] = m["status"] != "held_out"
                s["kind"] = m["kind"]
        manifest.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        entries.append(e)
    return entries


def main() -> int:
    ap = argparse.ArgumentParser(description="The team's labels as frozen evaluation sets (SUPER W3-2.1)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    fr = sub.add_parser("freeze")
    fr.add_argument("--db", type=Path, required=True, help="the database (only read, through a copy)")
    fr.add_argument("--out", type=Path, required=True, help="a PRIVATE folder outside the repo")
    fr.add_argument("--no-register", action="store_true")
    args = ap.parse_args()
    data = export_from(args.db)
    made = write_sets(data, args.out)
    for m in made:
        print(f"{m['name']}: {m['items']} items, {m['status']} -> {m['file']}")
    if data.get("disagreements"):
        print("left out where labellers disagree:", data["disagreements"])
    if not made:
        print("no agreed label yet: nothing written")
        return 0
    if not args.no_register:
        for e in register(made):
            print(f"registered {e['name']} ({e['status']})")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
