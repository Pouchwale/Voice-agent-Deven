"""S2-2 (SUPER CHAT_2): the speech-recognition vocabulary (services/stt_vocabulary.py) and the hearing.py audit.

The vocabulary is built from the knowledge base and Settings, by kind, within Sarvam's limits (50 terms, 64 characters),
and is sent only with STT_KEYTERMS on (off: key terms put in words nobody said on 30 Nov). The audit (tools/hearing_audit.py)
must keep finding: every clear fix leaves numbers and negations alone."""
from __future__ import annotations

import urllib.parse

import pytest

from app.defaults import DEFAULT_AGENT_SETTINGS
from app.services import sarvam, stt_vocabulary
from app.services.hearing import put_right
from app.services.stt_vocabulary import MAX_CHARS, MAX_TERMS, build

KB = {
    "company_name": "Pouch Wale",
    "kb_products": ("Layers: 3-layer and 4-layer pouches both keep the product fresh.\n"
                    "Pouch types: we also make sachets, spout pouches, special shape pouches and center seal pouches. "
                    "We don't make flat-bottom pouches.\n"
                    "Add-ons and finishes: a window, matte with gloss (spot UV), a metallic finish.\n"
                    "- Coffee, tea: quad seal bag\n- Nuts: standup pouch\n- Chocolates: 3-side seal pouch or standup pouch"),
    "kb_product_details": "Product: Makhana\n\nProduct: Milk powder, beverage mixes & hot chocolate\n",
    "kb_moq_orders": "MOQ: 1,000 pieces per design",
}


def test_terms_come_from_the_knowledge_base_by_kind():
    v = build(KB)
    assert v.groups["company"] == ["Pouch Wale"]
    assert {"quad seal bag", "standup pouch", "3-side seal pouch", "center seal pouch", "spout pouch",
            "special shape pouch", "flat-bottom pouch"} <= set(v.groups["packaging"])  # "pouches" is the term "pouch"
    assert v.groups["products"] == ["Makhana", "Milk powder", "beverage mixes", "hot chocolate"]
    assert {"window", "matte", "gloss", "spot UV", "metallic", "3-layer", "4-layer"} <= set(v.groups["materials"])
    assert "kraft" not in v.groups["materials"]  # a trade word the knowledge base doesn't use is not offered
    assert "PET" not in build({**KB, "kb_products": KB["kb_products"] + "\n- Pet food: standup pouch"}).terms
    assert "pieces" in v.groups["units"]
    assert not any(t.lower() in ("pouch", "pouches", "bag") for t in v.terms)  # a bare head word says nothing
    assert not any(t.split()[0].lower() in ("we", "a", "and", "or", "make") for t in v.groups["packaging"])


def test_the_live_defaults_build_a_list_within_the_limits():
    v = build(DEFAULT_AGENT_SETTINGS)
    assert 0 < len(v.terms) <= MAX_TERMS and all(len(t) <= MAX_CHARS for t in v.terms)
    assert len({t.lower() for t in v.terms}) == len(v.terms)


def test_the_team_list_comes_first_and_the_limits_are_kept():
    team = ["quad seal", "Quad Seal", "x" * 65, "a, b"] + [f"term {i}" for i in range(60)]
    v = build({**KB, "stt_vocabulary": team})
    assert v.terms[0] == "quad seal" and "Quad Seal" not in v.terms  # duplicates go, case-insensitive
    assert len(v.terms) == MAX_TERMS and all(len(t) <= MAX_CHARS for t in v.terms)
    why = dict(v.left_out)
    assert why["x" * 65].startswith("longer than") and why["a, b"].startswith("has a comma")
    assert why["Pouch Wale"].startswith("over the 50-term limit")  # never cut silently: the left out are named


def _url(monkeypatch, *, switch: bool, model: str = "saaras:v4", env_terms: str = "") -> dict[str, str]:
    monkeypatch.setattr(sarvam.settings, "stt_keyterms", switch)
    monkeypatch.setattr(sarvam.settings, "sarvam_stt_model", model)
    monkeypatch.setattr(sarvam.settings, "sarvam_stt_keyterms", env_terms)
    monkeypatch.setattr(stt_vocabulary, "for_call", lambda: build(KB).terms)
    stt = sarvam.RealtimeSTT(sample_rate=8000, encoding="mulaw", language_code="hi-IN", on_event=None)
    return dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(stt._url()).query))


def test_with_the_switch_off_no_key_terms_are_sent(monkeypatch):
    assert sarvam.settings.stt_keyterms is False  # the shipped default
    assert "keyterms" not in _url(monkeypatch, switch=False)


def test_with_the_switch_on_the_vocabulary_is_sent_to_v4_only(monkeypatch):
    import json

    sent = json.loads(_url(monkeypatch, switch=True)["keyterms"])
    assert sent == build(KB).terms
    assert "keyterms" not in _url(monkeypatch, switch=True, model="saaras:v3-realtime")  # v3 rejects them


@pytest.mark.parametrize("line", [
    "मुझे 3 side wheel नहीं चाहिए, 5000 pieces चाहिए", "center filled pouch नहीं चाहिए 2000", "cord seal 10,000 नहीं",
    "मुझे code seal bag नहीं चाहिए", "MQ कितना है 500 का", "three side silk pouch 3 हज़ार",
])
def test_a_fix_never_changes_a_number_or_a_negation(line):
    import re

    every = frozenset({"quad seal", "center seal", "3 side seal", "standup pouch"})
    fixed = put_right(line, every)
    assert fixed != line
    assert fixed.count("नहीं") == line.count("नहीं")

    def numbers(s: str) -> list[str]:  # (the 3 of "3 side seal" is the type's name: "three side" is written "3 side")
        return re.findall(r"\d[\d,]*", re.sub(r"(?:3|three)[\s-]*side", "", s, flags=re.I))

    assert numbers(fixed) == numbers(line)


def test_the_team_list_is_a_setting_kept_on_save():
    from app.services.settings_rules import validate_patch

    assert DEFAULT_AGENT_SETTINGS["stt_vocabulary"] == []  # default empty: the list is the knowledge base's alone
    clean = validate_patch({"stt_vocabulary": [" quad seal ", "", "zipper pouch"]})
    assert clean["stt_vocabulary"] == ["quad seal", "zipper pouch"]
    assert build({**KB, **clean}).groups["team"] == ["quad seal", "zipper pouch"]


def test_the_hearing_audit_reads_every_rule_and_attributes_a_fix(tmp_path):
    import sqlite3

    from tools import hearing_audit

    groups = hearing_audit.word_groups()
    assert all(groups.values()) and "cord" in groups["quad"] and "corduroy" in groups["quad seal, further off (only once named)"]
    db = tmp_path / "copy.db"
    con = sqlite3.connect(db)
    con.execute("create table transcript_turns (call_id int, role text, text text)")
    con.executemany("insert into transcript_turns values (?, 'user', ?)", [(1, "मुझे chord seal pouch चाहिए"),
                                                                          (2, "मुझे 5000 pieces चाहिए")])
    con.commit()
    con.close()
    out = tmp_path / "audit.json"
    assert hearing_audit.main(["--db", str(db), "--json", str(out)]) == 0
    import json

    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["evidence"]["quad"]["chord"] == ["call 1: मुझे chord seal pouch चाहिए"]
    assert "chord" not in report["without_evidence"].get("quad", [])
    assert report["evidence"]["quad seal, further off (only once named)"]["corduroy"]  # (only counted once named)
    assert report["number_or_negation_changed"] == [{"source": "calls 21-99", "line": "three side silk pouch",
                                                     "put_right": "3 side seal pouch", "negations": [0, 0],
                                                     "digits": [[], ["3"]]}]
