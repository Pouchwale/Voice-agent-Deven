"""SUPER wave 3, W3-2.4: the page "What each paid run unlocks" (GET /api/labels/paid-runs, services/paid_runs.py).

One table, read by the page and by the kit, so the two never drift: every run's cost, what it can switch on, the
labels it needs (counted live) and whether anything but the user's go is missing."""
from __future__ import annotations

import uuid as uuidlib

from app.db import SessionLocal
from app.models import Call, ChangeProposal, TeamLabel, ValidationItem, ValidationLabel, ValidationSet
from app.services import paid_runs
from tools import paid_run

from .test_outcomes import api  # noqa: F401


def _row(api, name: str) -> dict:
    return next(r for r in api.get("/api/labels/paid-runs").json()["runs"] if r["name"] == name)


def test_the_page_and_the_kit_read_one_table():
    assert list(paid_run.RUNS) == [r["name"] for r in paid_runs.CATALOGUE]
    for name, run in paid_run.RUNS.items():
        assert bool(run.steps) == (run.mode in ("tool", "app")), name  # every run that sends something has steps
        assert run.unlocks == tuple(paid_runs.BY_NAME[name]["unlocks"])


def test_every_run_shows_cost_unlocks_labels_and_readiness(api):
    got = api.get("/api/labels/paid-runs").json()
    assert got["hold"].startswith("Paid runs are on hold") and len(got["rules"]) == 6
    rows = {r["name"]: r for r in got["runs"]}
    assert rows["a4-model"]["ready"] and rows["a4-model"]["command"].startswith("python tools/paid_run.py a4-model")
    assert "READING_ASKS" in rows["reading-held-out"]["unlocks"] and rows["reading-held-out"]["labels"] == "reading"
    assert not rows["rehearsal-calls"]["ready"] and rows["rehearsal-calls"]["command"] is None
    assert not rows["objections"]["ready"] and not rows["objections"]["judged"]
    assert rows["s2-3-stt-bench"]["done"] and not rows["s2-3-stt-bench"]["ready"]
    for r in rows.values():
        assert r["measured"] and r["ready_why"] and r["judged_why"]


def _held_out_call(metrics: dict | None = None) -> int:
    with SessionLocal() as db:
        c = Call(uuid=uuidlib.uuid4().hex, channel="phone", direction="outbound", status="completed", metrics=metrics)
        db.add(c)
        db.commit()
        return c.id


def _reading(cid: int, n: int, answers: dict[str, bool]) -> None:
    with SessionLocal() as db:
        for who, asks in answers.items():
            db.add(TeamLabel(kind="reading", item=f"turn:{cid * 100 + n}", call_id=cid, turn_id=cid * 100 + n,
                             labeller=who, data={"asks": asks, "objections": [], "role": "unknown"}))
        db.commit()


def test_held_out_reading_labels_make_the_reading_run_ready(api, monkeypatch):
    from app.services import labels

    now = paid_runs._label_counts(SessionLocal())["reading_yes"].get("asks", 0)
    monkeypatch.setitem(paid_runs.RULES["reading"], "positives", now + 2)
    held, seen = _held_out_call(), _held_out_call()
    monkeypatch.setattr(labels, "SEEN_CALL_IDS", frozenset({seen}))
    _reading(held, 0, {"Asha": True, "Ravi": True})       # two people agree: counts
    _reading(held, 1, {"Asha": True, "Ravi": False})      # they disagree: doesn't count
    _reading(seen, 0, {"Asha": True})                     # a call the rules were built on: doesn't count
    row = _row(api, "reading-held-out")
    assert not row["ready"] and f"asks {now + 1}" in row["ready_why"]  # one short of the rule's number
    _reading(held, 2, {"Asha": True})
    row = _row(api, "reading-held-out")
    assert row["ready"] and row["judged"] and f"asks {now + 2}" in row["ready_why"]


def test_the_lead_engine_counts_only_held_out_calls_with_the_engine_stored(api, monkeypatch):
    before = paid_runs._label_counts(SessionLocal())["lead_with_engine"]
    monkeypatch.setitem(paid_runs.RULES["lead"], "calls", before + 1)
    with SessionLocal() as db:
        for metrics in ({"lead_engine": {"priority": "bde_now"}}, None):  # the second: a call from before the engine
            cid = _held_out_call(metrics)
            db.add(TeamLabel(kind="lead", item=f"call:{cid}", call_id=cid, labeller="Asha",
                             data={"priority": "bde_now", "outcome": "unknown"}))
        db.commit()
    row = _row(api, "lead-engine")
    assert row["judged"] and f"{before + 1} held-out labelled calls with the engine" in row["judged_why"]


def test_f3_needs_thirty_transcripts_labelled_by_two_people_and_g2_a_proposal(api):
    with SessionLocal() as db:
        s = ValidationSet(name="test set", created_by="Asha")
        db.add(s)
        db.flush()
        for i in range(30):
            item = ValidationItem(set_id=s.id, position=i, source="call", turns=[])
            db.add(item)
            db.flush()
            db.add_all([ValidationLabel(item_id=item.id, labeller=who, moments={}) for who in ("Asha", "Ravi")
                        if i < 29 or who == "Asha"])  # the last one by one person only
        db.commit()
    assert "29 transcripts" in _row(api, "f3-rejudge")["ready_why"] and not _row(api, "f3-rejudge")["ready"]
    with SessionLocal() as db:
        last = db.query(ValidationItem).filter(ValidationItem.set_id == s.id, ValidationItem.position == 29).one()
        db.add(ValidationLabel(item_id=last.id, labeller="Ravi", moments={}))
        db.commit()
    assert _row(api, "f3-rejudge")["ready"] and _row(api, "f4-validation")["ready"]
    gates = _row(api, "g2-gate")
    with SessionLocal() as db:  # a draft (its free checks not passed) is not ready for the paid gate
        db.add(ChangeProposal(source="finding", target_kind="setting", target_key="learned_rules", title="d",
                              case={"history": [], "line": "x", "must": [], "must_not": []}, status="draft"))
        db.commit()
    assert _row(api, "g2-gate")["ready_why"] == gates["ready_why"]
    with SessionLocal() as db:
        db.add(ChangeProposal(source="finding", target_kind="setting", target_key="learned_rules", title="t",
                              case={"history": [], "line": "x", "must": [], "must_not": []}, status="checked"))
        db.commit()
    assert _row(api, "g2-gate")["ready"] and _row(api, "g2-gate")["ready_why"] != gates["ready_why"]
