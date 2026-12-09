"""The Knowledge base page (2026-11-29): the single "knowledge_base" box became 12 sections (13 since 2026-12-01), one setting each.

What must hold: the move loses nothing and never runs twice; each section reaches only the AI it is meant for (Tara,
the after-call lead scoring, or none); Settings' reset no longer touches the company facts; the history can be shown
per page; an old change to the single box is refused clearly instead of silently "undone"; and an old open Settings
tab can't silently lose a knowledge edit."""
from __future__ import annotations

import copy

import pytest
from fastapi.testclient import TestClient

from app.db import SessionLocal, utcnow
from app.defaults import DEFAULT_AGENT_SETTINGS, SETTING_LABELS, SETTINGS_VERSION
from app.defaults_legacy import V4_TEXTS, V6_TEXTS, V8_TEXTS
from app.main import app
from app.models import ReviewRun, ReviewSuggestion, SettingsChange
from app.services import agent_config, inbound_audio
from app.services.knowledge import (BUSINESS_KEYS, KB_KEYS, KB_SECTIONS, NEW_KB_KEYS, render_business_knowledge,
                                    sample_kit_text, split_old_knowledge)
from app.services.prompts import (DESIGN_NOTE, HAND_OVER_NOTE, WHAT_WE_MAKE_NOTE, build_analysis_prompt,
                                  static_system_prompt)
from app.services.review import agent as review_agent
from app.services.review.prompts import FIELD_HELP, FIELD_RULES
from app.services.session import CallSession
from app.services.shipping_price import kit_shipping_amount

LOCAL = ("127.0.0.1", 50000)
OLD_BOX = V8_TEXTS["knowledge_base"]
TEAM_ONLY = "Team note: the enquiry sheet is on the office drive."
CALLING_ONLY = "Calling rule: DND list checked every Monday by the office."


@pytest.fixture()
def client():
    with TestClient(app, client=LOCAL) as c:
        yield c


@pytest.fixture(autouse=True)
def _no_clip_prewarm(monkeypatch):
    """Every settings save pre-builds the inbound greeting clips. These tests don't need them, and a clip left in memory
    changes what a later test hears (test_plivo expects no cached "unavailable" message), as test_inbound also does."""
    monkeypatch.setattr(inbound_audio, "schedule_prewarm", lambda cfg: None)


def _lines(text: str) -> list[str]:
    return sorted(line for line in text.split("\n") if line.strip())


def _v8_row(**extra) -> dict:
    """A saved row as the backend of 2026-11-25..29 wrote it: every setting of the time, the single box, version 8."""
    row = {k: copy.deepcopy(v) for k, v in DEFAULT_AGENT_SETTINGS.items() if k not in NEW_KB_KEYS}
    return {**row, "knowledge_base": OLD_BOX, "_version": 8, **extra}


# ---------------------------------------------------------------- the one-time split
def test_the_shipped_box_splits_word_for_word_into_the_new_defaults():
    parts = split_old_knowledge(OLD_BOX)
    assert set(parts) == set(NEW_KB_KEYS)
    assert all(parts[k] == DEFAULT_AGENT_SETTINGS[k] for k in NEW_KB_KEYS)
    assert _lines("\n".join(parts.values())) == _lines(OLD_BOX)  # every line once, none lost or added
    assert "Company intro" in parts["kb_company"] and "Which pouch for which product" in parts["kb_products"]
    assert "- Oats, granola, breakfast cereals: standup pouch" in parts["kb_products"]
    assert parts["kb_sample_kit"].startswith("Free sample kit") and parts["kb_design"].startswith("Design:")
    assert parts["kb_moq_orders"].count("\n") == 2  # Development cost, MOQ, Price / rate
    assert not parts["kb_delivery"] and not parts["kb_boundaries"] and not parts["kb_team_notes"]


def test_an_edited_box_keeps_every_line_and_bullets_stay_with_their_label():
    text = ("Our own opening note without a label.\n"
            "MOQ: 2,000 pieces per design.\n"
            "- below that: 20% extra\n"
            "\n"
            "Design: we design for free.\n"
            "Something new nobody labelled.\n"
            "Free sample kit: ₹249 shipping.")
    parts = split_old_knowledge(text)
    assert _lines("\n".join(parts.values())) == _lines(text)
    assert parts["kb_company"] == "Our own opening note without a label."
    assert parts["kb_moq_orders"] == "MOQ: 2,000 pieces per design.\n- below that: 20% extra"
    assert parts["kb_design"] == "Design: we design for free.\nSomething new nobody labelled."
    assert parts["kb_sample_kit"] == "Free sample kit: ₹249 shipping."


@pytest.mark.parametrize("old", [V4_TEXTS["knowledge_base"], V6_TEXTS["knowledge_base"], OLD_BOX])
def test_an_untouched_old_box_gets_the_new_section_defaults(old):
    row = _v8_row(knowledge_base=old, _version=4)
    assert agent_config.upgrade_saved(row) is True
    assert "knowledge_base" not in row and row["_version"] == SETTINGS_VERSION
    assert all(row[k] == DEFAULT_AGENT_SETTINGS[k] for k in NEW_KB_KEYS)


def test_an_edited_box_is_split_and_deleted_facts_do_not_come_back():
    row = _v8_row(knowledge_base="Company: Pouch Wale, Mehsana.\nMOQ: 2,000 pieces.")
    agent_config.upgrade_saved(row)
    assert row["kb_company"] == "Company: Pouch Wale, Mehsana." and row["kb_moq_orders"] == "MOQ: 2,000 pieces."
    # the team had removed the sample kit and the product list: all ten sections are written, empty ones too
    assert all(k in row for k in NEW_KB_KEYS)
    assert row["kb_sample_kit"] == "" and row["kb_products"] == ""


def test_sections_already_saved_are_never_overwritten_by_the_old_box():
    """An older backend saving after the move (a rollback) puts the old box and version 8 back next to the sections."""
    row = _v8_row(kb_company="Edited on the Knowledge base page.", kb_moq_orders="MOQ: 500.")
    agent_config.upgrade_saved(row)
    assert row["kb_company"] == "Edited on the Knowledge base page." and row["kb_moq_orders"] == "MOQ: 500."
    assert "knowledge_base" not in row


def test_rows_without_the_old_box_get_nothing_split():
    meta_only = {"_version": 8}  # written by the inbound sync before any settings save
    agent_config.upgrade_saved(meta_only)
    assert not any(k in meta_only for k in NEW_KB_KEYS)
    fresh = {**copy.deepcopy(DEFAULT_AGENT_SETTINGS), "_review_since": "x"}  # review_agent.ensure_since, today
    agent_config.upgrade_saved(fresh)
    assert all(fresh[k] == DEFAULT_AGENT_SETTINGS[k] for k in NEW_KB_KEYS)


def test_loading_an_old_row_moves_the_box_once_and_saves_it(client):
    from app.models import AgentSettings
    with SessionLocal() as db:
        db.get(AgentSettings, 1).data = _v8_row(knowledge_base="Company: Pouch Wale.\nDesign: we design for free.")
        db.commit()
    agent_config._cache = None
    s = client.get("/api/settings").json()
    assert "knowledge_base" not in s
    assert s["kb_company"] == "Company: Pouch Wale." and s["kb_design"] == "Design: we design for free."
    assert s["kb_products"] == "" and s["objection_handling"] == DEFAULT_AGENT_SETTINGS["objection_handling"]
    with SessionLocal() as db:
        saved = db.get(AgentSettings, 1).data
    assert "knowledge_base" not in saved and saved["_version"] == SETTINGS_VERSION


# ---------------------------------------------------------------- who reads what
@pytest.fixture()
def cfg() -> dict:
    return {**copy.deepcopy(DEFAULT_AGENT_SETTINGS), "kb_team_notes": TEAM_ONLY, "kb_calling_rules": CALLING_ONLY,
            "kb_delivery": "First order: usually 12 working days.", "kb_boundaries": "Never pack ganja."}


@pytest.mark.parametrize("direction, purpose", [("outbound", None), ("inbound", None), ("outbound", "callback")])
def test_heer_reads_her_sections_and_never_the_team_or_scoring_ones(cfg, direction, purpose):
    p = static_system_prompt(cfg, direction, purpose)
    knowledge = p.split("# Business knowledge\n", 1)[1].split("\n# ", 1)[0]
    assert "## Company\n" in knowledge and "## Delivery & capacity\nFirst order" in knowledge
    assert "## Boundaries (always follow these)\nNever pack ganja." in knowledge
    assert all(line in p for line in _lines(OLD_BOX))  # today's facts all still reach her
    assert TEAM_ONLY not in p and CALLING_ONLY not in p
    assert cfg["interest_rules"] not in p  # lead scoring is for the after-call analysis only
    assert cfg["objection_handling"] in p.split("# Objection handling\n", 1)[1]


def test_empty_sections_are_left_out_of_her_prompt():
    knowledge = render_business_knowledge(DEFAULT_AGENT_SETTINGS)
    assert "## Delivery" not in knowledge and "## Quotes" not in knowledge and "## Boundaries" not in knowledge
    assert knowledge.index("## Company") < knowledge.index("## Products") < knowledge.index("## Design")


def test_a_typed_top_heading_cannot_open_a_new_prompt_section(cfg):
    cfg["kb_delivery"] = "# Delivery\nFirst order: 12 days."
    p = static_system_prompt(cfg, "outbound", None)
    assert "\n# Delivery\n" not in p and "### Delivery\nFirst order: 12 days." in p


def test_lead_scoring_reaches_only_the_after_call_analysis(cfg):
    system = build_analysis_prompt(cfg, None, "AGENT: नमस्ते\nCUSTOMER: हाँ जी", "outbound")[0]["content"]
    assert cfg["interest_rules"] in system
    assert TEAM_ONLY not in system and CALLING_ONLY not in system and "Hybrid LED" not in system


def test_every_section_has_one_reader_and_a_label():
    assert len(KB_SECTIONS) == 13 and len(set(KB_KEYS)) == 13
    assert {s.audience for s in KB_SECTIONS} == {"heer", "scoring", "team"}
    assert {s.key for s in KB_SECTIONS if s.audience == "team"} == {"kb_calling_rules", "kb_team_notes"}
    assert [s.key for s in KB_SECTIONS if s.audience == "scoring"] == ["interest_rules"]
    assert all(k in DEFAULT_AGENT_SETTINGS for k in KB_KEYS) and "knowledge_base" not in DEFAULT_AGENT_SETTINGS
    assert all(SETTING_LABELS[k].startswith("Knowledge base: ") for k in KB_KEYS)
    assert SETTING_LABELS["knowledge_base"] == "Knowledge base (single box, before the split)"
    assert all(s.word_refs and s.hint for s in KB_SECTIONS)


def test_the_kit_charge_comes_from_the_sample_kit_section(cfg):
    assert kit_shipping_amount(sample_kit_text(cfg)) == 199
    cfg["kb_sample_kit"] = "Free sample kit: the customer pays only ₹249 shipping."
    assert kit_shipping_amount(sample_kit_text(cfg)) == 249
    cfg["kb_sample_kit"] = ""
    cfg["kb_moq_orders"] += "\nThe kit costs ₹149 shipping."  # written elsewhere: still found
    assert kit_shipping_amount(sample_kit_text(cfg)) == 149


class _Said:
    _last_agent_text = CallSession._last_agent_text

    def __init__(self, cfg):
        self.cfg = cfg
        self.history = [{"role": "assistant", "content": "जी, ठीक है। लगभग कितनी quantity चाहिए?"}]
        self._cut_answer = None


def test_design_and_what_we_make_answers_need_their_section(cfg):
    assert CallSession._turn_notes(_Said(cfg), "आप लोग design भी बनाते हो क्या?", None, None, None)[-1] == DESIGN_NOTE
    assert CallSession._turn_notes(_Said(cfg), "आप क्या क्या बनाते हो?", None, None, None)[-1] == WHAT_WE_MAKE_NOTE
    empty = {**cfg, "kb_design": "", "kb_company": ""}
    assert CallSession._turn_notes(_Said(empty), "आप लोग design भी बनाते हो क्या?", None, None, None)[-1] == \
        HAND_OVER_NOTE
    assert CallSession._turn_notes(_Said(empty), "आप क्या क्या बनाते हो?", None, None, None)[-1] == HAND_OVER_NOTE


def test_no_fact_is_restated_in_the_design_and_what_we_make_notes():
    assert "design library" not in DESIGN_NOTE and "don't make designs" not in DESIGN_NOTE
    assert "custom printed" not in WHAT_WE_MAKE_NOTE and "Design part of the business knowledge" in DESIGN_NOTE


# ---------------------------------------------------------------- the call-review agent
def test_review_agent_may_only_reword_heers_sections():
    assert set(FIELD_RULES) == set(FIELD_HELP) and set(FIELD_RULES) <= set(DEFAULT_AGENT_SETTINGS)
    assert "knowledge_base" not in FIELD_RULES
    for key in BUSINESS_KEYS:
        assert FIELD_RULES[key] == ("edit",) and "NEVER add or change a fact" in FIELD_HELP[key]
    assert not {"interest_rules", "kb_calling_rules", "kb_team_notes"} & set(FIELD_RULES)
    with pytest.raises(ValueError):  # no new text appended to a section
        review_agent._apply_operation("kb_company", "append", {"value": "We export to Dubai."}, "Company: x")


def test_empty_sections_are_not_offered_to_the_review_agent(cfg):
    fields = review_agent.editable_fields(cfg)
    assert "kb_company" in fields and "kb_delivery" in fields  # this cfg has delivery text
    assert "kb_next_steps" not in fields and "kb_team_notes" not in fields and "interest_rules" not in fields


def test_a_waiting_suggestion_for_the_old_box_is_retired():
    with SessionLocal() as db:
        run = ReviewRun(trigger="manual", status="done", stage="Done", model="test", call_count=1)
        db.add(run)
        db.flush()
        old = ReviewSuggestion(run_id=run.id, field="knowledge_base", title="Old", rationale="", expected_effect="",
                               evidence=[], base_value="a", proposed_value="b")
        keep = ReviewSuggestion(run_id=run.id, field="learned_rules", title="Keep", rationale="", expected_effect="",
                                evidence=[], base_value="", proposed_value="- x")
        db.add_all([old, keep])
        db.commit()
        ids = old.id, keep.id
    assert review_agent.retire_removed_field_suggestions() >= 1
    with SessionLocal() as db:
        assert db.get(ReviewSuggestion, ids[0]).status == "superseded"
        assert db.get(ReviewSuggestion, ids[1]).status == "pending"


# ---------------------------------------------------------------- saving, reset, history, undo (through the API)
def test_the_page_gets_its_section_list(client):
    sections = client.get("/api/settings/knowledge-sections").json()
    assert [s["key"] for s in sections] == list(KB_KEYS)
    company = sections[0]
    assert company["title"] == "Company" and company["audience"] == "heer" and "3.9" in company["word_refs"]
    assert company["hint"] and company["note"]


def test_a_section_is_saved_with_a_name_and_listed_in_its_own_history(client):
    r = client.put("/api/settings", json={"kb_delivery": "First order: usually 12 working days."},
                   headers={"X-Actor": "Deven"})
    assert r.status_code == 200 and r.json()["kb_delivery"].startswith("First order")
    client.put("/api/settings", json={"voice": "ishita"})  # a Settings change: not on the Knowledge base page
    kb = client.get("/api/settings/history", params={"keys": ",".join(KB_KEYS)}).json()
    assert kb["items"][0]["changes"][0]["key"] == "kb_delivery" and kb["items"][0]["actor"] == "Deven"
    assert kb["items"][0]["changes"][0]["label"] == "Knowledge base: Delivery & capacity"
    assert all(any(c["key"] in KB_KEYS for c in e["changes"]) for e in kb["items"])
    everything = client.get("/api/settings/history").json()
    assert everything["total"] > kb["total"]


def test_the_filtered_history_pages_correctly(client):
    for i in range(3):
        client.put("/api/settings", json={"kb_team_notes": f"note {i}"})
        client.put("/api/settings", json={"voice": ("ishita", "kavya", "shreya")[i]})
    first = client.get("/api/settings/history", params={"keys": "kb_team_notes", "limit": 2}).json()
    assert len(first["items"]) == 2 and first["has_more"] is True and first["total"] == 3
    rest = client.get("/api/settings/history", params={"keys": "kb_team_notes", "limit": 2,
                                                       "before_id": first["items"][-1]["id"]}).json()
    assert len(rest["items"]) == 1 and rest["has_more"] is False
    assert [e["changes"][0]["new"] for e in first["items"] + rest["items"]] == ["note 2", "note 1", "note 0"]


def test_settings_reset_leaves_the_knowledge_base_alone(client):
    client.put("/api/settings", json={"kb_company": "Company: edited.", "objection_handling": "Edited answers.",
                                      "interest_rules": "hot: edited.", "voice": "ishita"})
    s = client.post("/api/settings/reset").json()
    assert s["voice"] == DEFAULT_AGENT_SETTINGS["voice"]  # Settings went back
    assert s["kb_company"] == "Company: edited." and s["objection_handling"] == "Edited answers."
    assert s["interest_rules"] == "hot: edited."
    reset_entry = client.get("/api/settings/history").json()["items"][0]
    assert reset_entry["source"] == "reset" and not {c["key"] for c in reset_entry["changes"]} & set(KB_KEYS)


def test_an_old_change_to_the_single_box_is_refused_not_silently_undone(client):
    with SessionLocal() as db:
        only_old = SettingsChange(source="settings", label="Changed Knowledge base", actor="Deven",
                                  changes={"knowledge_base": {"old": "a", "new": "b"}}, created_at=utcnow())
        mixed = SettingsChange(source="settings", label="Changed Knowledge base, Voice",
                               changes={"knowledge_base": {"old": "a", "new": "b"},
                                        "voice": {"old": "kavya", "new": DEFAULT_AGENT_SETTINGS["voice"]}})
        db.add_all([only_old, mixed])
        db.commit()
        ids = only_old.id, mixed.id
    items = {e["id"]: e for e in client.get("/api/settings/history", params={"limit": 200}).json()["items"]}
    assert items[ids[0]]["undoable"] is False and items[ids[1]]["undoable"] is True
    assert items[ids[0]]["changes"][0]["label"] == "Knowledge base (single box, before the split)"
    r = client.post(f"/api/settings/history/{ids[0]}/undo")
    assert r.status_code == 409 and "can't be undone" in r.json()["detail"]["message"]
    with SessionLocal() as db:
        assert db.get(SettingsChange, ids[0]).undone_by is None  # not marked undone
    r = client.post(f"/api/settings/history/{ids[1]}/undo")
    assert r.status_code == 200 and r.json()["settings"]["voice"] == "kavya"
    assert r.json()["change"]["skipped"] == ["Knowledge base (single box, before the split)"]


def test_an_old_settings_tab_cannot_silently_drop_a_knowledge_edit(client):
    r = client.put("/api/settings", json={"knowledge_base": "typed in a tab opened last week", "voice": "ishita"})
    assert r.status_code == 422 and "moved to its own page" in r.json()["detail"]
    assert client.get("/api/settings").json()["voice"] == DEFAULT_AGENT_SETTINGS["voice"]  # nothing was saved
