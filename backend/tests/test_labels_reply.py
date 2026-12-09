"""The labelling page's "Her reply handled the pushback" answer (the user's yes, 5 Dec): the page shows her reply under
each customer line, a line with pushback can say yes / no / can't tell, and the objection scoring reads it."""
from __future__ import annotations

from app.db import SessionLocal
from app.services import labels, objection_scoring

from .test_labels import TICKED, _call
from .test_outcomes import api  # noqa: F401

CONV = [("agent", "नमस्ते, मैं तारा बोल रही हूँ।"), ("user", "आपका rate बहुत ज़्यादा है"),
        ("agent", "जी, समझ सकती हूँ। rate quality के हिसाब से है।"), ("agent", "आपको कितने pieces चाहिए?"),
        ("user", "देखते हैं"), ("user", "हमारा supplier पहले से है")]
PRICE = {**TICKED, "asks": False, "objections": ["price"]}


def test_each_line_shows_her_reply_and_none_when_the_customer_spoke_again_first(api):
    call, ids = _call(CONV)
    lines = {x["turn_id"]: x for x in api.get(f"/api/labels/calls/{call.id}", params={"by": "Asha"}).json()["lines"]}
    assert lines[ids[1]]["after"] == "जी, समझ सकती हूँ। rate quality के हिसाब से है।"  # her first line after it only
    assert lines[ids[4]]["after"] is None  # the customer spoke again before she did
    assert lines[ids[5]]["after"] is None  # the call ends on the customer
    assert lines[ids[4]]["before"] == "आपको कितने pieces चाहिए?"  # (unchanged)


def test_two_customer_lines_in_a_row_her_reply_belongs_to_the_second_only(api):
    call, ids = _call([("agent", "नमस्ते"), ("user", "rate ज़्यादा है"), ("user", "और MOQ भी"), ("agent", "जी, दोनों बताती हूँ।")])
    lines = {x["turn_id"]: x for x in api.get(f"/api/labels/calls/{call.id}", params={"by": "Asha"}).json()["lines"]}
    assert lines[ids[1]]["after"] is None and lines[ids[2]]["after"] == "जी, दोनों बताती हूँ।"


def test_the_reply_answer_is_kept_only_on_a_line_with_pushback(api):
    call, ids = _call(CONV)
    url = f"/api/labels/calls/{call.id}/lines/{ids[1]}"
    assert api.post(url, json={"by": "Asha", "reading": {**PRICE, "reply_ok": False}}).json()["reading"]["reply_ok"] is False
    no_pushback = api.post(url, json={"by": "Ravi", "reading": {**TICKED, "reply_ok": True}}).json()["reading"]
    assert "reply_ok" not in no_pushback  # nothing to judge without pushback
    cant_tell = api.post(url, json={"by": "Mina", "reading": PRICE}).json()["reading"]
    assert "reply_ok" not in cant_tell  # can't tell = left out, never "no"
    bad = api.post(url, json={"by": "Asha", "reading": {**PRICE, "reply_ok": "yes"}})
    assert bad.status_code == 422 and "reply" in bad.json()["detail"].lower()


def test_an_agreed_reply_answer_reaches_the_objection_scores(api):
    call, ids = _call(CONV)
    url = f"/api/labels/calls/{call.id}/lines/{ids[1]}"
    for who in ("Asha", "Ravi"):
        api.post(url, json={"by": who, "reading": {**PRICE, "reply_ok": True}})
    with SessionLocal() as db:
        rows = [r for r in labels.export(db)["reading"]["held_out"] if r["turn_id"] == ids[1]]
    assert rows and rows[0]["labels"]["reply_ok"] is True
    item = {**rows[0], "reading": {"objections": [{"kind": "price", "quote": "rate बहुत ज़्यादा है"}]}}
    got = objection_scoring.score([item])["replies"]
    assert (got["judged"], got["ok"], got["not_evaluated"]) == (1, 1, 0)


def test_two_labellers_who_disagree_on_the_reply_leave_it_not_evaluated(api):
    call, ids = _call(CONV)
    url = f"/api/labels/calls/{call.id}/lines/{ids[1]}"
    api.post(url, json={"by": "Asha", "reading": {**PRICE, "reply_ok": True}})
    api.post(url, json={"by": "Ravi", "reading": {**PRICE, "reply_ok": False}})
    with SessionLocal() as db:
        out = labels.export(db)
    row = next(r for r in out["reading"]["held_out"] if r["turn_id"] == ids[1])
    assert "reply_ok" not in row["labels"] and out["disagreements"].get("reading.reply_ok", 0) >= 1
    assert objection_scoring.score([{**row, "reading": {"objections": []}}])["replies"]["judged"] == 0
