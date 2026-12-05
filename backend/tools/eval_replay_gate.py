r"""The replay regression gate (SUPER S3-3): what Heer's code decides on every customer turn, before vs after a change.

Free: no AI, no speech, no network, no key. The replays are scripted: the customer's lines and her replies are the
stored ones (calls 95-105, read from a COPY of the database) plus the written conversations in
backend/datasets/replay_scenarios.json. For every customer turn the code under test decides, and the gate records:
  plan     what the call has settled and what she asks next (call_plan)
  kind     what the line is (answer_kind), whether it asks us something, needs our expert, asks for a person, says
           "I already told you", can't hear her, only checks the line
  ending   whether this line lets the call end (may_end)
  guard    which sentences of her reply the reply guard replaces, and with what kind of claim
  spoken   how each sentence of her reply is said: a fingerprint of the text sent to the voice (speakable), so a
           change in how she says a reply shows (W3-3.1), and the report still never prints a line
and at the end of each conversation:
  ledger   every question and what became of it (question_ledger; "absent" in a release from before it)
  lines    every customer line's outcome as rebuilt from the transcript (answered / joined / unanswered)
Functions are found by name in the backend's app.services modules, so the gate keeps working when session.py is split
into modules (wave 2): a function that moved is still found; one that was removed shows as "absent".

  record  : python tools/eval_replay_gate.py record --backend <dir>\backend --db <copy> --out before.jsonl
  compare : python tools/eval_replay_gate.py compare before.jsonl after.jsonl [--approved ops\replay-approved.json]
  gate    : python tools/eval_replay_gate.py gate --before <live>\backend --after <new>\backend --db <live db>
            [--approved <new>\ops\replay-approved.json] [--out-dir <folder>]
            (copies the database, records both in their own process, compares; exit 1 on a difference no approval names)

An approval (ops/replay-approved.json) names what may differ and why: {"approved": [{"field": "ledger", "reason": "...",
"by": "..."}, {"field": "plan", "conv": "97", "turn": 12, "reason": "...", "by": "..."}]}. "field" may be "*"; a
missing "conv" or "turn" matches every one. The record files hold customer lines: they stay in the temporary or
--out-dir folder (never in the repo), and the printed report shows decisions only, never a line.
"""
from __future__ import annotations

import argparse
import contextlib
import dataclasses
import hashlib
import importlib
import json
import os
import pkgutil
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

TOOL = Path(__file__).resolve()
SCENARIOS = TOOL.parents[1] / "datasets" / "replay_scenarios.json"
CALLS = tuple(range(95, 106))
ABSENT = "absent"
KNOWN_MODULES = ("session", "endings", "reply_guard", "prompts", "line_talk", "question_ledger", "knowledge",
                 "shipping_price", "call_memory", "order_size", "pressing")
MAX_SHOWN = 40
SENTENCE_END = re.compile(r"(?<=[।.!?])\s+")


# ------------------------------------------------------------------ recording (inside the backend under test)
class Finder:
    """A function by name from the backend's app.services package: the usual modules first, then any other."""

    def __init__(self) -> None:
        self._cache: dict[str, Any] = {}
        self._mods: list[Any] | None = None

    def _modules(self) -> list[Any]:
        if self._mods is None:
            import app.services as pkg

            names = list(KNOWN_MODULES) + sorted(m.name for m in pkgutil.iter_modules(pkg.__path__)
                                                 if m.name not in KNOWN_MODULES)
            mods = []
            for n in names:
                with contextlib.suppress(Exception):
                    mods.append(importlib.import_module(f"app.services.{n}"))
            self._mods = mods
        return self._mods

    def __call__(self, name: str) -> Any:
        if name not in self._cache:
            self._cache[name] = next((getattr(m, name) for m in self._modules()
                                      if callable(getattr(m, name, None)) and getattr(getattr(m, name), "__module__", "")
                                      == m.__name__), None)
        return self._cache[name]


def plain(value: Any) -> Any:
    """A JSON value that compares the same whenever the decision is the same (sets sorted, records as dicts)."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: plain(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if hasattr(value, "_asdict"):
        return {k: plain(v) for k, v in value._asdict().items()}
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))}
    if isinstance(value, (set, frozenset)):
        return sorted((plain(v) for v in value), key=lambda v: json.dumps(v, ensure_ascii=False, sort_keys=True))
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return repr(value)


def safely(fn: Any, *args: Any, **kwargs: Any) -> Any:
    if fn is None:
        return ABSENT
    try:
        return plain(fn(*args, **kwargs))
    except Exception as e:  # noqa: BLE001  (a decision that now raises is a difference worth seeing)
        return {"error": type(e).__name__}


def conversations(db_path: str | None, calls: tuple[int, ...], scenarios: Path | None) -> list[tuple[str, list]]:
    out: list[tuple[str, list]] = []
    if db_path:
        with contextlib.closing(sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True)) as db:
            for call_id in calls:
                rows = db.execute("select role, text, interrupted from transcript_turns where call_id = ? and role in "
                                  "('agent', 'user') order by id", (call_id,)).fetchall()
                out.append((str(call_id), [(r, " ".join((t or "").split()), bool(i)) for r, t, i in rows]))
    if scenarios is not None and scenarios.exists():
        for s in json.loads(scenarios.read_text(encoding="utf-8"))["scenarios"]:
            out.append((s["id"], [(r, " ".join(t.split()), False) for r, t in s["turns"]]))
    return out


def _settings(db_path: str | None) -> dict[str, Any]:
    from app.defaults import DEFAULT_AGENT_SETTINGS

    cfg = dict(DEFAULT_AGENT_SETTINGS)
    if db_path:
        with contextlib.closing(sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True)) as db:
            with contextlib.suppress(sqlite3.Error):
                row = db.execute("select data from agent_settings order by id desc limit 1").fetchone()
                if row and row[0]:
                    cfg.update(json.loads(row[0]))
    return cfg


def _guard(find: Finder, reply: str, theirs: str, cfg: dict[str, Any]) -> Any:
    guard, kit, kit_text = find("guard_sentence"), find("kit_shipping_amount"), find("sample_kit_text")
    if guard is None:
        return ABSENT
    try:
        amount = kit(kit_text(cfg)) if kit and kit_text else None
        parts = [p for p in SENTENCE_END.split(reply) if p.strip()]  # (the gate's own split: the same for both sides)
        caught = []
        for i, sentence in enumerate(parts):
            safe, kind = guard(sentence, kit_amount=amount, theirs=theirs)
            if kind is not None:
                caught.append({"sentence": i, "kind": kind, "replaced": safe != sentence})
        return caught
    except Exception as e:  # noqa: BLE001
        return {"error": type(e).__name__}


def _spoken(find: Finder, reply: str, cfg: dict[str, Any]) -> Any:
    speakable = find("speakable")
    if speakable is None:
        return ABSENT
    try:
        return [hashlib.sha256(speakable(p, cfg).encode("utf-8")).hexdigest()[:12]
                for p in SENTENCE_END.split(reply) if p.strip()]
    except Exception as e:  # noqa: BLE001
        return {"error": type(e).__name__}


def _turn(find: Finder, before: list[dict[str, Any]], text: str, cfg: dict[str, Any]) -> dict[str, Any]:
    plan = find("call_plan")
    p = None
    out: dict[str, Any] = {}
    if plan is None:
        out["plan"] = ABSENT
    else:
        try:
            p = plan(before, text, cfg)
            out["plan"] = {k: plain(getattr(p, k, None)) for k in ("settled", "capped", "next", "later")}
        except Exception as e:  # noqa: BLE001
            out["plan"] = {"error": type(e).__name__}
    asks = safely(find("asks_for_info"), text)
    told = safely(find("says_already_told"), text)
    out["kind"] = {"answer_kind": safely(find("answer_kind"), text), "asks": asks,
                   "expert": safely(find("needs_expert"), text), "wants_expert": safely(find("wants_our_expert"), text),
                   "told": told, "cant_hear": safely(find("cant_hear"), text),
                   "checks_line": safely(find("checks_line"), text)}
    left = bool(getattr(p, "next", None)) if p is not None else False
    out["ending"] = safely(find("may_end"), text, before, asks=asks is True, complains=told is True, unclear=False,
                           questions_left=left)
    return out


def _lines_and_replies(rows: list, ql: Any) -> tuple[list[dict], list]:
    """The customer lines and her replies as the transcript shows them (as roadmap E's replay: a line is answered by the
    reply after it; lines before that reply are joined into the last one)."""
    lines: list[dict] = []
    replies: list = []
    waiting: list[int] = []
    for role, text, interrupted in rows:
        if role == "user":
            if text:
                lines.append({"n": len(lines) + 1, "text": text, "what": "unanswered"})
                waiting.append(len(lines))
        elif waiting:
            for n in waiting[:-1]:
                lines[n - 1].update(what="joined", into=waiting[-1])
            lines[waiting[-1] - 1]["what"] = "answered"
            if ql is not None:
                replies.append(ql.Reply(len(replies) + 1, tuple(waiting), bool(interrupted), text))
            waiting = []
    return lines, replies


def record(backend: str, db_path: str | None, calls: tuple[int, ...], scenarios: Path | None, out_path: Path) -> int:
    sys.path.insert(0, str(Path(backend).resolve()))
    os.chdir(backend)
    find = Finder()
    cfg = _settings(db_path)
    try:
        ql = importlib.import_module("app.services.question_ledger")
    except ImportError:
        ql = None
    n = 0
    with out_path.open("w", encoding="utf-8") as out:
        for conv, rows in conversations(db_path, calls, scenarios):
            history: list[dict[str, Any]] = []
            for i, (role, text, _) in enumerate(rows):
                if not text:
                    continue
                if role == "user":
                    decided = _turn(find, history, text, cfg)
                    reply = next((t for r, t, _ in rows[i + 1:] if r == "agent" and t), None)
                    if reply is not None:
                        theirs = " ".join([m["content"] for m in history if m["role"] == "user"] + [text])
                        decided["guard"] = _guard(find, reply, theirs, cfg)
                        decided["spoken"] = _spoken(find, reply, cfg)
                    out.write(json.dumps({"conv": conv, "turn": i, "decisions": decided}, ensure_ascii=False,
                                         sort_keys=True) + "\n")
                    n += 1
                history.append({"role": "user" if role == "user" else "assistant", "content": text})
            lines, replies = _lines_and_replies(rows, ql)
            ledger: Any = ABSENT
            if ql is not None:
                try:
                    ledger = [{k: plain(getattr(q, k, None)) for k in ("id", "kind", "topic", "status", "asks", "lost",
                                                                       "corrects")} for q in ql.build(lines, replies)]
                except Exception as e:  # noqa: BLE001
                    ledger = {"error": type(e).__name__}
            out.write(json.dumps({"conv": conv, "turn": "end", "decisions": {
                "ledger": ledger, "lines": [[ln["n"], ln["what"]] for ln in lines]}}, ensure_ascii=False,
                sort_keys=True) + "\n")
    print(f"recorded {n} customer turns with {backend}")
    return 0


# ------------------------------------------------------------------ comparing
def load_record(path: Path) -> dict[tuple[str, str], dict[str, Any]]:
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            out[(str(row["conv"]), str(row["turn"]))] = row["decisions"]
    return out


def differences(before: dict, after: dict) -> list[dict[str, Any]]:
    diffs = []
    for key in sorted(set(before) | set(after), key=lambda k: (k[0], k[1] != "end", int(k[1]) if k[1].isdigit() else 0)):
        b, a = before.get(key), after.get(key)
        if b is None or a is None:
            diffs.append({"conv": key[0], "turn": key[1], "field": "turn", "before": "present" if b else "missing",
                          "after": "present" if a else "missing"})
            continue
        for field in sorted(set(b) | set(a)):
            if b.get(field, ABSENT) != a.get(field, ABSENT):
                diffs.append({"conv": key[0], "turn": key[1], "field": field, "before": b.get(field, ABSENT),
                              "after": a.get(field, ABSENT)})
    return diffs


def _approves(rule: dict[str, Any], diff: dict[str, Any]) -> bool:
    return (rule.get("field") in ("*", diff["field"])
            and ("conv" not in rule or str(rule["conv"]) == diff["conv"])
            and ("turn" not in rule or str(rule["turn"]) == diff["turn"]))


def load_approved(path: Path | None) -> list[dict[str, Any]]:
    if path is None or not path.exists():
        return []
    rules = json.loads(path.read_text(encoding="utf-8")).get("approved", [])
    for r in rules:
        if not (r.get("field") and r.get("reason") and r.get("by")):
            raise ValueError(f"an approval needs field, reason and by: {r}")
    return rules


def _short(value: Any) -> str:
    s = json.dumps(value, ensure_ascii=False, sort_keys=True)
    return s if len(s) <= 160 else s[:157] + "..."


def compare(before: Path, after: Path, approved: Path | None) -> int:
    diffs = differences(load_record(before), load_record(after))
    rules = load_approved(approved)
    open_ = [d for d in diffs if not any(_approves(r, d) for r in rules)]
    turns = len([k for k in load_record(after) if k[1] != "end"])
    print(f"replay gate: {turns} customer turns compared; {len(diffs)} differences, {len(diffs) - len(open_)} approved, "
          f"{len(open_)} not approved")
    for d in open_[:MAX_SHOWN]:  # decisions only: the customer's words are never printed
        print(f"  {d['conv']} turn {d['turn']} {d['field']}: {_short(d['before'])} -> {_short(d['after'])}")
    if len(open_) > MAX_SHOWN:
        print(f"  ... and {len(open_) - MAX_SHOWN} more")
    print("REPLAY GATE PASSED" if not open_ else "REPLAY GATE FAILED: approve each difference in ops/replay-approved.json "
          "(field, reason, by) or fix the change")
    return 0 if not open_ else 1


def gate(before: Path, after: Path, db: Path | None, approved: Path | None, out_dir: Path | None, python: str) -> int:
    work = Path(tempfile.mkdtemp(prefix="heer-replay-gate-"))
    try:
        copy = None
        if db is not None and db.exists():
            copy = work / "voice_agent.db"
            with contextlib.closing(sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)) as src, \
                    contextlib.closing(sqlite3.connect(copy)) as dst:
                src.backup(dst)
        else:
            print("replay gate: no database copy: the written scenarios only")
        dest = out_dir or work
        dest.mkdir(parents=True, exist_ok=True)
        for name, backend in (("before", before), ("after", after)):
            data = work / f"data-{name}"
            data.mkdir()
            env = {**os.environ, "HEER_DATA_DIR": str(data), "HEER_ENV_FILE": os.devnull,
                   "RECORDINGS_DIR": str(data / "recordings"), "HEER_SUPERVISED": "",
                   "DATABASE_URL": "sqlite:///" + (data / "unused.db").as_posix(), "PYTHONIOENCODING": "utf-8"}
            args = [python, "-B", str(TOOL), "record", "--backend", str(backend), "--out", str(dest / f"{name}.jsonl")]
            if copy is not None:
                args += ["--db", str(copy)]
            r = subprocess.run(args, env=env, cwd=str(backend), capture_output=True, text=True, encoding="utf-8")
            if r.returncode != 0:
                print(f"replay gate: recording with the {name} code failed:\n" + "\n".join(r.stderr.splitlines()[-12:]))
                return 2
            print(r.stdout.strip())
        return compare(dest / "before.jsonl", dest / "after.jsonl", approved)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _calls(spec: str) -> tuple[int, ...]:
    out: list[int] = []
    for part in spec.split(","):
        a, _, b = part.partition("-")
        out += list(range(int(a), int(b or a) + 1))
    return tuple(out)


def main() -> int:
    ap = argparse.ArgumentParser(description="The replay regression gate (SUPER S3-3)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    rec = sub.add_parser("record")
    rec.add_argument("--backend", required=True)
    rec.add_argument("--db")
    rec.add_argument("--calls", default="95-105")
    rec.add_argument("--no-scenarios", action="store_true")
    rec.add_argument("--out", type=Path, required=True)
    cmp_ = sub.add_parser("compare")
    cmp_.add_argument("before", type=Path)
    cmp_.add_argument("after", type=Path)
    cmp_.add_argument("--approved", type=Path)
    g = sub.add_parser("gate")
    g.add_argument("--before", type=Path, required=True)
    g.add_argument("--after", type=Path, required=True)
    g.add_argument("--db", type=Path)
    g.add_argument("--approved", type=Path)
    g.add_argument("--out-dir", type=Path)
    g.add_argument("--python", default=sys.executable)
    a = ap.parse_args()
    if a.cmd == "record":
        return record(a.backend, a.db, _calls(a.calls), None if a.no_scenarios else SCENARIOS, a.out.resolve())
    if a.cmd == "compare":
        return compare(a.before, a.after, a.approved)
    return gate(a.before.resolve(), a.after.resolve(), a.db, a.approved, a.out_dir, a.python)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
