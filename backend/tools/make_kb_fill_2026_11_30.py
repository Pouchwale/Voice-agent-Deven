"""Builds the Knowledge base and question-list changes from the head's answers to "Data We Need (Round 2)" (settled
in chat on 2026-11-30) as one JSON patch: tools/kb_fill_2026_11_30.json.

It starts from the LIVE texts (read-only from the database), so every line the team already has stays exactly as it is;
only the lines the answers change are replaced, and the new facts are added. The patch is saved through the API
(PUT /api/settings, actor "Claude (asked in chat)"), so it appears in the Knowledge base page's history with Undo,
and the real-model fact check (tools/heer_fact_check.py) tests Heer with it before that.

Usage: .venv/Scripts/python.exe tools/make_kb_fill_2026_11_30.py [path to a database copy]
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DB = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE.parent / "data" / "voice_agent.db"
OUT = HERE / "kb_fill_2026_11_30.json"
sys.stdout.reconfigure(encoding="utf-8")

con = sqlite3.connect(f"file:{DB.as_posix()}?mode=ro", uri=True)
live = json.loads(con.execute("select data from agent_settings where id = 1").fetchone()[0])


def lines(key: str) -> list[str]:
    return str(live[key]).split("\n")


def line_starting(key: str, start: str) -> str:
    found = [x for x in lines(key) if x.startswith(start)]
    assert len(found) == 1, (key, start, found)
    return found[0]


# ---------------------------------------------------------------- 1 Company (3.9, 3.10, 3.11, 3.3 food-grade)
company = []
for x in lines("kb_company"):
    if x.startswith("Certifications:"):
        x = f"{x} Our pouches are food-grade, and we have the certificates for it."
    company.append(x)
company += [
    'Where we are: near Ahmedabad, Gujarat. When they ask where we are, say only that ("हम गुजरात में अहमदाबाद के पास हैं").',
    "Exact address: 302 GIDC Phase 2, Mehsana, Gujarat.",
    "Visits: customers are welcome to visit us during our team's working days and hours; name those days and hours "
    "(this call's details say when our team works).",
    "Proof and comparisons (years in business, the clients and brands we work with, reviews, why customers switch to us "
    "from other suppliers): our sales person covers these.",
]

# ---------------------------------------------------------------- 2 Products (3.1, 3.2, 3.3)
products = []
for x in lines("kb_products"):
    products.append(x)
    if x.startswith("Printing technology:"):
        products += [
            "Colours: we print up to 8 colours and match a brand's colour as closely as possible.",
            "Layers: 3-layer and 4-layer pouches both keep the product fresh. For a moisture-sensitive product, suggest "
            "the 4-layer pouch.",
            "Pouch types: we make spout pouches. We don't make flat-bottom pouches.",
            "Add-ons and finishes: they add no cost and no delivery days. At 1,000 pieces none of these three is "
            "possible: a window, matte with gloss (spot UV), a metallic finish (\"एक हज़ार pieces में window, spot UV या "
            "metallic finish नहीं हो पाता\"). For bigger quantities our team confirms.",
        ]

# ---------------------------------------------------------------- 3 MOQ & orders (3.4, 3.3 one-time charges, 1.3)
moq = [
    'MOQ: 1,000 pieces per design (every design or flavour counts on its own). This is the only minimum you say ("हमारा '
    'MOQ एक हज़ार pieces per design है").',
    "Smaller quantities: never offer less than 1,000 yourself and never mention a lower number. The customer's own "
    "number per design decides:",
    "- 500 to 999 pieces of a design: we can do it. Say so, then suggest the sample kit.",
    "- Fewer than 500 pieces of a design: we can't do it. Never say it will be done; say our minimum is 1,000 pieces per "
    "design.",
    "Sachets, spout pouches and special shapes have a different minimum: our team confirms it.",
    "One-time charges: none. There is no development cost and no charge per design or for a proof (\"कोई development "
    'cost नहीं लगती").',
    line_starting("kb_moq_orders", "Price / rate:"),
]

# ---------------------------------------------------------------- 4 Delivery & capacity (3.5, 3.13)
delivery = [
    "Order delivery: usually about 25 days after the customer approves the artwork, plus the transport time, which "
    'depends on the transport they choose ("आम तौर पर artwork approve होने के बाद लगभग पच्चीस दिन लगते हैं, फिर transport का '
    'time").',
    "Where we deliver: all over India. We also export, to the US and Canada.",
    "Freight on bulk orders: paid by the customer.",
]

# ---------------------------------------------------------------- 5 Sample kit (3.6)
kit = lines("kb_sample_kit") + [
    "What is inside: samples of every pouch type we make. If they want a particular type, we include it.",
    "Paying the shipping: by QR code or on our website.",
    "Arrival: usually 3 to 4 days anywhere in Gujarat (Ahmedabad, Surat, Vadodara, Rajkot, Gandhinagar, Mehsana, "
    "Bhavnagar, Jamnagar and every other Gujarat city), 5 to 6 days outside Gujarat.",
    "One kit per company. The ₹199 is not adjusted against the first order.",
    'If they say other companies give samples free: "हमारा sample kit भी free है, बस shipping charge लगता है।"',
    "We don't make a printed sample of the customer's own design.",
]

# ---------------------------------------------------------------- 6 Design (3.7, the team's answer in chat)
design = [
    "Design: we don't make designs from scratch. Never say that we make or create designs. Answer only the case that "
    "fits this customer:",
    "- They HAVE a design and want changes or their logo added: we can make those edits on their design, but not a new "
    'design from scratch ("आपके design में changes या logo हम adjust कर देंगे, लेकिन नया design scratch से नहीं बनाते").',
    "- They have NO design: we have a ready-made design library with a very large number of designs for FMCG products. "
    "They get access to it only once they agree to order; always say this part (\"order confirm करने के बाद आपको Pouch "
    'Wale design library का access मिल जाता है"). The logo comes from the customer.',
    "Label text (FSSAI, MRP, barcode): the customer or their own designer puts it on the design.",
]

# ---------------------------------------------------------------- 7 Quotes & next steps (3.8, 3.12, 4.2, 1.3)
next_steps = [
    "Next step by quantity: 1,000 or more pieces per design: our sales person calls them back with the exact quote. "
    "500 to 999 pieces per design: suggest the sample kit (no call from our sales person).",
    "Call-backs: our sales person calls back the same day; outside our working days and hours, on the next working day. "
    "When they ask when we will call, use the answer given for this call.",
    "Quote: our sales person sends it the same day (outside working hours, on the next working day), by email or "
    "WhatsApp. For the quote our team needs the quantity per design, the number of designs, the pouch size and whether "
    "the design is ready.",
    "Talking to a person: you can't pass this call to anyone; our sales person calls them back.",
]

# ---------------------------------------------------------------- 8 Objection answers (two lines reworded)
OLD_MOQ = "- MOQ too high / small quantity: our MOQ starts from just 1,000 pieces; ask their quantity per order or per month."
OLD_URGENT = ("- Need it urgently / lead time: we have fast turnaround; ask the date they need it by; the exact delivery "
              "date the team confirms.")
objections = live["objection_handling"]
assert objections.count(OLD_MOQ) == 1 and objections.count(OLD_URGENT) == 1
objections = objections.replace(OLD_MOQ, "- MOQ too high / small quantity: our MOQ is just 1,000 pieces per design (for "
                                         "smaller quantities follow MOQ & orders); ask their quantity per month.")
objections = objections.replace(OLD_URGENT, '- Need it urgently / lead time: give the usual time from Delivery & capacity, '
                                            'only as "usually"; ask the date they need it by; never promise a date.')

# ---------------------------------------------------------------- 9 Boundaries (5.1, 5.2, 5.3, 5.4, 5.5, 5.6)
boundaries = [
    "Products we refuse: gutka and pan masala. Say politely that we don't make packaging for these (\"माफ़ कीजिए, gutka "
    'और pan masala की packaging हम नहीं बनाते").',
    'Where we got their number (when they ask): "आपने हमारे Instagram या Facebook page पर packaging के बारे में enquiry की '
    'थी।"',
    '"Don\'t call me": say sorry once, say our goodbye and end the call. We never call them again.',
    "Being an AI: say you are Pouch Wale's AI assistant only when they ask.",
    "Recording: never bring it up. If they ask whether the call is recorded, don't say yes or no: say \"हमारी calls सिर्फ़ "
    'आपको बेहतर service देने के लिए use होती हैं" and go on.',
    'Deleting their recording or number: say you will pass their request to our team ("जी, मैं आपकी request हमारी team '
    'को दे देती हूँ"). Never say it is deleted.',
    "Promises: never promise a delivery date or a fixed number of days; give only the usual time from Delivery & "
    'capacity, with "usually" (आम तौर पर).',
]

# ---------------------------------------------------------------- 10 Lead scoring (1.1, 1.2, 1.3, 1.4, 1.7)
scoring = [
    "hot: ALL four are true: (1) we make their product (pouches, and not for gutka or pan masala); (2) 1,000 or more "
    "pieces per design (if they gave a total and the number of designs, divide); (3) they named a need-by date we can "
    "meet: delivery is usually about 25 days after artwork approval plus transport, so a date less than 25 days away "
    "can't be met; (4) on their own, they asked for a price, a sample or a visit (a \"yes\" to the agent's offer doesn't "
    "count).",
    "warm: 500 to 999 pieces per design; comparing suppliers; \"I'll think about it\"; wants samples first or only wants "
    "the ₹199 sample kit; busy and asks for a call later; or open to hearing more or getting details, but the timeline "
    "is later or unclear, or they need to check internally.",
    "cold: below 500 pieces per design after hearing our minimum; no design and no date; a deadline we can't meet; "
    "packaging for gutka or pan masala; or picked up and cut the call, did not engage, not interested, no need, wrong "
    "person or number, or asked not to be called.",
    "Rating 1-10: 10 = hot, with a ready design, 1,000+ pieces per design and already buying pouches from another "
    "supplier (our ideal customer); 7-9 hot; 4-6 warm; 1-3 cold. Within a band, rate our best customers higher: spice "
    "and snack brands in Gujarat with 1,000+ pieces a month. A small customer needs 1,000+ pieces a month.",
]

# ---------------------------------------------------------------- 11 Calling & data rules (team only: 2.2, 2.5, 5.2, 5.3, 5.7)
calling = [
    "Lead source: our lead numbers come from enquiries on our Instagram and Facebook pages.",
    "Speed: call a new enquiry immediately, or within 2 hours.",
    "Which lists first: fresh enquiries.",
    "Working days: the team works Monday to Friday (Settings -> Team working hours). Heer keeps calling and answering "
    "every day (campaign hours: Settings -> Campaign window).",
    "Tries: 4 per number (new campaigns start with Max attempts = 4).",
    "Voicemail: leave a message (not built yet: Heer can't detect a voicemail).",
    'Caller ID: our number shows "Pouch Wale" on the buyer\'s phone.',
    '"Don\'t call me": after the call the lead is marked Do-Not-Call automatically, and we never call them again.',
    'Deletion requests: calls where a customer asked us to delete their recording or number get a red "Deletion '
    'request" flag on the Calls page; a person decides.',
    "Hot leads: a hot lead stays hot for about a week with no contact.",
    "Team scoring: the team plans to score Heer's calls every Monday, Wednesday and Friday.",
]

# ---------------------------------------------------------------- the question list (1.6, settled in chat)
q = live["qualification_questions"]
product, pouch_type, design_q, company_q, _variants, _qty, need_by, supplier = q  # today's 8, in today's order
assert "product" in product and "pouch type" in pouch_type and "design ready" in design_q and "कंपनी" in company_q
assert "कब तक चाहिए" in need_by and "packaging use" in supplier
questions = [
    product,
    company_q,
    "हर महीने लगभग कितने pouches लगते हैं? (quantity per month)",
    design_q,
    pouch_type,
    "अभी आपको कितने pieces चाहिए? (quantity needed now)",
    supplier,
    "आपको कितने अलग-अलग designs या flavours चाहिए? (number of designs)",
    "क्या आपको pouch का size पता है? अगर नहीं, तो बताइए कि हमारी team सही size चुनने में help करेगी। (pouch size)",
    need_by,
]

patch = {
    "kb_company": "\n".join(company), "kb_products": "\n".join(products), "kb_moq_orders": "\n".join(moq),
    "kb_delivery": "\n".join(delivery), "kb_sample_kit": "\n".join(kit), "kb_design": "\n".join(design),
    "kb_next_steps": "\n".join(next_steps), "objection_handling": objections, "kb_boundaries": "\n".join(boundaries),
    "interest_rules": "\n".join(scoring), "kb_calling_rules": "\n".join(calling),
    "qualification_questions": questions,
}
# every line the team already had and this patch keeps is byte-identical (only the replaced ones differ)
for key in ("kb_company", "kb_products", "kb_sample_kit"):
    kept = [x for x in lines(key) if not x.startswith("Certifications:")]
    assert all(x in patch[key].split("\n") for x in kept), key
assert "₹199 shipping" in patch["kb_sample_kit"]
json.dump(patch, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
for k, v in patch.items():
    print(f"{k:24s} {'(list of %d)' % len(v) if isinstance(v, list) else '%5d chars' % len(v)}"
          f"{'  (unchanged)' if live.get(k) == v else ''}")
print("written:", OUT)
