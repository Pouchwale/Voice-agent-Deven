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
from app.services.paid_runs import (GOOD_OUTCOMES, NOT_MEASURED, READING_SWITCHES, RULES,  # noqa: E402,F401
                                     rules_text)  # (the rules live with the page that shows them)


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


DECISIONS = ("asks", "told", "no_calls", "line_check", "cant_hear")


def _norm(text: str) -> str:
    return " ".join(str(text or "").split())


def _score(pairs: list[tuple[bool, bool]]) -> dict:
    tp = sum(1 for got, want in pairs if got and want)
    fp = sum(1 for got, want in pairs if got and not want)
    fn = sum(1 for got, want in pairs if not got and want)
    return {"n": len(pairs), "yes_labels": tp + fn, "tp": tp, "fp": fp, "fn": fn,
            "precision": round(tp / (tp + fp), 4) if tp + fp else None,
            "recall": round(tp / (tp + fn), 4) if tp + fn else None}


def compare_lines(predictions: list[dict], labels: list[dict]) -> dict:
    """The AI reading (and the word rules) against the team's labels, line by line. `predictions` are in the order
    the evaluator read `labels` (tools/paid_run.py records them): every disagreement is listed, and every gap:
    a line whose reading was unusable, a decision the labellers left open (they disagreed), a line with no prediction."""
    out: dict[str, Any] = {"lines": len(labels), "predicted": len(predictions), "decisions": {}, "disagreements": [],
                           "missing": {"no_prediction": 0, "unusable_reading": 0, "text_mismatch": 0,
                                       "label_left_open": {k: 0 for k in DECISIONS}}}
    pairs: dict[str, dict[str, list]] = {k: {"ai": [], "rules": []} for k in DECISIONS}
    obj_pairs: dict[str, list[tuple[bool, bool]]] = {}
    objection_lines = 0
    for i, lab in enumerate(labels):
        want = lab.get("labels") or {}
        pred = predictions[i] if i < len(predictions) else None
        if pred is None:
            out["missing"]["no_prediction"] += 1
            continue
        if _norm(pred.get("text")) != _norm(lab.get("text")):
            out["missing"]["text_mismatch"] += 1  # (the order broke: never compared to the wrong line)
            continue
        if not pred.get("usable"):
            out["missing"]["unusable_reading"] += 1
        for k in DECISIONS:
            if k not in want:
                out["missing"]["label_left_open"][k] += 1
                continue
            ai = (pred.get("ai") or {}).get(k) if pred.get("usable") else None
            rules = (pred.get("rules") or {}).get(k)
            if ai is not None:
                pairs[k]["ai"].append((bool(ai), bool(want[k])))
            if rules is not None:
                pairs[k]["rules"].append((bool(rules), bool(want[k])))
            if (ai is not None and bool(ai) != bool(want[k])) or ai is None:
                out["disagreements"].append({"line": i + 1, "text": lab.get("text"), "decision": k,
                                             "team": bool(want[k]), "ai": ai if ai is not None else "unusable",
                                             "rules": rules})
        if "objections" in want and pred.get("usable"):
            told = set(want.get("objections") or [])
            objection_lines += bool(told)
            for kind in set(pred.get("objections") or []) | told:
                obj_pairs.setdefault(kind, []).append((kind in (pred.get("objections") or []), kind in told))
    for k in DECISIONS:
        out["decisions"][k] = {"ai": _score(pairs[k]["ai"]), "rules": _score(pairs[k]["rules"])}
    out["objections"] = {"lines_with_pushback": objection_lines, "kinds": {k: _score(v) for k, v in obj_pairs.items()}}
    return out


def as_repeat(comparison: dict) -> dict:
    """A comparison in the shape reading_verdicts takes (one repeat)."""
    def pr(x: dict) -> dict | None:
        return None if x["precision"] is None and x["recall"] is None else \
            {"precision": x["precision"] or 0.0, "recall": x["recall"] or 0.0}
    return {"reading": {k: v for k, d in comparison["decisions"].items() if (v := pr(d["ai"])) is not None},
            "rules": {k: v for k, d in comparison["decisions"].items() if (v := pr(d["rules"])) is not None}}


def _objections_from_comparisons(comparisons: list[dict] | None = None) -> dict:
    """(CHAT_2, 11e98bf) OBJECTION_POLICY from the kit's line-by-line comparisons (compare_lines): per pushback kind
    the lowest precision over the repeats, with enough lines."""
    rule = RULES["objections"]
    if not comparisons:
        return {"OBJECTION_POLICY": {"verdict": NOT_MEASURED, "why": "no reading of the team's held-out lines yet"}}
    lines = min(c["objections"]["lines_with_pushback"] for c in comparisons)
    if lines < rule["lines"]:
        return {"OBJECTION_POLICY": {"verdict": NOT_MEASURED,
                                     "why": f"{lines} held-out lines with pushback labelled; the rule needs {rule['lines']}"}}
    kinds = sorted({k for c in comparisons for k in c["objections"]["kinds"]})
    worst = {k: min((c["objections"]["kinds"].get(k, {}).get("precision") or 0.0) for c in comparisons) for k in kinds}
    ok = all(v >= rule["precision"] for v in worst.values())
    return {"OBJECTION_POLICY": {"verdict": "may go on" if ok else "stays off",
                                 "why": "lowest precision per kind: " + ", ".join(f"{k} {v:.0%}" for k, v in worst.items())
                                        + f" (needs {rule['precision']:.0%}) on {lines} pushback lines"}}


def _objections_from_scores(repeats: list[dict] | None = None, *, held_out: bool = True) -> dict:
    """(CHAT_1, 620a422) OBJECTION_POLICY from message_reading_eval's objection scores (one objection_scoring.score()
    per repeat)."""
    from app.services import objection_scoring

    return {"OBJECTION_POLICY": objection_scoring.verdict(list(repeats or []), RULES["objections"], held_out=held_out,
                                                          repeats=RULES["reading"]["repeats"])}  # (same run, same 3)


def _is_comparison(item: dict) -> bool:
    return isinstance(item, dict) and "lines_with_pushback" in (item.get("objections") or {})


def objections_verdict(repeats: list[dict] | None = None, *, held_out: bool = True) -> dict:
    """OBJECTION_POLICY. Two scorers were built for it on 5 Dec and both are kept (the integration): given the kit's
    line-by-line comparisons (compare_lines) it uses CHAT_2's rule, given objection_scoring.score() results CHAT_1's."""
    items = list(repeats or [])
    if items and all(_is_comparison(c) for c in items):
        return _objections_from_comparisons(items)
    return _objections_from_scores(items, held_out=held_out)


def combine_objection_verdicts(*verdicts: dict) -> dict:
    """Both scorers' verdicts on the same run, the safe way: "stays off" if either measured one says so, "may go on"
    only if every measured one says so, NOT MEASURED when neither could judge."""
    items = [v["OBJECTION_POLICY"] for v in verdicts if v and "OBJECTION_POLICY" in v]
    measured = [i for i in items if i["verdict"] != NOT_MEASURED]
    if not measured:
        return {"OBJECTION_POLICY": {"verdict": NOT_MEASURED,
                                     "why": "; ".join(dict.fromkeys(i["why"] for i in items)) or "no reading yet"}}
    ok = all(i["verdict"] == "may go on" for i in measured)
    return {"OBJECTION_POLICY": {"verdict": "may go on" if ok else "stays off",
                                 "why": " | ".join(i["why"] for i in measured)}}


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
    disagree = [{"call": r["call"], "engine": r["engine"], "team": r["team"], "outcome": r.get("outcome")}
                 for r in both if r["engine"] != r["team"]]
    missing = {"no_engine_priority": [r["call"] for r in held if not r.get("engine")],
               "no_outcome": sum(1 for r in both if not r.get("outcome"))}
    return {"calls_labelled": len(rows), "held_out": len(held), "with_engine": len(both), "agree": agree,
            "disagreements": disagree, "missing": missing,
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
