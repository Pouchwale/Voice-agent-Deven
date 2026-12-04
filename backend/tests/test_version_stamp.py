"""Roadmap H-C (4 Dec 2026): a full version stamp on every call.

Calls 100-104 shared one settings version although the code changed before call 104, and a call read its settings when
it was dialled but its settings version only when the customer answered. Now every call names the settings revision
read together with its settings, the release and its content hash, the AI, speech and voice models, the prompt's hash
and the caller-memory switch; a score names its rules version, and a re-analysis keeps the earlier score. The phone, the
AI and the voice are fakes here.
"""
from __future__ import annotations

import json
import threading

import pytest

from app import release
from app.config import get_settings
from app.models import ACTIVE_CALL_STATUSES
from app.services import agent_config, metering, vobiz
from app.services import analysis as analysis_mod
from app.services import stamp as version_stamp
from app.services.call_manager import manager
from app.services.prompts import static_system_prompt
from app.services.sarvam import model_for, voice_for
from app.services.session import CallSession

from .fakes import FakeTransport
from .test_inbound import _answer, _call, _lead, _row, _start_stream, _stream_uuid, _wait, client  # noqa: F401
from .test_review_agent import _pitch_call

settings = get_settings()
KEYS = ("learned_rules", "silence_timeout_sec", "interest_rules", "inbound_enabled", "caller_memory")


@pytest.fixture()
def restore():
    """The settings these tests change, put back afterwards."""
    before = {k: agent_config.load_agent_settings()[k] for k in KEYS}
    yield
    agent_config.save_agent_settings(before)


def _outbound(client, phone: str) -> str:
    r = client.post("/api/calls", json={"lead_id": _lead(phone, "Stamp Lead")})
    assert r.status_code == 201, r.text
    return r.json()["uuid"]


def _connect_and_stop(client, uuid: str, pid: str, *, answer: bool) -> None:
    """The customer's media stream starts, the greeting plays, the line closes; then the session's stamp is written."""
    tok = vobiz.url_token(uuid)
    if answer:  # (an outbound call: the provider says it was answered)
        assert client.post(f"/vobiz/answer/{uuid}/{tok}", data={"CallUUID": pid}).status_code == 200
    with client.websocket_connect(f"/vobiz/stream/{uuid}/{tok}") as ws:
        _start_stream(ws, pid)
        _wait(lambda: uuid in manager.sessions and manager.sessions[uuid].greeted)
        ws.send_text(json.dumps({"event": "stop"}))
    _wait(lambda: _call(uuid).status not in ACTIVE_CALL_STATUSES)
    _wait(lambda: bool((_call(uuid).stamp or {}).get("prompt_sha256")))


# ------------------------------------------------------------------------------------------------ the stamp itself
def test_a_settings_save_while_the_phone_rings_keeps_the_dial_time_version(client, restore):
    agent_config.save_agent_settings({"learned_rules": "- Say the company name once, early.", "caller_memory": False})
    at_dial = agent_config.current_revision()
    cfg = agent_config.load_agent_settings()
    uuid = _outbound(client, "+919300000901")
    dialled = _call(uuid).stamp  # written with the row
    assert dialled["settings_rev"] == at_dial and version_stamp.missing(dialled, connected=False) == []
    assert (dialled["direction"], dialled["purpose"]) == ("outbound", "outbound")
    # while the phone rings, someone saves a change the prompt shows
    agent_config.save_agent_settings({"learned_rules": "- Never say the company name."})
    assert agent_config.current_revision() > at_dial
    _connect_and_stop(client, uuid, "prov-stamp-901", answer=True)
    row = _call(uuid)
    stamp = row.stamp
    assert stamp["settings_rev"] == at_dial and row.metrics["settings_rev"] == at_dial  # (was the newer revision)
    assert version_stamp.missing(stamp) == []
    assert stamp["prompt_sha256"] == version_stamp.rebuilt_prompt_hash(stamp)  # rebuilt from the dial-time settings
    newer = static_system_prompt(agent_config.load_agent_settings(), "outbound", "outbound")
    assert stamp["prompt_sha256"] != version_stamp.prompt_hash(newer)  # the call really ran on the dial-time rules
    r = release.info()
    assert (stamp["release"], stamp["release_kind"], stamp["git_sha"]) == (r["id"], r["kind"], r["sha"])
    assert (stamp["ai_model"], stamp["stt_model"]) == (settings.openai_model, settings.sarvam_stt_model)
    assert (stamp["voice"], stamp["voice_model"]) == (voice_for(cfg), model_for(voice_for(cfg)))
    assert stamp["caller_memory"] is False  # (switched off above)
    assert client.get(f"/api/calls/{uuid}").json()["stamp"] == stamp  # the call's page gets it


def test_an_inbound_call_is_stamped_when_it_is_answered(client, restore):
    at_answer = agent_config.current_revision()
    r = _answer(client, "inb-stamp-1", "+919300000902")
    uuid = _stream_uuid(r.text)
    assert _call(uuid).stamp["settings_rev"] == at_answer and _call(uuid).stamp["direction"] == "inbound"
    current = agent_config.load_agent_settings()["silence_timeout_sec"]
    agent_config.save_agent_settings({"silence_timeout_sec": 9 if current != 9 else 11})  # saved while it connects
    _connect_and_stop(client, uuid, "inb-stamp-1", answer=False)
    stamp = _call(uuid).stamp
    assert stamp["settings_rev"] == at_answer and (stamp["direction"], stamp["purpose"]) == ("inbound", "inbound")
    assert version_stamp.missing(stamp) == [] and stamp["prompt_sha256"] == version_stamp.rebuilt_prompt_hash(stamp)
    # a caller turned away (inbound switched off) is stamped too: the settings that turned them away
    agent_config.save_agent_settings({"inbound_enabled": False})
    off = agent_config.current_revision()
    _answer(client, "inb-stamp-2", "+919300000903")
    turned_away = _row("inb-stamp-2")
    assert turned_away.end_reason == "inbound_off" and turned_away.stamp["settings_rev"] == off
    assert version_stamp.missing(turned_away.stamp, connected=False) == []


def test_a_browser_test_call_is_stamped(client):
    lead_id = _lead("+919300000904", "Browser Stamp")
    at_start = agent_config.current_revision()
    with client.websocket_connect("/ws/browser-call") as ws:
        ws.send_text(json.dumps({"type": "start", "lead_id": lead_id}))
        ready = json.loads(ws.receive_text())
        session = manager.sessions[ready["uuid"]]
        assert session.stamp["settings_rev"] == at_start and version_stamp.missing(session.stamp) == []
        ws.send_text(json.dumps({"type": "hangup"}))
        for _ in range(500):
            m = ws.receive()
            if m.get("type") == "websocket.close" or (m.get("text") and json.loads(m["text"]).get("type") == "ended"):
                break
    _wait(lambda: bool((_call(ready["uuid"]).stamp or {}).get("prompt_sha256")))
    stamp = _call(ready["uuid"]).stamp
    assert stamp["purpose"] == "outbound" and stamp["prompt_sha256"] == version_stamp.rebuilt_prompt_hash(stamp)


def test_a_call_whose_dial_state_was_lost_is_stamped_with_what_it_ran_on(client, restore):
    """A restart between dialling and the answer loses what the dial prepared: the call then runs on today's settings,
    and its stamp says so (not the dial-time version it never used)."""
    uuid = _outbound(client, "+919300000907")
    at_dial = _call(uuid).stamp["settings_rev"]
    manager.prepared.pop(uuid, None)  # (what a restart loses)
    agent_config.save_agent_settings({"learned_rules": "- Rules saved after the dial."})
    today = agent_config.current_revision()
    _connect_and_stop(client, uuid, "prov-stamp-907", answer=True)
    stamp = _call(uuid).stamp
    assert stamp["settings_rev"] == today != at_dial and version_stamp.missing(stamp) == []
    assert stamp["prompt_sha256"] == version_stamp.rebuilt_prompt_hash(stamp)


def test_calls_either_side_of_a_release_get_different_ids(client):
    first = _outbound(client, "+919300000905")
    original = release.RELEASE
    release.RELEASE = {"id": "rel-next", "sha": "f" * 40, "dirty": False, "content_sha256": "c" * 64}
    release.info.cache_clear()
    try:
        second = _outbound(client, "+919300000906")
    finally:
        release.RELEASE = original
        release.info.cache_clear()
    a, b = _call(first).stamp, _call(second).stamp
    assert a["release"] != b["release"] == "rel-next"
    assert (b["release_kind"], b["git_sha"], b["code_sha256"]) == ("release", "f" * 40, "c" * 64)


def test_a_session_nobody_stamped_takes_todays_version():
    cfg = agent_config.load_agent_settings()
    session = CallSession(call_id=0, call_uuid="stamp-unit", lead=None, cfg=cfg, transport=FakeTransport())
    try:
        assert session.stamp["settings_rev"] == agent_config.current_revision() == session.settings_rev
        assert version_stamp.missing(session.stamp) == []
        assert session.stamp["prompt_sha256"] == version_stamp.prompt_hash(session.system_prompt)
    finally:
        metering.end_call("stamp-unit")


def test_a_save_cannot_fall_between_the_settings_and_their_revision(restore, monkeypatch):
    """A save that arrives while the settings are being read waits until their revision has been read with them."""
    agent_config.save_agent_settings({"silence_timeout_sec": 12})
    real = agent_config.current_revision
    saver: list[threading.Thread] = []

    def revision_while_a_save_arrives() -> int:
        if not saver:  # (once) a save arrives at this very moment; it may take up to 0.3 s
            saver.append(threading.Thread(target=agent_config.save_agent_settings, args=({"silence_timeout_sec": 47},)))
            saver[0].start()
            saver[0].join(0.3)
        return real()

    monkeypatch.setattr(agent_config, "current_revision", revision_while_a_save_arrives)
    cfg, revision = agent_config.settings_and_revision()
    saver[0].join(10)
    monkeypatch.setattr(agent_config, "current_revision", real)
    assert cfg["silence_timeout_sec"] == 12  # read before the save...
    assert agent_config.settings_at(revision)["silence_timeout_sec"] == 12  # ...and so was its revision
    assert agent_config.load_agent_settings()["silence_timeout_sec"] == 47  # (the save itself went through after)


# ------------------------------------------------------------------------------------------------ scoring
def test_a_re_analysis_keeps_the_earlier_score_and_each_names_its_rules(client, restore, monkeypatch):
    answers = [{"interest": "warm", "rating": 6, "summary": "First look."},
               {"interest": "hot", "rating": 9, "summary": "Second look."}]
    seen: list[str] = []

    async def scoring(messages, max_tokens=None):
        seen.append(json.dumps(messages, ensure_ascii=False))
        return {**answers.pop(0), "qualified": False, "sentiment": "positive", "next_action": None,
                "qualification": [], "key_points": [], "objections": [], "objection_tags": []}

    monkeypatch.setattr(analysis_mod, "complete_json", scoring)
    uuid = _pitch_call()  # a finished call with a conversation, scored cold 3/10 before stamps existed
    first = agent_config.current_revision()
    assert client.post(f"/api/calls/{uuid}/reanalyze").status_code == 200
    row = _call(uuid)
    assert (row.interest, row.rating) == ("warm", 6) and row.stamp["scoring"]["settings_rev"] == first
    assert row.stamp["earlier_scores"] == [{"interest": "cold", "rating": 3, "summary": "Test call.",
                                            "settings_rev": None, "release": None, "at": None}]
    agent_config.save_agent_settings({"interest_rules": "HOT: wants a quote this week. NEW-RULE-MARKER"})
    second = agent_config.current_revision()
    assert client.post(f"/api/calls/{uuid}/reanalyze").status_code == 200
    row = _call(uuid)
    assert (row.interest, row.rating) == ("hot", 9) and row.stamp["scoring"]["settings_rev"] == second
    assert "NEW-RULE-MARKER" in seen[1] and "NEW-RULE-MARKER" not in seen[0]  # the version named is the one used
    kept = row.stamp["earlier_scores"]
    assert len(kept) == 2 and (kept[1]["interest"], kept[1]["rating"], kept[1]["summary"]) == ("warm", 6, "First look.")
    assert kept[1]["settings_rev"] == first and kept[1]["release"] == release.info()["id"] and kept[1]["at"]


def test_an_earlier_score_is_kept_even_without_a_rating():
    kept = version_stamp.keep_earlier(None, interest="warm", rating=None, summary="Asked for a quote.")
    assert kept["earlier_scores"] == [{"interest": "warm", "rating": None, "summary": "Asked for a quote.",
                                       "settings_rev": None, "release": None, "at": None}]
    assert version_stamp.keep_earlier({"x": 1}, interest="unknown", rating=None, summary="-") == {"x": 1}  # no score
    stamp: dict = {}
    for i in range(12):
        stamp = version_stamp.keep_earlier(stamp, interest="cold", rating=i % 10, summary=None)
    assert len(stamp["earlier_scores"]) == version_stamp.EARLIER_KEPT and stamp["earlier_scores"][-1]["rating"] == 1
