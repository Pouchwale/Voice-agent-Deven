"""Build the settings for the go-live of 2026-12-01: what the user chose on 2026-11-30.

Reads the LIVE settings (read-only), changes only what is named below and writes golive_2026_12_01.json with the changed
settings. Every old line must be there exactly once, so it stops instead of overwriting newer wording: run it again right
before saving. Saving the file is a separate step (the Knowledge base and the Settings each get their own history entry,
with undo). The fact check can try it first (--patch tools/golive_2026_12_01.json).

What the user chose:
- the starting lines keep their words; only punctuation changes, so the voice pauses naturally (sample 3 of
  voice-samples/greeting-2026-11-30, "final");
- her speed goes from 0.92 to 1.10 (the same sample);
- illegal drugs are refused (call 90: गांजा): no pouch advice, sample kit or call back, help with another product, and
  the lead is cold. The code follows the Boundaries line (services/refused.py): undoing it there turns the rule off.

Usage (from backend/):  .venv/Scripts/python.exe tools/make_golive_2026_12_01.py
"""
from __future__ import annotations

import copy
import json
import sqlite3
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
DB = BACKEND / "data" / "voice_agent.db"
OUT = Path(__file__).with_name("golive_2026_12_01.json")

CHANGES: dict[str, list[tuple[str, str]]] = {
    "opening_line": [("नमस्ते {lead_name_ji}! मैं Pouch Wale से {agent_name} बोल रही हूँ।  क्या",
                      "नमस्ते {lead_name_ji}। मैं Pouch Wale से, {agent_name} बोल रही हूँ। क्या")],
    "inbound_greeting": [("नमस्ते {lead_name_ji}! Pouch Wale से {agent_name}", "नमस्ते {lead_name_ji}। Pouch Wale से, {agent_name}")],
    "inbound_greeting_known": [("नमस्ते {lead_name_ji} बताइए?", "नमस्ते {lead_name_ji}, बताइए?")],
    "callback_greeting": [("नमस्ते {lead_name_ji}! Pouch", "नमस्ते {lead_name_ji}। Pouch"), ("sorryyy! अभी", "sorryyy। अभी")],
    "kb_boundaries": [
        ('("माफ़ कीजिए, gutka और pan masala की packaging हम नहीं बनाते").',
         '("माफ़ कीजिए, gutka और pan masala की packaging हम नहीं बनाते").\n'
         "Illegal drugs (ganja, charas, opium, heroin, cocaine and others): we refuse these too. Say politely that we "
         'don\'t make packaging for that ("माफ़ कीजिए, इसकी packaging हम नहीं बनाते"). Give no pouch advice, sample kit or '
         "call back for it. If they have another product, help them with that one."),
    ],
    "kb_sample_kit": [("for gutka or pan masala, or on a wrong number.",
                       "for gutka, pan masala or illegal drugs, or on a wrong number.")],
    "interest_rules": [
        ("(pouches, and not for gutka or pan masala)", "(pouches, and not for gutka, pan masala or illegal drugs such as ganja)"),
        # (samples or a call later would make them warm)
        ("packaging for gutka or pan masala;", "packaging for gutka or pan masala; wants packaging only for an illegal drug "
                                               "such as ganja (always cold, whatever else they ask for);"),
    ],
}
NUMBERS: dict[str, tuple[float, float]] = {"tts_pace": (0.92, 1.10)}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.path.insert(0, str(BACKEND))
    from app.defaults import DEFAULT_AGENT_SETTINGS
    from app.services.agent_config import upgrade_saved

    con = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
    saved = json.loads(con.execute("select data from agent_settings where id = 1").fetchone()[0])
    upgrade_saved(saved)
    cfg = {**copy.deepcopy(DEFAULT_AGENT_SETTINGS), **saved}
    patch: dict[str, object] = {}
    for key, pairs in CHANGES.items():
        text = cfg[key]
        for old, new in pairs:
            if text.count(old) != 1:
                sys.exit(f"{key}: this must be there exactly once, found {text.count(old)} times: {old!r}")
            text = text.replace(old, new)
        patch[key] = text
    for key, (old, new) in NUMBERS.items():
        if cfg[key] != old:
            sys.exit(f"{key}: expected {old}, found {cfg[key]}")
        patch[key] = new
    OUT.write_text(json.dumps(patch, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(patch)} settings -> {OUT.name}")
    for key, value in patch.items():
        print(f"\n== {key}\n{value}")


if __name__ == "__main__":
    main()
