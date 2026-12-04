"""Call-review agent: status, runs, the evaluation method, and approving / rejecting its suggestions.

Nothing here changes a setting except POST /suggestions/{id}/approve, i.e. a person's explicit approval.
"""
from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, Body, HTTPException

from ..defaults import DEFAULT_AGENT_SETTINGS
from ..services import agent_config, inbound_audio, steady_voice
from ..services.ai_prices import price
from ..services.llm import review_client
from ..services.repo import run_db
from ..services.review import agent as review
from ..services.review import data_requests
from ..services.review import proposals, validation
from ..config import get_settings
from ..services.review.prompts import FIELD_HELP, FIELD_RULES, ISSUE_CATEGORIES

router = APIRouter(prefix="/api/review", tags=["review"])

STEPS = [
    "Picks the calls: phone calls in which the customer spoke (outbound, plus inbound if switched on). An "
    "automatic review runs once enough new calls are waiting; \"Run review now\" takes the most recent calls.",
    "Measures each call from its recording and transcript (no AI): who talked how long, slow replies, long "
    "monologues, talking over the customer, dead air, hanging up during an agent reply, customers asking to "
    "repeat, questions asked twice.",
    "Judges each call with the review model, using \"How calls are judged\": the outcome, whether, where (which "
    "agent turn) and why the customer was lost, the agent's mistakes and what worked.",
    "Checks the proof: every quote must really be in the cited agent turn and every timing fact must exist. "
    "Findings without proof are removed; \"lost because of the agent\" without a proven mistake becomes "
    "\"unclear\". Normal reasons to end a call (not interested, wrong number, busy) never count against the agent.",
    "Checks why each finding happened: a missing fact, a rule that blocks the answer, the AI ignoring a fact or rule "
    "it had, the AI inventing one, our code (a hand-over our code asks for), speech recognition, or speed. A cause "
    "without its proof becomes \"unclear\". Facts customers asked for that the Knowledge base lacks go to the data "
    "requests for management.",
    "Looks across the calls: a problem must be proven in at least the required number of calls to become a "
    "suggestion. Each suggestion is one small, validated change to one setting.",
    "Waits for you: nothing changes until you approve a suggestion (you can edit it first). Approved changes "
    "appear in Settings > Change history, where they can be undone.",
]


def _raise(e: review.ReviewError) -> None:
    raise HTTPException(e.status, {"message": str(e), **e.data} if e.data else str(e)) from None


@router.get("/status")
async def get_status():
    return await run_db(review.status)


@router.get("/method")
def method():
    """How the review agent evaluates calls (shown on the Review page)."""
    cfg = agent_config.load_agent_settings()
    return {"steps": STEPS, "rubric": cfg.get("review_rubric"),
            "default_rubric": DEFAULT_AGENT_SETTINGS["review_rubric"], "categories": list(ISSUE_CATEGORIES),
            "fields": [{"key": k, "label": agent_config.SETTING_LABELS.get(k, k), "how": list(v), "help": FIELD_HELP[k]}
                       for k, v in FIELD_RULES.items()]}


_models_cache: dict[str, Any] = {"at": 0.0, "ids": None}


def _price(model: str) -> dict[str, Any] | None:
    p = price(model)
    return None if p is None else {"input": p.input, "cached": p.cached, "output": p.output,
                                   "since": p.since.isoformat()}


@router.get("/models")
async def models():
    """Models offered for reviews (only priced ones: roadmap F2), with their price in US$ per million tokens, and
    whether the reviews' OpenAI key can use them (checked at most once an hour)."""
    if _models_cache["ids"] is None or time.monotonic() - _models_cache["at"] > 3600:
        try:
            page = await review_client().models.list()
            _models_cache.update(at=time.monotonic(), ids={m.id for m in page.data})
        except Exception:  # noqa: BLE001
            _models_cache.update(at=time.monotonic(), ids=None)
    ids = _models_cache["ids"]
    return {"models": [{"id": m, "note": note, "available": None if ids is None else m in ids, "price": _price(m)}
                       for m, note in review.MODEL_CHOICES]}


@router.get("/runs")
async def runs(limit: int = 20):
    return await run_db(review.list_runs, max(1, min(limit, 100)))


@router.get("/runs/{run_id}")
async def run_detail(run_id: int):
    try:
        return await run_db(review.run_detail, run_id)
    except review.ReviewError as e:
        _raise(e)


@router.post("/runs", status_code=201)
async def start(body: dict[str, Any] = Body(default={})):
    """Start a review now. body: {"limit": number of most recent calls (1-15, default 10)}."""
    try:
        limit = int(body.get("limit") or 10)
    except (TypeError, ValueError):
        raise HTTPException(422, "limit must be a number") from None
    try:
        return await review.start_run("manual", limit)
    except review.ReviewError as e:
        _raise(e)


@router.get("/suggestions")
async def suggestions(status: str | None = None, limit: int = 100):
    return await run_db(review.list_suggestions, status, max(1, min(limit, 500)))


@router.post("/suggestions/{suggestion_id}/approve")
async def approve(suggestion_id: int, body: dict[str, Any] = Body(default={})):
    """Approve (optionally with an edited value). 409 if the setting changed since: repeat with force=true.
    Roadmap G2: with the test gate on (PROPOSAL_GATE, the default) a suggestion is approved through its proposal
    (POST /suggestions/{id}/propose); this one-click path is the gate switch's rollback only."""
    if get_settings().proposal_gate:
        raise HTTPException(409, "Approving goes through a proposal now: a named approver and the test (or an "
                                 "override with a reason). Use “Make a proposal”.")
    try:
        out = await run_db(review.approve, suggestion_id, body.get("value"), bool(body.get("force")))
    except review.ReviewError as e:
        _raise(e)
    # like every settings change: keep the ready-made clips in step (a no-op unless a spoken clip changed)
    saved = await run_db(agent_config.load_agent_settings)
    inbound_audio.schedule_prewarm(saved)
    steady_voice.schedule(saved)
    await review.publish()
    return out


@router.post("/suggestions/{suggestion_id}/reject")
async def reject(suggestion_id: int, body: dict[str, Any] = Body(default={})):
    try:
        out = await run_db(review.reject, suggestion_id, body.get("note"))
    except review.ReviewError as e:
        _raise(e)
    await review.publish()
    return out


# ---------------------------------------------------------------------- data requests (roadmap F3)
@router.get("/data-requests")
async def list_data_requests(status: str | None = None):
    return await run_db(data_requests.list_requests, status)


@router.post("/data-requests/{request_id}")
async def decide_data_request(request_id: int, body: dict[str, Any] = Body(default={})):
    """Mark a data request answered, dismissed or open again (a named person; recorded in the activity log)."""
    try:
        return await run_db(data_requests.set_status, request_id, str(body.get("status") or ""),
                            str(body.get("by") or ""), body.get("note"))
    except data_requests.DataRequestError as e:
        raise HTTPException(e.status, str(e)) from None


# ---------------------------------------------------------------------- checking the reviewer (roadmap F4)
def _vraise(e: validation.ValidationError) -> None:
    raise HTTPException(e.status, str(e)) from None


@router.get("/validation/sets")
async def validation_sets():
    return await run_db(validation.list_sets)


@router.post("/validation/sets", status_code=201)
async def create_validation_set(body: dict[str, Any] = Body(default={})):
    """Freeze a new set: the newest rehearsal calls (`calls`, at most 60) and the 30 written transcripts."""
    try:
        limit = max(0, min(int(body.get("calls", 30)), validation.MAX_CALLS))
    except (TypeError, ValueError):
        raise HTTPException(422, "calls must be a number") from None
    try:
        ids = await run_db(validation.rehearsal_calls, limit) if limit else []
        return await run_db(validation.create_set, str(body.get("name") or ""), str(body.get("by") or ""), ids,
                            bool(body.get("written", True)))
    except validation.ValidationError as e:
        _vraise(e)


@router.get("/validation/sets/{set_id}/label")
async def validation_labelling(set_id: int, by: str = ""):
    """The blind labelling view: transcripts and the asking person's own labels only."""
    try:
        return await run_db(validation.labelling_view, set_id, by)
    except validation.ValidationError as e:
        _vraise(e)


@router.post("/validation/items/{item_id}/label")
async def save_validation_label(item_id: int, body: dict[str, Any] = Body(default={})):
    try:
        moments = body.get("moments")
        if not isinstance(moments, dict):
            raise validation.ValidationError("moments must be {agent turn: [mistakes]}", 422)
        return await run_db(validation.save_label, item_id, str(body.get("by") or ""), moments)
    except validation.ValidationError as e:
        _vraise(e)


@router.get("/validation/sets/{set_id}/report")
async def validation_report(set_id: int, bar: float = 0.9):
    if bar not in (0.8, 0.9):
        raise HTTPException(422, "The precision bar is 0.9 or 0.8 (decision 11).")
    try:
        return await run_db(validation.set_report, set_id, bar)
    except validation.ValidationError as e:
        _vraise(e)


@router.get("/validation/sets/{set_id}/estimate")
async def validation_estimate(set_id: int, model: str):
    try:
        return await run_db(validation.estimate, set_id, model)
    except validation.ValidationError as e:
        _vraise(e)


@router.post("/validation/sets/{set_id}/runs", status_code=201)
async def start_validation_run(set_id: int, body: dict[str, Any] = Body(default={})):
    """Paid: the review judge over every transcript of the set. Needs a name and `confirmed: true` (the page shows the
    estimate first); goes through the review spending limits."""
    try:
        return await validation.start_run(set_id, str(body.get("model") or ""), str(body.get("role") or "primary"),
                                          str(body.get("by") or ""), body.get("confirmed") is True)
    except validation.ValidationError as e:
        _vraise(e)


@router.post("/reports/{report_id}/feedback")
async def finding_feedback(report_id: int, body: dict[str, Any] = Body(default={})):
    """Agree or disagree with one finding of a review (a named person)."""
    try:
        return await run_db(validation.give_feedback, report_id, str(body.get("turn") or ""),
                            str(body.get("category") or ""), str(body.get("verdict") or ""), str(body.get("by") or ""),
                            body.get("note"))
    except validation.ValidationError as e:
        _vraise(e)


@router.get("/validation/feedback")
async def finding_feedback_summary():
    return await run_db(validation.feedback_summary)


# ---------------------------------------------------------------------- the governed path (roadmap G2)
def _praise(e: proposals.ProposalError) -> None:
    raise HTTPException(e.status, str(e)) from None


async def _after_settings_change() -> None:
    """Like every settings change: keep the ready-made clips in step (a no-op unless a spoken line changed)."""
    saved = await run_db(agent_config.load_agent_settings)
    inbound_audio.schedule_prewarm(saved)
    steady_voice.schedule(saved)


@router.post("/suggestions/{suggestion_id}/propose", status_code=201)
async def propose_suggestion(suggestion_id: int, body: dict[str, Any] = Body(default={})):
    """A review suggestion becomes a proposal (optionally with an edited value)."""
    try:
        out = await run_db(proposals.from_suggestion, suggestion_id, str(body.get("by") or ""))
        if body.get("value") is not None and body.get("value") != out["proposed_value"]:
            out = await run_db(lambda: proposals.edit(out["id"], str(body.get("by") or ""),
                                                      proposed_value=body.get("value")))
        return out
    except proposals.ProposalError as e:
        _praise(e)


@router.get("/proposals/targets")
async def proposal_targets():
    """What a proposal may change, with today's value (the call page's "Suggest a change" box)."""
    return await run_db(proposals.targets)


@router.get("/proposals")
async def list_proposals(status: str | None = None):
    return await run_db(proposals.list_proposals, status)


@router.post("/proposals", status_code=201)
async def create_proposal(body: dict[str, Any] = Body(default={})):
    """A proposal from a finding, feedback on a call, or a data answer (or a ticket for a lesson or the code)."""
    try:
        return await run_db(lambda: proposals.create(
            source=str(body.get("source") or ""), target_kind=str(body.get("target_kind") or ""),
            target_key=str(body.get("target_key") or ""), title=str(body.get("title") or ""),
            proposed_value=body.get("proposed_value"), rationale=str(body.get("rationale") or ""),
            case=body.get("case"), source_ref=body.get("source_ref") if isinstance(body.get("source_ref"), dict) else {},
            by=str(body.get("by") or "")))
    except proposals.ProposalError as e:
        _praise(e)


@router.get("/proposals/{proposal_id}")
async def get_proposal(proposal_id: int):
    try:
        return await run_db(proposals.get, proposal_id)
    except proposals.ProposalError as e:
        _praise(e)


@router.post("/proposals/{proposal_id}/{action}")
async def proposal_action(proposal_id: int, action: str, body: dict[str, Any] = Body(default={})):
    """edit | approve | override | apply | undo | reject | close (a ticket). Every one needs a name ("by")."""
    by = str(body.get("by") or "")
    try:
        if action == "edit":
            out = await run_db(lambda: proposals.edit(proposal_id, by, proposed_value=body.get("proposed_value"),
                                                      case=body.get("case"), title=body.get("title")))
        elif action == "approve":
            out = await run_db(proposals.approve, proposal_id, by)
        elif action == "override":
            out = await run_db(proposals.override_gate, proposal_id, by, str(body.get("reason") or ""))
        elif action == "apply":
            out = await run_db(proposals.apply, proposal_id, by, bool(body.get("force")))
            await _after_settings_change()
        elif action == "undo":
            out = await run_db(proposals.undo, proposal_id, by)
            await _after_settings_change()
        elif action == "reject":
            out = await run_db(proposals.reject, proposal_id, by, str(body.get("note") or ""))
        elif action == "close":
            out = await run_db(proposals.close_ticket, proposal_id, by, str(body.get("note") or ""))
        else:
            raise HTTPException(404, "Unknown action.")
    except proposals.ProposalError as e:
        _praise(e)
    await review.publish()
    return out
