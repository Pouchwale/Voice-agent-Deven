"""Phase 3 (14 Dec 2026): a Knowledge base edit can no longer switch a code rule off without a word. The code reads some
facts by their wording (the MOQ line, the address line, the kit's "₹199 shipping", the drugs in Boundaries); a save that
would stop one is refused with its name unless the person confirms it, and /api/settings/check says so beforehand."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import knowledge
from app.services.agent_config import load_agent_settings

MOQ = "MOQ: 1,000 pieces per design\nWhen a customer asks, we accept 500 to 999 pieces of a design."
SIGNED = {"X-Actor": "Test Person"}


@pytest.fixture()
def client():
    with TestClient(app, client=("127.0.0.1", 50000)) as c:
        before = {k: load_agent_settings().get(k) for k in ("kb_moq_orders", "kb_boundaries")}
        yield c
        c.put("/api/settings?confirm_off=moq_rule,drug_refusal", json=before, headers=SIGNED)


def test_every_code_rule_names_what_it_needs():
    assert set(knowledge.CODE_RULES) == set(knowledge.code_rules({}))
    assert all(r["label"] and r["needs"] for r in knowledge.CODE_RULES.values())


def test_rewording_the_moq_line_is_named_before_and_refused_without_confirmation(client):
    assert client.put("/api/settings", json={"kb_moq_orders": MOQ}, headers=SIGNED).status_code == 200
    assert knowledge.code_rules(load_agent_settings())["moq_rule"]
    reworded = {"kb_moq_orders": "Minimum order is 1,000 pieces per design; 500 to 999 pieces when they ask."}
    check = client.post("/api/settings/check", json=reworded).json()
    assert [r["key"] for r in check["switched_off"]] == ["moq_rule"]
    r = client.put("/api/settings", json=reworded, headers=SIGNED)
    assert r.status_code == 409 and r.json()["detail"]["switched_off"][0]["key"] == "moq_rule"
    assert load_agent_settings()["kb_moq_orders"] == MOQ  # nothing was saved
    ok = client.put("/api/settings?confirm_off=moq_rule", json=reworded, headers=SIGNED)
    assert ok.status_code == 200 and not knowledge.code_rules(load_agent_settings())["moq_rule"]


def test_an_edit_that_keeps_the_rules_working_saves_as_before(client):
    assert client.put("/api/settings", json={"kb_moq_orders": MOQ}, headers=SIGNED).status_code == 200
    kept = {"kb_moq_orders": MOQ + "\nPrinting plates are charged once per design."}
    assert client.post("/api/settings/check", json=kept).json() == {"switched_off": []}
    assert client.put("/api/settings", json=kept, headers=SIGNED).status_code == 200


def test_cutting_the_drug_sentence_is_caught(client):
    with_drugs = {"kb_boundaries": "We never make packaging for illegal drugs such as ganja."}
    assert client.put("/api/settings", json=with_drugs, headers=SIGNED).status_code == 200
    r = client.put("/api/settings", json={"kb_boundaries": "We are always polite."}, headers=SIGNED)
    assert r.status_code == 409 and "drug" in r.json()["detail"]["message"].lower()
