"""Default, editable agent configuration (Settings page writes over these).

Facts about PouchWale come from the PouchWale team (MOQ, per-piece pricing, sample kit, which pouch for
which product) and the brand kit. Anything not written in the knowledge base (exact rates, delivery dates,
unusual sizes or finishes) is never quoted: the agent says the team will cover it.
"""
from .defaults_legacy import V4_TEXTS, V6_TEXTS, V9_TEXTS, V10_TEXTS
from .services.knowledge import KB_SECTIONS

# How the call-review agent judges a call (Settings -> Review agent, editable). The review code adds the
# evidence (numbered transcript turns T#, timing facts F# from the recording), everything the agent was told on
# that call (Knowledge base, call flow, questions, lead-scoring rules) and the answer format.
# Version 10 (2026-11-30): judged like a sales head, toward an order, not only where interest was lost.
# Version 11 (2026-12-03, roadmap G1): the exact place on the first ask is right (the 2 Dec rule), not a broken rule.
REVIEW_RUBRIC = """\
Goal: judge each call the way our best sales head would. Did the agent move this lead toward an order the right
way: right facts from the knowledge base, our qualification questions, objections answered our way, and the ONE
next step our rules give for this lead? Find where the call lost the customer or missed a chance, with proof. A
customer who simply isn't a fit is not the agent's fault, and a normal reason to end a call is not a finding.

Lost because of the agent (needs proof): the customer was engaged or neutral, and right after a specific
agent turn their engagement dropped. They hung up during or just after it, got curt or annoyed, had to repeat
themselves, said they weren't understood, or stopped answering, and that agent turn did something wrong.

Not the agent's fault (report as the customer's side, never count against the agent): not interested before
hearing any pitch; wrong number or wrong person; busy, call later; already has a supplier and firmly declines;
a real price / MOQ / product mismatch the agent handled politely; the customer's own bad line; a test call.

Agent mistakes (category: what it looks like):
- too_long: a reply far longer than needed (about 25+ words, several sentences) or a monologue.
- many_questions: two or more questions in one reply.
- ignored_question: the customer asked something and the reply didn't answer it.
- repeated_question: asked for something the customer had already told us.
- pushy: kept pitching after a clear no, or rushed them to a next step.
- wrong_info: said something the knowledge base doesn't say, contradicted it, promised what we don't offer,
  or claimed an order / booking was confirmed.
- rule_break: broke a rule the agent was given: the Boundaries, a promise it may never make, what it may say
  about recording. (Giving our exact place as soon as a customer asks where we are is right, even on the first ask.)
- missed_question: an engaged customer was let go without one of our qualification questions that mattered for
  this lead.
- wrong_next_step: offered a next step our rules don't give for this lead, or several at once.
- missed_signal: the customer showed a buying signal (asked for a price, a sample or a visit, or gave a big
  quantity) and the agent didn't move toward the next step.
- objection_missed: the customer raised an objection and the agent didn't use our objection answer for it.
- misheard: replied as if the customer had said something else.
- unnatural: robotic, formal or scripted wording, numbers read out, the wrong language for this customer.
- slow_reply: the customer waited too long for an answer (proof: a response gap from the recording).
- talked_over: the agent spoke over the customer (proof: an overlap from the recording).
- weak_opening: the greeting or first pitch is where they disengaged.
- no_next_step: an interested customer was let go without a clear next step.
- other: anything else, explained.

Also check the after-call lead score against our lead-scoring rules, and list the customer's questions the agent
couldn't answer because the knowledge base doesn't have the fact.

Proof rules: every finding names the agent turn (T#) and copies an exact quote from it, and/or cites a timing
fact (F#) from the recording. wrong_info, rule_break, missed_question, wrong_next_step and objection_missed also
copy the exact words of the fact or rule they break (wrong_info may instead say the fact isn't in the knowledge
base at all). No proof, no finding. Never guess what the customer felt or meant beyond what they said and did.
Also note what worked well, with the same kind of proof.
"""

DEFAULT_AGENT_SETTINGS: dict = {
    # ---------------- identity ----------------
    "agent_name": "",  # optional personal name; empty = introduce only the company
    "company_name": "Pouch Wale",
    "agent_gender": "female",
    "voice": "suhani",  # Bulbul v3 female speaker chosen by the client (sweet, natural Hindi)
    "language_code": "hi-IN",
    "tts_pace": 1.0,         # Sarvam: 1.0 = natural pace for conversational agents
    "tts_temperature": 0.7,  # Sarvam: 0.7-0.8 = warm, conversational (lower = steadier, flatter)
    # How the voice should say words it would otherwise mispronounce ("written = spoken"). Applied to
    # the audio only; transcripts keep the original spelling. Brand names in Devanagari sound native.
    # Hindi calls use the Devanagari spellings; English calls skip those and use the Latin ones below them.
    "pronunciations": [
        "PouchWale = पाउच वाले",
        "GP3 = जी पी थ्री",
        "MOQ = एम ओ क्यू",
        "D2C = डी टू सी",
        "GST = जी एस टी",
        "ISO = आई एस ओ",
        "GMP = जी एम पी",
        "BOPP = बी ओ पी पी",
        "LDPE = एल डी पी ई",
        "gsm = जी एस एम",
        "kg = किलो",
        "Mehsana = मेहसाणा",
        "EcoVadis = इको वैडिस",
        "info@pouchwale.com = इन्फो at पाउच वाले dot com",
        "₹199 = one ninety nine रुपये",
        "3-side seal = थ्री साइड सील",
        "3 side seal = थ्री साइड सील",
        "three side seal = थ्री साइड सील",
        "side seal = साइड सील",
        "center seal = सेंटर सील",
        "centre seal = सेंटर सील",
        "quad seal = क्वाड सील",
        "stand-up = स्टैंड अप",
        "standup = स्टैंड अप",
        "spout = स्पाउट",
        "PouchWale = Pouch Waale",
        "GP3 = G P 3",
        "MOQ = M O Q",
        "D2C = D to C",
        "GST = G S T",
        "BOPP = B O P P",
        "LDPE = L D P E",
        "gsm = G S M",
        "kg = kilo",
        "info@pouchwale.com = info at Pouch Waale dot com",
        "₹199 = one ninety nine rupees",
        "3-side seal = three side seal",
        "3 side seal = three side seal",
    ],

    # ---------------- call script ----------------
    # Permission-first opener (~4 s): short and polite, asks for time before pitching.
    "opening_line": "नमस्ते {lead_name_ji}! मैं {company_name} से बोल रही हूँ। बस दो minute लूँगी, अभी बात कर सकते हैं?",
    "call_purpose": (
        "Outbound call to a business lead. Find out if they need custom printed flexible packaging (pouches), "
        "qualify them, and set up the next step.\n"
        "Call flow:\n"
        "1) The opening line already asked if they have two minutes.\n"
        "2) If yes: in ONE short sentence say why you called, e.g. \"हम custom pouch बनाते हैं — जैसे namkeen, "
        "dry fruits, spices के packets होते हैं, वैसे आपके brand के लिए custom printed\", then ask the first "
        "qualification question.\n"
        "3) If busy / call later: ask for a convenient time, confirm it, end politely.\n"
        "4) If not interested or wrong person: thank them and end politely.\n"
        "5) Ask the qualification questions one at a time; once you know their product, suggest the right pouch "
        "from the product list in the business knowledge. Then offer ONE next step: the one \"Quotes & next "
        "steps\" in the business knowledge gives for their quantity and pouch type. If they are undecided, or don't "
        "know the pouch type, style or design, you may offer the free sample kit (only one ninety nine rupees "
        "shipping) as optional help, once."
    ),
    # Company facts, one section each: the Knowledge base page (services/knowledge.py says who reads which).
    # Tara reads sections 1-7 and 9 on every call; anything not written there is never invented: she says
    # the team will cover it (see the deflection rule in the prompt). Empty sections are left out of her prompt.
    "kb_company": (
        "Company: Pouch Wale (website pouchwale.com), a packaging company near Ahmedabad, Gujarat, India. "
        "Contact: info@pouchwale.com.\n"
        "Company intro (when they ask about the company, say this): \"हम Pouch Wale हैं, गुजरात में अहमदाबाद "
        "के पास स्थित एक packaging company। हम brands के लिए custom printed pouches बनाते हैं, जिसमें आपको "
        "low MOQ, premium quality और fast delivery मिलती है।\"\n"
        "What we do: custom printed pouches for brands. Say it like: \"हम custom pouch बनाते हैं — जैसे "
        "namkeen, dry fruits, spices के packets होते हैं, वैसे आपके brand के लिए custom printed.\"\n"
        "Why us: low MOQ and fast turnaround.\n"
        "Certifications: GMP, ISO 9001, ISO 14001, ISO 45001, EcoVadis Silver 2024."
    ),
    "kb_products": (
        "Printing technology: we use Hybrid LED technology. If they ask how we print or which technology, say "
        "only that (\"हम Hybrid LED technology use करते हैं\"); don't explain it and don't name any other "
        "printing method.\n"
        "Size / dimensions: the customer gives us the pouch size they need, and our team also helps them "
        "choose the right size.\n"
        "Which pouch for which product (suggest these; for a product not listed, the team advises):\n"
        "- Milk powder, beverage mixes, hot chocolate: 3-side seal pouch or center seal pouch\n"
        "- Coffee, tea: quad seal bag\n"
        "- Rice (premium / basmati): quad seal bag or center seal pouch\n"
        "- Nuts, dry fruits, cashews: standup pouch\n"
        "- Namkeen, snacks, popcorn, bakery: standup pouch, 3-side seal pouch or center seal pouch\n"
        "- Chocolates, candy: 3-side seal pouch or standup pouch\n"
        "- Grains, flour: center seal pouch\n"
        "- Spices, seasonings, masalas: standup pouch, sachets or center seal pouch\n"
        "- Paneer, tofu, dairy products: vacuum / high-barrier pouch\n"
        "- Frozen or fried foods: freeze-grade pouch\n"
        "- Beverages, juices: spout pouch\n"
        "- Sauces, ketchup: spout pouch\n"
        "- Nutritional supplements: standup pouch or center seal pouch\n"
        "- Cosmetics, beauty: special shape pouch or standup pouch; 3-side seal pouch for items like face "
        "masks\n"
        "- Pet food (dog food, cat food): standup pouch or center seal pouch\n"
        "- Seeds, fertilizers, agro chemicals: center seal pouch, standup pouch or quad seal bag\n"
        "- Khakhra, papad: standup pouch or 3-side seal pouch\n"
        "- Medicines, pharmaceuticals, ayurvedic supplements: center seal pouch or standup pouch\n"
        "- Mukhwas, supari, mouth freshener: standup pouch (retail) or sachet (small packs)\n"
        "- Ready-to-eat / instant meals: standup pouch or 3-side seal pouch\n"
        "- Oats, granola, breakfast cereals: standup pouch"
    ),
    "kb_product_details": "",
    "kb_moq_orders": (
        "Development cost: there is no development cost (\"कोई development cost नहीं लगती\").\n"
        "MOQ: starts from 1,000 pieces (\"MOQ एक हज़ार pieces से start होता है\").\n"
        "Price / rate: always quoted PER PIECE (pcs), NEVER per kg. There are no fixed rates to tell: our "
        "team shares the exact per-piece quote once they know the size, quantity and print."
    ),
    "kb_delivery": "",
    "kb_sample_kit": (
        "Free sample kit: the kit is free, the customer pays only ₹199 shipping (\"Sample kit free है, बस one "
        "ninety nine rupees shipping charges लगते हैं\"). The shipping charge is exactly one hundred and "
        "ninety-nine rupees: always say it as \"one ninety nine rupees\", in Hindi calls too. Our team sends "
        "the sample kit details on WhatsApp after the call. Suggest it to customers who are undecided or "
        "comparing."
    ),
    "kb_design": (
        "Design: we don't make designs. After the customer confirms the order, they get access to the Pouch "
        "Wale design library. If they ask whether we make the design: \"नहीं, design हम नहीं बनाते, लेकिन "
        "order confirm होने के बाद आपको Pouch Wale design library का access मिल जाता है।\""
    ),
    "kb_next_steps": "",
    "kb_boundaries": "",
    "kb_calling_rules": "",
    "kb_team_notes": "",
    # Written in Devanagari + English words: the agent copies this style, and Bulbul pronounces
    # Devanagari Hindi far more naturally than Hindi typed in Roman letters.
    # The team's order (2026-11-30): the need-by date always last; no "who decides" question, and none about the
    # quantity per month (only how many pieces they need now).
    "qualification_questions": [
        "आप किस product के लिए packaging ढूंढ रहे हैं? (product category)",
        "क्या मैं आपकी कंपनी का नाम जान सकती हूँ?",
        "क्या आपका design ready है? अगर नहीं, तो पूछिए: आपका design कब तक ready हो जाएगा? (Record: Ready / Not "
        "ready + by when)",
        "क्या pouch type already decided है, या हमारी team suggest करे?",
        "अभी आपको कितने pieces चाहिए? (quantity needed now)",
        "क्या आप अभी अपने product के लिए किसी तरह की packaging use कर रहे हैं? अगर हाँ, तो अगले turn में पूछिए: आप अभी "
        "किस company की packaging use कर रहे हैं? (उस company का नाम दोहराइए मत।) अगर नहीं या पता नहीं, तो company मत "
        "पूछिए। (Record: Yes + company / No / Not Sure)",
        "आपको कितने अलग-अलग designs या flavours चाहिए? (number of designs)",
        "क्या आपको pouch का size पता है? अगर नहीं, तो बताइए कि हमारी team सही size चुनने में help करेगी। (pouch size)",
        "Packaging कब तक चाहिए? (timeline / urgency)",
    ],
    "objection_handling": (
        "Use Acknowledge -> Clarify -> Respond -> Advance. Never argue, never disparage competitors.\n"
        "- Price too high / what is the rate: we quote per piece (never per kg); acknowledge, explain value "
        "(print quality, low MOQ, fast turnaround), offer an exact per-piece quote from our team.\n"
        "- Asks the price per kg: say politely that we quote per piece, not per kg, and the team will share it.\n"
        "- MOQ too high / small quantity: our MOQ starts from just 1,000 pieces; ask how many pieces they "
        "need.\n"
        "- Already have a supplier: respect it, ask what they would improve, suggest the free sample kit (only "
        "₹199 shipping) to compare.\n"
        "- Undecided / wants to see the quality first: suggest the free sample kit (only ₹199 shipping).\n"
        "- Need it urgently / lead time: we have fast turnaround; ask the date they need it by; the exact delivery "
        "date the team confirms.\n"
        "- Send details / catalogue: agree that our team will send them on WhatsApp, confirm WhatsApp on this "
        "number, ask one qualifying question first.\n"
        "- Call later / busy: ask a convenient time, confirm it, end politely.\n"
        "If they push back twice on the same thing, or ask for a final price, a discount or firm dates, hand off: "
        "offer a call back from our team."
    ),
    "interest_rules": (
        "hot: strong interest — clear packaging need plus a quantity or a timeline within about 30 days, OR asks "
        "for a quote / sample / expert call, OR agrees to order.\n"
        "warm: normal interest — open to hearing more or getting details, but the timeline is later or unclear, "
        "or they need to check internally.\n"
        "cold: picked up and cut the call, did not engage, not interested, no need, wrong person/number, or "
        "asked not to be called."
    ),
    # Said when the call hits its maximum length: wraps up warmly, promises nothing, names the brand last.
    "closing_line": ("अच्छा जी, मैं आपका ज़्यादा time नहीं लूँगी, आपसे बात करके अच्छा लगा! Packaging की कोई भी ज़रूरत "
                     "हो, तो {company_name} को ज़रूर याद कीजिए।"),

    # ---------------- silence handling ----------------
    "silence_timeout_sec": 10,
    # Calm on purpose: "हेलो...?" with drawn-out dots came out as a loud, stretched "हेलोooo?" on a live call.
    "silence_prompt_text": "हेलो, मेरी आवाज़ आ रही है आपको?",
    "silence_final_wait_sec": 3,
    "silence_goodbye_text": "लगता है line पर आवाज़ नहीं आ रही है। कोई बात नहीं, {company_name} की तरफ़ से thank you, आपका दिन अच्छा रहे!",

    # ---------------- conversation feel ----------------
    # Played only when a reply is slow. Neutral on purpose: they play before the reply is known, so
    # none of them may agree ("बिल्कुल") or disagree. "हम्म" / "एक second" = thinking (after a
    # question); the others acknowledge what the customer just said.
    "fillers_enabled": True,
    # None of these claims to have understood: a filler plays BEFORE the reply exists, so "जी, समझ गई" would
    # be said even to words the agent didn't catch.
    # no "हम्म, एक second": a long, drawn-out filler the user disliked (2026-11-24)
    "filler_words": ["हम्म", "जी", "अच्छा", "हाँ जी", "अच्छा जी"],
    "filler_delay_ms": 800,
    "barge_in_enabled": True,
    # Human touches (each can be switched off on its own):
    "caller_memory": True,       # off = every call is treated as a first call (for testing); nothing is deleted
    "fast_replies": True,        # start writing the reply the moment the customer stops talking (~0.4 s sooner)
    "listening_sounds": True,    # a soft "हम्म" / "जी" in the pauses of a long customer sentence
    "natural_variation": True,   # slightly different pace per reply + short natural pauses between sentences
    "mood_matching": True,       # shorter and calmer with a busy / irritated customer, warmer with a friendly one
    # Phone calls: how loud a sentence is, is measured against the line's noise as it is now (audit S-2); off = the older
    # measurement, which dropped real answers spoken over steady noise. A voice far away stays ignored either way.
    "noise_gate_v2": True,
    # A number she says as a price, a size or thickness, a percentage, a weight or volume, or a number of days / weeks /
    # months / years must be in her facts, the customer's words or the code's notes for that turn (audit N-3); any other
    # is replaced by the expert hand-over line. Off: only rupee amounts and discounts are checked, as before.
    "guard_numbers_traceable": True,
    "max_call_sec": 300,

    # ---------------- calling window (every outbound call: Call now, campaigns, call-backs) ----------------
    # IST, kept inside 09:00-21:00 (services/compliance.py; audit T-12). A call-back the customer asked for may be
    # placed outside the window and the days, with the reason written, never outside 09:00-21:00.
    "call_window_start": "09:30",
    "call_window_end": "19:30",
    "call_days": [0, 1, 2, 3, 4, 5, 6],  # 0 = Monday .. 6 = Sunday
    # Phone only leads whose consent to be called (consent_at) is recorded and no older than consent_valid_days.
    # Off until counsel confirms the rule (plan D9): no lead has consent data yet, so on would refuse every lead.
    "require_consent": False,
    "consent_valid_days": 7,

    # ---------------- our team's working days and hours (IST) ----------------
    # When the sales team works (0 = Monday .. 6 = Sunday). Tara promises call-backs and quotes "today" inside these
    # hours and "on the next working day" outside them (prompts.team_time_line); visits happen in them too. Tara
    # herself keeps calling (Calling window) and answering every day.
    "team_days": [0, 1, 2, 3, 4],
    "team_hours_start": "09:00",
    "team_hours_end": "18:00",

    # ---------------- calling switches ----------------
    "outbound_enabled": True,  # off: "Call now" and campaigns place no calls
    "inbound_enabled": True,   # off: callers hear the unavailable message (or a busy tone), logged as missed

    # ---------------- inbound calls ----------------
    # Every caller who has not spoken with us before ({lead_name_ji} = "Rahul जी" when the number is a lead
    # with a name, else just "जी"). Short on purpose: the caller expects us to speak first, then talks.
    "inbound_greeting": "नमस्ते {lead_name_ji}! {company_name} से बोल रही हूँ, बताइए?",
    # Only for callers who had a real conversation with us before (never claim a talk that didn't happen).
    "inbound_greeting_known": "नमस्ते {lead_name_ji}! {company_name} से बोल रही हूँ, आपसे फिर बात करके अच्छा लगा। बताइए?",
    "inbound_purpose": (
        "Inbound call: the customer called {company_name}'s number and you answered.\n"
        "Call flow:\n"
        "0) If they say they got or missed a call from this number: yes, we had called them. Give the reason "
        "in one short sentence, ask if now is a good time, then continue like an enquiry.\n"
        "1) Find out why they called and help with that first — answer questions about our pouches, "
        "printing, samples or ordering in a few words.\n"
        "2) If you don't know their name yet, ask it politely early on, and their business / product.\n"
        "3) While helping, qualify them naturally with the qualification questions (skip what is already known).\n"
        "4) Once you know their product, suggest the right pouch from the product list in the business "
        "knowledge. Offer ONE next step: the one \"Quotes & next steps\" in the business knowledge gives for their "
        "quantity and pouch type. If they are undecided, or don't know the pouch type, style or design, you may offer "
        "the free sample kit (only one ninety nine rupees shipping) as optional help, once. For a call "
        "back, tell them when our team will call (the line for this call says when).\n"
        "5) An existing customer asking about an order, sample, delivery or payment, or making a complaint: "
        "apologise if needed, take the details, never guess a status, promise a call back from our team "
        "with a time.\n"
        "6) They want a specific person or a human: take a short message and a convenient call-back time.\n"
        "7) A vendor, a job seeker or a wrong number: answer briefly and close politely.\n"
        "8) If they only wanted to check something: answer, ask once if there is anything else, thank them, end."
    ),
    # Said when an inbound call reaches inbound_max_call_sec.
    "inbound_closing_line": (
        "अच्छा जी, मैं आपकी details हमारे expert को दे देती हूँ, वो आपको जल्दी call करेंगे। {company_name} को call करने "
        "के लिए thank you!"
    ),
    "inbound_max_call_sec": 600,  # callers with a real enquiry talk longer than cold calls
    # Our call back to someone whose inbound call we missed (an OUTBOUND call, but they called us first).
    "callback_greeting": (
        "नमस्ते {lead_name_ji}! {company_name} से बोल रही हूँ। आपने हमें call किया था, उस वक़्त हम बात नहीं कर पाए, "
        "sorry! अभी दो minute बात हो सकती है?"
    ),
    "inbound_off_action": "message",  # message: play the unavailable message then hang up | reject: busy tone
    "inbound_unavailable_message": (
        "नमस्ते! {company_name} में call करने के लिए thank you। अभी हम call नहीं ले पा रहे हैं, "
        "हमारी team जल्दी आपको call back करेगी।"
    ),

    # ---------------- tone & accent ----------------
    "speaking_tone": "warm",      # warm | professional | energetic | calm
    "language_mix": "hinglish",   # hinglish | hindi | english (the customer's own language still wins)

    # ---------------- learned rules ----------------
    # Extra rules added to the agent's core instructions. The call-review agent suggests them (each one only
    # after a person approves it); the team can also write them by hand.
    "learned_rules": "",

    # ---------------- call-review agent ----------------
    # Reviews finished calls (recording timing + transcript + call data), finds where and why customers were
    # lost, and suggests script changes. Nothing is changed until a person approves a suggestion.
    "review_enabled": True,
    "review_every_calls": 5,         # an automatic review after this many new calls with a conversation
    "review_min_evidence": 2,        # a problem must show up in at least this many calls to become a suggestion
    "review_model": "gpt-4o-mini",   # OpenAI model for reviews (live calls keep OPENAI_MODEL); only a priced one
    # how much a model that thinks first (gpt-5 and later) thinks before its verdict: sent with every review request
    # (roadmap F2). "medium" is what those models do when they are not told (reviews never told them before F2).
    "review_reasoning_effort": "medium",
    "review_include_inbound": True,  # inbound calls are reviewed too (outbound always)
    "review_rubric": REVIEW_RUBRIC,  # how calls are judged (editable)

    # ---------------- AI spending limits (roadmap F2: services/spend_caps.py) ----------------
    # US$ per calendar month (OpenAI's month), counted from the record of every AI request (F1). At the monthly limit no
    # new outbound or test call starts and reviews stop; calls in progress finish and inbound calls are still answered.
    "ai_month_cap_usd": 50.0,
    "review_month_cap_usd": 20.0,    # reviews alone, within the limit above: they stop first, the calls go on
    # one review run: the 12 runs to 4 Dec averaged about 50,000 tokens, $0.25 to $1.50 on gpt-5.5 depending on how many
    # were answer tokens (their split wasn't recorded before F1)
    "review_run_cap_usd": 5.0,

    # ---------------- speech recognition (S2-2, SUPER CHAT_2: services/stt_vocabulary.py) ----------------
    # Words the team wants speech recognition to expect, one per line (Settings keeps 30; a term over 64 characters is
    # left out). Sent only with STT_KEYTERMS on, which is off: on 30 Nov key terms put in words nobody had said. The
    # knowledge base adds its own pouch types, materials, units and products after these.
    "stt_vocabulary": [],
}

# Allowed values of the choice settings (validated on save, used by the prompt).
# What each setting is called on the Settings page (settings history and review suggestions show these).
SETTING_LABELS: dict[str, str] = {
    "agent_name": "Agent name", "company_name": "Company name", "agent_gender": "Agent gender",
    "voice": "Voice", "language_code": "Language", "tts_pace": "Speaking pace",
    "tts_temperature": "Voice expressiveness", "pronunciations": "Pronunciations",
    "opening_line": "Opening line", "call_purpose": "Call script (outbound)",
    "qualification_questions": "Qualification questions", "closing_line": "Closing line (outbound)",
    "silence_timeout_sec": "Silence timeout", "silence_prompt_text": "\"Are you there?\" line",
    "silence_final_wait_sec": "Wait after \"are you there?\"", "silence_goodbye_text": "Silence goodbye line",
    "fillers_enabled": "Fillers", "filler_words": "Filler words", "filler_delay_ms": "Filler delay",
    "barge_in_enabled": "Barge-in", "caller_memory": "Remember earlier calls", "fast_replies": "Fast replies", "listening_sounds": "Listening sounds",
    "natural_variation": "Natural voice variation", "mood_matching": "Mood matching",
    "noise_gate_v2": "Hear voices over noise", "guard_numbers_traceable": "Numbers only from our facts",
    "max_call_sec": "Max outbound call length", "call_window_start": "Calling window start",
    "call_window_end": "Calling window end", "call_days": "Calling days", "require_consent": "Consent required",
    "consent_valid_days": "Consent valid for (days)", "team_days": "Team working days",
    "team_hours_start": "Team hours start", "team_hours_end": "Team hours end", "outbound_enabled": "Outbound calling",
    "inbound_enabled": "Inbound calling", "inbound_greeting": "Inbound greeting (new caller)",
    "inbound_greeting_known": "Inbound greeting (known caller)", "inbound_purpose": "Call script (inbound)",
    "inbound_closing_line": "Closing line (inbound)", "inbound_max_call_sec": "Max inbound call length",
    "callback_greeting": "Call-back greeting", "inbound_off_action": "When inbound is off",
    "inbound_unavailable_message": "Unavailable message", "speaking_tone": "Speaking tone",
    "language_mix": "Language mix", "learned_rules": "Learned rules", "review_enabled": "Review agent",
    "review_every_calls": "Review every N calls", "review_min_evidence": "Proof needed (calls)",
    "review_model": "Review model", "review_include_inbound": "Review inbound calls",
    "review_rubric": "How calls are judged", "review_reasoning_effort": "Review reasoning effort",
    "ai_month_cap_usd": "AI spending limit per month", "review_month_cap_usd": "Review spending limit per month",
    "review_run_cap_usd": "Spending limit per review run",
    "stt_vocabulary": "Words to listen for",
    # no longer a setting (the history is kept forever); the name stays for old history entries that list it
    "history_days": "Keep history (days)",
    # the single box that held every fact before the Knowledge base page split it into sections (2026-11-29)
    "knowledge_base": "Knowledge base (single box, before the split)",
    # the Knowledge base page: one entry per section (objection_handling and interest_rules moved there too)
    **{s.key: f"Knowledge base: {s.title}" for s in KB_SECTIONS},
}

SPEAKING_TONES = ("warm", "professional", "energetic", "calm")
LANGUAGE_MIXES = ("hinglish", "hindi", "english")
INBOUND_OFF_ACTIONS = ("message", "reject")
REVIEW_EFFORTS = ("none", "low", "medium", "high")  # review_reasoning_effort (ignored by the gpt-4 models)

# Earlier shipped defaults. A saved value still equal to one of these was never customised, so the
# one-time upgrade (services/agent_config.py) replaces it with the current default.
# Version 9 (2026-11-29): the single "knowledge_base" box became the Knowledge base page's sections (kb_* keys);
# agent_config.upgrade_saved splits a saved row's old box once (services/knowledge.py).
# Version 10 (2026-11-30): the head's answers: ONE next step in both call flows, the team's questions, the review
# rubric judged toward an order (untouched version 9 texts get these; see V9_TEXTS).
# Version 11 (2026-12-03, roadmap G1): the review rubric's address line follows the 2 Dec rule (V10_TEXTS).
SETTINGS_VERSION = 11
LEGACY_DEFAULTS: dict[str, list] = {
    # version 4 texts, before the PouchWale team's facts (MOQ, per-piece pricing, sample kit, product -> pouch);
    # version 6-7 texts, before "our team sends the details" and the exact ₹199 wording
    **{k: [v] + ([V6_TEXTS[k]] if k in V6_TEXTS else []) for k, v in V4_TEXTS.items()},
    "opening_line": ["नमस्ते {lead_name_ji}! मैं {company_name} से बोल रही हूँ। क्या अभी दो minute बात कर सकते हैं?"],
    # version 6 goodbyes (no company name: the team wants every goodbye to name the brand)
    "closing_line": ["आपका time देने के लिए बहुत-बहुत धन्यवाद! Have a great day.",
                     "अच्छा जी, मैं आपका ज़्यादा time नहीं लूँगी। आपसे बात करके अच्छा लगा, thank you! आपका दिन अच्छा रहे।"],
    "inbound_closing_line": ["अच्छा जी, मैं आपकी details हमारे expert को दे देती हूँ, वो आपको जल्दी call करेंगे। "
                             "Call करने के लिए thank you!"],
    "silence_prompt_text": ["Hello? क्या आप call पर हैं? मेरी आवाज़ आ रही है?", "हेलो...? मेरी आवाज़ आ रही है आपको?"],
    "silence_goodbye_text": ["आप respond नहीं कर रहे हैं, इसलिए हम अभी call end कर रहे हैं। Thank you!",
                             "लगता है line पर आवाज़ नहीं आ रही है। कोई बात नहीं, आपका दिन अच्छा रहे। Thank you!"],
    "filler_words": [["हम्म", "अच्छा", "जी", "ओके", "हाँ जी", "ओह, got it"]],
    "filler_delay_ms": [650],
}
# version 9 texts, before the head's answers (2026-11-30): added to each key's earlier shipped texts
for _key, _text in V9_TEXTS.items():
    LEGACY_DEFAULTS.setdefault(_key, []).append(_text)
# version 10 texts, before the rubric's address line was fixed (2026-12-03, roadmap G1)
for _key, _text in V10_TEXTS.items():
    LEGACY_DEFAULTS.setdefault(_key, []).append(_text)
# Fillers the team asked to remove: they sound foreign / robotic on an Indian business call.
# "समझ गई" too: a filler plays before the reply exists, so it claimed to understand words it never caught.
DROPPED_FILLERS = {"ओके", "ओह", "ओह, got it", "ok", "okay", "oh", "oh yeah", "yeah", "got it", "ओह यस", "ओके जी",
                   "जी, समझ गई", "समझ गई", "जी समझ गई", "समझ गया"}

# Settings exposed as read-only info (come from .env, not editable in UI)
LLM_FIXED = {"max_tokens_note": "LLM reply budget is fixed by LLM_MAX_TOKENS in backend/.env"}
