"""Build the settings change of 8 Dec 2026: the user's own rules from call 114, and staying on topic (call 117).

On call 114 the user, testing her on a call of their own, told her on the call how she should talk:
- "Pouch type आपने तो खुद suggest कर दिया था पूछे बिना": she named three pouch types as soon as she heard "namkeen";
- "आपको पूछना चाहिए था कि कितने products हैं नमकीन में": after the product, ask how many items or flavours they have;
- "pouch का type नहीं पता, तो size कैसे बोलूँगा?": the size only once the pouch type is known (code does it too:
  call_memory.plan);
- "मैंने तो पूछा ही नहीं कि मुझे delivery का बताओ": nothing they didn't ask about.
Her written call flow told her to "suggest the right pouch" as soon as she knew the product; that sentence goes.

Reads the LIVE settings read-only (from --db: a copy, or the live file opened read-only), changes only what is named
below and writes asking_2026_12_08.json with the changed keys. Every old text must be there exactly once, so it stops
instead of overwriting newer wording: run it again right before saving. Saving is a separate step (one history entry
per key, with undo). The fact check can try it first (tools/heer_fact_check.py --patch tools/asking_2026_12_08.json).

Usage (from backend/):  .venv/Scripts/python.exe tools/make_asking_2026_12_08.py --db <database>
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
sys.stdout.reconfigure(encoding="utf-8")
OUT = Path(__file__).with_name("asking_2026_12_08.json")

ASK_FIRST = ("Never suggest or name a pouch type on your own: once you know their product, ask how many different "
             "items or flavours they have, and later whether their pouch type is decided. Only when they ask which "
             "pouch suits them, or say it isn't decided, suggest the ONE best pouch for their product from the product "
             "list in the business knowledge, with a short reason.")

TEXT_CHANGES: dict[str, list[tuple[str, str]]] = {
    "call_purpose": [(
        "5) Ask the qualification questions one at a time; once you know their product, suggest the right pouch from "
        "the product list in the business knowledge. Then offer ONE next step",
        f"5) Ask the qualification questions one at a time. {ASK_FIRST} Then offer ONE next step")],
    "inbound_purpose": [(
        "4) Once you know their product, suggest the right pouch from the product list in the business knowledge. "
        "Offer ONE next step",
        f"4) {ASK_FIRST} Offer ONE next step")],
}

DESIGNS_OLD = "आपको कितने अलग-अलग designs या flavours चाहिए? (number of designs)"
DESIGNS_NEW = ("आपके product में कितने अलग-अलग items या flavours हैं? (number of designs; जैसे: नमकीन में कितने variants हैं — "
               "product पता चलते ही यही पूछिए)")
QUESTION_CHANGES: list[tuple[str, str]] = [
    ("क्या pouch type already decided है, या हमारी team suggest करे?",
     "क्या आपने pouch type decide किया है, या मैं आपके product के हिसाब से suggest करूँ? (अगर वो suggest करने को कहें: "
     "उनके product के लिए ONE best pouch, एक छोटे reason के साथ)"),
    ("क्या आपको pouch का size पता है? अगर नहीं, तो बताइए कि हमारी team सही size चुनने में help करेगी। (pouch size)",
     "क्या आपको pouch का size पता है? अगर नहीं, तो बताइए कि हमारी team सही size चुनने में help करेगी। (pouch size; "
     "सिर्फ़ तब पूछिए जब pouch type तय हो चुका हो)"),
    ("Packaging कब तक चाहिए? (timeline / urgency)",
     "Packaging कब तक चाहिए? (timeline / urgency; सिर्फ़ पूछिए: हमारा delivery time तभी बताइए जब वो पूछें, या उनकी date "
     "उससे पहले की हो)"),
]

LEARNED = """From the owner's own test call (8 Dec 2026). Always:
- Ask first, suggest later: never name, list or explain pouch types before the customer asks which pouch suits them or tells you their pouch type isn't decided (wrong: "नमकीन के लिए standup pouch, 3-side seal pouch या center seal pouch अच्छे options हैं" right after they name their product). When they ask, suggest the ONE best pouch for their product with a short reason, and don't recommend it again unless they ask again.
- Right after they name their product, ask how many different items or flavours they have in it ("नमकीन में कितने variants हैं?").
- Never ask the pouch size while their pouch type is not decided.
- Answer only what they asked. Never add a fact they didn't ask about (wrong: our usual delivery time when you ask when they need the packaging). Say a fact unasked only when what they told you clashes with it: they need the pouches sooner than our usual delivery, or fewer pieces than our minimum.
- Never say the same thing back twice: a detail you have repeated once ("पाँच variants, समझ गई") is not repeated again.
- Stay on topic: never tell or offer jokes, and never chat about their food, lunch, money or personal life; never give personal advice or suggest they ask anybody for money or help. Say in one short sentence that you can only help with packaging."""


def _once(text: str, old: str, new: str, key: str) -> str:
    n = text.count(old)
    if n != 1:
        sys.exit(f"{key}: the old text is there {n} times, not once; read the live settings again: {old[:80]!r}")
    return text.replace(old, new)


def build(cfg: dict) -> dict:
    from app.services import call_memory

    patch: dict = {}
    for key, pairs in TEXT_CHANGES.items():
        text = str(cfg.get(key) or "")
        for old, new in pairs:
            text = _once(text, old, new, key)
        patch[key] = text
    questions = list(cfg.get("qualification_questions") or [])
    if questions.count(DESIGNS_OLD) != 1 or not questions[0].startswith("आप किस product"):
        sys.exit("qualification_questions: not the list this change was written for; read the live settings again")
    questions.remove(DESIGNS_OLD)
    questions.insert(1, DESIGNS_NEW)  # right after the product (the user, call 114)
    for old, new in QUESTION_CHANGES:
        if questions.count(old) != 1:
            sys.exit(f"qualification_questions: {old[:60]!r} is there {questions.count(old)} times, not once")
        questions[questions.index(old)] = new
    patch["qualification_questions"] = questions
    if str(cfg.get("learned_rules") or "").strip():
        sys.exit("learned_rules is not empty any more: add these rules to it by hand")
    patch["learned_rules"] = LEARNED
    # every question still means the topic it meant (code counts her asks by topic: call_memory.questions_for)
    before = sorted(k for _, keys in call_memory.questions_for(cfg) for k in keys)
    after = [k for _, keys in call_memory.questions_for({**cfg, **patch}) for k in keys]
    if sorted(after) != before or after[:3] != ["product", "designs", "company"]:
        sys.exit(f"the questions' topics changed: {after}")
    return patch


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", required=True, help="the database to read the settings from (opened read-only)")
    args = ap.parse_args()
    con = sqlite3.connect(f"file:{Path(args.db).as_posix()}?mode=ro", uri=True)
    cfg = json.loads(con.execute("select data from agent_settings where id = 1").fetchone()[0])
    con.close()
    patch = build(cfg)
    OUT.write_text(json.dumps(patch, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {OUT.name}: {', '.join(patch)}")


if __name__ == "__main__":
    main()
