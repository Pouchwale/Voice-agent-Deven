"""How well the message reading names the customer's pushback, scored against the team's labels (SUPER, CHAT_2's
request to CHAT_1, 5 Dec 2026). Free: pure code over results that already exist; nothing is sent anywhere and nothing
Heer says changes (OBJECTION_POLICY stays off; this only measures whether it may go on).

Inputs, one item per customer line:
    {"call": 123, "turn_id": 456, "text": "the customer's line",
     "labels": the team's agreed label for the line (labels.check_reading: "objections" [kinds], "budget", "role", ...),
     "reading": the message reading for the line (MessageReading or its to_dict()), None when no usable reading,
     "reply": her next line on the call (optional)}

What a line counts as:
- NOT EVALUATED, never "no objection": no label, the labellers skipped it (noise, half a word), no pushback field (the
  labellers disagree on it: labels.agreed leaves it out; or a hand-made set has none), or no usable reading. Each reason is counted on its own.
- "no objection" only when the team ticked no pushback (objections == []).
A line's pushback is a SET of kinds on both sides, so a line with two objections counts each kind once, and a kind the
reading repeats is one prediction. Per call, a kind raised on several lines counts once (the "calls" view).

Budget and the decision-maker are not pushback kinds in Heer: the reading reports them as `budget_words` and `role`,
the team ticks "budget" and picks a role. They are scored here too, as their own rows.

Whether her reply handled the pushback well needs a person: on the labelling page a line with pushback shows her reply
and asks "Her reply handled the pushback: yes / no / can't tell" (label key "reply_ok": True / False, or {kind: ...}).
A reply with no agreed answer stays NOT EVALUATED, shown with her words and whether the team's "Objection answers"
section has a line for that kind.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any, Iterable

from . import objections as objections_mod
from .message_reading import OBJECTION_KINDS

ROLE_CLASSES = ("decides", "advises")  # "unknown" = no sign of the speaker's part (the label "Can't tell")
NOT_EVALUATED = "not evaluated"
EXAMPLES_MAX = 25


# ------------------------------------------------------------------------------------------------ one line
def label_state(labels: Any) -> tuple[str, frozenset[str]]:
    """("objection" | "none", kinds) or (NOT_EVALUATED, reason as the only element)."""
    if not isinstance(labels, dict) or not labels:
        return NOT_EVALUATED, frozenset({"no label"})
    if labels.get("skip"):
        return NOT_EVALUATED, frozenset({"skipped by the labellers"})
    if "objections" not in labels or not isinstance(labels["objections"], list):
        return NOT_EVALUATED, frozenset({"no pushback label (labellers disagree, or the set has none)"})
    kinds = frozenset(k for k in labels["objections"] if k in OBJECTION_KINDS)
    return ("objection" if kinds else "none"), kinds


def predicted(reading: Any) -> dict[str, Any] | None:
    """The reading's pushback, budget and role as plain values; None when there is no usable reading."""
    if reading is None:
        return None
    data = reading.to_dict() if hasattr(reading, "to_dict") else reading
    if not isinstance(data, dict):
        return None
    quotes: dict[str, str] = {}
    for o in data.get("objections") or ():
        kind = o.get("kind") if isinstance(o, dict) else getattr(o, "kind", None)
        quote = o.get("quote") if isinstance(o, dict) else getattr(o, "quote", "")
        if kind in OBJECTION_KINDS and kind not in quotes:  # (a kind named twice is one prediction)
            quotes[kind] = " ".join(str(quote or "").split())
    return {"kinds": quotes, "budget": bool(" ".join(str(data.get("budget_words") or "").split())),
            "budget_words": str(data.get("budget_words") or ""), "role": data.get("role") or "unknown",
            "role_words": str(data.get("role_words") or "")}


# ------------------------------------------------------------------------------------------------ numbers
def prf(tp: int, fp: int, fn: int) -> dict[str, Any]:
    """Precision, recall and F1; None where the labels can't support the number (nothing named / nothing labelled)."""
    p = tp / (tp + fp) if tp + fp else None
    r = tp / (tp + fn) if tp + fn else None
    f1 = None if p is None or r is None else (2 * p * r / (p + r) if p + r else 0.0)
    return {"tp": tp, "fp": fp, "fn": fn, "precision": p, "recall": r, "f1": f1}


def pct(x: float | None) -> str:
    return "n/a" if x is None else f"{x:.0%}"


# ------------------------------------------------------------------------------------------------ scoring
def score(items: Iterable[dict[str, Any]], cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Every number of the report (see the module's docstring). `cfg`: the agent settings whose "Objection answers"
    section is checked for a line per kind (None: not checked)."""
    items = list(items)
    skipped: Counter[str] = Counter()
    per_kind = {k: Counter() for k in OBJECTION_KINDS}
    detect = Counter()
    confusions: Counter[str] = Counter()
    both_found = same_kinds = 0
    by_call_label: dict[Any, set[str]] = defaultdict(set)
    by_call_said: dict[Any, set[str]] = defaultdict(set)
    budget = Counter()
    role = {c: Counter() for c in ROLE_CLASSES}
    role_lines = 0
    examples: dict[str, list[dict[str, Any]]] = {"correct": [], "missed": [], "wrong": [], "wrong_kind": []}
    replies: list[dict[str, Any]] = []
    labelled_pushback = evaluated = 0

    def example(bucket: str, item: dict, kind: str, quote: str = "", said: str = "") -> None:
        if len(examples[bucket]) < EXAMPLES_MAX:
            examples[bucket].append({"call": item.get("call"), "turn_id": item.get("turn_id"), "kind": kind,
                                     **({"said_kind": said} if said else {}),
                                     "customer_words": " ".join(str(item.get("text") or "").split())[:300],
                                     "reading_quote": quote})

    for n, item in enumerate(items):
        state, kinds = label_state(item.get("labels"))
        labels = item.get("labels") if isinstance(item.get("labels"), dict) else {}
        if state == "objection":  # her reply is judged on the label alone (the reading doesn't change what she said)
            ok = labels.get("reply_ok")
            for kind in sorted(kinds):
                judged = ok.get(kind) if isinstance(ok, dict) else ok
                replies.append({"call": item.get("call"), "turn_id": item.get("turn_id"), "kind": kind,
                                "customer_words": " ".join(str(item.get("text") or "").split())[:300],
                                "her_reply": " ".join(str(item.get("reply") or "").split())[:300] or None,
                                "team_answer": (bool(objections_mod.answer_for(kind, cfg)) if cfg is not None
                                                else None),
                                "reply_ok": judged if isinstance(judged, bool) else NOT_EVALUATED})
        if state == NOT_EVALUATED:
            skipped[next(iter(kinds))] += 1
            continue
        said = predicted(item.get("reading"))
        if said is None:
            skipped["no usable reading"] += 1
            continue
        evaluated += 1
        labelled_pushback += state == "objection"
        named = set(said["kinds"])
        call_key = item.get("call") if item.get("call") is not None else ("line", n)
        by_call_label[call_key] |= kinds
        by_call_said[call_key] |= named
        # any pushback on the line, whatever its kind
        detect["tp" if kinds and named else "fp" if named else "fn" if kinds else "tn"] += 1
        for kind in OBJECTION_KINDS:
            if kind in kinds and kind in named:
                per_kind[kind]["tp"] += 1
                example("correct", item, kind, said["kinds"][kind])
            elif kind in named:
                per_kind[kind]["fp"] += 1
                example("wrong", item, kind, said["kinds"][kind])
            elif kind in kinds:
                per_kind[kind]["fn"] += 1
                example("missed", item, kind)
        if kinds and named:
            both_found += 1
            same_kinds += kinds == named
            for want in sorted(kinds - named):  # a kind taken for another: counted once per pair and line
                for got in sorted(named - kinds):
                    confusions[f"{want} -> {got}"] += 1
                    example("wrong_kind", item, want, said["kinds"][got], said=got)
        if isinstance(labels.get("budget"), bool):
            budget["tp" if labels["budget"] and said["budget"] else "fp" if said["budget"]
                   else "fn" if labels["budget"] else "tn"] += 1
        if labels.get("role") in (*ROLE_CLASSES, "unknown"):
            role_lines += 1
            for c in ROLE_CLASSES:
                if labels["role"] == c and said["role"] == c:
                    role[c]["tp"] += 1
                elif said["role"] == c:
                    role[c]["fp"] += 1
                elif labels["role"] == c:
                    role[c]["fn"] += 1

    kinds_out = {}
    for kind, c in per_kind.items():
        kinds_out[kind] = {**prf(c["tp"], c["fp"], c["fn"]), "labelled": c["tp"] + c["fn"], "named": c["tp"] + c["fp"]}
    micro = prf(*(sum(per_kind[k][x] for k in OBJECTION_KINDS) for x in ("tp", "fp", "fn")))
    call_counts = Counter()
    for key in by_call_label.keys() | by_call_said.keys():
        want, got = by_call_label[key], by_call_said[key]
        call_counts["tp"] += len(want & got)
        call_counts["fp"] += len(got - want)
        call_counts["fn"] += len(want - got)
    judged = [r for r in replies if isinstance(r["reply_ok"], bool)]
    return {
        "lines": {"total": len(items), "evaluated": evaluated, "with_pushback_labelled": labelled_pushback,
                  "labelled_no_pushback": evaluated - labelled_pushback, "not_evaluated": dict(skipped)},
        "detection": {**prf(detect["tp"], detect["fp"], detect["fn"]), "tn": detect["tn"]},
        "kinds": kinds_out,
        "micro": micro,
        "category": {"lines_both_found_pushback": both_found, "same_kinds": same_kinds,
                     "share_same_kinds": same_kinds / both_found if both_found else None,
                     "confusions": dict(confusions.most_common())},
        "calls": {**prf(call_counts["tp"], call_counts["fp"], call_counts["fn"]), "calls": len(by_call_label)},
        "budget": ({**prf(budget["tp"], budget["fp"], budget["fn"]), "tn": budget["tn"],
                    "lines": sum(budget.values())} if budget else {"lines": 0, "verdict": NOT_EVALUATED}),
        "role": {"lines": role_lines, **{c: prf(role[c]["tp"], role[c]["fp"], role[c]["fn"]) for c in ROLE_CLASSES}},
        "replies": {"pushback_labelled": len(replies), "judged": len(judged),
                    "ok": sum(r["reply_ok"] for r in judged),
                    "not_evaluated": len(replies) - len(judged),
                    "kinds_without_team_answer": sorted({r["kind"] for r in replies if r["team_answer"] is False}),
                    "items": replies[:EXAMPLES_MAX * 2]},
        "examples": examples,
    }


# ------------------------------------------------------------------------------------------------ the decision rule
def verdict(results: list[dict[str, Any]], rule: dict[str, Any], *, held_out: bool = True,
            repeats: int = 1) -> dict[str, str]:
    """OBJECTION_POLICY's rule (paid_runs.RULES["objections"]) over one score() per repeat of the reading; `repeats`:
    how many repeats must be scored (the reading's own rule: 3)."""
    if not held_out:
        return {"verdict": "NOT MEASURED", "why": "these labels are not held out (the rules were built on them)"}
    if not results:
        return {"verdict": "NOT MEASURED", "why": "no objection scores: the reading did not run over labelled lines"}
    if len(results) < repeats:
        return {"verdict": "NOT MEASURED", "why": f"{len(results)} of {repeats} repeats scored"}
    lines = min(r["lines"]["with_pushback_labelled"] for r in results)
    if lines < rule["lines"]:
        return {"verdict": "NOT MEASURED",
                "why": f"{lines} labelled pushback lines scored; the rule needs {rule['lines']}"}
    low: dict[str, float] = {}
    for r in results:
        for kind, k in r["kinds"].items():
            if k["precision"] is not None:
                low[kind] = min(low.get(kind, 1.0), k["precision"])
    if not low:
        return {"verdict": "stays off", "why": f"the reading named no pushback on {lines} labelled pushback lines"}
    under = {k: p for k, p in low.items() if p < rule["precision"]}
    seen = ", ".join(f"{k} {p:.0%}" for k, p in sorted(low.items()))
    if under:
        return {"verdict": "stays off", "why": f"precision under {rule['precision']:.0%} for "
                f"{', '.join(sorted(under))} (lowest per kind over {len(results)} repeat(s): {seen}; {lines} lines)"}
    return {"verdict": "may go on", "why": f"every kind the reading named is at least {rule['precision']:.0%} precise "
            f"(lowest per kind over {len(results)} repeat(s): {seen}; {lines} labelled pushback lines)"}


# ------------------------------------------------------------------------------------------------ printing
def summary_lines(result: dict[str, Any]) -> list[str]:
    """The plain-text table message_reading_eval prints (each row starts with "objections", "budget" or "role")."""
    def row(name: str, c: dict) -> str:
        return (f"{name:<28} precision {pct(c['precision']):>4} recall {pct(c['recall']):>4} f1 {pct(c['f1']):>4} "
                f"(tp {c['tp']} fp {c['fp']} fn {c['fn']})")
    ln = result["lines"]
    out = [f"objections scored: {ln['evaluated']} of {ln['total']} lines ({ln['with_pushback_labelled']} with pushback "
           f"labelled, {ln['labelled_no_pushback']} labelled no pushback); not evaluated: "
           f"{ln['not_evaluated'] or 'none'}",
           row("objections any-pushback", result["detection"]),
           *[row(f"objections {k}", c) for k, c in result["kinds"].items()],
           row("objections all-kinds", result["micro"]),
           row("objections per-call", result["calls"])]
    cat = result["category"]
    out.append(f"objections right-kind: {cat['same_kinds']} of {cat['lines_both_found_pushback']} lines where both "
               f"found pushback ({pct(cat['share_same_kinds'])}); taken for another: {cat['confusions'] or 'none'}")
    b = result["budget"]
    out.append(row("budget", b) if b.get("lines") else "budget                       not evaluated (no labelled line)")
    if result["role"]["lines"]:
        out += [row(f"role {c}", result["role"][c]) for c in ROLE_CLASSES]
    else:
        out.append("role                         not evaluated (no labelled line)")
    rp = result["replies"]
    out.append(f"replies to pushback: {rp['pushback_labelled']} labelled; judged by the team {rp['judged']} "
               f"(ok {rp['ok']}); not evaluated {rp['not_evaluated']}; kinds with no team answer line: "
               f"{rp['kinds_without_team_answer'] or 'none'}")
    return out


def report_markdown(result: dict[str, Any], title: str = "Objection scoring") -> str:
    """A report for people: the numbers, then the lines behind them (customer's words and the reading's quote)."""
    md = [f"# {title}", "", "Free: scored from the reading's results and the team's labels; nothing was sent anywhere.",
          "", "```", *summary_lines(result), "```", ""]
    names = {"correct": "Correctly found", "missed": "Missed (the team ticked it, the reading didn't name it)",
             "wrong": "Named wrongly (the reading named it, the team didn't tick it)",
             "wrong_kind": "Right line, wrong kind"}
    for bucket, name in names.items():
        rows = result["examples"][bucket]
        md += [f"## {name} ({len(rows)}{'+' if len(rows) == EXAMPLES_MAX else ''})", ""]
        if not rows:
            md += ["(none)", ""]
            continue
        md += ["| Call | Line | Kind | Customer's words | Reading's quote |", "|---|---|---|---|---|"]
        for e in rows:
            kind = e["kind"] + (f" (named {e['said_kind']})" if e.get("said_kind") else "")
            md.append(f"| {e['call']} | {e['turn_id']} | {kind} | {_cell(e['customer_words'])} | "
                      f"{_cell(e['reading_quote']) or '-'} |")
        md.append("")
    rp = result["replies"]
    md += ["## Her replies to labelled pushback", "",
           f"{rp['judged']} of {rp['pushback_labelled']} judged by the team"
           + ("" if rp["judged"] else " (no agreed team answer to \"her reply handled the pushback\" yet: NOT EVALUATED)")
           + ".", ""]
    if rp["items"]:
        md += ["| Call | Line | Kind | Customer's words | Her reply | Team answer line | Reply ok |",
               "|---|---|---|---|---|---|---|"]
        for r in rp["items"]:
            team = {True: "yes", False: "NO", None: "not checked"}[r["team_answer"]]
            ok = r["reply_ok"] if isinstance(r["reply_ok"], str) else ("yes" if r["reply_ok"] else "no")
            md.append(f"| {r['call']} | {r['turn_id']} | {r['kind']} | {_cell(r['customer_words'])} | "
                      f"{_cell(r['her_reply'] or '-')} | {team} | {ok} |")
    return "\n".join(md) + "\n"


def _cell(text: str) -> str:
    return " ".join(str(text or "").split()).replace("|", "/")[:160]
