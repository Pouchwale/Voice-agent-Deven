"""Build the second Knowledge base patch of 2026-11-30: the team's answers to the faults found after go-live.

Reads the LIVE settings (read-only), changes only the lines named below and writes kb_fixes_2026_11_30.json with the
changed settings. Every old line must be there exactly once, so it stops instead of overwriting newer wording. Saving the
file is a separate step (name + reason in the history, with undo).

What the team decided:
- no question about the quantity per month (it is removed from the questions and the objection answer);
- the sample kit: always under 1,000 pieces, and as optional help at any quantity when they don't know the type, style
  or design; once per call;
- sachets, spout, special shape and center seal pouches: we make them, 1,000 pieces or fewer is not possible, their
  minimum depends on the product and its size, and our team contacts the customer once we know what they need;
- GST is added at the end of the bill on a pouch order; the sample kit has only the shipping charge;
- colours are matched "as close as possible", nothing more;
- export: only the US and Canada are named (she once said "many countries"); another country is for our expert;
- a better rate for more pieces is for our expert; the reason for our minimum is not known yet, so none is given.

Usage (from backend/):  .venv/Scripts/python.exe tools/make_kb_fixes_2026_11_30.py
"""
from __future__ import annotations

import copy
import json
import sqlite3
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
DB = BACKEND / "data" / "voice_agent.db"
OUT = Path(__file__).with_name("kb_fixes_2026_11_30.json")

CHANGES: dict[str, list[tuple[str, str]]] = {
    "kb_moq_orders": [
        ('This is the only minimum you say ("हमारा MOQ एक हज़ार pieces per design है").',
         'This is the only minimum you say ("हमारा MOQ एक हज़ार pieces per design है"). Say only the number, never a '
         'reason for it; if they ask why, our expert explains it.'),
        ("Never say it will be done; say our minimum is 1,000 pieces per design.",
         "Never say it will be done; say our minimum is 1,000 pieces per design, then offer the sample kit."),
        ("Sachets, spout pouches and special shapes have a different minimum: our team confirms it.",
         "Types with their own minimum: sachet, spout pouch, special shape pouch, center seal pouch. We make all of "
         "these, but the 1,000 minimum and the smaller-quantity rule above don't apply to them:\n"
         "- 1,000 pieces or fewer is not possible for these types, even if the customer asks.\n"
         "- Their minimum depends on the product and its size. Never say a number for it (\"इस type में इतनी quantity "
         "नहीं हो पाएगी, इसका minimum product और size के हिसाब से होता है\").\n"
         "- Learn what they need (product, quantity, size, design), then say our team will contact them (\"हमारी team "
         "आपको contact करेगी\").\n"
         "Pieces per month or per year are not an order size: these rules go by the pieces they need now."),
        ("our team shares the exact per-piece quote once they know the size, quantity and print.",
         "our team shares the exact per-piece quote once they know the size, quantity and print. Whether the rate gets "
         "better for more pieces: our expert tells them; never say yes or no.\n"
         "GST: on a pouch order, GST is added at the end of the bill (\"pouch order में GST bill के end में add होता "
         "है\"). On the sample kit there is only the shipping charge. The GST rate, invoices and tax credit: our expert."),
    ],
    "kb_products": [
        ("Colours: we print up to 8 colours and match a brand's colour as closely as possible.",
         "Colours: we print up to 8 colours. Matching a brand's colour: say only \"as close as possible\", never exact "
         "or the same (\"हम आपके brand का colour as close as possible match करते हैं\")."),
        ("Pouch types: we make spout pouches. We don't make flat-bottom pouches.",
         "Pouch types: we also make sachets, spout pouches, special shape pouches and center seal pouches (their "
         "minimum is in MOQ & orders). We don't make flat-bottom pouches."),
    ],
    "kb_delivery": [
        ("We also export, to the US and Canada.",
         "We also export, to the US and Canada: name only these two. For any other country our expert confirms."),
    ],
    "kb_sample_kit": [
        ("Suggest it to customers who are undecided or comparing.",
         "Offer it once per call: always when they need fewer than 1,000 pieces; and, at any quantity, when they don't "
         "know which pouch type, style or design they want, or are undecided or comparing. It is optional (\"अगर आप "
         "चाहें तो sample kit order कर सकते हैं, इससे आपको help मिलेगी\"). Never offer it after \"don't call me\", for "
         "gutka or pan masala, or on a wrong number."),
    ],
    "kb_next_steps": [
        ("Next step by quantity: 1,000 or more pieces per design: our sales person calls them back with the exact "
         "quote. 500 to 999 pieces per design: suggest the sample kit (no call from our sales person).",
         "Next step by quantity and pouch type:\n"
         "- 1,000 or more pieces per design: our sales person calls them back with the exact quote.\n"
         "- 500 to 999 pieces per design: offer the sample kit (no call from our sales person).\n"
         "- Fewer than 500 pieces per design: not possible; offer the sample kit.\n"
         "- A type with its own minimum (see MOQ & orders): learn what they need, then our team contacts them.\n"
         "The sample kit can also be offered as help when they don't know the type, style or design (see Sample kit)."),
    ],
    "objection_handling": [
        ("our MOQ is just 1,000 pieces per design (for smaller quantities follow MOQ & orders); ask their quantity per "
         "month.",
         "our MOQ is just 1,000 pieces per design (for smaller quantities and for types with their own minimum follow "
         "MOQ & orders)."),
    ],
}
# both call flows: the one next step also goes by the pouch type, and the kit may help someone who doesn't know the type
FLOW_OLD = ('the one "Quotes & next steps" in the business knowledge gives for their quantity, or the free sample kit '
            '(only one ninety nine rupees shipping) if they are undecided.')
FLOW_NEW = ('the one "Quotes & next steps" in the business knowledge gives for their quantity and pouch type. If they '
            'are undecided, or don\'t know the pouch type, style or design, you may offer the free sample kit (only one '
            'ninety nine rupees shipping) as optional help, once.')
MONTHLY = "हर महीने लगभग कितने pouches लगते हैं? (quantity per month)"


def build(live: dict) -> dict:
    patch: dict = {}
    for key, pairs in CHANGES.items():
        text = live[key]
        for old, new in pairs:
            if text.count(old) != 1:
                raise SystemExit(f"{key}: expected this exactly once, found {text.count(old)}:\n{old}")
            text = text.replace(old, new)
        patch[key] = text
    for key in ("call_purpose", "inbound_purpose"):
        if live[key].count(FLOW_OLD) != 1:
            raise SystemExit(f"{key}: the next-step sentence has changed")
        patch[key] = live[key].replace(FLOW_OLD, FLOW_NEW)
    if live["qualification_questions"].count(MONTHLY) != 1:
        raise SystemExit("qualification_questions: the monthly question is not there exactly once")
    patch["qualification_questions"] = [q for q in copy.deepcopy(live["qualification_questions"]) if q != MONTHLY]
    return patch


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    con = sqlite3.connect(f"{DB.as_uri()}?mode=ro", uri=True)
    live = json.loads(con.execute("select data from agent_settings").fetchone()[0])
    patch = build(live)
    OUT.write_text(json.dumps(patch, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{OUT.name}: {', '.join(patch)}")
    for i, q in enumerate(patch["qualification_questions"], 1):
        print(i, q[:90])
