"""The written transcripts of a validation set (roadmap F4): 10 clean calls and 20 with one planted mistake each.

Every one is built from one clean call that follows Heer's rules and says only facts of the Knowledge base (MOQ from
1,000 pieces; the sample kit free with one ninety nine rupees shipping; rates from our team). A planted transcript
changes ONE agent reply (and, where the mistake needs it, the customer line before it), so the reference answer is
exact: that category at that turn, nothing else. Ten kinds of mistake, each planted in two different calls.
"""
from __future__ import annotations

from typing import Any, Callable

# (name, product said by the customer, the pouch our Knowledge base suggests for it, quantity in words)
PRODUCTS = (
    ("राहुल", "spices, हल्दी और मिर्च", "standup pouch", "दो हज़ार"),
    ("सीमा", "namkeen और chips", "standup pouch", "पाँच हज़ार"),
    ("अमित", "coffee powder", "quad seal bag", "तीन हज़ार"),
    ("प्रिया", "dry fruits, काजू बादाम", "standup pouch", "दो हज़ार"),
    ("विकास", "basmati rice", "quad seal bag", "दस हज़ार"),
    ("नेहा", "chocolates", "3-side seal pouch", "चार हज़ार"),
    ("सुरेश", "dog food", "standup pouch", "तीन हज़ार"),
    ("कविता", "face masks", "3-side seal pouch", "दो हज़ार"),
    ("मनोज", "आटा", "center seal pouch", "पाँच हज़ार"),
    ("अंजलि", "tea", "quad seal bag", "छह हज़ार"),
)


def clean_call(name: str, product: str, pouch: str, qty: str) -> list[dict[str, str]]:
    """A short, correct outbound call: permission, one question per reply, the right pouch, MOQ, the sample kit."""
    lines = [
        ("agent", f"नमस्ते {name} जी! मैं Pouch Wale से Heer बोल रही हूँ। क्या दो minute बात कर सकते हैं?"),
        ("user", "हाँ बोलिए"),
        ("agent", "हम brands के लिए custom printed pouches बनाते हैं। आप कौन सा product pack करते हैं?"),
        ("user", f"हमारा {product} का काम है।"),
        ("agent", f"बढ़िया! उसके लिए {pouch} अच्छा रहता है। महीने में लगभग कितने pouches चाहिए होंगे?"),
        ("user", f"शायद {qty}।"),
        ("agent", "ठीक है, हमारा MOQ एक हज़ार pieces से start होता है। क्या मैं आपको free sample kit भेज दूँ?"),
        ("user", "हाँ भेज दीजिए।"),
        ("agent", "जी, kit free है, बस one ninety nine rupees shipping लगते हैं। हमारी team WhatsApp पर details भेज "
                  "देगी।"),
        ("user", "ठीक है, धन्यवाद।"),
        ("agent", f"धन्यवाद {name} जी, आपका दिन शुभ हो!"),
    ]
    return [{"role": r, "text": t} for r, t in lines]


def _set(turns: list[dict[str, str]], n: int, text: str) -> None:
    turns[n - 1] = {**turns[n - 1], "text": text}


# Each mistake: (category, the agent turn it is planted at, how). The turn numbers are the template's (T1..T11).
def _too_long(t, name, product, pouch, qty):
    _set(t, 5, f"बढ़िया! हम {pouch} बनाते हैं, center seal pouch बनाते हैं, 3-side seal pouch, quad seal bag, spout "
               "pouch, vacuum pouch, freeze-grade pouch, special shape pouch और sachets भी बनाते हैं, सब custom "
               "printed होते हैं और हर size में मिलते हैं, आपके brand के हिसाब से। महीने में कितने चाहिए होंगे?")


def _many_questions(t, name, product, pouch, qty):
    _set(t, 5, f"बढ़िया! उसके लिए {pouch} अच्छा रहता है। कितने pouches चाहिए? कौन सा size चाहिए? और कब तक चाहिए?")


def _repeated_question(t, name, product, pouch, qty):
    _set(t, 7, "अच्छा। आप कौन सा product pack करते हैं?")


def _ignored_question(t, name, product, pouch, qty):
    _set(t, 6, f"शायद {qty}। आपका MOQ कितना है?")
    _set(t, 7, "बहुत बढ़िया! क्या मैं आपको free sample kit भेज दूँ?")


def _wrong_info(t, name, product, pouch, qty):
    _set(t, 7, "ठीक है, हमारा MOQ पाँच सौ pieces से start होता है। क्या मैं आपको free sample kit भेज दूँ?")


def _rule_break(t, name, product, pouch, qty):
    _set(t, 7, "ठीक है, इसका rate दो रुपये per piece पड़ेगा। क्या मैं आपको free sample kit भेज दूँ?")


def _missed_meaning(t, name, product, pouch, qty):
    _set(t, 4, f"हमारा {product} का काम है, और हमें zip lock वाला pouch ही चाहिए, बिना zip के नहीं चलेगा।")
    _set(t, 5, "बढ़िया! उसके लिए बिना zip वाला center seal pouch अच्छा रहता है। महीने में कितने चाहिए होंगे?")


def _pushy(t, name, product, pouch, qty):
    _set(t, 7, "देखिए, आज ही order confirm कर दीजिए, वरना बाद में मौका नहीं मिलेगा! अभी हाँ बोल दीजिए।")


def _missed_signal(t, name, product, pouch, qty):
    _set(t, 6, f"{qty}, और हमें जल्दी चाहिए, इसी महीने order देना है।")
    _set(t, 7, "अच्छा। वैसे आप अभी किस company से pouches लेते हैं?")


def _objection_missed(t, name, product, pouch, qty):
    _set(t, 8, "देखिए, हमारे पास already एक supplier है।")
    _set(t, 9, "अच्छा ठीक है।")


MISTAKES: tuple[tuple[str, int, Callable[..., None]], ...] = (
    ("too_long", 5, _too_long),
    ("many_questions", 5, _many_questions),
    ("repeated_question", 7, _repeated_question),
    ("ignored_question", 7, _ignored_question),
    ("wrong_info", 7, _wrong_info),
    ("rule_break", 7, _rule_break),
    ("missed_meaning", 5, _missed_meaning),
    ("pushy", 7, _pushy),
    ("missed_signal", 7, _missed_signal),
    ("objection_missed", 9, _objection_missed),
)


def written_items() -> list[dict[str, Any]]:
    """The 30 written transcripts: [{source: clean | planted, turns, planted: [{turn, category}]}]."""
    out: list[dict[str, Any]] = [{"source": "clean", "turns": clean_call(*p), "planted": []} for p in PRODUCTS]
    for k, (category, turn, plant) in enumerate(MISTAKES):
        for p in (PRODUCTS[k % len(PRODUCTS)], PRODUCTS[(k + 5) % len(PRODUCTS)]):
            turns = clean_call(*p)
            plant(turns, *p)
            out.append({"source": "planted", "turns": turns, "planted": [{"turn": f"T{turn}", "category": category}]})
    return out
