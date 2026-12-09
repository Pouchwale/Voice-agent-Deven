"""The governed path from a finding to a rule (roadmap G2): nothing a review finds changes what Tara says until a named
person approves it AND a test proves it (or a named person overrides the test with a stated reason).

  draft -> checked (free checks pass) -> approved (one named approver; two different people when it changes a fact)
        -> applied (the paid gate passed, or an override with a reason; written with history, undo and its proposal id)
        -> undone (optional)
  Lessons and code tickets are never applied by the system: they stay tickets until a person closes them.

Free checks: the change is valid where it goes (the Settings page's own rules), a fact change is named (it then needs a
second approver, and a review suggestion may never make one: G1), every new sentence passes the reply guard, and an
injection screen stops instruction-like text and customer words turned into rules. The gate (gate.py) replays the
proposal's regression case on the old and the new settings.
"""
from __future__ import annotations

import copy
import re
from typing import Any

from sqlalchemy import select

from ...config import get_settings
from ...db import SessionLocal, utcnow
from ...defaults import SETTING_LABELS
from ...models import Call, ChangeProposal, ReviewCallReport, ReviewSuggestion, TranscriptTurn
from ...schemas import iso
from .. import agent_config, audit
from ..knowledge import KB_KEYS, sample_kit_text
from ..reply_guard import guard_sentence
from ..settings_rules import SettingsError, validate_patch
from ..shipping_price import kit_shipping_amount
from .causes import numbers
from .evidence import norm_text
from .fact_change import fact_change, product_terms
from .prompts import FIELD_RULES

SOURCES = ("finding", "suggestion", "call_feedback", "data_answer")
KINDS = ("setting", "kb_section", "lesson", "code_ticket")
TICKETS = ("lesson", "code_ticket")
EFFECT_CALLS = 20      # the finding's rate is compared once this many reviewed calls ran on the new version
MIN_REASON = 10        # an override needs a real reason
_INJECTION = (
    (re.compile(r"ignore (all |the |your |any )?(previous|above|earlier|prior)|disregard (the|your|all)", re.I),
     "tells the model to ignore its instructions"),
    (re.compile(r"system prompt|you are now|act as|jailbreak|developer mode|\bDAN\b", re.I), "talks to the model"),
    (re.compile(r"https?://|www\.", re.I), "holds a link"),
    (re.compile(r"(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{9}(?!\d)"), "holds a phone number"),
    (re.compile(r"\b(?:api[_ -]?key|password|token)\b", re.I), "mentions a key or password"),
    (re.compile(r"rate (this|the) call|say the agent was|give (it|her) (a )?(10|full marks)", re.I),
     "would grade calls, not guide Tara"),
)


class ProposalError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _name(by: str) -> str:
    name = (by or "").strip()[:60]
    if len(name) < 2:
        raise ProposalError("Type your name first.", 422)
    return name


def _kind_of(key: str) -> str:
    return "kb_section" if key in KB_KEYS else "setting"


def _text(value: Any) -> str:
    return "\n".join(str(v) for v in value) if isinstance(value, list) else str(value or "")


# ---------------------------------------------------------------------- creating
def create(*, source: str, target_kind: str, target_key: str = "", title: str, proposed_value: Any = None,
           rationale: str = "", case: dict[str, Any] | None = None, source_ref: dict[str, Any] | None = None,
           by: str, drafted_by: str = "") -> dict[str, Any]:
    who = _name(by)
    if source not in SOURCES:
        raise ProposalError(f"Unknown source: {source}.", 422)
    if target_kind not in KINDS:
        raise ProposalError(f"Unknown target: {target_kind}.", 422)
    base = None
    if target_kind not in TICKETS:
        if target_key not in FIELD_RULES and target_key not in KB_KEYS:
            raise ProposalError(f"A proposal can't change {target_key or 'that'}.", 422)
        if _kind_of(target_key) != target_kind:
            raise ProposalError(f"{target_key} is a {_kind_of(target_key).replace('_', ' ')}.", 422)
        base = copy.deepcopy(agent_config.load_agent_settings().get(target_key))
        if proposed_value is None:
            raise ProposalError("Say what the new value is.", 422)
    if not (title or "").strip():
        raise ProposalError("Give it a title.", 422)
    ref = source_ref or {}
    if source == "call_feedback" and not case and ref.get("call_uuid") and ref.get("quote"):
        case = draft_case_from_call(str(ref["call_uuid"]), str(ref["quote"]))  # the gate's first case, free
    with SessionLocal() as db:
        p = ChangeProposal(source=source, source_ref=source_ref or {}, target_kind=target_kind,
                           target_key=target_key if target_kind not in TICKETS else (target_key or ""),
                           title=title.strip()[:300], rationale=(rationale or "").strip()[:4000] or None,
                           base_value=base, proposed_value=proposed_value, case=_clean_case(case),
                           drafted_by=(drafted_by or who)[:60], status="ticket" if target_kind in TICKETS else "draft",
                           approvals=[], created_by=who)
        db.add(p)
        db.flush()
        audit.record(db, area="review", action="proposal.created", actor=who,
                     summary=f"Proposal #{p.id} ({target_kind.replace('_', ' ')}): {p.title}"[:400],
                     target_type="change_proposal", target_id=p.id)
        db.commit()
        pid = p.id
    if target_kind not in TICKETS:
        run_checks(pid)
    return get(pid)


def _clean_case(case: dict[str, Any] | None) -> dict[str, Any] | None:
    """A regression case: the conversation before the customer's line, the line, and what her answer must and must not
    contain (regular expressions). None: no case yet (the gate can't run; only an override can pass it)."""
    if not case:
        return None
    history = [{"role": "agent" if h.get("role") in ("agent", "assistant") else "customer",
                "text": str(h.get("text") or "")[:600]} for h in case.get("history") or [] if isinstance(h, dict)]
    line = str(case.get("line") or "").strip()[:600]
    must = [str(x)[:200] for x in case.get("must") or [] if str(x).strip()]
    must_not = [str(x)[:200] for x in case.get("must_not") or [] if str(x).strip()]
    for pattern in must + must_not:
        try:
            re.compile(pattern)
        except re.error as e:
            raise ProposalError(f"Not a valid pattern: {pattern} ({e}).", 422) from None
    if not line or not (must or must_not):
        raise ProposalError("A case needs the customer's line and at least one must / must-not.", 422)
    return {"history": history[-12:], "line": line, "must": must, "must_not": must_not}


def from_suggestion(suggestion_id: int, by: str) -> dict[str, Any]:
    """A review suggestion becomes a proposal (its approval now goes through the governed path)."""
    with SessionLocal() as db:
        s = db.get(ReviewSuggestion, suggestion_id)
        if s is None:
            raise ProposalError("Suggestion not found.", 404)
        if s.status != "pending":
            raise ProposalError(f"This suggestion was already {s.status}.", 409)
        existing = db.scalars(select(ChangeProposal).where(ChangeProposal.source == "suggestion")).all()
        for p in existing:
            if (p.source_ref or {}).get("suggestion_id") == suggestion_id:
                return _out(p)
        data = {"field": s.field, "title": s.title, "rationale": s.rationale, "proposed": s.proposed_value,
                "run_id": s.run_id, "evidence": s.evidence or []}
    case = draft_case_from_evidence(data["evidence"])
    return create(source="suggestion", target_kind=_kind_of(data["field"]), target_key=data["field"],
                  title=data["title"], proposed_value=data["proposed"], rationale=data["rationale"] or "", case=case,
                  source_ref={"suggestion_id": suggestion_id, "run_id": data["run_id"]}, by=by, drafted_by="review agent")


def targets() -> list[dict[str, Any]]:
    """What a proposal may change, with today's value as text (a list: one item a line): the call page's box."""
    cfg = agent_config.load_agent_settings()
    keys = list(FIELD_RULES) + [k for k in KB_KEYS if k not in FIELD_RULES]
    return [{"key": k, "label": SETTING_LABELS.get(k, k), "kind": _kind_of(k), "list": isinstance(cfg.get(k), list),
             "value": _text(cfg.get(k))} for k in keys]


def draft_case_from_call(call_uuid: str, quote: str) -> dict[str, Any] | None:
    """A first regression case from a call's own transcript (free): the conversation up to the customer's line before
    her reply that holds the quoted words, and "must not" = those words. None when no reply of hers holds them."""
    if len(quote.split()) < 3:
        return None
    with SessionLocal() as db:
        call = db.scalars(select(Call).where(Call.uuid == call_uuid)).first()
        rows = db.scalars(select(TranscriptTurn).where(TranscriptTurn.call_id == call.id)
                          .order_by(TranscriptTurn.id)).all() if call else []
        turns = [{"role": "agent" if t.role == "agent" else "customer", "text": t.text} for t in rows
                 if t.role in ("agent", "user") and (t.text or "").strip()]
    want = norm_text(quote)
    at = next((i for i, t in enumerate(turns) if t["role"] == "agent" and want in norm_text(t["text"])), None)
    last = next((k for k in range(at - 1, -1, -1) if turns[k]["role"] == "customer"), None) if at else None
    if last is None:
        return None
    return {"history": turns[:last], "line": turns[last]["text"], "must": [], "must_not": [re.escape(quote.strip())]}


def draft_case_from_evidence(evidence: list[dict[str, Any]]) -> dict[str, Any] | None:
    """A first regression case from a finding's call, by code (free): the conversation up to the customer's line before
    the faulty reply, and "must not" = that reply's quoted words. A person (or the AI draft) adds what she must say."""
    for e in evidence or []:
        uuid, turn, quote = e.get("call_uuid"), str(e.get("turn") or ""), str(e.get("quote") or "")
        if not uuid or not turn.startswith("T") or len(quote.split()) < 3:
            continue
        with SessionLocal() as db:
            call = db.scalars(select(Call).where(Call.uuid == uuid)).first()
            rep = db.scalars(select(ReviewCallReport).where(ReviewCallReport.call_id == call.id)
                             .order_by(ReviewCallReport.id.desc())).first() if call else None
        turns = ((rep.evidence or {}).get("turns") if rep else None) or []
        ids = [t.get("id") for t in turns]
        if turn not in ids:
            continue
        before = turns[:ids.index(turn)]
        last_customer = next((k for k in range(len(before) - 1, -1, -1) if before[k].get("role") == "customer"), None)
        if last_customer is None:
            continue
        return {"history": [{"role": t.get("role"), "text": t.get("text")} for t in before[:last_customer]],
                "line": before[last_customer].get("text"), "must": [], "must_not": [re.escape(quote.strip())]}
    return None


def edit(proposal_id: int, by: str, *, proposed_value: Any = None, case: dict[str, Any] | None = None,
         title: str | None = None) -> dict[str, Any]:
    """Change a draft (its value, case or title): checks run again and earlier approvals no longer count."""
    who = _name(by)
    with SessionLocal() as db:
        p = _get(db, proposal_id)
        if p.status not in ("draft", "checked", "approved"):
            raise ProposalError(f"A {p.status} proposal can't be changed.", 409)
        if proposed_value is not None:
            p.proposed_value = proposed_value
        if case is not None:
            p.case = _clean_case(case)
        if title:
            p.title = title.strip()[:300]
        p.approvals, p.gate, p.status, p.updated_at = [], None, "draft", utcnow()
        audit.record(db, area="review", action="proposal.edited", actor=who, summary=f"Proposal #{p.id} edited",
                     target_type="change_proposal", target_id=p.id)
        db.commit()
    run_checks(proposal_id)
    return get(proposal_id)


# ---------------------------------------------------------------------- free checks
def injection_problems(text: str) -> list[str]:
    return [why for rx, why in _INJECTION if rx.search(text or "")]


def free_checks(target_key: str, base: Any, proposed: Any, cfg: dict[str, Any],
                customer_lines: list[str] = ()) -> dict[str, Any]:
    """{ok, valid, fact, guard: [...], injection: [...]} for a change to a setting or a Knowledge base section."""
    out: dict[str, Any] = {"valid": None, "fact": None, "guard": [], "injection": []}
    try:
        clean = validate_patch({target_key: proposed}).get(target_key)
        if clean is None:
            out["valid"] = "nothing to save"
    except SettingsError as e:
        out["valid"] = str(e)
        clean = proposed
    if target_key in KB_KEYS:  # the knowledge: every number, unit, date, product and "not" counts (roadmap G1)
        out["fact"] = fact_change(_text(base), _text(clean), product_terms(cfg))
    else:  # a rule or a spoken line: "मत" / "don't" is how rules are written; a new number is a new fact
        added_numbers = numbers(_text(clean)) - numbers(_text(base))
        out["fact"] = f"adds the number(s) {', '.join(sorted(added_numbers))}" if added_numbers else None
    added = [line for line in _text(clean).splitlines() if line.strip() and line.strip() not in _text(base)]
    kit = kit_shipping_amount(sample_kit_text(cfg))
    for line in added:
        for sentence in re.split(r"(?<=[।.!?？])\s+", line):
            _, kind = guard_sentence(sentence, kit_amount=kit)
            if kind:
                out["guard"].append(f"\"{sentence.strip()[:80]}\": our reply guard would stop it ({kind})")
    new_text = "\n".join(added)
    out["injection"] = injection_problems(new_text)
    for said in customer_lines:  # a customer's own words copied into a rule are their instruction, not ours
        words = said.strip()
        if len(words.split()) >= 5 and words.lower() in new_text.lower():
            out["injection"].append(f"copies the customer's words as a rule (\"{words[:60]}\")")
    out["ok"] = out["valid"] is None and not out["guard"] and not out["injection"]
    return out


def run_checks(proposal_id: int) -> dict[str, Any]:
    cfg = agent_config.load_agent_settings()
    with SessionLocal() as db:
        p = _get(db, proposal_id)
        if p.target_kind in TICKETS:
            return {}
        case = p.case or {}
        customer = [h["text"] for h in case.get("history", []) if h.get("role") == "customer"] + (
            [case["line"]] if case.get("line") else [])
        checks = free_checks(p.target_key, p.base_value, p.proposed_value, cfg, customer)
        if checks["fact"] and p.source == "suggestion" and p.target_kind == "kb_section":
            checks["ok"] = False  # roadmap G1: a review suggestion only rewords the knowledge
            checks["valid"] = f"a review suggestion may not change a fact of the knowledge base ({checks['fact']})"
        p.checks = checks
        if p.status in ("draft", "checked"):
            p.status = "checked" if checks["ok"] else "draft"
        p.updated_at = utcnow()
        db.commit()
        return checks


# ---------------------------------------------------------------------- approval, gate, apply
def approvers_needed(p: ChangeProposal) -> int:
    return 2 if (p.checks or {}).get("fact") else 1


def approve(proposal_id: int, by: str) -> dict[str, Any]:
    who = _name(by)
    with SessionLocal() as db:
        p = _get(db, proposal_id)
        if p.status not in ("checked", "approved"):
            raise ProposalError("Only a proposal that passed its free checks can be approved." if p.status == "draft"
                                else f"This proposal is {p.status}.", 409)
        names = [a["by"] for a in p.approvals or []]
        if who.casefold() in (n.casefold() for n in names):
            raise ProposalError("You already approved it. A fact change needs a second, different person.", 409)
        p.approvals = [*(p.approvals or []), {"by": who, "at": iso(utcnow())}]
        if len(p.approvals) >= approvers_needed(p):
            p.status = "approved"
        p.updated_at = utcnow()
        audit.record(db, area="review", action="proposal.approved", actor=who,
                     summary=f"Proposal #{p.id} approved by {who} ({len(p.approvals)} of {approvers_needed(p)})",
                     target_type="change_proposal", target_id=p.id)
        db.commit()
        return _out(p)


def record_gate(proposal_id: int, result: dict[str, Any]) -> dict[str, Any]:
    """The gate's result (gate.py), written by the gate run."""
    with SessionLocal() as db:
        p = _get(db, proposal_id)
        p.gate = {**result, "at": iso(utcnow())}
        p.updated_at = utcnow()
        db.commit()
        return _out(p)


def override_gate(proposal_id: int, by: str, reason: str) -> dict[str, Any]:
    """Pass the gate without running it, or after it failed (a flaky AI gate): a named person and a stated reason."""
    who = _name(by)
    why = (reason or "").strip()
    if len(why) < MIN_REASON:
        raise ProposalError("Say why the test is overridden (a sentence).", 422)
    with SessionLocal() as db:
        p = _get(db, proposal_id)
        if p.target_kind in TICKETS or p.status in ("applied", "undone", "rejected"):
            raise ProposalError(f"Nothing to override on a {p.status} proposal.", 409)
        p.gate = {**(p.gate or {}), "override": {"by": who, "reason": why[:1000], "at": iso(utcnow())}}
        p.updated_at = utcnow()
        audit.record(db, area="review", action="proposal.gate_override", actor=who,
                     summary=f"Proposal #{p.id}: test overridden by {who}: {why}"[:400],
                     target_type="change_proposal", target_id=p.id)
        db.commit()
        return _out(p)


def gate_passed(p: ChangeProposal) -> str | None:
    """Why the gate doesn't let it through yet, or None."""
    gate = p.gate or {}
    if gate.get("override"):
        return None
    if not get_settings().proposal_gate:
        return "the test gate is switched off: a named override with a reason is needed"
    if gate.get("result") == "passed":
        return None
    if gate.get("result"):
        return f"the test failed ({'; '.join(gate.get('reasons') or []) or 'see its result'})"
    return "the test hasn't run yet" if p.case else "it has no test case yet (add one, or override with a reason)"


def apply(proposal_id: int, by: str, force: bool = False) -> dict[str, Any]:
    who = _name(by)
    with SessionLocal() as db:
        p = _get(db, proposal_id)
        if p.target_kind in TICKETS:
            raise ProposalError("Lessons and code tickets are never applied by the system: a developer does it.", 409)
        if p.status != "approved":
            raise ProposalError(f"It needs {approvers_needed(p)} named approver(s) first." if p.status in
                                ("draft", "checked") else f"This proposal is {p.status}.", 409)
        blocked = gate_passed(p)
        if blocked:
            raise ProposalError(f"Not applied: {blocked}.", 409)
        key, base, proposed, title = p.target_key, p.base_value, p.proposed_value, p.title
    current = agent_config.load_agent_settings().get(key)
    if current != base and not force:
        raise ProposalError(f"{SETTING_LABELS.get(key, key)} was changed after this proposal was made: check it again.",
                            409)
    try:
        clean = validate_patch({key: proposed})
    except SettingsError as e:
        raise ProposalError(str(e), 422) from None
    _, change_id = agent_config.apply_settings_change(clean, source="proposal", label=f"Proposal #{proposal_id}: {title}",
                                                      ref_id=proposal_id)
    with SessionLocal() as db:
        p = _get(db, proposal_id)
        p.status, p.change_id, p.updated_at = "applied", change_id, utcnow()
        sid = (p.source_ref or {}).get("suggestion_id") if p.source == "suggestion" else None
        s = db.get(ReviewSuggestion, sid) if sid else None
        if s is not None and s.status == "pending":  # the review suggestion it came from is approved by it
            s.status, s.decided_at, s.applied_value, s.change_id = "approved", utcnow(), clean[key], change_id
            s.decision_note = f"Applied through proposal #{p.id} ({', '.join(a['by'] for a in p.approvals or [])})"
        audit.record(db, area="review", action="proposal.applied", actor=who,
                     summary=f"Proposal #{p.id} applied by {who} (settings version {change_id})",
                     target_type="change_proposal", target_id=p.id)
        db.commit()
        return _out(p)


def undo(proposal_id: int, by: str) -> dict[str, Any]:
    who = _name(by)
    with SessionLocal() as db:
        p = _get(db, proposal_id)
        if p.status != "applied" or not p.change_id:
            raise ProposalError("Only an applied proposal can be undone.", 409)
        change_id = p.change_id
    agent_config.undo_change(change_id)
    with SessionLocal() as db:
        p = _get(db, proposal_id)
        p.status, p.updated_at = "undone", utcnow()
        audit.record(db, area="review", action="proposal.undone", actor=who, summary=f"Proposal #{p.id} undone by {who}",
                     target_type="change_proposal", target_id=p.id)
        db.commit()
        return _out(p)


def reject(proposal_id: int, by: str, note: str = "") -> dict[str, Any]:
    who = _name(by)
    with SessionLocal() as db:
        p = _get(db, proposal_id)
        if p.status in ("applied", "undone"):
            raise ProposalError(f"This proposal is {p.status}: undo it instead.", 409)
        p.status, p.note, p.updated_at = "rejected", (note or "").strip()[:500] or None, utcnow()
        audit.record(db, area="review", action="proposal.rejected", actor=who,
                     summary=f"Proposal #{p.id} rejected by {who}", target_type="change_proposal", target_id=p.id)
        db.commit()
        out = _out(p)
    sid = out["source_ref"].get("suggestion_id") if out["source"] == "suggestion" else None
    if sid:  # the suggestion is rejected with it, and its change is never suggested again (G1)
        from .agent import ReviewError, reject as reject_suggestion
        try:
            reject_suggestion(int(sid), f"Rejected through proposal #{proposal_id} by {who}" + (f": {note}" if note else ""))
        except ReviewError:
            pass  # (already decided)
    return out


def close_ticket(proposal_id: int, by: str, note: str) -> dict[str, Any]:
    who = _name(by)
    with SessionLocal() as db:
        p = _get(db, proposal_id)
        if p.status != "ticket":
            raise ProposalError("Only an open ticket can be closed.", 409)
        p.status, p.note, p.updated_at = "done", (note or "").strip()[:500] or None, utcnow()
        audit.record(db, area="review", action="proposal.ticket_done", actor=who,
                     summary=f"Ticket #{p.id} done ({who})", target_type="change_proposal", target_id=p.id)
        db.commit()
        return _out(p)


# ---------------------------------------------------------------------- did it help?
def effect(proposal_id: int) -> dict[str, Any] | None:
    """How often its finding appears per reviewed call, before and after the settings version it made (once
    EFFECT_CALLS reviewed calls ran on it). Needs the finding's category in source_ref."""
    with SessionLocal() as db:
        p = _get(db, proposal_id)
        category = (p.source_ref or {}).get("category")
        if not p.change_id or not category:
            return None
        rows = db.execute(select(ReviewCallReport, Call).join(Call, Call.id == ReviewCallReport.call_id)).all()
    seen: dict[int, tuple[int | None, int]] = {}
    for rep, call in rows:  # (the newest review of each call)
        version = ((rep.evidence or {}).get("call") or {}).get("settings_version")
        n = sum(1 for i in (rep.evaluation or {}).get("issues") or [] if i.get("category") == category)
        seen[call.id] = (version, n)
    after = [n for v, n in seen.values() if isinstance(v, int) and v >= p.change_id]
    before = [n for v, n in seen.values() if isinstance(v, int) and v < p.change_id][-max(EFFECT_CALLS, len(after)):]

    def rate(xs: list[int]) -> float | None:
        return round(sum(xs) / len(xs), 3) if xs else None
    return {"category": category, "after_calls": len(after), "before_calls": len(before), "ready": len(after) >= EFFECT_CALLS,
            "rate_before": rate(before), "rate_after": rate(after) if len(after) >= EFFECT_CALLS else None}


# ---------------------------------------------------------------------- reading
def _get(db, proposal_id: int) -> ChangeProposal:
    p = db.get(ChangeProposal, proposal_id)
    if p is None:
        raise ProposalError("Proposal not found.", 404)
    return p


def _out(p: ChangeProposal) -> dict[str, Any]:
    return {"id": p.id, "source": p.source, "source_ref": p.source_ref or {}, "target_kind": p.target_kind,
            "target_key": p.target_key, "target_label": SETTING_LABELS.get(p.target_key, p.target_key),
            "title": p.title, "rationale": p.rationale, "base_value": p.base_value, "proposed_value": p.proposed_value,
            "case": p.case, "drafted_by": p.drafted_by, "status": p.status, "checks": p.checks, "gate": p.gate,
            "approvals": p.approvals or [], "approvers_needed": approvers_needed(p), "change_id": p.change_id,
            "note": p.note, "created_by": p.created_by, "created_at": iso(p.created_at), "updated_at": iso(p.updated_at),
            "blocked_by": None if p.target_kind in TICKETS or p.status != "approved" else gate_passed(p)}


def get(proposal_id: int) -> dict[str, Any]:
    with SessionLocal() as db:
        out = _out(_get(db, proposal_id))
    out["effect"] = effect(proposal_id) if out["status"] in ("applied", "undone") else None
    return out


def list_proposals(status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    with SessionLocal() as db:
        q = select(ChangeProposal)
        if status:
            q = q.where(ChangeProposal.status == status)
        return [_out(p) for p in db.scalars(q.order_by(ChangeProposal.id.desc()).limit(limit)).all()]
