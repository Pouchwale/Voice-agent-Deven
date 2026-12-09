"""What each paid run unlocks (SUPER wave 3, W3-2.4): one table of every row of "Paid runs for later" (SUPER.md), read by
the dashboard page /review/paid-runs and by the kit itself (tools/paid_run.py builds its runs from it).

For each run: what it costs (the row's estimate, and what the kit's dry run of 5 Dec counted with the tools' own plans),
which switches it can turn on, which team labels it is judged on and how many there are now, and whether it is ready.
Every paid run waits for the user's go (the hold of 4 Dec); "ready" says only that nothing else is missing. Read only:
nothing here sends anything.
"""
from __future__ import annotations

from collections import Counter
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Call, ChangeProposal, TeamLabel, ValidationItem, ValidationLabel, ValidationSet
from . import labels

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


HOLD = "Paid runs are on hold (the user, 4 Dec): each needs the user's go, a name and a budget."
DRY_RUN_ON = "2026-12-05"
COMMAND = "python tools/paid_run.py {name} --dry-run    (then, with the user's OK: --approved-by \"<name>\" --budget-usd N)"

CATALOGUE: tuple[dict[str, Any], ...] = (
    {"name": "a4-model", "row": "1", "title": "A4 replacement model check, per candidate (Hindi, rules, speed)",
     "requests": "~3,600", "tokens": "~11M", "usd": (5, 7), "mode": "tool", "labels": None, "needs": ("model",),
     "unlocks": ("OPENAI_MODEL -> the candidate before 14 Jan (target 7 Jan)",),
     "measured": "the kit as built: 842 requests, ~3.6M tokens (fact check 490, reading 314, speed test 38: the tools' "
                 "own plans); ~$0.40-0.60 at gpt-6-luna list prices",
     "validates": ('on the live settings and knowledge base (a database copy) with the code being released: the 94 fact-check cases x 3, replies built exactly as a call builds them and passed through her own last checks: does the candidate keep the facts, prices, expert boundary, refusals and endings rules (>= 95% of replies)', 'the message reading on every customer line of calls 95-105 (314): does the candidate return usable readings (<= 2% unusable), and where it disagrees with the word rules', 'speed from this PC: first word and first sentence on 8 customer lines x 2, candidate and live model side by side'),
     "not_validated": ('real phone calls: hearing, her voice, the phone line, barge-in and end-to-end wait (team rehearsal calls do that)', 'whether the readings are RIGHT: calls 95-105 have no team labels (reading-held-out does that)', 'the after-call analysis, lead scoring and the review agent (they are separate requests; not switched by this run)', 'how natural she sounds to a customer, Gujarati callers, behaviour under live load or rate limits, cost per call', 'nothing is switched: OPENAI_MODEL in backend/.env stays as it is until you decide'),
     "note": "Run first: the other evaluations should run on the model Tara will use after 14 Jan."},
    {"name": "reading-calls", "row": "2", "title": "C message reading on calls 95-105", "requests": "~300",
     "tokens": "~0.5M", "usd": (0.40, 0.60), "mode": "tool", "labels": None, "needs": (),
     "unlocks": ("C shadow numbers (how often the reading and the word rules disagree)",),
     "measured": "314 requests, ~628,000 tokens; ~$0.25-0.40 at gpt-4.1-mini", "validates": ('how often the AI reading and the word rules disagree, decision by decision, on 314 real customer lines',),
     "not_validated": ('which of the two is right (no labels)', 'anything she says: the reading is in shadow'),
     "note": ""},
    {"name": "reading-held-out", "row": "3", "title": "C message reading on the team's held-out lines, 3 times",
     "requests": "~2,500", "tokens": "<=5M", "usd": (2, 4), "mode": "tool", "labels": "reading", "needs": ("labels",),
     "unlocks": ("READING_ASKS", "READING_TOLD", "READING_CANT_HEAR", "READING_NO_CALLS", "B3 (can't-hear by reading)"),
     "measured": "3 requests and ~6,000 tokens per held-out line (~$0.003 a line at gpt-4.1-mini)",
     "validates": ("per decision (asks, told, can't hear, don't call, line check) the reading's precision and recall against the team's HELD-OUT labels, 3 repeats (stability), beside the word rules on the same lines", "per pushback kind the reading's precision (OBJECTION_POLICY), from the same requests", 'every line where the AI and the team disagree, and every gap (unusable reading, a label left open)'),
     "not_validated": ("lines unlike the labelled ones (the set's coverage is the team's choice)", "the reading's speed inside a call (its 4 s limit) or what she says after a switch goes on", 'budget and role (labelled, not scored yet)'),
     "note": "Needs the team's held-out reading labels (Team labels page, then tools/eval_labels.py freeze)."},
    {"name": "f3-rejudge", "row": "4", "title": "F3 the reviewer re-judges 30 labelled calls", "requests": "~30",
     "tokens": "~0.7M", "usd": (5, 7), "mode": "app", "labels": "validation", "needs": (),
     "unlocks": ("F3 acceptance (the review agent's findings shown as trusted)",),
     "measured": "30 requests, 690,000 tokens, $5.70 at gpt-5.5 (the validation page's own estimate)",
     "validates": ("the review agent's findings on 30 real calls against two people's blind labels (precision, recall, agreement)",),
     "not_validated": ('whether acting on its suggestions improves calls',),
     "note": "Started on the dashboard (Call review -> Is the review agent right?): its estimate, confirm and the review "
             "spending limits."},
    {"name": "f4-validation", "row": "5", "title": "F4 planted + clean transcripts x3 (main, same model again, second)",
     "requests": "~90", "tokens": "~2M", "usd": (16, 22), "mode": "app", "labels": "validation", "needs": (),
     "unlocks": ("reviewer precision (decision 11 bar)",),
     "measured": "3 runs x 30 requests, 2.07M tokens, ~$17 at gpt-5.5", "validates": ('planted mistakes found (of 20), false alarms on 10 clean transcripts, the same model twice (test-retest) and a second model',),
     "not_validated": ('precision on real calls (F3)',),
     "note": "Started on the dashboard, 3 runs."},
    {"name": "g2-gate", "row": "6", "title": "G2 rule/test gate, per settings version (one proposal)",
     "requests": "160-200", "tokens": "~1.2M", "usd": (0.25, 0.50), "mode": "tool", "labels": None,
     "needs": ("proposal",), "unlocks": ("applying a change proposal",),
     "measured": "12 requests and ~54,000 tokens for a proposal with no earlier cases (+12 per applied case)",
     "validates": ("one change proposal: its own test case fails before and passes after, and every earlier applied proposal's case still passes (3 runs each)",),
     "not_validated": ("any behaviour the cases don't cover",),
     "note": "The gate result is written to the proposal in the database copy; the report holds it."},
    {"name": "rehearsal-calls", "row": "7", "title": "Team rehearsal calls (A2's 8 + drain, E role-play, B2/B5)",
     "requests": "~30 per call", "tokens": "~0.1M per call", "usd": (0.05, 0.05), "mode": "calls", "labels": None,
     "needs": (), "unlocks": ("A2", "E policy", "B2", "B5"),
     "measured": "8 calls: about $0.40 AI + Rs 64 Sarvam (CHAT_3's test-call pack); the phone line NOT MEASURED",
     "validates": ('the whole call end to end, by ear, on the test-call sheet',),
     "not_validated": ('statistics: 8 calls are examples, not a measurement',),
     "note": "Real phone calls by the team after the deploy: no command makes them."},
    {"name": "objections", "row": "8", "title": "S1-4 objections / budget / role", "requests": "0 extra",
     "tokens": "0 extra", "usd": (0, 0), "mode": "rides", "labels": "reading", "needs": (),
     "unlocks": ("OBJECTION_POLICY",), "measured": "rides on reading-held-out",
     "validates": ("per pushback kind, the reading's precision on held-out lines (rides on reading-held-out)",),
     "not_validated": ("the team's answers to objections (OBJECTION_POLICY's words)",),
     "note": "No run of its own and no extra request: the same held-out readings are scored twice, by the kit's "
             "line-by-line comparison with the labels and by message_reading_eval.py (services/objection_scoring.py; "
             "per kind precision / recall / F1, missed and wrong lines with the customer's words); the policy may go "
             "on only if both agree. Her replies stay NOT EVALUATED until the team labels them."},
    {"name": "lead-engine", "row": "9", "title": "S1-2 lead engine vs the team and real outcomes", "requests": "0",
     "tokens": "0", "usd": (0, 0), "mode": "free", "labels": "lead", "needs": (),
     "unlocks": ("trusting the engine's priority",), "measured": "free (tools/eval_labels.py report)",
     "validates": ("the engine's priority vs the team's, and vs real sales outcomes, on held-out calls",),
     "not_validated": ('that a priority CAUSED an outcome',),
     "note": "Needs the team's lead labels on calls made after the engine is live, and 4+ weeks of sales results."},
    {"name": "s2-3-stt-bench", "row": "S2-3", "title": "Sarvam STT benchmark (40 lines x 4 configs)",
     "requests": "160 streams", "tokens": "14.9 min audio", "usd": (0.09, 0.09), "mode": "done", "labels": "stt",
     "needs": (), "unlocks": ("STT_KEYTERMS (stays off: wrong pouch types)",), "measured": "ran 5 Dec: ~Rs 9.10",
     "validates": ('word error rate per speech-recognition setting on 40 real lines, once labelled',),
     "not_validated": ('lines unlike those 40',),
     "note": "Word error rate is free once the 40 lines are labelled (tools/eval_labels.py report --stt-bench)."},
    {"name": "s2-5-voice-samples", "row": "S2-5", "title": "Sarvam voice samples, before / after", "requests": "55",
     "tokens": "3,702 characters", "usd": (0.09, 0.09), "mode": "done", "labels": None, "needs": (),
     "unlocks": ("SPEAKABLE_ENGLISH_V1 (decided: on)",), "measured": "ran 5 Dec: ~Rs 7.40", "validates": ('how 27 English sentences sound before / after the fix',),
     "not_validated": ('other sentences',),
     "note": ""},
)
BY_NAME = {r["name"]: r for r in CATALOGUE}


def _label_counts(db: Session) -> dict[str, Any]:
    """Agreed labels now, held out apart (the frozen sets are made from these)."""
    groups: dict[tuple[str, str], list[TeamLabel]] = {}
    for r in labels.current(db):
        groups.setdefault((r.kind, r.item), []).append(r)
    yes: Counter[str] = Counter()
    lead_held, lead_with_engine, stt, objection_lines = 0, 0, 0, 0
    engine = {cid: (m or {}).get("lead_engine") for cid, m in db.execute(select(Call.id, Call.metrics)).all()}
    for (kind, _), rows in groups.items():
        data, _ = labels.agreed(rows)
        if not data:
            continue
        held = labels.split_of(rows[0].call_id) == "held_out"
        if kind == "reading" and held:
            yes.update(k for k in labels.TICKS if data.get(k) is True)
            objection_lines += bool(data.get("objections"))
        elif kind == "lead" and held:
            lead_held += 1
            lead_with_engine += bool(engine.get(rows[0].call_id))
        elif kind == "stt" and data.get("text"):
            stt += 1
    newest = db.scalar(select(ValidationSet.id).order_by(ValidationSet.id.desc()))
    two = 0
    if newest is not None:
        per_item = Counter(db.scalars(select(ValidationLabel.item_id).join(
            ValidationItem, ValidationItem.id == ValidationLabel.item_id).where(ValidationItem.set_id == newest)).all())
        two = sum(1 for n in per_item.values() if n >= 2)
    gateable = db.scalar(select(func.count()).select_from(ChangeProposal).where(
        ChangeProposal.status.in_(("checked", "approved")), ChangeProposal.case.is_not(None))) or 0
    return {"reading_yes": dict(yes), "objection_lines": objection_lines, "lead_held_out": lead_held,
            "lead_with_engine": lead_with_engine, "stt": stt, "validation_set": newest, "validation_two": two,
            "proposals": gateable}


def status(db: Session) -> dict[str, Any]:
    """Every run with its readiness now: can it run (nothing missing but the go), and can its result be judged."""
    c = _label_counts(db)
    need_yes = RULES["reading"]["positives"]
    best_yes = max((c["reading_yes"].get(k, 0) for k in ("asks", "told", "cant_hear")), default=0)
    checks: dict[str, tuple[bool, str, bool, str]] = {
        "a4-model": (True, "kit dry-run passed", True, "rule built in (fact check, readings, speed vs live)"),
        "reading-calls": (True, "kit dry-run passed", False, "shadow numbers only: no switch is decided by it"),
        "reading-held-out": (best_yes >= need_yes, f"held-out lines that say yes: asks {c['reading_yes'].get('asks', 0)}, "
                             f"told {c['reading_yes'].get('told', 0)}, can't hear {c['reading_yes'].get('cant_hear', 0)}, "
                             f"don't call {c['reading_yes'].get('no_calls', 0)} (a switch needs {need_yes}; then freeze)",
                             best_yes >= need_yes, "per switch, on these labels"),
        "f3-rejudge": (c["validation_two"] >= 30, f"{c['validation_two']} transcripts of the newest validation set "
                       f"labelled by two people (needs 30)", c["validation_two"] >= 30, "the validation page's checks"),
        "f4-validation": (c["validation_set"] is not None, "a frozen validation set exists" if c["validation_set"]
                          else "no validation set frozen yet (the validation page makes one)",
                          c["validation_two"] >= 30, f"{c['validation_two']} transcripts labelled by two people"),
        "g2-gate": (c["proposals"] > 0, f"{c['proposals']} proposals with a test case waiting for the gate",
                    c["proposals"] > 0, "the gate's own result"),
        "rehearsal-calls": (False, "needs the deploy, the team and the user's OK", False, "by ear, on the test-call sheet"),
        "objections": (False, "rides on reading-held-out (no run of its own)",
                       c["objection_lines"] >= RULES["objections"]["lines"],
                       f"{c['objection_lines']} held-out pushback lines labelled (needs {RULES['objections']['lines']}); "
                       "scored per kind by the kit and by message_reading_eval.py"),
        "lead-engine": (True, "free", c["lead_with_engine"] >= RULES["lead"]["calls"],
                        f"{c['lead_with_engine']} held-out labelled calls with the engine's priority stored (needs "
                        f"{RULES['lead']['calls']}); {c['lead_held_out']} held-out lead labels in all"),
        "s2-3-stt-bench": (True, "ran 5 Dec", c["stt"] >= 40, f"{c['stt']} of 40 lines labelled (word error rate)"),
        "s2-5-voice-samples": (True, "ran 5 Dec", True, "decided: SPEAKABLE_ENGLISH_V1 on"),
    }
    runs = []
    for r in CATALOGUE:
        can_run, run_why, judged, judged_why = checks[r["name"]]
        runs.append({**{k: v for k, v in r.items() if k != "usd"}, "usd": list(r["usd"]),
                     "command": COMMAND.format(name=r["name"]) if r["mode"] in ("tool", "app") else None,
                     "ready": can_run and r["mode"] != "done", "ready_why": run_why, "judged": judged,
                     "judged_why": judged_why, "done": r["mode"] == "done"})
    return {"hold": HOLD, "dry_run_on": DRY_RUN_ON, "runs": runs, "rules": rules_text(), "labels": c}
