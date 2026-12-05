r"""The team's labels as frozen evaluation sets (SUPER wave 3, W3-2.1). Free: no key is read, nothing is sent anywhere.

rules : prints the decision rules: what each evaluation must show on the team's held-out labels before a switch may
        go on (the numbers are defaults, under "Decisions waiting" in SUPER.md).
report: the free part: the lead engine's priority vs the team's priority and vs the real outcome (confusion tables),
        and the STT bench's word error rate once its 40 lines are labelled. NOT MEASURED where there is nothing to
        compare. tools/paid_run.py prints the same verdicts after each paid evaluation.

freeze: reads the labels from a COPY of the database (the copy is made here; the database itself is only read), keeps
        for every item what all its labellers agree on, and writes one PRIVATE file per kind and split to --out (outside
        the repo: they hold customer lines). Each file is registered in backend/datasets/manifest.json: lines of calls
        95-105 as "seen" (the rules were built on them), every other call as "held_out" with "used_for_tuning": false.
        The STT bench transcripts go to stt-labels.json, the form `tools/stt_bench.py score --labels` reads; that set
        is "seen" (its unlabelled run already decided STT_KEYTERMS).

  .venv/Scripts/python.exe tools/eval_labels.py freeze --db "D:\GP3 Voice Agent\backend\data\voice_agent.db" --out <private folder>
       [--no-register]   (write the files only)
  .venv/Scripts/python.exe tools/eval_labels.py rules
  .venv/Scripts/python.exe tools/eval_labels.py report --db <database> [--lead-labels <frozen lead file>]
       [--stt-bench <the private stt-bench folder> --stt-labels <stt-labels file>] [--json out.json]
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from datetime import date
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

KIND_NOTES = {
    "reading": "What each customer line asks / tells / pushes back on, ticked by the team on the labelling page "
               "(/review/labels). Read by tools/message_reading_eval.py --lines.",
    "transcript": "What was really said on customer lines speech recognition got wrong (word error rate).",
    "lead": "The right lead priority per call (and the real outcome when known), by the team.",
}


# ------------------------------------------------------------------------------------------------ decision rules
# Defaults (SUPER.md "Decisions waiting", W3-2.3): the team may change the numbers; each verdict prints the rule it used.
RULES = {
    "reading": {"precision": 0.90, "positives": 20, "repeats": 3},
    "reading_no_calls": {"precision": 1.00, "positives": 10},
    "objections": {"precision": 0.85, "lines": 150},
    "lead": {"agreement": 0.80, "calls": 30},
    "stt": {"inserted_terms": 0},
    "a4": {"fact_check": 0.95, "unusable": 0.02},
}
READING_SWITCHES = {"asks": "READING_ASKS", "told": "READING_TOLD", "cant_hear": "READING_CANT_HEAR",
                    "no_calls": "READING_NO_CALLS"}
GOOD_OUTCOMES = ("interested", "quote_sent", "sample_sent", "won")
NOT_MEASURED = "NOT MEASURED"


def rules_text() -> list[str]:
    r, n, o, ld, a4 = RULES["reading"], RULES["reading_no_calls"], RULES["objections"], RULES["lead"], RULES["a4"]
    return [
        f"READING_ASKS / READING_TOLD / READING_CANT_HEAR may go on only if, on the team's HELD-OUT lines, in each of "
        f"{r['repeats']} repeats, the reading's precision is at least {r['precision']:.0%} AND its recall is no lower "
        f"than the word rules' on the same lines, with at least {r['positives']} labelled lines that say yes.",
        f"READING_NO_CALLS: the same with precision {n['precision']:.0%} and at least {n['positives']} labelled "
        "\"don't call me\" lines (a wrong one stops calls to a customer who wants them).",
        f"OBJECTION_POLICY: precision at least {o['precision']:.0%} per pushback kind on at least {o['lines']} "
        f"labelled pushback lines (held out).",
        f"The lead engine's priority is trusted only if it agrees with the team's priority on at least "
        f"{ld['agreement']:.0%} of at least {ld['calls']} held-out labelled calls, and its 'BDE call now' calls end "
        f"in interest, a quote, a sample or an order at least as often as the other calls.",
        f"STT_KEYTERMS may go on only if, on the 40 labelled STT bench lines, the vocabulary config puts in "
        f"{RULES['stt']['inserted_terms']} listed terms nobody said AND its word error rate is no higher than live's.",
        f"A4: the candidate model may replace the live one only if at least {a4['fact_check']:.0%} of its fact-check "
        f"replies keep the rules, at most {a4['unusable']:.0%} of its message readings are unusable, and its first "
        f"sentence comes no later than the live model's in the same run.",
    ]


def _labelled_yes(labels: list[dict], key: str) -> int:
    return sum(1 for x in labels if (x.get("labels") or {}).get(key) is True)


def reading_verdicts(repeats: list[dict], labels: list[dict], *, held_out: bool = True) -> dict:
    """Per READING_* switch, from message_reading_eval's results (one dict per repeat: {"reading": {key: {recall,
    precision}}, "rules": {...}}) on the labels it ran over."""
    out = {}
    for key, switch in READING_SWITCHES.items():
        rule = RULES["reading_no_calls"] if key == "no_calls" else RULES["reading"]
        yes = _labelled_yes(labels, key)
        got = [(r.get("reading") or {}).get(key) for r in repeats]
        theirs = [(r.get("rules") or {}).get(key) for r in repeats]
        if not held_out:
            v, why = NOT_MEASURED, "these labels are not held out (the rules were built on them)"
        elif yes < rule["positives"]:
            v, why = NOT_MEASURED, f"{yes} labelled lines say yes; the rule needs {rule['positives']}"
        elif len(repeats) < RULES["reading"]["repeats"] or any(g is None for g in got):
            v, why = NOT_MEASURED, f"{sum(g is not None for g in got)} of {RULES['reading']['repeats']} repeats scored"
        else:
            low_p = min(g["precision"] for g in got)
            low_r = min(g["recall"] for g in got)
            rules_r = max((t or {}).get("recall", 0) for t in theirs)
            ok = low_p >= rule["precision"] and low_r >= rules_r
            v = "may go on" if ok else "stays off"
            why = (f"lowest precision {low_p:.0%} (needs {rule['precision']:.0%}), lowest recall {low_r:.0%} vs the "
                   f"word rules' {rules_r:.0%}, on {yes} yes-lines")
        out[switch] = {"verdict": v, "why": why}
    return out


def objections_verdict() -> dict:
    return {"OBJECTION_POLICY": {"verdict": NOT_MEASURED, "why": "tools/message_reading_eval.py does not score "
                                 "objections yet (requested from CHAT_1); the labels are collected on the page"}}


def a4_verdict(results: dict, live_model: str, candidate: str) -> dict:
    fc = (results.get("fact-check") or {}).get("fact_check")
    rd = results.get("reading") or {}
    rp = (results.get("replies") or {}).get("replies") or {}
    if not fc or not rd.get("messages") or len(rp) < 2:
        return {"A4 model switch": {"verdict": NOT_MEASURED, "why": "a step has no result"}}
    rate = fc["passed"] / max(1, fc["total"])
    bad = rd.get("unusable", 0) / rd["messages"]
    live, cand = rp.get(live_model), rp.get(candidate)
    ok = rate >= RULES["a4"]["fact_check"] and bad <= RULES["a4"]["unusable"] and None not in (live, cand) and \
        cand <= live
    return {"A4 model switch": {"verdict": "may go on" if ok else "stays off",
                                "why": f"fact check {rate:.0%} kept the rules, {bad:.0%} unusable readings, first "
                                       f"sentence {cand} ms vs live {live} ms"}}


def lead_report(rows: list[dict]) -> dict:
    """rows: [{"call", "engine": priority or None, "team": priority, "outcome": stage or None, "split"}]. The engine vs
    the team and vs the real outcome, as confusion tables (held-out calls decide)."""
    from app.services.lead_engine import PRIORITIES

    held = [r for r in rows if r.get("split", "held_out") == "held_out"]
    both = [r for r in held if r.get("engine")]
    vs_team = {e: {t: sum(1 for r in both if r["engine"] == e and r["team"] == t) for t in PRIORITIES} for e in PRIORITIES}
    outcomes = sorted({r["outcome"] for r in both if r.get("outcome")})
    vs_outcome = {e: {o: sum(1 for r in both if r["engine"] == e and r.get("outcome") == o) for o in outcomes}
                  for e in PRIORITIES}
    agree = sum(1 for r in both if r["engine"] == r["team"])
    rule = RULES["lead"]
    if len(both) < rule["calls"]:
        verdict, why = NOT_MEASURED, (f"{len(both)} held-out calls have both the team's priority and the engine's; "
                                      f"the rule needs {rule['calls']}")
    else:
        rate = agree / len(both)
        with_outcome = [r for r in both if r.get("outcome")]
        bde = [r for r in with_outcome if r["engine"] == "bde_now"]
        rest = [r for r in with_outcome if r["engine"] != "bde_now"]
        good = (lambda xs: sum(r["outcome"] in GOOD_OUTCOMES for r in xs) / len(xs) if xs else None)
        g_bde, g_rest = good(bde), good(rest)
        outcome_ok = g_bde is not None and g_rest is not None and g_bde >= g_rest
        verdict = "trusted" if rate >= rule["agreement"] and outcome_ok else "not trusted"
        why = (f"agrees with the team on {agree} of {len(both)} ({rate:.0%}, needs {rule['agreement']:.0%}); "
               + (f"BDE-call-now calls ended well {g_bde:.0%} vs others {g_rest:.0%}" if outcome_ok or
                  (g_bde is not None and g_rest is not None) else "real outcomes: NOT MEASURED (too few recorded)"))
    return {"calls_labelled": len(rows), "held_out": len(held), "with_engine": len(both), "agree": agree,
            "engine_vs_team": vs_team if both else NOT_MEASURED,
            "engine_vs_outcome": vs_outcome if both and outcomes else NOT_MEASURED,
            "verdict": {"lead engine priority": {"verdict": verdict, "why": why}}}


def stt_verdict(score: dict) -> dict:
    c = score.get("configs") or {}
    live, voc = c.get("live") or {}, c.get("vocabulary") or {}
    if not isinstance(live.get("wer"), (int, float)) or not isinstance(voc.get("wer"), (int, float)):
        return {"STT_KEYTERMS": {"verdict": NOT_MEASURED, "why": f"{score.get('labelled', 0)} of "
                                 f"{score.get('lines', 40)} lines labelled (word error rate needs labels); already off: "
                                 f"the vocabulary put a wrong pouch type on 2 of 40 lines"}}
    ok = voc.get("terms_not_in_live_output", 1) <= RULES["stt"]["inserted_terms"] and voc["wer"] <= live["wer"]
    return {"STT_KEYTERMS": {"verdict": "may go on" if ok else "stays off",
                             "why": f"word error rate {voc['wer']:.1%} vs live {live['wer']:.1%}; listed terms put in "
                                    f"that live didn't hear: {voc.get('terms_not_in_live_output')}"}}


def lead_rows_from(db: Path, lead_labels: Path | None = None) -> list[dict]:
    """The team's priority per call (a frozen file, else the agreed labels of a COPY of `db`) with the engine's
    priority stored with the call (metrics "lead_engine": calls made before the engine have none)."""
    if lead_labels is not None:
        labelled = [{**x, "split": "held_out"} for x in json.loads(lead_labels.read_text(encoding="utf-8"))]
    else:
        data = export_from(db)
        labelled = [{**x, "split": s} for s in ("held_out", "seen") for x in data["lead"][s]]
    con = sqlite3.connect(f"file:{_copy(db).as_posix()}?mode=ro", uri=True)
    engine = {}
    for cid, metrics in con.execute("select id, metrics from calls"):
        try:
            engine[cid] = ((json.loads(metrics) if metrics else {}) or {}).get("lead_engine", {}).get("priority")
        except (ValueError, AttributeError):
            engine[cid] = None
    con.close()
    return [{"call": x["call"], "engine": engine.get(x["call"]), "team": x["priority"], "split": x["split"],
             "outcome": x["outcome"] if x.get("outcome") not in (None, "unknown") else x.get("recorded_outcome")}
            for x in labelled]


def print_table(title: str, table: Any) -> None:
    print(title)
    if not isinstance(table, dict):
        print(f"  {table}")
        return
    cols = sorted({c for row in table.values() for c in row}, key=lambda c: list(next(iter(table.values()))).index(c))
    print("  engine \\ " + " | ".join(cols))
    for k, row in table.items():
        print(f"  {k:<12} " + " | ".join(f"{row[c]:>{len(c)}}" for c in cols))


def _copy(db: Path) -> Path:
    """A consistent copy through SQLite's backup API, the database opened read-only (a plain file copy can miss what
    is still in its -wal file)."""
    tmp = Path(tempfile.mkdtemp(prefix="labels-freeze-")) / "copy.db"
    src = sqlite3.connect(f"file:{Path(db).as_posix()}?mode=ro", uri=True)
    dst = sqlite3.connect(tmp)
    try:
        src.backup(dst)
    finally:
        src.close()
        dst.close()
    return tmp


def export_from(db: Path) -> dict:
    """The agreed labels of a COPY of `db` (services/labels.export)."""
    copy = _copy(db)
    os.environ.setdefault("DATABASE_URL", "sqlite:///" + copy.as_posix())  # (the app's own engine, if this imports it)
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app import models
    from app.services import labels

    engine = create_engine("sqlite:///" + copy.as_posix())  # its own connection: only ever the copy
    try:
        _up_to_date(engine)  # (a copy of an older database: the tables and columns the app adds when it starts)
        with Session(engine) as s:
            return labels.export(s)
    finally:
        engine.dispose()


def _up_to_date(engine: Any) -> None:
    """On the COPY: every table the app has, and every nullable column an older database lacks (main._add_columns'
    rule, on this connection)."""
    from sqlalchemy import text

    from app.db import Base

    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            have = {row[1] for row in conn.execute(text(f'PRAGMA table_info("{table.name}")'))}
            for column in table.columns:
                if column.name not in have and (column.nullable or column.server_default is not None):
                    conn.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{column.name}" '
                                      f'{column.type.compile(dialect=engine.dialect)}'))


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
    sub.add_parser("rules")
    rp = sub.add_parser("report")
    rp.add_argument("--db", type=Path, help="the database (only read, through a copy)")
    rp.add_argument("--lead-labels", type=Path, help="a frozen lead label file (held out)")
    rp.add_argument("--stt-bench", type=Path, help="the private STT bench folder (lines.json, results.json)")
    rp.add_argument("--stt-labels", type=Path, help="its labels (stt-labels-<day>.json)")
    rp.add_argument("--json", type=Path, help="write the whole report here")
    args = ap.parse_args()
    if args.cmd == "rules":
        print("\n".join(f"- {x}" for x in rules_text()))
        return 0
    if args.cmd == "report":
        return report_main(args)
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


def report_main(args: argparse.Namespace) -> int:
    out: dict[str, Any] = {"rules": rules_text()}
    if args.db is not None:
        lead = lead_report(lead_rows_from(args.db, args.lead_labels))
        out["lead"] = lead
        print(f"Lead engine: {lead['calls_labelled']} calls with the team's priority, {lead['held_out']} held out, "
              f"{lead['with_engine']} of those with the engine's priority stored")
        print_table("engine priority (rows) vs the team's priority (columns), held-out calls:", lead["engine_vs_team"])
        print_table("engine priority (rows) vs the real outcome (columns), held-out calls:", lead["engine_vs_outcome"])
        for name, v in lead["verdict"].items():
            print(f"{name}: {v['verdict']} ({v['why']})")
    if args.stt_bench is not None:
        from tools import stt_bench
        labels = json.loads(args.stt_labels.read_text(encoding="utf-8")) if args.stt_labels else None
        score = stt_bench.score(args.stt_bench, labels)
        out["stt"] = {"score": score, "verdict": stt_verdict(score)}
        for name, c in score["configs"].items():
            print(f"STT {name:<14} word error rate {c['wer']}")
        for name, v in out["stt"]["verdict"].items():
            print(f"{name}: {v['verdict']} ({v['why']})")
    if args.json:
        args.json.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
