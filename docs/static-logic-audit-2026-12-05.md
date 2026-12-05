# Static logic vs dynamic intelligence: audit of Heer's hardcoded decisions

Date: 2026-12-05. Code: `D:/Heer-dev-s1/backend/app/services` at 66ae5ea plus SUPER CHAT_1's S1-1 edits (a `sales_profile` import and metrics lines in session.py; none in the audited region). Read-only: nothing was changed, no tests were run, no network was used. `sales_profile.py` and `lead_engine.py` (CHAT_1's own new modules) were left out.

**Done in SUPER S1-5 (CHAT_1):** `question_ledger.LEDGER_VERSION` removed (dead); `session._PUNCT` is now `endings._SPLIT` (byte-identical, one pattern); `sales_profile._KIT` already uses `call_memory._KIT` (S1-2). **Not done, on purpose:** `prompts.build_system_prompt` stays (the tests' one-call entry to the full prompt; removing it buys nothing); `numbers.parse_spoken_number` is CHAT_2's file (a request); `prompts._DEVANAGARI` duplicates live in CHAT_2's and CHAT_3's files; `message_reading.WANTS` / `line_reader.WANTS` stay separate (two readers' schemas). Every other row waits for the message reading's paid evaluation.

## How it was done

1. **Counted first** with an AST script (see "Count check"). Every regex site and word list it found is either a row below or is named in a module's "not a decision" line.
2. **Checked references** for every module-level name in the 20 modules. The scan covers `backend/app`, `backend/tools` and, separately, `backend/tests`. Every DEAD claim was then proved with grep over the whole worktree.
3. **Classified each decision into one class**: business_invariant, safety_compliance, performance, conversation_workaround, legacy, duplicate, or "unclear" with the reason. Git history does not help with blame: `git log -S` finds every name first in the squashed commit 6808351. So "the failure it patches" comes from the comments and docstrings, which name the calls (call 61, 90, 99 ...).
4. **Granularity**: one row per regex object, word list, pattern table, literal threshold or literal-text `if`. Regex fragments that only build a bigger regex are not rows. Spoken text, prompt prose and schema enums are "not a decision" and are listed by name under each module.
5. Some rows use short class names: BI = business_invariant, SC = safety_compliance, PERF = performance, CW = conversation_workaround, DUP = duplicate. MR = the planned message reading (message_reading.py, switched off, waiting for its paid evaluation).

## Count check

Raw counter (AST, 20 modules). A "site" is one call in the source. One site can build many regex objects at runtime: refused `_DRUGS` builds 12 from one site and no_smell `_rules` builds 18.

| Module | re.compile/_rx sites (literal) | compile sites built from a variable | inline re.* with literal pattern | module-level string collections | entries |
|---|---|---|---|---|---|
| call_memory | 45 | 2 | 15 | 9 | 71 |
| line_reader | 1 | 0 | 1 | 1 | 5 |
| message_reading | 1 | 0 | 1 | 7 | 38 |
| question_ledger | 3 | 0 | 2 | 4 | 20 |
| ask_reader | 0 | 0 | 0 | 0 | 0 |
| end_reader | 0 | 0 | 0 | 0 | 0 |
| order_reader | 0 | 0 | 0 | 1 | 7 |
| order_size | 51 | 1 | 8 | 2 | 14 |
| pressing | 28 | 1 | 6 | 7 | 15 |
| endings | 33 | 0 | 5 | 3 | 96 |
| line_talk | 8 | 0 | 5 | 2 | 264 |
| hearing | 10 | 1 | 0 | 0 | 0 |
| refused | 23 | 4 | 2 | 3 | 473 |
| no_smell | 6 | 1 | 1 | 1 | 2 |
| reply_guard | 12 | 0 | 12 | 3 | 21 |
| numbers | 9 | 0 | 3 | 5 | 142 |
| hindi_words | 1 | 0 | 0 | 2 | 760 |
| shipping_price | 3 | 0 | 1 | 2 | 168 |
| prompts | 30 | 1 | 11 | 25 | 332 |
| session | 75 | 0 | 15 | 31 | 757 |
| **total** | **339** | **11** | **88** | **108** | **3,185** |

The module audits found a few lists the counter missed and added them as rows:
- session `_DAYS_SAID`
- order_size `_MAY_COME_FIRST`
- call_memory `_PLAIN_WORDS`
- prompts `ACK_WORDS`

**Comparison with the earlier audit** (about 424 compiled regexes, about 100 inline regexes, and 86 word lists with 3,755 entries, across 22 modules). My counts are lower: 350 compile sites, 88 inline regexes, and 108 collections with 3,185 entries, across 20 modules. The numbers broadly agree. The gaps come from four places:
- **Scope.** This audit covers 20 modules. The earlier one covered 22, and `sales_profile.py` and `lead_engine.py` were skipped here. The earlier audit probably also counted other modules that hold regexes, such as `early_reply.py`, `llm.py`, `analysis.py` and `end_of_turn.py`, which are outside this brief.
- **Sites versus objects.** I count source sites. Counting runtime objects gives more. For example, call_memory `TOPICS` holds 11 compile sites and refused `_NAMED` plus `_DRUGS` build 24 objects from 2 sites. No runtime count was possible, because importing the modules fails: `pydantic_settings` is not installed in this Python.
- **What counts as a list.** My collections include enums, reply templates and word maps; hindi_words.WORDS alone has 734 entries. Only module-level collections count, not lists inside functions. The earlier rule for "word list" is not recorded, so its 3,755 cannot be reproduced exactly. My figure is a lower bound on words, because many more words sit inside regex alternations.

## Summary: classes per module

Each item has exactly one class. DEAD is marked separately from the class.

| Module | Items | business_invariant | safety_compliance | performance | conversation_workaround | legacy | duplicate | unclear | DEAD |
|---|---|---|---|---|---|---|---|---|---|
| call_memory | 70 | 27 | 8 | 4 | 28 | 0 | 2 | 1 | 0 |
| line_reader | 10 | 0 | 1 | 7 | 1 | 0 | 0 | 1 | 0 |
| message_reading | 7 | 1 | 1 | 4 | 0 | 0 | 0 | 1 | 0 |
| question_ledger | 6 | 0 | 0 | 1 | 3 | 0 | 1 | 1 | 1 (not counted in items) |
| ask_reader | 3 | 0 | 0 | 3 | 0 | 0 | 0 | 0 | 0 |
| end_reader | 4 | 1 | 0 | 3 | 0 | 0 | 0 | 0 | 0 |
| order_reader | 3 | 1 | 0 | 2 | 0 | 0 | 0 | 0 | 0 |
| order_size | 60 | 10 | 0 | 2 | 43 | 0 | 5 | 0 | 0 |
| pressing | 32 | 10 | 0 | 4 | 15 | 0 | 3 | 0 | 0 |
| endings | 42 | 19 | 1 | 1 | 21 | 0 | 0 | 0 | 0 |
| line_talk | 13 | 0 | 0 | 1 | 11 | 0 | 1 | 0 | 0 |
| hearing | 7 | 0 | 0 | 1 | 6 | 0 | 0 | 0 | 0 |
| refused | 26 | 1 | 4 | 1 | 20 | 0 | 0 | 0 | 0 |
| no_smell | 10 | 0 | 8 | 0 | 2 | 0 | 0 | 0 | 0 |
| reply_guard | 17 | 8 | 0 | 0 | 6 | 0 | 3 | 0 | 0 |
| numbers | 18 | 9 | 1 | 0 | 1 | 1 | 0 | 6 | 1 |
| hindi_words | 3 | 0 | 0 | 0 | 2 | 0 | 0 | 1 | 0 |
| shipping_price | 5 | 2 | 0 | 0 | 0 | 0 | 3 | 0 | 0 |
| prompts | 55 | 9 | 7 | 4 | 23 | 1 | 11 | 0 | 1 |
| session | 126 | 23 | 5 | 4 | 67 | 2 | 24 | 1 | 0 |
| **Total** | **517** | **121** | **36** | **42** | **249** | **4** | **53** | **12** | **3** |

**Recommendations over the 517 rows:**

| Recommendation | Rows |
|---|---|
| keep | 339 |
| replace by the message reading after its evaluation | 100 |
| merge with another place | 58 |
| move number to knowledge base/settings | 18 |
| remove (dead, proven) | 2 |

The 2 removals are parse_spoken_number and build_system_prompt. LEDGER_VERSION is not a decision, so it has no row, but it is dead too.

**What the 12 "unclear" rows are.** Six numbers.py regexes (`_TIME`, `_DIMENSION`, `_DECIMAL`, `_PERCENT`, `_PLAIN`, `_DIGITS_IN_WORD`) and `hindi_words.has_hindi` only shape how her voice speaks numbers and words; none of the six classes fits them. The other five each give their reason in their row.

## Main findings

**Workarounds are the biggest class.** 249 of 517 items (48%) are conversation_workarounds, and session (67), order_size (43), call_memory (28), prompts (23), endings (21) and refused (20) hold most of them. Most name the call they came from. They are not all equal:
- **Order-size cues (order_size).** These are cross-checked by the live order_reader on lines with 1,000 pieces or fewer, so "keep" is right for them. message_reading does not cover order sizes.
- **Meaning rules.** Questions, "I already told you", "I can't hear you", corrections, denials and "don't call me" are the 100 rows marked "replace by the message reading after its evaluation".

**Business facts are typed into code instead of read from the knowledge base:**
- **Minimum order 1,000** appears in:
  - order_size `_STATES_MINIMUM` (OS-39) and `LARGEST_CHECKED = 1000` (OS-45). Raising the minimum in the knowledge base would take the AI check away from numbers above 1,000.
  - reply_guard `_MOQ_REASON` (RG-8)
  - the order_reader prompt examples
  - session.py:600 (SES-53) and :736 (SES-64)
  - the "एक हज़ार" wording at prompts.py:842-843 and 899-900

  `knowledge.moq_rule` already exists.
- **Kit charge 199** appears in pressing.py:166 and at session.py:557 and 1439 (SES-45, SES-112). shipping_price reads it from the knowledge base correctly (SP-1).
- **Special pouch types (OR-3).** `order_reader.TYPES` and its prompt hardcode four types. If the team adds a type in the knowledge base, that type loses its own minimum on AI-checked lines, through `combine()` (order_size.py:331) and session.py:729.
- **Other literals:**
  - Ahmedabad / GIDC / Mehsana (SES-59, 80, 81; `_OUR_AREA` and `_OUR_PLACE` are legacy from the area-then-place rule removed on 2 Dec)
  - "Hybrid LED" (SES-90)
  - "पाउचवाले" (SES-96)
  - "Pouch Wale" in prompts `AI_QUESTION_NOTE` (prompts.py:1102)
  - the team-hours and calling-window fallbacks in prompts.py, which repeat defaults.py:287-301
- **Two refusal rules work differently.** The drug rule is switched by the knowledge base Boundaries section (RF-1). The gutka / pan masala rule `session._REFUSED` (SES-62) is not: it is always on.

**The same meaning is detected in several places:**
- **Number words: 5 places.** numbers.py, shipping_price (SP-3, SP-4, used by reply_guard), reply_guard (RG-9, RG-10), session `_NUMBER_WORDS` and early_reply `_ENGLISH_NUMBERS`. call_memory `_NUMBER` (CM, line 145) is the spoken-number pattern without the word-edge guard, so "अचार" matches there and not in numbers.py.
- **Sample / kit: 5 places.** call_memory `_KIT`, pressing `_KIT` (adds "199"), session `_SAMPLE`, session `_KIT_OR_DELIVERY` / shipping_price `_TOPIC`, and sales_profile `_KIT`.
- **"Our team will contact you": 3 detectors in session** (`_TEAM_CONTACTS_THEM`, `_SAID_NEXT_STEP`, `gives_next_step`), plus pressing `_EXPERT` / `_WILL`.
- **"Can you hear me" / "say again".** line_talk `_THEIR_VOICE`, `_CANT_HEAR` and `_CHECKS`; prompts `_HEAR_ME_PHRASES`; session `_CAN_YOU_HEAR`, `_SAY_AGAIN` and `_SAY_AGAIN_WORDS`; message_reading `_MAY_BE_HEARING`. This is exactly what the message reading is meant to replace.
- **"Asked again" / "already told".** pressing `_ASKING_AGAIN` has the same branches as prompts `_TOLD_YOU`.
- **Supplier, packaging-now and company questions** are detected in both prompts.py (1175-1203) and call_memory `TOPICS`.
- **Greeting words, why, price words, unsure:**
  - session `GREETING_WORDS` = prompts `_HELLO_WORDS`
  - session `_WHY` = order_size `_ASKS_WHY`
  - session `_PRICE_WORDS` / `_PRICE_PHRASES` = pressing `_RATE` / order_size `_PRICE`
  - session `_UNSURE` = call_memory `_SAYS_UNSURE`

  Each pair or group is listed in its rows.

**Correction to one row.** SES-64 says session.py:736 uses "the same literal" as SES-53 (session.py:600). It does not quite: line 600 is `हज़ार|हजार|1,?000|thousand` with IGNORECASE, and line 736 is `हज़ार|1,?000|thousand` without it. They mean the same thing, but merging them changes behaviour slightly, for "हजार" and for "Thousand".

## Safe to change now

Only items that are provably dead, or exact duplicates whose removal changes no behaviour, are listed here. Everything else waits for the message reading's evaluation.

**Dead (zero references in backend/app and backend/tools):**

1. **`question_ledger.LEDGER_VERSION` (question_ledger.py:31, `= "v1"`).**
   - Proof: a grep over the whole worktree (`*.py`, `*.ts`, `*.tsx`, `*.json`, `*.bat`, `*.ps1`) finds only the definition line. refs.json shows 0 uses in its own file, other files and tests.
   - Removing it changes nothing.
2. **`numbers.parse_spoken_number` (numbers.py:158).**
   - Proof: grep finds it only at its definition and in `backend/tests/test_head_answers.py:164-165`. Nothing is used only by it: `spoken_numbers` is also used at order_size.py:351, 400 and 405 and reply_guard.py:132.
   - Removing it changes no runtime behaviour. The same change must point that test at `spoken_numbers`.
3. **`prompts.build_system_prompt` (prompts.py:1343).**
   - Proof: grep finds it only at its definition and in tests: `test_humanize.py:14, 35, 40` and `test_units.py:5, 65, 68`. Nothing is used only by it: `static_system_prompt` and `lead_context` are used by session, review/agent, memory, stamp and tools.
   - Removing it changes no runtime behaviour. The same change must move those tests to `static_system_prompt` + `lead_context`.

**Exact duplicates (byte-identical pattern and flags), where importing one from the other changes nothing:**

4. **`session._PUNCT` (session.py:107) and `endings._SPLIT` (endings.py:27).** Both are `re.compile(r"[\s\.,!?।'\"…-]+")` with no flags. Both are word splitters.
5. **`prompts._DEVANAGARI` (prompts.py:440).** It is byte-identical to `early_reply.py:21` and `llm.py:158`: `re.compile(r"[ऀ-ॣ]")`, no flags. The two copies are outside the 20 audited modules.
6. **`message_reading.WANTS` (message_reading.py:46) and `line_reader.WANTS` (line_reader.py:47).** Both are `("talk", "later", "no", "no_calls", "told")`. This is a schema list, not a decision. Merging it ties the two readers' schemas together, which is fine only while they are meant to stay equal.

**Not safe, although they look like duplicates (they differ, so merging changes behaviour):**
- session.py:600 vs :736: different words and flags (see above).
- call_memory `_NUMBER` vs numbers `_SPOKEN_NUMBER_RX` / order_size `_ONE`: no word-edge guard.
- call_memory `_KIT` vs session `_SAMPLE`: "kit" is word-bounded in `_SAMPLE`.
- pressing `_KIT` adds "199"; pressing `_WILL` adds "can".
- prompts `_SAYS_YES` vs refused `_YES`: the start of a line vs every word of it.
- call_memory `_KIT` was byte-identical to `sales_profile._KIT`: merged in S1-2 (sales_profile imports call_memory's).

## Per-module tables

### call_memory.py

items: 70 | business_invariant 27 | safety_compliance 8 | performance 4 | conversation_workaround 28 | legacy 0 | duplicate 2 | unclear 1 | DEAD 0

| id | file:line | name | what it decides (one line) | class | evidence | recommendation |
|---|---|---|---|---|---|---|
| CM-1 | call_memory.py:40 | TIMEOUT_SEC = 8.0 | Gives up on the background notes request after 8 s | PERF | "in the background: nobody waits for it"; read() keeps the earlier notes on timeout | keep |
| CM-2 | call_memory.py:41 | MAX_ASKS = 2 | A question they don't answer is asked at most twice; a third time only after she couldn't hear, or for the product (one_question 929-930) | BI | Team rules: never ask again, closing message on the 3rd same ask; literal in code | keep (literal; could move to settings) |
| CM-3 | call_memory.py:72 | TOPICS["product"].asks | Her sentence asks about their product | BI | Team's question list (docstring 17); stops her asking again (call 99) | keep |
| CM-4 | call_memory.py:78 | TOPICS["company"].asks | Her sentence asks for their company name | BI | Same; repeated by prompts.py:1175-1176 (_COMPANY_WORD + _NAME_WORD on her line) | keep (canonical) |
| CM-5 | call_memory.py:82 | TOPICS["design"].asks | Her sentence asks whether the design is ready | BI | Team question; a lookahead leaves out "हो जाए/होग" phrasings | keep |
| CM-6 | call_memory.py:87 | TOPICS["design_when"].asks | Her sentence asks by when the design will be ready | BI | Team question | keep |
| CM-7 | call_memory.py:91 | TOPICS["type"].asks | Her sentence asks the pouch type | BI | Call 99: asked the type again after they agreed to quad seal | keep |
| CM-8 | call_memory.py:97 | TOPICS["pieces"].asks | Her sentence asks how many pieces | BI | Call 99: asked the quantity nine times | keep |
| CM-9 | call_memory.py:102 | TOPICS["packaging_now"].asks | Her sentence asks whether they use packaging now | BI | Team question; repeated by prompts.py:1194 _ASKED_PACKAGING_NOW | keep (canonical) |
| CM-10 | call_memory.py:108 | TOPICS["supplier"].asks | Her sentence asks whose packaging they use | BI | Team question; repeated by prompts.py:1193 _ASKED_WHOSE | keep (canonical) |
| CM-11 | call_memory.py:112 | TOPICS["designs"].asks | Her sentence asks how many designs or flavours | BI | Team question; designs feed the per-design MOQ | keep |
| CM-12 | call_memory.py:116 | TOPICS["size"].asks | Her sentence asks the pouch size or fill weight | BI | Team question | keep |
| CM-13 | call_memory.py:122 | TOPICS["date"].asks | Her sentence asks when they need the pouches | BI | Team question | keep |
| CM-14 | call_memory.py:129 | ALSO["extras"] | Proof words that a note about add-ons, material or finish is real (foil, window, zip, matte, valve…) | BI | The finishes we offer, as a literal list, not read from the knowledge base; overlaps order_size.py:447 (zipper); also used as proof by message_reading.py:186 via _proved | keep (list is literal; KB has "Product details") |
| CM-15 | call_memory.py:132 | ALSO["situation"] | Proof words for their situation (launch, new brand, budget, AI design, festival) | CW | Very broad words ("start", "शुरू", "\bai\b"); no failure cited | keep (also used by MR proof) |
| CM-16 | call_memory.py:137 | _OFFERS["kit"] | Her sentence offers the sample kit (counted as asked) | BI | Kit offered once (KIT_ALREADY_OFFERED, prompts.py:806); overlaps session.py:694 _KIT_NAMED (kit_was_offered) | keep |
| CM-17 | call_memory.py:138 | _OFFERS["call_time"] | Her sentence asks when to call them | BI | Rule: never ask again | keep |
| CM-18 | call_memory.py:141 | _MONTHLY | Her question asks a monthly/yearly volume, so one_question replaces it with "how many now" | BI | "the team, 2026-11-30": never ask a monthly volume; overlaps order_size.py:126 _REGULAR (their side) | keep |
| CM-19 | call_memory.py:144 | _ASKS_WORD | Her sentence is a question or a request ("?", बताइए, please tell); otherwise no topic counts as asked | CW | Comment: "expert … बताएंगे" was once taken for a question and the reply lost the end of its sentence | keep |
| CM-20 | call_memory.py:145 | _NUMBER | The notes' "pieces" value has a number in it | DUP | Same pattern as order_size.py:161 _ONE and numbers.py:171 _SPOKEN_NUMBER_RX. This copy has no word-edge guard: checked, "अचार" matches here (the "चार" in it) but not in numbers.py:171 | merge with numbers._SPOKEN_NUMBER_RX |
| CM-21 | call_memory.py:161-168 | topics_asked tie-breaks | supplier drops company/packaging_now; designs drops design/pieces; design_when/kit/call_time drop date | CW | Each comment quotes one sentence ("किस company की packaging…", "कब तक sample चाहिए?") | keep |
| CM-22 | call_memory.py:163 | inline "ready है\|is your" | With design_when also asked, design counts only when the sentence asks "ready है / is your" | CW | One phrasing tie-break | keep |
| CM-23 | call_memory.py:169 | inline "कितन\|how many" | A sentence with a number that only repeats their number back is not a pieces question | CW | Comment "लगभग एक हज़ार pieces, सही है?" | keep |
| CM-24 | call_memory.py:188 | questions_for size-only rule | A team question that matches size plus other topics counts as size only | CW | Patches one team-question wording ("…हमारी team सही size चुनने में help करेगी") | keep |
| CM-25 | call_memory.py:237 | _SAYS_TOPIC["company"] | Their line is about the company name | BI | Rule: never ask again; same meaning as their side of prompts.py:1175-1176 | replace by MR after its evaluation |
| CM-26 | call_memory.py:238 | _SAYS_TOPIC["design"] | Their line mentions design at all | BI | Rule: never ask again; any "design" word counts (broad) | replace by MR after its evaluation |
| CM-27 | call_memory.py:239 | _SAYS_TOPIC["design_when"] | Their line has design + a time | BI | Rule: never ask again | replace by MR after its evaluation |
| CM-28 | call_memory.py:240 | _SAYS_TOPIC["packaging_now"] | Their line says what they pack in now (packets, envelopes, loose…) | CW | Comment: "अभी हम कागज़ के लिफ़ाफ़े में देते हैं" got the packaging question again; overlaps prompts.py:1196 _NOT_USING ("loose") | replace by MR after its evaluation |
| CM-29 | call_memory.py:247 | _SAYS_TOPIC["supplier"] | Their line names where they buy ("X से लेते") | BI | Rule: never ask again; the same meaning is in prompts.py:1197 and 1203 | replace by MR after its evaluation (and merge the prompts copies into it) |
| CM-30 | call_memory.py:248 | _SAYS_TOPIC["designs"] | Their line has a number + designs/flavours | BI | Per-design MOQ input; numbers stay with code by design | keep |
| CM-31 | call_memory.py:249 | _SAYS_TOPIC["size"] | Their line has number + unit (gram, ml, inch) or "size है/चाहिए" | BI | Numbers stay with code by design | keep |
| CM-32 | call_memory.py:250 | _SAYS_TOPIC["date"] (_TIME, 228) | Their line has a time (days, months, festivals, कल, urgent) | BI | Rule: never ask again; _TIME is also imported by pressing.py:28; overlaps order_size.py:122 _DEADLINE | keep (the date is not a number reading, but MR "facts" could cover it later) |
| CM-33 | call_memory.py:256 | _TELLS["product"] | "X के लिए pouch" / "बनाता हूँ" tells the product without being asked | CW | Added for unasked answers (comment 252-254); a long exclusion list of words | replace by MR after its evaluation |
| CM-34 | call_memory.py:258 | _TELLS["design"] | "file ready है" tells the design is ready | CW | Comment: "भिंडी और लोबिया… CorelDRAW फाइल ready है" got "आपका design ready है?" | replace by MR after its evaluation |
| CM-35 | call_memory.py:265 | _TELLS["date"] | A time + "चाहिए/need/delivery" tells the date | CW | Same comment block | replace by MR after its evaluation |
| CM-36 | call_memory.py:267 (+466) | _YES_NO | A plain हाँ/नहीं answers design and packaging_now; only "ready/not ready/yes/no" values are kept | BI | These are the team's two yes-or-no questions | keep (MR uses _proved too) |
| CM-37 | call_memory.py:268 | _ABOUT_A_CALL | A line about a call or a clock time is never the delivery date; it reopens call_time | CW | Notes prompt: "When our team should call them is never the date"; overlaps endings.py:379 _A_TIME, session.py:209 _SAYS_A_TIME | keep |
| CM-38 | call_memory.py:269 | _SAYS_UNSURE | Their line proves "unsure" (पता नहीं, not decided, बाद में, a bare नहीं) | BI | Rule: never ask again; call 99 notes made up "unsure" topics (docstring 8-9); overlaps prompts.py:1196 | replace by MR after its evaluation |
| CM-39 | call_memory.py:274 | _NO_COMPANY | They buy from no company in particular (local, market, online), so there is no supplier to ask | CW | Comment "call them what she may, she asked again"; also used by prompts.supplier_name_note via no_fixed_company | replace by MR after its evaluation |
| CM-40 | call_memory.py:283 | _INTRODUCES | They say who they are ("X से बोल रहा हूँ", "I'm Meera from…") | SC | Feeds introduces() → prompts.company_name_note (never say their company name) and plan (don't ask it again) | keep (safety hook); detection could move to MR |
| CM-41 | call_memory.py:299 | _SHOP_ANSWERS | "Rathore Namkeen, Ratlam बोल रहा हूँ" style intro: 2+ name words before the city | CW | Comment: the notes AI took "Namkeen" for the product | replace by MR after its evaluation |
| CM-42 | call_memory.py:303 | _NAMES_BUSINESS | A name followed by a business word (Foods, Traders, भंडार…) | CW | Comment: the notes AI missed it in one call; overlaps prompts.py:42 _COMPANY_WORDS | replace by MR after its evaluation |
| CM-43 | call_memory.py:311 | _STATES_NAME | "मेरा … brand है Snuffle Jar", "my brand is X" | CW | Comment: the notes AI missed "Snuffle Jar" and she asked again two lines later | replace by MR after its evaluation |
| CM-44 | call_memory.py:326 | _HAS_DESIGN | A "yes"-kind line still proves the design topic when it says मेरे पास / ready / I have | CW | Proof helper for _proved | keep |
| CM-45 | call_memory.py:327 | _JUST_WORDS | Words that are no product or company name (हाँ, pouch, company…) | CW | Stops generic AI values counting as a name or product. "company" is listed twice (34 entries, 33 unique) | keep (remove the duplicate entry) |
| CM-46 | call_memory.py:339 | DAY_RELATIVE | Dates from an earlier call ("next week") are asked again, not carried over | BI | Roadmap D2; also used by call_state.py:246 | keep |
| CM-47 | call_memory.py:380 | NEVER_SHOWN | Company and supplier values are never shown in her notes | SC | Never say the customer's company name (comment: she confirmed the name out loud) | keep |
| CM-48 | call_memory.py:408 | request_settings(800, 0) | Notes request: at most 800 tokens, temperature 0 | PERF | Cost and stable output; literal | keep |
| CM-49 | call_memory.py:417, 420-423 | _plain + _copied | An AI value counts only if at least half its words are in the customer's line (nukta and ।  removed) | unclear | Checks the AI's notes (call 99); no class fits. Also used by line_reader.py and message_reading.py | keep |
| CM-50 | call_memory.py:365 | MAX_VALUE = 70 | Notes values are cut to 70 chars; a longer line is shown as "answered", not quoted | PERF | Keeps her notes short; also used by line_reader.py:149 and message_reading.py:184 | keep |
| CM-51 | call_memory.py:524 | _BRAND | Capitalised 2+ word names in the company note are kept to remove from her reply | SC | Never say their company name; also used by line_reader.py:155 | keep |
| CM-52 | call_memory.py:525 | _POSTPOSITION | After a removed name: "आपके brand" if a postposition follows, else "आपका brand" | SC | Grammar for without_name | keep |
| CM-53 | call_memory.py:526 | _CONFIRMS | A "…सही है? / right?" question about the name is dropped whole | SC | Never say their company name | keep |
| CM-54 | call_memory.py:534 | without_name rx | Matches the company name in her sentence | SC | Practice calls: "Snuffle Jar के लिए…" three times | keep |
| CM-55 | call_memory.py:537, 538, 539, 541, 544, 547, 548 | without_name rewrites (inline) | Hindi or English check, "नाम X" removal, a sentence that is only the name is dropped, "X के लिए / X जी" removal, "your brand('s)" | SC | Never say their company name | keep |
| CM-56 | call_memory.py:580 | _CHANGES (6 regexes from one dict) | Their line changes design/type/quantity/designs/size/date, so the topic reopens | CW | Word lists for "बदल / बढ़ा / change"; corrections are an MR intent | replace by MR after its evaluation |
| CM-57 | call_memory.py:585 | _KIT | Their line mentions a sample or kit, so the kit topic reopens | DUP | Same regex as sales_profile.py:62 _KIT; pressing.py:166 _KIT adds "199"; overlaps session.py:193 _KIT_WORDS | merge with pressing._KIT |
| CM-58 | call_memory.py:634, 674 | names_drug check in plan | An illegal-drug product is never settled or carried over from an earlier call | SC | Team rule: refuse drugs by code (refused.py owns the words) | keep |
| CM-59 | call_memory.py:638-646, 665-666, 692-695 | plan flow rules | design "ready" → don't ask when; packaging "no" → no supplier question; supplier told → packaging_now settled; ask "when" only after "not ready" | BI | The team's question flow | keep |
| CM-60 | call_memory.py:667-671 | items > 1 → designs | Two or more products named means as many designs (unless they say otherwise) | CW | A guess she says out loud so they can correct it (understood_note) | keep |
| CM-61 | call_memory.py:713 | best_kind split + ≥3 words | A line that answers and asks: a 3+ word "full" clause counts as the answer | CW | Docstring: "Saturday तक हो जाएगा, sample kit मिल सकता है क्या?" | keep |
| CM-62 | call_memory.py:726 | _NEEDS_POUCHES | "…pouch चाहिए" right before one number marks it as the quantity | CW | Docstring: "250 gram का pouch चाहिए चालीस हज़ार"; numbers stay with code by design | keep |
| CM-63 | call_memory.py:728 | SURELY_PIECES = 1000 | That number counts as pieces only if ≥ 1000 | CW | Literal, not linked to the knowledge base MOQ (equal to it by chance) | keep (literal) |
| CM-64 | call_memory.py:819-820 | spoken_question split + ≤18 words | Team question cut at "(" or the first "?", used only if ≤18 words, else the built-in wording | CW | Docstring: her notes mixed two wordings | keep |
| CM-65 | call_memory.py:827 | _PLAIN_WORDS | Words of a plain topic question; more than 1 other word → not swapped for the team's recorded wording | CW | Serves steady_voice calm takes (voice tone fix); a set comprehension the counter did not list | keep |
| CM-66 | call_memory.py:838 | _ALL_OF_THEM | "दोनों/सभी के लिए…" keeps her own question, not the team's | CW | Comment example | keep |
| CM-67 | call_memory.py:847 | team_question inline | Only a Hindi (Devanagari) sentence ending in "?" with exactly one topic is swapped | CW | Calm takes exist only for the Hindi team questions | keep |
| CM-68 | call_memory.py:906 | _OPENER | Her opening reaction (अच्छा, जी, ठीक है, sure…) is kept when the rest of her sentence is dropped | CW | Used by without_name, team_question, one_question; overlaps session.py:1047 _NO_ACK_BEFORE | keep |
| CM-69 | call_memory.py:908 | _CANT_HEAR | Her sentence says she couldn't hear (आवाज़ साफ़ नहीं, फिर से बोलिए, repeat) | CW | Allows a third ask (one_question 928); used by session.py:1520 and review/listening.py:58. Overlaps session.py:149 _SAY_AGAIN and line_talk.py:51 _CANT_HEAR (those check the customer's words, not hers) | keep |
| CM-70 | call_memory.py:153, 717, 744, 799, 804 | lru_cache(maxsize=4096) ×5 | Caches readings of the same sentence | PERF | The whole call is read again every turn | keep |

Counter sites → rows: 45 literal compiled = CM-3..13 (11), 14-15 (2), 16-17 (2), 18, 19, 25-29 + 30-31 (7: lines 237-240, 247-249), 33-35 (3), 37, 38, 39, 40, 41, 42, 43, 44, 51, 52, 53, 54, 56 (580), 57, 62, 66, 68, 69. 2 variable-built = CM-20 (145) and CM-32 (250). 15 inline = 163 CM-22, 169 CM-23, 417 CM-49, 537/538/539/541/544/547/548 CM-55, 713 CM-61, 819 CM-64, 847 CM-67, and 801 + 940 (not a decision, below). 9 collections = TOPICS / ALSO / _OFFERS / _SAYS_TOPIC / _TELLS (containers, one row per entry), _YES_NO CM-36, _JUST_WORDS CM-45, DAY_RELATIVE CM-46, NEVER_SHOWN CM-47. Not counted by the counter: _PLAIN_WORDS (CM-65) and _CHANGES' inner dict (581).

Not a decision (call_memory): TOPICS[*].hindi/.english and .label/.meaning (question and label text), ALSO labels and meanings, PROMPT (notes request text), build_request JSON schema enum ("told"/"unsure"/"none"), _label's kit/call_time label dict (901), memory_note text, inline 801 (_sentences splitter) and 940 (closing punctuation), _clean, _rx. Fragments that only build the regexes above: _DEV, _B, _E, _COMPANY, _HOW_MANY, _PIECES, _VARIANTS, _UNIT, _TIME, _NAME_WORD, _NOT_THEIRS, _CHANGE.

### line_reader.py

Counts line: `items: 10 | business_invariant 0 | safety_compliance 1 | performance 7 | conversation_workaround 1 | legacy 0 | duplicate 0 | unclear 1 | DEAD 0`

| id | file:line | name | what it decides (one line) | class | evidence | recommendation |
|---|---|---|---|---|---|---|
| LR-1 | line_reader.py:42 | TIMEOUT_SEC = 4.0 | request gives up after 4 s (session waits at most READ_MAX_SEC = 2.0) | performance | comment l.42 | keep |
| LR-2 | line_reader.py:43 | MIN_WORDS = 8 | lines of 8+ words are read by the AI before she answers | performance | "about one real line in eight" (docstring) | keep |
| LR-3 | line_reader.py:44 (+79) | MAX_WORDS_LIST = 7, lower bound 2 | a 2-7 word list is read while the product is unknown | performance | "मिर्ची, हल्दी और धनिया powder" | keep |
| LR-4 | line_reader.py:70 | _JOINS | "और/and/comma" marks a short list worth reading | performance | worth_reading gate | keep |
| LR-5 | line_reader.py:76 | worth_reading: kind != "full" | only "full" lines are ever read | performance | literal-text if | keep |
| LR-6 | line_reader.py:45 | MAX_PRODUCTS = 6 | more than 6 products -> none kept (a whole range) | unclear | heuristic cap, no evidence for 6; also products_said l.163 | keep |
| LR-7 | line_reader.py:46 | MAX_MESSAGES = 6 | only the last 6 messages are sent | performance | build_request l.85 | keep |
| LR-8 | line_reader.py:93 | request_settings(300, 0) | max 300 tokens, temperature 0 | performance | literal | keep |
| LR-9 | line_reader.py:102 | _in_the_message: prefix >= 3 | a product word matches a 3+ letter prefix ("मिर्च"/"मिर्ची") | conversation_workaround | literal 3; spelling-variant patch | keep |
| LR-10 | line_reader.py:116,151 | names_drug filter | drug products/product facts from the AI are dropped | safety_compliance | drugs rule; same as message_reading.py:187 | keep |

not a decision (line_reader): WANTS (schema enum, exact copy of message_reading.WANTS:46), PROMPT, _words splitter (67). Trust gates without literals: product and wants words must be in the message; failure -> word patterns decide.

### message_reading.py

Counts line: `items: 7 | business_invariant 1 | safety_compliance 1 | performance 4 | conversation_workaround 0 | legacy 0 | duplicate 0 | unclear 1 | DEAD 0`

| id | file:line | name | what it decides (one line) | class | evidence | recommendation |
|---|---|---|---|---|---|---|
| MR-1 | message_reading.py:39 | TIMEOUT_SEC = 4.0 | no answer in 4 s -> reading dropped (None) | performance | read() l.217; shadow only | keep |
| MR-2 | message_reading.py:40 | MAX_MESSAGES = 8 | only the last 8 messages are sent | performance | build_request l.123 (cost/latency) | keep |
| MR-3 | message_reading.py:41 | MAX_QUOTE = 120 | quotes/proofs cut to 120 chars before the in-message check | unclear | a size cap; no evidence for 120 | keep |
| MR-4 | message_reading.py:47 | NUMBER_TOPICS | pieces/designs/size facts from the AI are always dropped | business_invariant | project fact: numbers are read by code (order_size), never by an AI | keep |
| MR-5 | message_reading.py:143 | request_settings(400, 0) | max 400 output tokens, temperature 0 | performance | literal | keep |
| MR-6 | message_reading.py:187 | product fact + names_drug | a product fact naming a drug is dropped | safety_compliance | drugs rule; same check line_reader.py:151 (both call refused.names_drug) | keep |
| MR-7 | message_reading.py:274 | _MAY_BE_HEARING | with only READING_CANT_HEAR on, only lines that may be about hearing are read | performance | config.py comment "broad pre-check keeps the cost"; session.py:2730; overlaps session._CAN_YOU_HEAR:1286 (other purpose) | keep |

not a decision (message_reading): INTENTS, QUESTION_TOPICS, QUESTION_KINDS, WANTS (exact copy of line_reader.WANTS), EXPERT_TOPICS (topic map, see QL-6), DECISIONS (switch names, used only in tools/message_reading_eval.py), PROMPT, _norm (73). Trust gates without literals: quote, proof, wants_words and cant_hear_words must be in the message; corrects must be an earlier id with intent "correction"; unknown wants -> "talk".

### question_ledger.py

Counts line: `items: 6 | business_invariant 0 | safety_compliance 0 | performance 1 | conversation_workaround 3 | legacy 0 | duplicate 1 | unclear 1 | DEAD 1 (LEDGER_VERSION, not a decision, not counted in items)`

| id | file:line | name | what it decides (one line) | class | evidence | recommendation |
|---|---|---|---|---|---|---|
| QL-1 | question_ledger.py:34 | LOST | line outcomes that leave a question open as "lost" | unclear | internal codes, a hand-kept subset of session.LINE_DISPOSITIONS:301 (all 8 present there); not about customer words | keep |
| QL-2 | question_ledger.py:35 | MAX_KEPT = 100 | at most 100 ledger entries saved | performance | to_dicts storage cap | keep |
| QL-3 | question_ledger.py:44 | _CLARIFY | "मतलब?", "what do you mean" = a clarify question | conversation_workaround | call 101 "मतलब" as filler (comment l.43); overlaps order_size._ABOUT_TYPE:455; reading decides when present | replace by the message reading after its evaluation |
| QL-4 | question_ledger.py:47 | _CORRECTS | "नहीं, मैं X के लिए नहीं पूछ रहा", "I meant" supersedes the newest question | conversation_workaround | one family of phrasings; reading's "correction" intent replaces it (build l.151) | replace by the message reading after its evaluation |
| QL-5 | question_ledger.py:50 | _STILL_WAITING | "answer my question" reopens the newest answered one | conversation_workaround | phrasing list; no other place found | replace by the message reading after its evaluation |
| QL-6 | question_ledger.py:96 | EXPERT_TOPICS | a reading's topic rate/date/send makes the question "expert", whatever kind it gave | duplicate | same set as message_reading.EXPERT_TOPICS:48 and pressing RATE/DATE/SEND:32 | merge with message_reading.EXPERT_TOPICS (message_reading.py:48) |

not a decision (question_ledger): KINDS, STATUSES (enums); LEDGER_VERSION (DEAD: 0 refs in app, tools, tests, frontend); _same normaliser (113); sentence split (121).

### ask_reader.py

Counts line: `items: 3 | business_invariant 0 | safety_compliance 0 | performance 3 | conversation_workaround 0 | legacy 0 | duplicate 0 | unclear 0 | DEAD 0`

| id | file:line | name | what it decides (one line) | class | evidence | recommendation |
|---|---|---|---|---|---|---|
| AR-1 | ask_reader.py:21 | TIMEOUT_SEC = 1.8 | no answer in 1.8 s -> the patterns decide | performance | ask() l.75; blocks her reply | keep |
| AR-2 | ask_reader.py:22 | MAX_MESSAGES = 40 | last 40 messages sent | performance | build_request l.39 | keep |
| AR-3 | ask_reader.py:46 | request_settings(20 + 15*n, 0) | token budget per line read | performance | literal | keep |

not a decision (ask_reader): PROMPT, schema enum [RATE, DATE, SEND]. Trust gate without literals: an AI answer only counts for what pressing.may_ask allowed for that line (l.64); one malformed number -> whole answer unusable.

### end_reader.py

Counts line: `items: 4 | business_invariant 1 | safety_compliance 0 | performance 3 | conversation_workaround 0 | legacy 0 | duplicate 0 | unclear 0 | DEAD 0`

| id | file:line | name | what it decides (one line) | class | evidence | recommendation |
|---|---|---|---|---|---|---|
| ER-1 | end_reader.py:20 | TIMEOUT_SEC = 1.8 | no answer in 1.8 s -> the call goes on | performance | ask() l.58 | keep |
| ER-2 | end_reader.py:21 | MAX_MESSAGES = 10 | last 10 messages sent | performance | build_request l.33 | keep |
| ER-3 | end_reader.py:36 | request_settings(15, 0) | 15 tokens, temperature 0 | performance | literal | keep |
| ER-4 | end_reader.py:59,62,63 | failure / unknown -> False | any failure or unclear answer means "don't end" | business_invariant | team rule: only the customer ends a call (docstring) | keep |

not a decision (end_reader): PROMPT, schema enum yes/no.

### order_reader.py

items: 3 | business_invariant 1 | safety_compliance 0 | performance 2 | conversation_workaround 0 | legacy 0 | duplicate 0 | unclear 0 | DEAD 0

| id | file:line | name | what it decides (one line) | class | evidence | recommendation |
|---|---|---|---|---|---|---|
| OR-1 | order_reader.py:26 | TIMEOUT_SEC = 1.8 | after 1.8 s the patterns decide alone | performance | customer is waiting; median 0.8 s measured 2026-11-30 | keep |
| OR-2 | order_reader.py:27 | MAX_MESSAGES = 14 | only the last 14 lines go to the AI | performance | cost/latency; request_settings(30, 0) caps the answer too | keep |
| OR-3 | order_reader.py:28 | TYPES | the AI may only answer sachet / spout / special shape / center seal / other / undecided / none | business_invariant | LITERAL copy of the KB "types with their own minimum" list (knowledge.special_types); PROMPT L48 puts standup, 3-side, quad, zipper, vacuum, flat bottom in "other". combine() (order_size.py:331) turns "other" into types {"other"}, which overrides types_named, and session.py:729 checks `order.types & names`: if the team adds e.g. quad seal to the KB list, a checked line (<=1,000 pieces) loses its own-minimum rule | move number to knowledge base/settings (build the enum from knowledge.special_types) |

Not a decision (order_reader): PROMPT (AI instructions; contains literal example "हमारा minimum एक हज़ार है" and the type split, see OR-3); _LETTERS "ABCDEF" (answer enum, at most 6 numbers offered); json schema in build_request.

### order_size.py

items: 60 | business_invariant 10 | safety_compliance 0 | performance 2 | conversation_workaround 43 | legacy 0 | duplicate 5 | unclear 0 | DEAD 0

| id | file:line | name | what it decides (one line) | class | evidence | recommendation |
|---|---|---|---|---|---|---|
| OS-1 | order_size.py:28 | SMALLEST_PLAIN = 50 | below 50 a number is an order only with "piece" + need/only words | conversation_workaround | literal 50; comment: "एक pouch", "दो pouch", "5 हज़ार" heard as "पाँच" | keep |
| OS-2 | order_size.py:69 | _UNIT | a number followed by pieces/pouches/quantity (up to 5 words between) counts as pieces | business_invariant | core of reading an order size by code; overlaps pressing._PIECE (pressing.py:65) | keep |
| OS-3 | order_size.py:72 | _MEASURE | a number followed by grams, days, rupees, designs, sizes etc. is not pieces | business_invariant | the "what does this number count" table; overlaps reply_guard units (reply_guard.py:139-143), call_memory._UNIT (call_memory.py:235) | keep |
| OS-4 | order_size.py:82 | _OPEN_END | "1000 से कम", "or more", "+" after a number: not an order | conversation_workaround | phrasing list | keep |
| OS-5 | order_size.py:83 | _QTY_BEFORE | "quantity ..." right before a bare number makes it an order | conversation_workaround | phrasing cue | keep |
| OS-6 | order_size.py:84 | _ABOUT | "लगभग/around" before a number (with pouch words) makes it an order | conversation_workaround | phrasing cue | keep |
| OS-7 | order_size.py:85 | _ABOUT_AFTER | "के करीब / or so" after a number, same use | conversation_workaround | phrasing cue | keep |
| OS-8 | order_size.py:86 | _LESS_MORE | "less than / under / कुछ / ₹" before a number: not an order | conversation_workaround | phrasing cue | keep |
| OS-9 | order_size.py:89 | _TOO_MUCH | "1000 तो ज़्यादा है": a number they turn down | conversation_workaround | docstring example; same job in order_reader PROMPT ("a number they turn down") | keep |
| OS-10 | order_size.py:93 | _NOT_THIS | "1000 नहीं", "don't need": number turned down | conversation_workaround | phrasing list with verb exceptions ("नहीं हो?") | keep |
| OS-11 | order_size.py:96 | _NOT_BEFORE | "not / don't need" right before a number | conversation_workaround | overlaps OS-57 (order_size.py:463) | merge with OS-57 |
| OS-12 | order_size.py:97 | _OUR_MINIMUM | "minimum (is) ..." before a number: it is our MOQ repeated | conversation_workaround | overlaps session._MINIMUM (session.py:591), OS-39 | keep |
| OS-13 | order_size.py:98 | _IT_IS | with OS-12: "minimum 1000 है?" restates ours | conversation_workaround | phrasing cue | keep |
| OS-14 | order_size.py:100 | _NEED_NEXT | "600 चाहिए / बनवा दो" right after a bare number makes it an order | conversation_workaround | docstring: "मुझे 600 चाहिए" | keep |
| OS-15 | order_size.py:104 | _NEED | the sentence asks for pouches (चाहिए, order, need, trial...) | conversation_workaround | long verb list | keep |
| OS-16 | order_size.py:111 | _ONLY | "सिर्फ़ / only / just" lets a small or unit number count | conversation_workaround | "5 piece ही कर दो" comment | keep |
| OS-17 | order_size.py:112 | _PRICE | the sentence asks a price | duplicate | same meaning as session._PRICE_WORDS / _PRICE_PHRASES (session.py:157-159) | merge with session._PRICE_WORDS |
| OS-18 | order_size.py:114 | _CAN_NEXT | "minimum 500 हो सकता?" makes 500 an order | conversation_workaround | phrasing cue | keep |
| OS-19 | order_size.py:116 | _PAYS | pay/दूं/shipping words: a bare number is money | conversation_workaround | comment cites call 97 ("199 आपको दूं तो?") | keep |
| OS-20 | order_size.py:117 | _ASKS_WHY | a clause asking "why" has no order | duplicate | same word set as session._WHY (session.py:592) | merge with session._WHY |
| OS-21 | order_size.py:118 | _POUCH_WORD | the line names pouches at all (wants_pouches) | conversation_workaround | used with OS-15 | keep |
| OS-22 | order_size.py:119 | _LOOK | "देख / दिखा / to see": small number is not an order | conversation_workaround | phrasing cue | keep |
| OS-23 | order_size.py:122 | _DEADLINE | "दो हफ़्ते में", "next month" removed before reading | conversation_workaround | phrasing list | keep |
| OS-24 | order_size.py:126 | _REGULAR | per month/day/year volume: never an order (also says_regular_volume) | duplicate | same meaning as call_memory._MONTHLY (call_memory.py:141, narrower: month/year only); docstring "हर महीने 300 pouches" | merge with call_memory._MONTHLY |
| OS-25 | order_size.py:130 | _HABIT | past or current buying/use ("लेते हैं", "बनवाए थे", "we use") | conversation_workaround | long verb-form list | keep |
| OS-26 | order_size.py:141 | _IT_IS_SO | "होता है / आता है": describes, not orders | conversation_workaround | phrasing cue | keep |
| OS-27 | order_size.py:143 | _WHICH | "जिसमें / जो" before a type: the pouch they want | conversation_workaround | comment example | keep |
| OS-28 | order_size.py:144 | _THE_OLD_ONE | "अभी / पहले / current": the type they use now | conversation_workaround | phrasing cue | keep |
| OS-29 | order_size.py:145 | _PACK | box, roll, sample, kit, machine, per-minute sentences: no order | conversation_workaround | overlaps kit words (shipping_price._TOPIC, session._SAMPLE session.py:1432) | keep |
| OS-30 | order_size.py:149 | _WE_SAID | "आपने कहा", other companies/suppliers: not their number | conversation_workaround | phrasing list | keep |
| OS-31 | order_size.py:154 | _DROPPED | "सोचा था / रहने दो / cancel": plan dropped | conversation_workaround | overlaps OS-55 (रहने दो, cancel at order_size.py:460) | keep |
| OS-32 | order_size.py:156 | _CLAUSES | where one clause ends (। ? , but, लेकिन, क्योंकि...) | duplicate | same meaning as line_talk._CLAUSES (line_talk.py:145), different word sets | merge with line_talk._CLAUSES |
| OS-33 | order_size.py:158 | _LISTED | "500, 600" is a range, not two sentences | conversation_workaround | comment | keep |
| OS-34 | order_size.py:160 | _RANGE | reads a number or range ("10 से 15 हज़ार") | business_invariant | code reads numbers by design | keep |
| OS-35 | order_size.py:161 | _ONE | any spoken number (gate + _values) | business_invariant | built from numbers.SPOKEN_NUMBER (reuse) | keep |
| OS-36 | order_size.py:167 | _ASKS_PIECES | Heer's last question asked how many pieces | conversation_workaround | phrasing list of her questions | keep |
| OS-37 | order_size.py:173 | _ABOUT_THE_PAST | her question was about a past order/supplier | conversation_workaround | "पिछली बार कितने pouch बनवाए थे?" | keep |
| OS-38 | order_size.py:174 | _ASKS_OTHER_NUMBER | her question asked size, grams, designs, when | conversation_workaround | phrasing list | keep |
| OS-39 | order_size.py:178 | _STATES_MINIMUM | Heer just said our minimum (then a bare number can be their order) | business_invariant | LITERAL "एक हज़ार / 1,000 pieces / one thousand pieces"; MOQ is in KB (knowledge.moq_rule, knowledge.py:188). Same literal in reply_guard.py:67 and session.py:600,736 | move number to knowledge base/settings |
| OS-40 | order_size.py:206 | _BARE_UNIT | a bare "हज़ार/सौ" after an unknown word is not read | conversation_workaround | comment: Marathi "पंधरा हजार" would read as 1,000 | keep |
| OS-41 | order_size.py:207 | _MAY_COME_FIRST | words allowed before a bare "हज़ार" (word list, ~120 words) | conversation_workaround | used only by _unknown_number (L218); not in counter (frozenset) | keep |
| OS-42 | order_size.py:222 | _ASKS_SIZE | her question asked the pack size, so their number is a size | conversation_workaround | comment example | keep |
| OS-43 | order_size.py:251, :307 | max(values) >= 10_000_000 | 8+ digits is a phone number, not an order | duplicate | same meaning as numbers.LONG_DIGITS (numbers.py:22, 8+ digits); literal twice | merge with numbers.LONG_DIGITS |
| OS-44 | order_size.py:277 | len(clause.split()) <= 5 | after our minimum, a short clause with a bare number is their order | conversation_workaround | literal 5 | keep |
| OS-45 | order_size.py:293 | LARGEST_CHECKED = 1000 | only lines with a number <= 1,000 get the paid order_reader check (worth_checking, session.py:2444/2458) | performance | LITERAL 1000 = KB MOQ and "1,000 pieces or fewer" (knowledge.py:201-206); comment "our rules are about 1,000 pieces or fewer". If the team raises the MOQ in KB, numbers above 1,000 lose the AI check | move number to knowledge base/settings |
| OS-46 | order_size.py:339 | _DESIGNS | how many designs/flavours they named | business_invariant | MOQ is per design (KB "1,000 pieces per design") | keep |
| OS-47 | order_size.py:341 | _EACH | "each / per design / हर design": quantity is per design | business_invariant | per-design MOQ split (per_design) | keep |
| OS-48 | order_size.py:344 | _TOTAL | "total / कुल / मिलाकर": quantity is split over designs | business_invariant | per_design divides | keep |
| OS-49 | order_size.py:373 | _SAID_AS_THEIRS | her "आपके 500 pieces" is replaced by their real quantity | conversation_workaround | comment cites practice calls 2026-11-30 | keep |
| OS-50 | order_size.py:375 | _FOR_PIECES | "500 pieces के लिए" in her sentence, same fix | conversation_workaround | same practice calls | keep |
| OS-51 | order_size.py:376 | _WEIGHT | a weight in her sentence that isn't theirs is swapped for theirs | conversation_workaround | "तीन सौ ग्राम" to a customer of 200 (2026-11-30) | keep |
| OS-52 | order_size.py:408 | "दोनों\|तीनों\|चारों" | their number covers all designs, so a multiple is fine | conversation_workaround | literal-text if in right_numbers | keep |
| OS-53 | order_size.py:427 (+:453 _TYPES) | _TYPE_WORDS | which pouch type the words name (11 types, everyday words "टोंटी वाला") | business_invariant | what we make; which types have own MOQ comes from KB (knowledge.special_types, knowledge.py:206, via types_named). Same everyday words also given to the AI as text (prompts.py:378); hearing._CLEAR (hearing.py:44) fixes misheard names | keep |
| OS-54 | order_size.py:455 | _ABOUT_TYPE | a question about what a type is does not want it | conversation_workaround | question detection by words | replace by the message reading after its evaluation |
| OS-55 | order_size.py:457 | _NOT_TYPE | type turned down after it ("नहीं चाहिए", "की जगह", cancel) | conversation_workaround | overlaps OS-31 | keep |
| OS-56 | order_size.py:462 | _SWITCH | "switch to X": earlier wanted types dropped | conversation_workaround | comment "quad seal bags burst ... switch to center seal" | keep |
| OS-57 | order_size.py:463 | _NOT_TYPE_BEFORE | "not / instead of / without" before a type | conversation_workaround | overlaps OS-11 (same negation words) | merge with OS-11 |
| OS-58 | order_size.py:492-495 | types_named discards | with two types, zipper is a feature; spout beats standup | business_invariant | product taxonomy as literal-text ifs | keep |
| OS-59 | order_size.py:512 | _SUGGESTS | Heer recommended a type (it becomes the type when they chose none) | conversation_workaround | phrasing list (best, suit, recommend...) | keep |
| OS-60 | order_size.py:228,296,347,466,488,499,505,516 | lru_cache (maxsize 1024/4096) | cache readings, a whole call is re-read every turn | performance | docstring "pure ... and cached" | keep |

Not a decision (order_size): NamedTuples NumberSaid / OrderRead / Pieces / OrderSoFar; combine() kind map {"none","undecided"} (schema); fragments _DEV, _B, _E, _PIECE, _POUCH, _BREAKS, _BETWEEN, _JOIN, _NOT_PIECES, _WITH, _NOT_A_POUCH; mechanical splitters/tokenisers (counter "inline"): L183 last-question finder, L191, L217, L351, L381, L400, L405 split/word regexes; _values scale (100_000/1000/100) is number arithmetic.

### pressing.py

Counts line: `items: 32 | business_invariant 10 | safety_compliance 0 | performance 4 | conversation_workaround 15 | legacy 0 | duplicate 3 | unclear 0 | DEAD 0`

| id | file:line | name | what it decides (one line) | class | evidence | recommendation |
|---|---|---|---|---|---|---|
| PRS-1 | pressing.py:34 | CLOSE_AT = 3 | the third ask for rate/date/send gets the closing message | business_invariant | user's rule 2026-12-01 (docstring); literal; also review/listening.py:53 | move number to knowledge base/settings |
| PRS-2 | pressing.py:67 | _RATE | the line plainly asks for our rate | business_invariant | rate is expert-only (3-ask rule); first versions found 106 of 205 unseen asks (comment l.198) | replace by the message reading after its evaluation |
| PRS-3 | pressing.py:93 | _NOT_RATE | GST, MOQ, discount, "rate ठीक है", supplier's rate are not a rate ask | conversation_workaround | exception list (comment l.91) | replace by the message reading after its evaluation |
| PRS-4 | pressing.py:113 | _DATE | the line asks for a delivery date | business_invariant | date is expert-only (3-ask rule) | replace by the message reading after its evaluation |
| PRS-5 | pressing.py:137 | _NOT_DATE | a call, a quote, their design, shelf life, printed date are not a date ask | conversation_workaround | exception list (comment l.136) | replace by the message reading after its evaluation |
| PRS-6 | pressing.py:148 | _SEND | the line asks for our number / where to send the design | business_invariant | send is expert-only (3-ask rule) | replace by the message reading after its evaluation |
| PRS-7 | pressing.py:163 | _NOT_SEND | their own number, where we got it, delete, wrong number are not a send ask | conversation_workaround | exception list (comment l.162) | replace by the message reading after its evaluation |
| PRS-8 | pressing.py:166 | _KIT | the line is about the sample kit (incl. "199") | duplicate | same words as call_memory._KIT:585 and sales_profile._KIT:62, also session._SAMPLE:1432; pressing adds word-bounded kit + 199 | merge with call_memory._KIT (call_memory.py:585) |
| PRS-9 | pressing.py:167 | _NOT_KIT | "sample नहीं चाहिए, main pouch का rate" is still a rate ask | conversation_workaround | comment l.167 | keep |
| PRS-10 | pressing.py:168 | _OF_POUCHES | pouches/pieces named = not only the kit | conversation_workaround | asked_for kit test l.193 | keep |
| PRS-11 | pressing.py:169 | KIT_WORDS = 7 | a kit word up to 7 words before a match makes it about the kit | conversation_workaround | literal; "sample kit मिले तो देख लूँ? कीमत क्या होगी?" | keep |
| PRS-12 | pressing.py:175-179 | _found windows | exception searched in 4 words after, 2 words before (send) or the clause before | conversation_workaround | literal window sizes, no cited call | keep |
| PRS-13 | pressing.py:202 | _MAYBE (rate/date/send) | lines that may ask in unknown words go to ask_reader | performance | gate for the AI (to_read); "about once in twelve real calls" (ask_reader docstring) | keep |
| PRS-14 | pressing.py:207 | _ASKS | the line looks like it asks anything (gate before _MAYBE) | performance | may_ask l.215; overlaps line_talk._ASKS:128, session.asks_for_info | keep |
| PRS-15 | pressing.py:260 | MAX_TO_READ = 8 | at most 8 lines sent to ask_reader | performance | literal cap on request size | keep |
| PRS-16 | pressing.py:238 | _CLOSED | her closing message was said (also when cut off) | business_invariant | user's closing rule; text-coupled to CLOSING (l.221) | keep |
| PRS-17 | pressing.py:239 | _SHORT | her short reply was said | business_invariant | user's rule; text-coupled to SHORT (l.227) | keep |
| PRS-18 | pressing.py:342 | step: shorts >= 2 / last_short | after the closing, a further repeat gets the goodbye and she ends the call | business_invariant | user's rule 2026-12-01; the only end not wanted by the customer (docstring l.11-12); literal 2 | move number to knowledge base/settings |
| PRS-19 | pressing.py:310 | look: kit-charge override | "कितने का है?" right after she talked about the kit is not a rate ask | conversation_workaround | comment l.311 | keep |
| PRS-20 | pressing.py:347 | _PRESSING_WORDS (342 words) | words that only press her on (nothing new to answer) | conversation_workaround | rest_of / says_more; one big list | replace by the message reading after its evaluation |
| PRS-21 | pressing.py:359 | _TOO_MANY | "इतने सवाल क्यों", "stop asking": none of her questions | conversation_workaround | tired_of_questions -> session.py:2335,3906; overlaps prompts._TOLD_YOU:949 ("keep asking", "how many times will you ask") | replace by the message reading after its evaluation |
| PRS-22 | pressing.py:361 | _ASKING_AGAIN | "बार बार / फिर से ... पूछ", "keep asking" | duplicate | same meaning as prompts._TOLD_YOU:949 branches "(बार[- ]बार\|फिर से)...पूछ" and "keep (on )?asking"; docstring l.365 itself says that is says_already_told | merge with prompts._TOLD_YOU (prompts.py:949) |
| PRS-23 | pressing.py:374 | _COVERED | any price/delivery part counts as the repeated ask | conversation_workaround | "उस size का कितना rate बताया था?" (comment) | keep |
| PRS-24 | pressing.py:391 | _A_NUMBER | a new number means the line says something new | conversation_workaround | says_more -> step new=True | keep |
| PRS-25 | pressing.py:398 | says_more: >= 2 fresh words | two new non-pressing words = something new | conversation_workaround | literal 2 | keep |
| PRS-26 | pressing.py:402 | _WHAT_YOU_NEED | "आपको और क्या details चाहिए?" reopens her questions after the closing | conversation_workaround | look on_again l.318 | keep |
| PRS-27 | pressing.py:415 | _HANDS_OVER | her sentence leaves something to our expert/team | business_invariant | nothing said twice; "our expert will" not added again (docstring l.14); session.py:1497-1499 | keep |
| PRS-28 | pressing.py:418 | _ABOUT | which of rate/date/send her hand-over is about | business_invariant | hands_over; same rule as PRS-27 | keep |
| PRS-29 | pressing.py:423 | _TOUCHES | their line touches the topic, so her hand-over stays | conversation_workaround | said_before l.465; broad word lists | keep |
| PRS-30 | pressing.py:438 | _WILL | her sentence promises (future tense / will / can) | duplicate | session._WILL:1431 is the same regex minus "can"; with _EXPERT (≈ session._OUR_TEAM:1426) it means "our team will" in passes_on and session l.1509 | merge with session._WILL (session.py:1431) |
| PRS-31 | pressing.py:450 | _alike >= 0.5 | two answers sharing half their words are "nearly the same" | business_invariant | nothing said twice (other_words); literal Jaccard 0.5 | keep |
| PRS-32 | pressing.py:188,211,429 | lru_cache(maxsize=4096) x3 | caches asked_for, may_ask, hands_over | performance | "the whole call is read again on every turn" (l.188) | keep |

not a decision (pressing): RATE, DATE, SEND (topic enum); PRESSED_FOR, CLOSING, CLOSING_NO_CALL, SHORT, SHORT_NO_CALL, GOODBYE, GOODBYE_NO_CALL, QUESTION, OUR_LINES, ENDS_BECAUSE, OTHER_WORDS (spoken text); fragments _W, _GLUE, _TELL, _WANT, _PIECE, _RATE_WORD, _DELIVERY, _GOODS, _HOW_LONG, _WHICH_DAY, _WHEN, _SURE, _COMES, _EVENT, _BY, _YES_NO, _LEAD_TIME, _CHAT, _ADDRESS, _NUM, _NUMBER, _DESIGN, _HOW_TO, _EXPERT; splitters _clean (47), _line_words (370), rest_of part split (381), _alike split (449).

### endings.py

Counts line: `items: 42 | business_invariant 19 | safety_compliance 1 | performance 1 | conversation_workaround 21 | legacy 0 | duplicate 0 | unclear 0 | DEAD 0`

| id | file:line | name | what it decides (one line) | class | evidence | recommendation |
|---|---|---|---|---|---|---|
| END-1 | endings.py:49 | _HANG_UP | they tell her to hang up ("phone रख दो", "hang up") | business_invariant | team rule: only the customer ends a call; call 99 in docstring; may_end + wants_to_stop | keep |
| END-2 | endings.py:56 | _NOT_HANG_UP | negations cancel a hang-up ("phone मत रखना", "why did you cut") | conversation_workaround | "each used to get a goodbye (found 2026-11-30)" | keep |
| END-3 | endings.py:69 | _BYE | they say bye / "अब रखती हूँ" | business_invariant | customer ends the call; call 69 exception for "order रखते हैं" | keep |
| END-4 | endings.py:76 | _BACK_TO_HER | a bye followed by "आप बोलिए" was for someone near them | conversation_workaround | bye said to a child in a blind practice call (comment l.74) | keep |
| END-5 | endings.py:80 | BYE_WORDS = 8 | a bye in a line over 8 words is "unsure" and goes to end_reader | conversation_workaround | literal; same bye-to-a-child failure; routes to the AI (session._second_opinion) | keep |
| END-6 | endings.py:81 | _THANKS | "thank you" words for only_thanks | business_invariant | prompt rule "thank you and nothing else" (prompts.py:264); overlaps session._BARE_THANKS:1446 (her sentence, not theirs) | keep |
| END-7 | endings.py:82 | _THANKS_ONLY_WORDS = 8 | thanks counts as a goodbye only in lines of 8 words or fewer | conversation_workaround | literal; call 26 "धन्यवाद। हम brands के लिए..." went on | keep |
| END-8 | endings.py:113 | _NO_CALLS | "don't call me" -> Do-Not-Call and the call may end | safety_compliance | Do-Not-Call; call 45 and "call मत काटना" exceptions in comment; same meaning read by message_reading wants=no_calls (switch reading_no_calls) | replace by the message reading after its evaluation (keep as fallback) |
| END-9 | endings.py:125 | _CONDITION | "if ... don't call" is a worry, not Do-Not-Call | conversation_workaround | call 103 (2026-12-01) made a lead DNC wrongly | replace by the message reading after its evaluation |
| END-10 | endings.py:144 | _REFUSES | they turn the whole thing down ("interested नहीं", "ज़रूरत नहीं") | business_invariant | customer wants to stop; may_end, wants_to_stop, call_state.py:227 | keep |
| END-11 | endings.py:154 | _SHORT_REFUSAL | "रहने दो" counts only on its own, not about a detail | conversation_workaround | "mango shape का रहने दो, standup कर दो" | keep |
| END-12 | endings.py:155 | _WRONG_NUMBER | wrong number ends the call | business_invariant | also used by analysis.py:32, prompts.py:33 via wrong_number | keep |
| END-13 | endings.py:171 | _MAYBE_NO | lines that may refuse in other words go to end_reader before she answers | performance | gate only: "1 in 1,000 real lines" read by AI (session._check_refusal:2471) | keep |
| END-14 | endings.py:181 | _DETAIL | a refusal clause naming a detail (kit, size, days, call...) is not sent to the AI | conversation_workaround | "sample kit रहने दो", "10 दिन नहीं चाहिए" (comment l.170) | keep |
| END-15 | endings.py:202 | _BUSY | they are busy now (meeting, driving, "बाद में call") | business_invariant | customer wants to stop now; overlaps line_reader wants="later" (AI) | keep |
| END-16 | endings.py:216 | _LITTLE_TIME | "time नहीं है", "भीड़ है" = busy | conversation_workaround | phrasing list; exceptions need END-17 | replace by the message reading after its evaluation |
| END-17 | endings.py:219 | _WANTS_IT_NOW | "जल्दी बोलो", "time नहीं है, जल्दी चाहिए" are not busy | conversation_workaround | exception to END-16 (comment l.214) | replace by the message reading after its evaluation |
| END-18 | endings.py:222 | _CALL_LATER | they name a time to be called ("कल शाम call करो") | business_invariant | wants_later -> may_end "they are busy" | keep |
| END-19 | endings.py:251 | _LATER_FROM_US | "I'll let you know", "मैं देखता हूँ" ends the call | business_invariant | listed as wanting to stop in module docstring | keep |
| END-20 | endings.py:269 | _WRAP_UP | her last question was "anything else?" | business_invariant | condition for "नहीं, बस" to end (docstring); also call_memory.py:32 via asks_anything_else | keep |
| END-21 | endings.py:270 | _NOTHING_MORE (67 words) | every word says "nothing more" | business_invariant | "नहीं, बस" to "anything else?" ends the call (docstring) | keep |
| END-22 | endings.py:275 | _NO_WORDS | a real no-word must be in it ("ठीक है" alone is not) | conversation_workaround | call 72 went on after "ठीक है" | keep |
| END-23 | endings.py:276 | _PLAIN_NO | a plain "no" with her questions left = no question of theirs, call goes on | conversation_workaround | may_end l.478 sub-rule; "thank you - और कुछ? - नहीं" exception | keep |
| END-24 | endings.py:287 | _INVITES | she left it open without a "?" ("कोई और बात हो तो बताइए") | business_invariant | left_open; also refused.py:346,386 | keep |
| END-25 | endings.py:296 | _NO_FIRST | the line starts with a no | business_invariant | part of no_thats_all ("नहीं, अभी इतना ही") | keep |
| END-26 | endings.py:297 | _THATS_ALL | "बस", "that's all", "कुछ नहीं" | business_invariant | part of no_thats_all | keep |
| END-27 | endings.py:299 | _MORE_TO_SAY | "लेकिन", "rate", "continue"... cancel "that's all" | conversation_workaround | call 37 "नहीं नहीं कुछ नहीं continue" | keep |
| END-28 | endings.py:303 | _ASKED_IT | "बस यही पूछना था" = they asked what they wanted | business_invariant | also strips such words before session.asks_for_info:495 (without_asked_it) | keep |
| END-29 | endings.py:307 | _NO_MORE_QUESTIONS | "कोई और सवाल नहीं" | business_invariant | part of no_thats_all | keep |
| END-30 | endings.py:334 | _GOODBYE | her sentence is a goodbye: dropped unless the call may end | business_invariant | call 99 (2026-11-30) cut off an ordering customer; session.py:1061,3490 | keep |
| END-31 | endings.py:343 | _THANKS_FOR_CALLING | "thanks for calling" is a goodbye except in an inbound first reply | business_invariant | is_goodbye first_reply flag | keep |
| END-32 | endings.py:350 | is_goodbye: endswith "?" | a goodbye-like sentence ending in "?" is not a goodbye | conversation_workaround | "बाद में बात करेंगे तो कब?" (comment) | keep |
| END-33 | endings.py:362 | _ABOUT_CALLING_BACK | her last line is about a call back, so "ठीक है" settles it and the call ends | business_invariant | may_end l.472 "the call back is settled" | keep |
| END-34 | endings.py:363 | _AGREES (46 words) | the line is only a yes ("हाँ ठीक है", "हौ") | conversation_workaround | general yes-lexicon; also session.py:1301,1407,1412; overlaps session._GO_AHEAD_WORDS:150 | keep |
| END-35 | endings.py:374 | _GOES_ON | "बोलिए", "go ahead" after "not now" = they talk on | conversation_workaround | talks_on / not_now; phrasing list | keep |
| END-36 | endings.py:378 | _A_CALL | her last question names a call (so a time is an answer, not "later") | conversation_workaround | _asks_when; greeting "2 मिनट बात कर सकती हूँ?" exception in docstring | keep |
| END-37 | endings.py:379 | _A_TIME | her last question asks when | conversation_workaround | _asks_when; "कब तक" excluded | keep |
| END-38 | endings.py:380 | _THE_ORDER | "when" about the order is not about a call back | conversation_workaround | "packaging कब तक चाहिए?" (docstring l.385) | keep |
| END-39 | endings.py:392 (+402-403) | _TIME_WORDS (79 + _AGREES) and digit/_DAY check | the line only names a call-back time | conversation_workaround | only_a_time: "नहीं, कल शाम साढ़े चार बजे, ठीक है?" | keep |
| END-40 | endings.py:482 | may_end: agree x3 | "ठीक है" - "जी, ठीक है।" - "ठीक है" with no questions left ends the call | conversation_workaround | comment l.483 | keep |
| END-41 | endings.py:484 | may_end: asked_them endswith "?" | thanks right after her question is no answer, call goes on | conversation_workaround | l.487-488 | keep |
| END-42 | endings.py:494 | may_end: first reply "नहीं" | a plain no to her greeting ends the call | business_invariant | literal len(agent) <= 1 and "नहीं" in words | keep |

not a decision (endings): _SPLIT, _CLAUSE (splitters); fragments _LEAD_IN, _PHONE, _DO, _CALL, _CALL_DO, _US, _DAY, _TALK, _CALL_THEN, _ON_THE_DAY, _THEIRS; inline last-question regex `[^।.?!？]*[?？]` at 282 and 386 (same regex also line_talk.py:163), sentence split at 485; types Ending, Lines.

### line_talk.py

Counts line: `items: 13 | business_invariant 0 | safety_compliance 0 | performance 1 | conversation_workaround 11 | legacy 0 | duplicate 1 | unclear 0 | DEAD 0`

| id | file:line | name | what it decides (one line) | class | evidence | recommendation |
|---|---|---|---|---|---|---|
| LT-1 | line_talk.py:51 | _CANT_HEAR | they can't hear/understand her: no answer, she repeats | conversation_workaround | call 100/101 (docstring); old pattern knew 9 of 28 unseen; frozen, reading_cant_hear switch is the planned replacement; overlaps session._SAY_AGAIN:149 (say-again part), call_memory._CANT_HEAR:908 is HER sentence (not same) | replace by the message reading after its evaluation |
| LT-2 | line_talk.py:87 (+97) | _WHAT + len <= 4 | "क्या?", "sorry?" alone = didn't hear | conversation_workaround | call 101 "क्या?" lost a question; literal 4; overlaps session._SAY_AGAIN_WORDS:154 | replace by the message reading after its evaluation |
| LT-3 | line_talk.py:88 | _WITH_WHAT | filler words allowed around "क्या?" | conversation_workaround | part of LT-2 | replace by the message reading after its evaluation |
| LT-4 | line_talk.py:78 | _UNDECIDED | "समझ नहीं आ रहा कौन सा लूँ" is their doubt, not hearing | conversation_workaround | exception to LT-1 (comment l.75) | replace by the message reading after its evaluation |
| LT-5 | line_talk.py:84 | _THEIR_VOICE | "मेरी आवाज़ आ रही है?" asks whether WE hear THEM | duplicate | same meaning as prompts._HEAR_ME_PHRASES:532 ("मेरी आवाज़ आ रही", "can you hear me") used by prompts.hello_check | merge with prompts._HEAR_ME_PHRASES (prompts.py:532) |
| LT-6 | line_talk.py:104 | _CHECKS | her last question was a line check ("आवाज़ आ रही है?") | conversation_workaround | call 100/101: a "हाँ जी, आ रही है" answered the question before it | keep |
| LT-7 | line_talk.py:107 (+179) | _PLAIN (285 words) + unknown-Latin-word rule | the reply to her line check is only about the line | conversation_workaround | 16 ways to say "yes I can", old rule knew none (docstring) | replace by the message reading after its evaluation |
| LT-8 | line_talk.py:119 | _MARKS | words showing a line is about hearing / go on | conversation_workaround | only_the_line l.179 | replace by the message reading after its evaluation |
| LT-9 | line_talk.py:124 | _TELLS | the line also tells something (numbers, product, time...) | conversation_workaround | used by only_the_line and _tells_too; overlaps call_memory._TELLS:255 (per-topic) | replace by the message reading after its evaluation |
| LT-10 | line_talk.py:128 | _ASKS | the line also asks something | conversation_workaround | overlaps pressing._ASKS:207, session.asks_for_info | replace by the message reading after its evaluation |
| LT-11 | line_talk.py:132 | _AROUND (258 words) | English words that are not a name or product | conversation_workaround | _tells_too l.155 | replace by the message reading after its evaluation |
| LT-12 | line_talk.py:155 | _tells_too: [a-z]{4,} | an unknown English word of 4+ letters = a name/product, so the line tells | conversation_workaround | literal 4; "Our company name is ..., but I can hardly hear you" | replace by the message reading after its evaluation |
| LT-13 | line_talk.py:91,160,167 | lru_cache(maxsize=4096) x3 | caches cant_hear, checks_line, only_the_line | performance | cache | keep |

not a decision (line_talk): fragments _NOT, _GAP, _VOICE, _LINK, _CLEAR, _UNCLEAR, _CUTS, _NOISE, _FAULT, _LOW, _WHICH; _CLAUSES (splitter); _words tokenizer (35); checks_line last-question regex (163).

### hearing.py

Scope: all of it. Counter: 10 literal compile sites (5 pairs in `_CLEAR`), 1 built from a variable (`_FAR`), no inline regex, no word lists.
Git history is squashed (`git log -S` finds every name first in 6808351), so origin comes from the docstring: call 99 (2026-11-30, "quad seal" said 7 times and written as "cord seal", "code seal", "center filled") and call 97.

items: 7 | business_invariant 0 | safety_compliance 0 | performance 1 | conversation_workaround 6 | legacy 0 | duplicate 0 | unclear 0 | DEAD 0

| id | file:line | name | what it decides (one line) | class | evidence | recommendation |
|---|---|---|---|---|---|---|
| HR-1 | hearing.py:45 | `_CLEAR` quad seal (+ "fine" check at :47) | Rewrites "cord seal", "code seal", "quard fill" etc. to "quad seal" before anything reads the line | conversation_workaround | Docstring: call 99, speech recognition sound-alikes after key terms were turned off. Lists specific mishearings | keep (speech fix comes before any reader; the message reading would read the already-fixed text) |
| HR-2 | hearing.py:48 | `_CLEAR` center seal | "central seal", "center filled" become "center seal" | conversation_workaround | Same docstring, call 99 list ("center filled") | keep |
| HR-3 | hearing.py:50 | `_CLEAR` 3 side seal | "free side seal", "3 side wheel" become "3 side seal" | conversation_workaround | Docstring example "3 side wheel" | keep |
| HR-4 | hearing.py:52 | `_CLEAR` standup | "stand up field" becomes "standup pouch" | conversation_workaround | One mishearing | keep |
| HR-5 | hearing.py:53 | `_CLEAR` MOQ | "MQ" / "MOV" (not "mov file") become "MOQ" | conversation_workaround | One mishearing, with a hand-made exception for video words | keep |
| HR-6 | hearing.py:56-60 | `FAR_OFF` / `_FAR` | "corduroy pouch", "Godrej pouch" become "quad seal" only once quad seal came up on the call | conversation_workaround | Docstring; the same table also feeds `prompts.misheard_note` (prompts.py:622, shared import, not a copy) | keep |
| HR-7 | hearing.py:63 | `lru_cache(maxsize=2048)` on `put_right` | Re-uses the fix for lines read again on each turn | performance | Pure function, cache only | keep |

Not a decision: `_DEV`, `_B`, `_E`, `_POUCH`, `_SEAL`, `_LIKE_SEAL`, `_THEN`, `_QUAD`, `_QUAD_WORD`, `_CENTER`, `_SIDE` (fragments of HR-1..HR-6).

### refused.py

Scope: all of it. Counter: 23 literal compile sites, 4 built from variables (`_WE_DONT`, `_SAID` ×2, `_NAMED` ×12, `_POUCH_RX`), 2 inline, 3 word lists (`_MATERIAL` 11, `_NO_PRODUCT` 453, `_YES` 9 = 473 entries).
Team rule (user, 2026-11-30, after call 90): refuse illegal drugs by code, only while the Knowledge base Boundaries names drugs. The drug words and the switch are safety_compliance. The many phrasing rules around them (denials, "I said X", which product they named) are workarounds: they enumerate wordings, and the call's notes AI already backs them up one line later (docstring).

items: 26 | business_invariant 1 | safety_compliance 4 | performance 1 | conversation_workaround 20 | legacy 0 | duplicate 0 | unclear 0 | DEAD 0

| id | file:line | name | what it decides (one line) | class | evidence | recommendation |
|---|---|---|---|---|---|---|
| RF-1 | refused.py:55 | `_IN_THE_KB` / `rule_on` | The drug rule is on only while the KB Boundaries section names drugs | safety_compliance | Switch lives in the KB (good); session.py:1215, 1362 | keep |
| RF-2 | refused.py:68 | `_DRUGS` (12 patterns) | Which drug a line names (गांजा, charas, opium, heroin, MDMA ...) | safety_compliance | Team rule; भांग and "weed" left out on purpose (docstring) | keep |
| RF-3 | refused.py:84 | `_AGAINST` | De-addiction / test-kit products are not refused | safety_compliance | Precision of the same rule ("नशा छुड़ाने की दवा") | keep |
| RF-4 | refused.py:89-91 | `_THEN_NOT` → `_WE_DONT`, `_WE`, `_TO_US` | "हम गांजे का काम नहीं करते" is a denial, "गांजा नहीं मिलेगा क्या?" is not | conversation_workaround | Enumerated phrasings in the comment (:86-88) | replace by the message reading after its evaluation (corrections) |
| RF-5 | refused.py:92 | `_SAYS_NOT` | Denial right after the drug word ("गांजा नहीं, काजू", "गांजा कब बोला?") | conversation_workaround | Comment lists one phrasing per branch | replace by the message reading after its evaluation |
| RF-6 | refused.py:98 | `_NOT_BEFORE` | English denial before the word ("I don't sell ganja") | conversation_workaround | Phrasing list | replace by the message reading after its evaluation |
| RF-7 | refused.py:102-103 | `_WHO_SAID` + `_ENDS_HERE` | "किसने बोला गांजा, मैंने तो खाजा बोला" | conversation_workaround | One phrasing in the comment | replace by the message reading after its evaluation |
| RF-8 | refused.py:125 | `_SAID` (2) / `_said_goods` | "I said khaja" names a product, so the drug match is dropped | conversation_workaround | Docstring examples | replace by the message reading after its evaluation (corrections) |
| RF-9 | refused.py:136 | `_TAKES_BACK` | Joke / "I didn't say that" / "छोड़ो" ends the refusal | conversation_workaround | Docstring: denials in words "the patterns don't know" are left to the notes AI | replace by the message reading after its evaluation |
| RF-10 | refused.py:154 | `_GOODS` (~250 product words) | They named an ordinary product (ends the refusal; feeds `goods_listed`) | conversation_workaround | Closed product lexicon; also used by line_reader.py:162 and pressing.py:318 via `another_product` | keep (the notes AI backs it up); grow it only from real lines |
| RF-11 | refused.py:168 | `_SAYS_NO_TO` | "मखाना नहीं" is not naming a product | conversation_workaround | Comment example | keep until the reading's evaluation |
| RF-12 | refused.py:169 | `_GOODS_NOT` | "नमकीन जैसा", "चाय पी रहा हूँ", "चाय के packet में" are not products | conversation_workaround | Comment examples | keep until the reading's evaluation |
| RF-13 | refused.py:172 | `_GOODS_NOT_BEFORE` | "उसका आटा", "like X" are not products | conversation_workaround | Comment examples | keep until the reading's evaluation |
| RF-14 | refused.py:174-176 | `_ANOTHER` + `_NO_OTHER` | "एक और product है" vs "और कोई product नहीं" | conversation_workaround | Comment examples; used by pressing.py:318, 328 | keep until the reading's evaluation |
| RF-15 | refused.py:178-194 | `_NAMED` (12) + `_POUCH_OF` / `_POUCH_RX` | A product not on the list, named by sentence shape ("X के लिए pouch चाहिए") | conversation_workaround | 12 sentence shapes from the comments | keep until the reading's evaluation |
| RF-16 | refused.py:179,196 | `_MATERIAL` (11) + `_NO_PRODUCT` (453 words) | Words in that slot that are not a product (pronouns, pouch words, numbers ...) | conversation_workaround | Stop-word list that has to grow with every new wording | keep until the reading's evaluation |
| RF-17 | refused.py:221 | `_VERB` | "रखने के लिए" is a purpose, not a product | conversation_workaround | Comment | keep until the reading's evaluation |
| RF-18 | refused.py:237,245 | `_LIST_JOIN` + `_MADE_INTO` | Splits "मिर्ची, हल्दी और धनिया" into several products, but not "रागी और गुड़ की cookies" | conversation_workaround | Comment examples; feeds line_reader | keep until the reading's evaluation |
| RF-19 | refused.py:239 | `_KIND_OF` | "spices का brand" is the kind of business, not a product | conversation_workaround | Comment example | keep until the reading's evaluation |
| RF-20 | refused.py:243 | `_OPEN_LIST` | "etc.", "वगैरह": the list goes on, so no count | conversation_workaround | Comment | keep until the reading's evaluation |
| RF-21 | refused.py:249 | `_MORE_PRODUCTS` | "बहुत सारे products हैं" means the named ones are not all | conversation_workaround | Comment: call 61; used at session.py:1172 | replace by the message reading after its evaluation |
| RF-22 | refused.py:338-340 | notes-product check in `refused_drug` | The notes' product from the same or a later line ends the refusal, unless it is only stop-words | conversation_workaround | Uses `_NO_PRODUCT` again ("छोटे zip pouch" is no product) | keep |
| RF-23 | refused.py:354 | `_SAYS_NO` / `says_no` / `refuses` | Her sentence says we don't make something (counts her refusals; session.py:1310 checks her sentences) | safety_compliance | Implements the refusal rotation and "a refusal never goes with pouch advice" | keep |
| RF-24 | refused.py:371 | refusal rotation `said < len(_REFUSAL)` | Next refusal wording, never the same one twice in a row | business_invariant | Team rule "nothing said twice" | keep |
| RF-25 | refused.py:375,381 | `_YES` (9 words) in `just_heard` | A bare "हाँ / जी / yes" after a refusal gets "जी, बताइए" | conversation_workaround | Overlaps prompts._SAYS_YES (prompts.py:1195): same meaning, different shape (all words vs line start), so not removable as an exact copy | merge with prompts._SAYS_YES |
| RF-26 | refused.py:114 etc. | `lru_cache(maxsize=4096)` ×5 | The whole call is read again every turn | performance | Comment at :114 | keep |

Not a decision: `_REFUSAL` and `NOTE` (spoken / AI text), `Drug` (record type), `_DEV`, `_B`, `_E`, `_NO`, `_NOT`, `_PACK`, `_WORD` (fragments), inline split at :380 and tokenizer at :339.
Also noted: session._REFUSED (session.py:693, gutka / pan masala) is a second refusal rule that is NOT switched by the Boundaries section, unlike RF-1 (see SES rows).

### no_smell.py

Scope: all of it. Counter: 6 literal compile sites, 1 built from a variable (`_rules`: 9 patterns, built twice = 18 runtime objects), 1 inline, 1 collection (`SAFE`, spoken text).
Team rule (user, 2026-11-30: "remove the aroma"): never say aroma/खुशबू; smell questions go to the expert. So the items below are safety_compliance unless noted.

items: 10 | business_invariant 0 | safety_compliance 8 | performance 0 | conversation_workaround 2 | legacy 0 | duplicate 0 | unclear 0 | DEAD 0

| id | file:line | name | what it decides (one line) | class | evidence | recommendation |
|---|---|---|---|---|---|---|
| NS-1 | no_smell.py:109,162 | `_NEVER` / `_WORDS[_NEVER]` | Words she never says at all (aroma, खुशबू and spellings) | safety_compliance | Team never-say rule, docstring | keep |
| NS-2 | no_smell.py:110,116 | `_SMELL` + `_DOES` → `_CLAIM` | Her sentence claims what a pack does to a smell, so every smell word goes | safety_compliance | Team rule "never say a pouch keeps a smell in or out" (also prompts.py:404) | keep |
| NS-3 | no_smell.py:129 | `_ABOUT` | Customer's line asks about smell and their pack (not a fragrance they sell) → expert note | safety_compliance | Routes to SMELL_NOTE (session.py:2258, 2281, 3862) | keep; the reading could take the question part later, the never-say check stays code |
| NS-4 | no_smell.py:134 | `_ONLY` | A bare "smell?" / "और खुशबू?" question | safety_compliance | Same rule, short form | keep |
| NS-5 | no_smell.py:120 | `_GOOD` (list of other pack benefits) | Which neighbours let one smell word be cut out of a list ("moisture और aroma") | safety_compliance | Mechanics of the never-say rewrite | keep |
| NS-6 | no_smell.py:146-158 | `_rules()` (9 rewrite patterns) | How to cut the smell word or part out of her sentence | safety_compliance | Rewrite of the never-say rule; the last two patterns match one sentence shape ("aroma बनाए रखने के लिए quad seal bag best है"), with SAFE as fallback | keep |
| NS-7 | no_smell.py:163 | `_TO_THE_END` | Cut from a joining word to the end when the smell sits in a trailing clause | safety_compliance | Same rewrite | keep |
| NS-8 | no_smell.py:162,169 | `_WORDS[_ANY]` / `mentions_smell` | Any smell word in her reply (fact check, tests) | safety_compliance | Used by tools/heer_fact_check.py:46 | keep |
| NS-9 | no_smell.py:189 | `len(_WORD.findall(kept)) >= 3` | A trimmed sentence of fewer than 3 words is replaced by the expert line | conversation_workaround | Literal size threshold for "is what's left still a sentence" | keep |
| NS-10 | no_smell.py:118 | `_WILL_DO` (drops "आत") | "खुशबू आती है" (how their product smells) is not a question about the pack | conversation_workaround | Hand-made exception by string replace on one verb form | keep |

Overlaps only: llm.py:78 lists smell words to keep a reply piece whole (different purpose); prompts.SMELL_NOTE / SMELL_SAID_NOTE are the notes these trigger.
Not a decision: `SAFE` (spoken text), `_ANY`, `_AND`, `_JOIN`, `_ASKED_FOR`, `_WORD` (fragments / tokenizer), inline `re.search(_DEV)` at :181 (picks "।" or ".").

### reply_guard.py

items: 17 | business_invariant 8 | safety_compliance 0 | performance 0 | conversation_workaround 6 | legacy 0 | duplicate 3 | unclear 0 | DEAD 0

| id | file:line | name | what it decides (one line) | class | evidence | recommendation |
|---|---|---|---|---|---|---|
| RG-1 | reply_guard.py:40 (+:38 _MONEY_WORD, :39 _NUM) | _ANY_AMOUNT | any rupee/paise amount she writes (per piece too) is replaced unless it is the kit charge | business_invariant | team quotes rates, not Heer (docstring); kit charge from KB via kit_amount (session.py:3859). Overlaps SP-5 | keep |
| RG-2 | reply_guard.py:43 | _OWN_PACK | the customer's own pack named by its price ("एक रुपये वाली पुड़िया") may be said back | conversation_workaround | practice call cited in docstring | keep |
| RG-3 | reply_guard.py:47 (+:45 _PERCENT, :46 _DISCOUNT_WORD) | _DISCOUNT | a percentage with a discount word | business_invariant | no discount promises; _PERCENT is its own short number-word list (overlaps numbers lexicon) | keep |
| RG-4 | reply_guard.py:51 | _ORDER_DONE | "order confirm/book/place/note हो गया" is not said | business_invariant | call 15 said exactly that (docstring); "noted" branch to a softer line | keep |
| RG-5 | reply_guard.py:61 (+:57 _COLOUR, :58 _EXACT) | _EXACT_COLOUR | an exact colour match promise | business_invariant | team promises "as close as possible"; colour words overlap session._A_COLOUR/_COLOUR_MATCH (session.py:603-606, customer side) | keep |
| RG-6 | reply_guard.py:63 | _NO_PROMISE | hedge words (नहीं, close, possible, expert) make a colour line safe | conversation_workaround | exception list | keep |
| RG-7 | reply_guard.py:65 | _SIZE_DECIDES | "product ... size" after the MOQ reason keeps the sentence | conversation_workaround | exception to RG-8 ("what the team does say") | keep |
| RG-8 | reply_guard.py:66 | _MOQ_REASON | a "because/ताकि" reason after the minimum is cut off | conversation_workaround | call 99 ("क्योंकि print quality अच्छी रहती है"); catches one phrasing of "say no fact we weren't given"; LITERAL "एक हज़ार / 1,000 / one thousand pieces" (MOQ is in KB, knowledge.moq_rule); literal >= 3 words (L276) | move number to knowledge base/settings |
| RG-9 | reply_guard.py:90-93 | _ONES / _TEENS / _TYS | English words used to write the kit charge "one ninety nine" | duplicate | same as numbers._EN_UNITS/_EN_TENS (numbers.py:79-81), inverse direction | merge with numbers._EN_UNITS |
| RG-10 | reply_guard.py:95 | _HINDI_VARIANTS | निन्यानबे/निन्यान्वे/हजार treated as the same word | duplicate | same variants in numbers._WORD_VALUE (numbers.py:76-78) and shipping_price._HINDI_NUMBERS | merge with numbers._WORD_VALUE |
| RG-11 | reply_guard.py:146 (+:139-145 units, _RANGE_TO, _NUMBER_RUN) | _WITH_UNIT | a number with micron/mm/gram/%/days etc. is a claim that must be in her facts | business_invariant | audit 2026-12-02 N-3 (0 of 7 caught before); Settings guard_numbers_traceable (default on, session.py:3875); allowed numbers come from KB facts + customer words. Unit lists overlap OS-3 and order_size._WEIGHT | keep |
| RG-12 | reply_guard.py:154 | _QUANTITY_AFTER | a number followed by pieces/designs/बजे is no claim | conversation_workaround | exemption word list | keep |
| RG-13 | reply_guard.py:156 | _LESS | a percentage followed by कम/less/off is a discount | duplicate | same meaning as RG-3 _DISCOUNT (reply_guard.py:47), both give the "discount" line | merge with reply_guard._DISCOUNT |
| RG-14 | reply_guard.py:157-158 | _ARTICLE / _ALSO_A_VERB | "एक/one/a" and "दो" are no number unless a price follows | conversation_workaround | "बता दो", "एक pouch" (comment) | keep |
| RG-15 | reply_guard.py:149-153, :196-206 | _PER_ITEM / _PRICE_VERB / _PRICE_WORD / _COMES_TO (inline) | a bare number said as a price ("साढ़े तीन का पड़ेगा") | business_invariant | N-3; customer-side price words overlap session._PRICE_WORDS (session.py:157) and OS-17 | keep |
| RG-16 | reply_guard.py:216 | _LINES | a fact line's every number is allowed as that line's claim kind | business_invariant | comment: "turnaround दो से तीन हफ़्ते" passed by value alone on past calls | keep |
| RG-17 | reply_guard.py:276, :280, :286 | endswith("?") | a question claims nothing (MOQ reason, order, colour) | business_invariant | literal-text ifs; "क्या order confirm हो गया?" comment | keep |

Not a decision (reply_guard): SAFE_LINES (reply templates); _kit_forms (100..999 wording), _english_rest, _normal, _among (1e-6), _pack_price; mechanical: L127, L132, L164, L165 splits, L279 Devanagari check picking "।" or ".".

### numbers.py

items: 18 | business_invariant 9 | safety_compliance 1 | performance 0 | conversation_workaround 1 | legacy 1 | duplicate 0 | unclear 6 | DEAD 1

| id | file:line | name | what it decides (one line) | class | evidence | recommendation |
|---|---|---|---|---|---|---|
| NUM-1 | numbers.py:11 (+:75-78 variants) | _UNITS / _WORD_VALUE | Hindi words 0-99 and spelling variants (पांच, छः, निन्यानबे) | business_invariant | the one number lexicon that MOQ and the guards rely on; copied in shipping_price._HINDI_NUMBERS (SP-3), session._NUMBER_WORDS (session.py:1592), reply_guard._HINDI_VARIANTS (RG-10) | keep |
| NUM-2 | numbers.py:22 | LONG_DIGITS | 8+ digits (phone, GST, order id) are never read aloud | safety_compliance | privacy; used by sarvam.py and session.py; same meaning as OS-43 | keep |
| NUM-3 | numbers.py:53 | _TIME | "3:30" spoken as "साढ़े तीन" | unclear | voice formatting of her output; none of the six classes fits | keep |
| NUM-4 | numbers.py:54 | _DIMENSION | "6x9" spoken as "छह बाय नौ" | unclear | voice formatting | keep |
| NUM-5 | numbers.py:55 | _DECIMAL | "1.5" spoken as "डेढ़" | unclear | voice formatting | keep |
| NUM-6 | numbers.py:56 | _PERCENT | "10%" spoken as "दस percent" | unclear | voice formatting | keep |
| NUM-7 | numbers.py:57 | _PLAIN | plain digits spoken as Hindi words | unclear | voice formatting | keep |
| NUM-8 | numbers.py:58 | _DIGITS_IN_WORD | "3-side" spoken as "3 side" | unclear | voice formatting | keep |
| NUM-9 | numbers.py:79 | _EN_UNITS | English zero..nineteen | business_invariant | lexicon; copied in reply_guard._ONES/_TEENS (RG-9), shipping_price._ENGLISH_NUMBERS (SP-4), early_reply._ENGLISH_NUMBERS (early_reply.py:41) | keep |
| NUM-10 | numbers.py:81 | _EN_TENS | English twenty..ninety | business_invariant | lexicon; copied in reply_guard._TYS (RG-9) | keep |
| NUM-11 | numbers.py:84 | _MULTIPLIER | सौ, हज़ार, लाख, hundred, thousand, lakh | business_invariant | lexicon (no करोड़/crore: reply_guard._NUM adds them itself) | keep |
| NUM-12 | numbers.py:86-87 | _FRACTION, _PLUS_HALF, _PLUS_QUARTER, _MINUS_QUARTER | डेढ़, ढाई, आधा, साढ़े, सवा, पौने | business_invariant | lexicon | keep |
| NUM-13 | numbers.py:137 | prev == "एक" and value >= 3 | "एक पाँच सौ" = about 500, not 1 and 500 | conversation_workaround | literal-text if with literal 3 | keep |
| NUM-14 | numbers.py:101 | digits / "2k" regex | "1,200", "2k" read as values | business_invariant | inline; "k" = 1000 | keep |
| NUM-15 | numbers.py:158 | parse_spoken_number | one whole number or None | legacy | DEAD in production: only tests/test_head_answers.py:164-165 call it; superseded by spoken_numbers; it calls only spoken_numbers, which order_size.py:351/400/405 and reply_guard.py:132 use, so nothing is used only by it | remove (dead, proven) (point the test at spoken_numbers) |
| NUM-16 | numbers.py:166-170 | SPOKEN_NUMBER (+_NUMBER_WORDS, _ONE_WORD) | what counts as one spoken number (whole words; not "दोनों", "pack", "2nd") | business_invariant | shared by order_size, call_memory, pressing, session, reply_guard (22 refs) | keep |
| NUM-17 | numbers.py:171 | _SPOKEN_NUMBER_RX | finds every number in a text (numbers_in, for reply_guard N-3) | business_invariant | "the चार of अचार is none" | keep |
| NUM-18 | numbers.py:173 | _GLUED | splits "120gsm", "6x9" so each number is found (unglue, reply_guard) | business_invariant | feeds the N-3 number guard | keep |

Not a decision (numbers): hindi_number, _clock (minute cases 0/15/30/45), _decimal (".5" words), _n cap 10**11 (all output wording); mechanical: L187 split, L203 double-space squeeze.

### hindi_words.py

items: 3 | business_invariant 0 | safety_compliance 0 | performance 0 | conversation_workaround 2 | legacy 0 | duplicate 0 | unclear 1 | DEAD 0

| id | file:line | name | what it decides (one line) | class | evidence | recommendation |
|---|---|---|---|---|---|---|
| HW-1 | hindi_words.py:20-178 | WORDS (734 entries, verified with ast) | English word -> Devanagari spelling, so a Hindi voice says "pieces" as "पीसेस" without changing tone; hyphen compounds split (L194) | conversation_workaround | patches a voice failure: call 74, 2026-11-24 ("change tone" on English words; pitch moved 2.0 vs 0.9 semitones). Covers packaging words, common English words she says, cities, days, months; words not listed stay English. Audio only via sarvam.py:175 (Hindi voices only). Also reused, not duplicated: session.content_words (session.py:1603, partial vs final transcript compare), early_reply.py:109/125 (via s.WORDS), tools/stt_benchmark.py | keep |
| HW-2 | hindi_words.py:196 (+:179 _LETTERS) | all-capitals 2-5 letters | an unknown acronym ("FSSAI", "UPI") is spelled letter by letter | conversation_workaround | literal thresholds 2..5 | keep |
| HW-3 | hindi_words.py:186, :204 | has_hindi | a sentence with no Devanagari letter is left in English letters | unclear | voice formatting rule (one-off English reply read as English); none of the six classes fits | keep |

Not a decision (hindi_words): _LATIN_WORD (tokeniser).

### shipping_price.py

items: 5 | business_invariant 2 | safety_compliance 0 | performance 0 | conversation_workaround 0 | legacy 0 | duplicate 3 | unclear 0 | DEAD 0

| id | file:line | name | what it decides (one line) | class | evidence | recommendation |
|---|---|---|---|---|---|---|
| SP-1 | shipping_price.py:20 | _KB_AMOUNT | the kit shipping charge is the "₹N shipping" written in the KB Sample kit section | business_invariant | number comes from KB (knowledge.sample_kit_text, knowledge.py:229); no KB line = guard off. Good. But literal 199 elsewhere: pressing._KIT (pressing.py:166), session._ABOUT_KIT (session.py:1439), session._ABOUT_THE_ORDER (session.py:557) | keep (move the 199 literals in pressing/session to KB) |
| SP-2 | shipping_price.py:22 | _TOPIC | the reply or turn is about the sample kit / shipping | duplicate | same meaning as session._KIT_OR_DELIVERY (session.py:883), session._KIT_WORDS (session.py:193), session._SAMPLE (session.py:1432), pressing._KIT (pressing.py:166), call_memory._KIT (call_memory.py:585), sales_profile._KIT (sales_profile.py:62) | merge with session._KIT_OR_DELIVERY |
| SP-3 | shipping_price.py:24 | _HINDI_NUMBERS (137 words) | Hindi number words for spotting a spoken amount | duplicate | copy of numbers._UNITS/_WORD_VALUE/_MULTIPLIER/_FRACTION (numbers.py:11-87); also imported by reply_guard as _NUM_WORD (reply_guard.py:34) so the money guard depends on this copy | merge with numbers._NUMBER_WORDS |
| SP-4 | shipping_price.py:34 | _ENGLISH_NUMBERS (31 words) | English number words for the same | duplicate | copy of numbers._EN_UNITS/_EN_TENS/_MULTIPLIER (numbers.py:79-85), lacks "lakh" | merge with numbers._NUMBER_WORDS |
| SP-5 | shipping_price.py:43 (+:40 _CURRENCY, :41 _PER_PIECE) | _AMOUNT | any rupee amount in a kit sentence becomes the KB amount; per-piece amounts are left alone | business_invariant | call: "एक सौ उनसठ रुपये" (₹159) once on a live call (docstring). Overlaps reply_guard._ANY_AMOUNT (RG-1) which also catches per-piece and paise | merge with reply_guard._ANY_AMOUNT |

Not a decision (shipping_price): L74 digits extraction (only picks the log message).

### prompts.py

items: 55 | business_invariant 9 | safety_compliance 7 | performance 4 | conversation_workaround 23 | legacy 1 | duplicate 11 | unclear 0 | DEAD 1

| id | file:line | name | what it decides (one line) | class | evidence | recommendation |
|---|---|---|---|---|---|---|
| PRM-1 | prompts.py:37 | _HONORIFICS | Titles skipped when she greets a lead by name (Mr, Smt, श्री…) | DUP | Same meaning as analysis.py:60 _TITLES (largely the same words) | merge with analysis._TITLES |
| PRM-2 | prompts.py:42 | _COMPANY_WORDS | A lead "name" with Pvt/Ltd/Traders/Foods… is a business: greet with just "जी" | SC | Never say the customer's company name; overlaps call_memory.py:303 _NAMES_BUSINESS suffixes | keep |
| PRM-3 | prompts.py:47 (+54, 56, 61, 65) | _LETTER + "&"/"@"/digit/initial checks | A lead name with no letter, digits, "&" or "@" (an email) is never read out as a name | SC | Never read a number, email or company out loud as a name | keep |
| PRM-4 | prompts.py:172-174, 185-188, 356 | settings fallbacks | Team days Mon-Fri, hours 09:00-18:00, calling window 09:30-19:30 when the settings are empty | BI | Numbers come from settings; the literal fallbacks repeat defaults.py:287-288 and 299-301 (written twice in this file) | merge with defaults.DEFAULT_AGENT_SETTINGS |
| PRM-5 | prompts.py:190-195 | team_time_line "today" rule | Before team end time on a working day → "today", else the next working day by name | BI | Team rule 2026-11-30 (same-day call-backs and quotes), worked out by code from settings | keep |
| PRM-6 | prompts.py:201 | _EMAIL | Email addresses are removed before reaching the live prompt | SC | Privacy: "it could read them out" (206-207) | keep |
| PRM-7 | prompts.py:202 | _GSTIN | GST numbers are removed | SC | Privacy | keep |
| PRM-8 | prompts.py:203 | _PAN | PAN numbers are removed | SC | Privacy. With IGNORECASE it also removes any 5-letter + 4-digit + 1-letter token (harmless over-removal) | keep |
| PRM-9 | prompts.py:440 | _DEVANAGARI | A word or turn contains Devanagari | DUP | The same regex is at early_reply.py:21 and llm.py:158 | merge with early_reply._DEVANAGARI |
| PRM-10 | prompts.py:514-515 | spoke_hindi ≥3 words | 3+ Devanagari words end the English stretch she switched to by herself | CW | Rules out "हाँ जी" (docstring); literal threshold | keep |
| PRM-11 | prompts.py:449 | _ROMAN_HINDI | Hindi in Roman letters (kya, hai, chahiye…) means the turn is not English | CW | Only for typed browser tests and other speech recognition modes (comment 448); overlaps session.py:133 | keep |
| PRM-12 | prompts.py:461 (+474-476) | _ENGLISH_SENTENCE + ≥3 words | A turn is English only with 3+ English words including a sentence word (I, you, is, can…) | CW | Calls 54, 72, 82, 95 and 25 got English replies for one English phrase | keep |
| PRM-13 | prompts.py:473 | inline "thank you" removal | "thank you" never makes a turn English | CW | Calls 82, 95 ("Okay, thank you.") | keep |
| PRM-14 | prompts.py:506 | ACK_WORDS ("अच्छा",) | A filler starting with अच्छा never fills a gap; it is joined to her answer (session) | BI | The user's rule 2026-12-01 (comment 503-504); a one-item tuple the counter did not list | keep |
| PRM-15 | prompts.py:528 | _HELLO_WORDS | Hello spellings for the quick "are you there" check | DUP | The same hello spellings are in session.py:100 GREETING_WORDS | merge with session.GREETING_WORDS |
| PRM-16 | prompts.py:529 | _HELLO_EXTRA | Words allowed around "hello" (जी, sir, अरे…) in a quick hello | PERF | "quick replies without the LLM" (518) | keep |
| PRM-17 | prompts.py:530 | _THERE_PHRASES | "are you there / लाइन पर हो" → quick hello reply | PERF | Quick reply without the AI; overlaps line_talk.py:104 _CHECKS (the same phrases, on her lines) | keep |
| PRM-18 | prompts.py:532 | _HEAR_ME_PHRASES | They ask whether we can hear them → quick "yes, I can hear you" | DUP | Same meaning as line_talk.py:84 _THEIR_VOICE ("they ask whether WE hear THEM"); overlaps session.py:1286 _CAN_YOU_HEAR; line_check is an MR intent | merge with line_talk._THEIR_VOICE |
| PRM-19 | prompts.py:541-548 | hello_check limits | Quick reply only for ≤8 words (≤4 for bare hellos); "नहीं"/"not" blocks hear_me | PERF | Fast path; the नहीं/not check keeps "can't hear you" out | keep |
| PRM-20 | prompts.py:557 | _IRRITATED | Customer is irritated → MOOD_NOTES["irritated"] | CW | Call 99, a blind practice call ("printer ने परेशान"); overlaps endings.py:113 _NO_CALLS (stop calling) and review/evidence.py:78 FRICTION["irritated"] | keep |
| PRM-21 | prompts.py:565 | _HURRY | In a hurry but still talking → "brief" | CW | Call 45 ("quickly मुझे बता सकते हैं") | keep |
| PRM-22 | prompts.py:567 | _FRIENDLY | Friendly words (हाहा, वाह, wow) → "friendly" | CW | Spotting single words for tone; no call cited | keep |
| PRM-23 | prompts.py:614 | _MISHEARD (8 patterns) | Typical misheard words (silk/field/wheel/SQ/माई/Masjid) → MISHEARD_NOTE | CW | Calls 49, 19, 21, 37; overlaps hearing.py:30 _LIKE_SEAL (fixes the same words) and reuses hearing.FAR_OFF | keep |
| PRM-24 | prompts.py:842-843, 899-900 | literal "एक हज़ार" in MOQ wording | The example wording for our minimum says एक हज़ार (1000) | BI | moq comes from the knowledge base, but the example is hard-coded and goes wrong if the MOQ changes. Also hard-coded: "Pouch Wale" in AI_QUESTION_NOTE (1102) instead of cfg company_name, and "सोमवार से शुक्रवार, नौ से छह" in visit_note (176) | move number to knowledge base/settings (use hindi_number(moq)) |
| PRM-25 | prompts.py:949 | _TOLD_YOU | "मैंने बता दिया / I already told you" → TOLD_YOU_NOTE, not irritated | CW | Calls 82, 99 (comments 942, 959); overlaps pressing.py:361 _ASKING_AGAIN, review/evidence.py:76 FRICTION["already told you"]; "told" is an MR intent | replace by MR after its evaluation |
| PRM-26 | prompts.py:986 | _YOU_ASKED | "ये तो आपने अभी पूछा था" (she asked it before) | CW | Part of says_already_told | replace by MR after its evaluation |
| PRM-27 | prompts.py:990 | _YOU | "आप/आपने" must be present for _YOU_ASKED | CW | Leaves out "आपसे पहले भी पूछा था" | replace by MR after its evaluation |
| PRM-28 | prompts.py:991 | _YOU_SAID | "आपने कहा / you said" → it is not their complaint | CW | Exception inside says_already_told | replace by MR after its evaluation |
| PRM-29 | prompts.py:993 | _TOLD_SOMEONE | Somebody else told them, or they told somebody else → not about her | CW | Exception | replace by MR after its evaluation |
| PRM-30 | prompts.py:996 | _THEY_SAID | "उसने / X ने" → somebody else said it | CW | Exception | replace by MR after its evaluation |
| PRM-31 | prompts.py:997 | _I_SAID | "मैंने/हमने/I/we" → the speaker is the one who told | CW | Exception | replace by MR after its evaluation |
| PRM-32 | prompts.py:1041 | _THEN_CHANGED | "पहले X बोला था, अब Y" is a change of mind, not "I told you" | CW | A practice call (she said sorry and repeated the old answer); "correction" is an MR intent | replace by MR after its evaluation |
| PRM-33 | prompts.py:1175 | _COMPANY_WORD | company/brand/business words for COMPANY_NAME_NOTE | DUP | The same word list as call_memory.py:64 _COMPANY (this one adds ब्रैंड/बिजनेस spellings) | merge with call_memory._COMPANY |
| PRM-34 | prompts.py:1176 | _NAME_WORD | With _COMPANY_WORD: her line asked for, or their line gives, the company name | DUP | On her line it means the same as call_memory.py:78 TOPICS["company"].asks; on theirs, call_memory.py:237 _SAYS_TOPIC["company"]. Serves "never say their company name" | merge with call_memory TOPICS["company"] |
| PRM-35 | prompts.py:1193 | _ASKED_WHOSE | She just asked which company's packaging they use | DUP | Same meaning as call_memory.py:108 TOPICS["supplier"].asks | merge with call_memory TOPICS["supplier"].asks |
| PRM-36 | prompts.py:1194 | _ASKED_PACKAGING_NOW | She just asked whether they use packaging | DUP | Same meaning as call_memory.py:102 TOPICS["packaging_now"].asks | merge with call_memory TOPICS["packaging_now"].asks |
| PRM-37 | prompts.py:1195 | _SAYS_YES | Their answer starts with a plain yes | DUP | Same meaning as refused.py:375 _YES; overlaps session.py:91 BACKCHANNELS | merge with refused._YES |
| PRM-38 | prompts.py:1196 | _NOT_USING | No / not sure / don't know / loose → NO_PACKAGING_NOTE | CW | Comment 1185-1186: one note for three cases made her ask "which company?" after a name; overlaps call_memory.py:269 _SAYS_UNSURE | replace by MR after its evaluation |
| PRM-39 | prompts.py:1197 | _NAMES_SUPPLIER | They name where they buy → SUPPLIER_NAME_NOTE (don't say it back) | DUP | Same meaning as call_memory.py:247 _SAYS_TOPIC["supplier"] and prompts.py:1203 _BUYS_FROM; serves "never say the supplier's name" (2026-11-24, 4 of 4) | merge with call_memory _SAYS_TOPIC["supplier"] |
| PRM-40 | prompts.py:1203 | _BUYS_FROM | Same, also when she did not ask ("Maruti Polypack, Rajkot से ही…") | DUP | Same meaning as PRM-39 and call_memory.py:247 | merge with call_memory _SAYS_TOPIC["supplier"] |
| PRM-41 | prompts.py:1254 | _LANG_ASK | A language word needs an ask word (speak, बोल, में…) to be a request | CW | "English labels chahiye" mentions English but asks nothing | keep |
| PRM-42 | prompts.py:1258 (+1288-1289) | _SHORT_ASK_WORDS + ≤4 words | "In English", "English sir" count as a request with no ask word | CW | Comment 1256-1257 | keep |
| PRM-43 | prompts.py:1261 | _ENGLISH_WORD | The message names English | BI | Reply in the language the customer asks for (prompt LANGUAGE RULE) | keep |
| PRM-44 | prompts.py:1262 | _HINDI_WORD | The message names Hindi | BI | Same | keep |
| PRM-45 | prompts.py:1267 | _CANT_HINDI | "हिंदी कम समझ आती है" → English | CW | Call 23 (both languages in one line) | keep |
| PRM-46 | prompts.py:1268 | _CANT_ENGLISH | "English नहीं आती" → Hindi | CW | Call 23 | keep |
| PRM-47 | prompts.py:1270 | _ON_THE_PACK | Language words about labels, print, design or name are not a request | CW | "मेरे label English में हैं" switched the whole call to English | keep |
| PRM-48 | prompts.py:1272 | _SPEAK | …unless a speak verb is also there | CW | Exception to PRM-47 | keep |
| PRM-49 | prompts.py:1298-1305 | _number_line checks | caller_type, "+" and "+91" decide hidden / international / Indian; digits never reach the model | SC | "never say any number aloud", digits are private (1304) | keep |
| PRM-50 | prompts.py:1329-1330 | lead_context notes guard + [:600] | Team notes only on our own calls (an inbound caller ID is unsigned), cut to 600 chars | SC | Privacy (comment 1327-1328) | keep |
| PRM-51 | prompts.py:1340 | first_call_lead fields | With "Remember earlier calls" off, only name, phone and caller_type are shown | BI | The memory switch (off for testing since 2026-11-21) | keep |
| PRM-52 | prompts.py:1361 | inline "^rating" in interest_rules | The team's own lead-scoring scale replaces the general 1-10 scale | BI | Knowledge base "Lead scoring" (comment 1358-1359) | keep |
| PRM-53 | prompts.py:773, 776, 777 | address_parts | The quoted part of "Exact address:" is said first; "(full address:" is stripped | BI | The user, 2026-12-02: exact place on first ask (comment 744-746) | keep |
| PRM-54 | prompts.py:1024, 1136 | character limits 300 / 220 | Cut lengths for their rest text and her cut-off answer inside notes | PERF | Prompt size | keep |
| PRM-55 | prompts.py:1343 | build_system_prompt | Joins the static prompt and lead_context into one string | legacy | DEAD: no reference in backend/app or backend/tools, only tests (test_humanize.py, test_units.py). It was replaced by the cached static_system_prompt + lead_context split. Nothing is used ONLY by it: static_system_prompt is used in session, review/agent, stamp and 3 tools; lead_context in session, memory and 3 tools; now_line via lead_context | remove (dead, proven) after the 2 tests move to static_system_prompt + lead_context |

Counter sites → rows: 30 compiled = PRM-3 (_LETTER), 6, 7, 8, 9, 20, 21, 25-31 (7), 32, 33, 34, 35, 36, 37, 38, 39, 40, 41, 43, 44, 45, 46, 47, 48. 1 variable-built = PRM-23 (614). 11 inline = 473 PRM-13, 514 PRM-10, 773/776/777 PRM-53, 1361 PRM-52, plus the tokenisers 56 (PRM-3), 474 (PRM-12), 540 (PRM-19), 1288 (PRM-42) and 85 (not a decision). 25 lists = 10 decision lists (PRM-1, 2, 11, 12, 15, 16, 17, 18, 22, 42) + 15 not a decision (below).

Not a decision (prompts): OBJECTION_TAGS, CALL_REASONS (analysis schema enums); _DAYS, _MONTHS, _DAY_NAMES (date formatting); TONES, LANGUAGE_STYLES (settings → prompt text); ENGLISH_LINES, LISTENING_SOUNDS, ENGLISH_FILLERS, HELLO_REPLY, OPENING_REPLY, HEAR_YOU_REPLY, MOOD_NOTES, CHECK_IN_LINES (spoken or prompt text); inline 85 (fill_template space squeeze); relative_age's day/hour cut-offs (how an earlier call's age is worded); every *_NOTE string and note-building function body (prose).

### session.py

Scope: module-level regexes, word lists, pattern tables and inline literal re.* calls in D:\Heer-dev-s1\backend\app\services\session.py lines 85-1700 (+ inline 3842), plus literal-text `if`s and literal thresholds inside the small module-level functions there. File audited as on disk (uncommitted edit = `sales_profile` import + metrics lines 4603-4604 only; nothing in this region changed). Class logic (CallSession._turn_notes etc.) not audited.

Counter check: 75 literal compiled sites confirmed (1 = `_PUNCT` is a tokenizer, listed under "not a decision"); 0 variable-built; 15 inline (7 decide something, 8 are splitters/clean-ups); 31 string collections confirmed (2 are not decisions: LINE_DISPOSITIONS, READING_SWITCHES). One collection the counter missed: `_DAYS_SAID` (1440, a frozenset built from `"...".split()`), added as SES-118. Derived sets `_SINGLE_REACTIONS`, `_REACTION_WORDS`, `_GREETING_REACTION_WORDS` (from BACKCHANNELS/GREETING_WORDS) and `_KIT_SENDING` (from _EXPERT_PHRASES) are covered by their source rows. Regex fragments (`_A_COLOUR`, `_COLOUR_LIKE`, `_NOT_OURS`, `_NOT_PRINTED`, `_WHERE`, `_WORD_END`, `_SENT`, `_DELETE_WHAT`, `_DELETE_HOW`, `_DESIGN`) are covered by the regex they build.

DEAD: none. Every item is reached from live code: the module functions are called from CallSession._turn_notes / _respond / _last_check / _on_stt / _pick_filler / _note_cut / _her_questions / _claim_prefetch, and all of those are called. Two are live but switched off by default: LEDGER_WINDOW (only when `ledger_policy`, config.py:90 = False) and the KEEP_* noise-gate thresholds (only through final_gate behind noise_gate_v2).

items: 126 | business_invariant 23 | safety_compliance 5 | performance 4 | conversation_workaround 67 | legacy 2 | duplicate 24 | unclear 1 | DEAD 0

| id | file:line | name | what it decides (one line) | class | evidence | recommendation |
|---|---|---|---|---|---|---|
| SES-1 | session.py:91 | BACKCHANNELS | a line made only of reactions ("हाँ", "अच्छा ओह") is not a turn and does not stop her | performance | barge-in decision in _on_stt/_false_start must come in milliseconds, before any AI can read; call 77 added the "ओह/वाह" reactions; overlaps call_memory._OPENER (call_memory.py:906) | keep |
| SES-2 | session.py:100 | GREETING_WORDS | "Hello?" / "बोलिए" counts as a reaction while she greets or talks | duplicate | same hello words as prompts._HELLO_WORDS (prompts.py:528, used by hello_check) | merge with prompts._HELLO_WORDS |
| SES-3 | session.py:102 | MAX_BACKCHANNEL_WORDS (=5) | a run of up to 5 reactions still counts as one reaction | performance | used by is_backchannel and could_be_reaction (real-time barge-in) | keep |
| SES-4 | session.py:111 | _TRAILING_WORDS (+ sounds_unfinished "," "..." "-" endings) | a turn ending on "और/तो/and" is unfinished: wait 0.7 s more | performance | real-time end-of-turn cue, also used by end_of_turn.py:59; overlaps _CUT_OFF_WORDS (190) | keep |
| SES-5 | session.py:132 | _QUESTION_WORDS | a question word means "thinking" filler, not "अच्छा" | duplicate | same question words as _ASK_WORDS (session.py:139); is_question vs asks_for_info decide the same thing two ways | merge with _ASK_WORDS |
| SES-6 | session.py:134 | _QUESTION_STARTS | an English line starting "what/can/is..." is a question (filler choice) | duplicate | same as _ASK_STARTS (session.py:142) | merge with _ASK_STARTS |
| SES-7 | session.py:136 | _THINKING_MARKERS | which filler clips are "thinking" ones (हम्म, एक second) | performance | fillers exist to cover AI latency (_pick_filler, _maybe_filler); matches the filler TEXTS in settings, so a renamed filler silently changes class | keep |
| SES-8 | session.py:139 | _ASK_WORDS | a question word makes the line an ask (asks_for_info) | conversation_workaround | asks_for_info is the rules side of message reading's "ask" (message_reading.py:235, switch reading_asks); overlaps line_talk._ASKS (128), pressing._ASKS (207) | replace by the message reading after its evaluation |
| SES-9 | session.py:142 | _ASK_STARTS | "can/do/is..." as first word makes an ask | conversation_workaround | as SES-8 | replace by the message reading after its evaluation |
| SES-10 | session.py:143 | _ASK_TOPICS | "Rate?", "MOQ" alone are a question | conversation_workaround | comment: "Rate?" is a question in one word; also gates "मुझे rate चाहिए" | replace by the message reading after its evaluation |
| SES-11 | session.py:144 | _ASK_PHRASES | "बता दो", "suggest", "tell me" make an ask without a question word | conversation_workaround | phrase list in asks_for_info | replace by the message reading after its evaluation |
| SES-12 | session.py:148 | _CAN_YOU | "आप ... सकते हैं" is a request | conversation_workaround | one phrasing, asks_for_info | replace by the message reading after its evaluation |
| SES-13 | session.py:149 | _SAY_AGAIN | "फिर से बोलिए", "repeat" is not an ask | duplicate | same meaning as line_talk.cant_hear (_WHAT + _CANT_HEAR, line_talk.py:51/87/92), imported here as didnt_get_it | merge with line_talk.cant_hear |
| SES-14 | session.py:151 | _GO_AHEAD_WORDS | "हाँ जी बताइए" only invites her to speak: not an ask | conversation_workaround | overlaps endings._GOES_ON (endings.py:374) | replace by the message reading after its evaluation |
| SES-15 | session.py:154 | _SAY_AGAIN_WORDS | a line made only of "क्या बोला / सुनाई नहीं दिया" words is not an ask | duplicate | same as line_talk._WHAT/_WITH_WHAT word test (line_talk.py:87-95) | merge with line_talk.cant_hear |
| SES-16 | session.py:157 | _PRICE_WORDS | rate/price/discount words send the question to the expert | duplicate | implements the expert-boundary rule, but "asks the price" is also pressing._RATE (pressing.py:67) and order_size._PRICE (order_size.py:112) | merge with pressing._RATE |
| SES-17 | session.py:159 | _PRICE_PHRASES | "कितने का पड़ेगा", "सस्ता" (better rate for more) go to the expert | duplicate | team 2026-11-30 (never yes/no on cheaper); same meaning as pressing._RATE (pressing.py:67) | merge with pressing._RATE |
| SES-18 | session.py:163 | _EXPERT_WORDS | size/specs, payment, machines, GST, catalogue, compostable go to the expert | business_invariant | expert boundary (only price, exact specs, payment, complex work, missing facts go to the expert); literal list, KB-gated comments say delivery moved to KB 2026-11-30 | replace by the message reading after its evaluation (kind "expert") |
| SES-19 | session.py:181 | _EXPERT_PHRASES | "कितने साल", "भेज दो", "eco-friendly", big brands go to the expert | business_invariant | same rule; "eco-friendly" added after a blind practice call; feeds _KIT_SENDING | replace by the message reading after its evaluation (kind "expert") |
| SES-20 | session.py:190 | _CUT_OFF_WORDS | a 2-4 word line of only these ("तो कौन") is cut off, asks nothing | conversation_workaround | comment cites real calls; overlaps _TRAILING_WORDS (111) and message reading "garbled" | replace by the message reading after its evaluation |
| SES-21 | session.py:193 | _KIT_WORDS | a kit word makes a question about the kit (answered from KB) | duplicate | same meaning as call_memory._KIT (call_memory.py:585), pressing._KIT (pressing.py:166), session._SAMPLE (1432) | merge with call_memory._KIT |
| SES-22 | session.py:194 | _TEAM_WORDS | the line mentions our team/expert (push-back gate) | duplicate | same as session._OUR_TEAM (1426) and pressing._EXPERT (pressing.py:414) | merge with pressing._EXPERT |
| SES-23 | session.py:196 | _PUSH_BACK | "सब आपकी team करेगी तो आप क्या करेंगे": they want HER answer | conversation_workaround | one complaint family; makes asks_for_info true and picks OWN_ANSWER_NOTE | keep |
| SES-24 | session.py:202 | _WANTS_EXPERT | asks to be connected / book a meeting: our expert calls them | conversation_workaround | call 68 (comment); EXPERT_CALL_NOTE | keep |
| SES-25 | session.py:209 | _SAYS_A_TIME | a clock time ("3 बजे", "at 11") settles the call-back time | business_invariant | deterministic time reading like order numbers; feeds call_plan time_given and TIME_AGREED_NOTE; overlaps endings._ON_THE_DAY (endings.py:221), call_memory._ABOUT_A_CALL (268) | keep |
| SES-26 | session.py:215 | _CALL_ME | "call कर / phone लगा / call me" asks for a call | conversation_workaround | overlaps endings._A_CALL (endings.py:378), endings._CALL_LATER (222) | keep |
| SES-27 | session.py:217 | _PITCH_STARTS | her sentence starts "हम / our company / pouchwale" (pitch test part 1) | business_invariant | team rule "what we make said once" (calls 68-70); is_our_pitch -> _no_repeat_pitch | keep |
| SES-28 | session.py:219 | _PITCH_WHAT | pitch test part 2: names pouch/packaging | business_invariant | as SES-27 | keep |
| SES-29 | session.py:220 | _PITCH_MADE | pitch test part 3: "बनाते/make/manufacture" | business_invariant | as SES-27 | keep |
| SES-30 | session.py:221 | _ASKS_WHAT_WE_MAKE | "आप क्या बनाते हो" gets the what-we-make line | conversation_workaround | routes WHAT_WE_MAKE_NOTE; reading has topic "what_we_make" | replace by the message reading after its evaluation |
| SES-31 | session.py:225 | _ASKS_OUR_NAME | "आपके brand का नाम क्या है": answer is our name only | conversation_workaround | call 68, 2nd alternative added for call 104; overlaps _ASKS_WHO (1092) "आपका नाम" | replace by the message reading after its evaluation (about_us) |
| SES-32 | session.py:235 | _SLOW_DOWN (+ SLOW_DOWN_PACE 0.88) | "धीरे बोलिए": rest of the call at 0.88 speed | conversation_workaround | call 82 (promised slower, wasn't); literal pace in code | move number to knowledge base/settings |
| SES-33 | session.py:314 | ACK_MIN_WORDS (=8) | "अच्छा" only answers a message of 8+ words | conversation_workaround | user 2026-12-01 "अच्छा" timing; _tells_us_more | keep |
| SES-34 | session.py:315 | _NO_ACK | no "अच्छा" to a worry, problem, "but", "नहीं चाहिए" | conversation_workaround | comment: sounds as if she didn't care; _tells_us_more | keep |
| SES-35 | session.py:440 | _NEEDS_SOMETHING | words over her greeting that state a need are answered | conversation_workaround | call 97 (greeting stopped by a sound); overlaps endings._GOES_ON (374), call_memory._NEEDS_POUCHES (726) | keep |
| SES-36 | session.py:444 | _WHO_IS_IT | "कौन बोल रहा है" over the greeting is not answered | duplicate | same meaning as _ASKS_WHO (session.py:1092) "कौन ... बोल रह", "who is this" | merge with _ASKS_WHO |
| SES-37 | session.py:452 | clear_at_the_start: ≤6 words | a short who-is-it over the greeting waits | conversation_workaround | call 97 | keep |
| SES-38 | session.py:485 | _RHETORICAL | "नाम जानकर क्या करोगी" asks nothing | conversation_workaround | one phrasing family, stripped before asks_for_info | replace by the message reading after its evaluation |
| SES-39 | session.py:505-513 | asks_for_info literal ifs ("आप"+_CAN_YOU, "चाहिए"+topic, "?"+≥3 words, "पता नहीं") | ad-hoc ask/not-ask overrides | conversation_workaround | comments: "Omix Foods?" (recogniser "?"), "पता नहीं कितना चाहिए" answers us | replace by the message reading after its evaluation |
| SES-40 | session.py:514 | inline findall "[^।.?!？]+[?？]" + WHOLE_QUESTION_WORDS (=5) | a 5+ word question inside a longer line makes it an ask | conversation_workaround | recogniser puts "?" on short pieces ("ठीक है ना? Bye.") | replace by the message reading after its evaluation |
| SES-41 | session.py:535,578 | needs_expert / asks_gst_detail carve-out sets ({"total","टोटल"}, rate/total removed) | "total में GST?" is a GST ask, not a price ask | conversation_workaround | inline literal word sets in two functions | keep |
| SES-42 | session.py:547 | _ABOUT_OUR_WORK | "कितने pouch बना लेते हो", "which brands buy from you" go to the expert | business_invariant | facts we weren't given go to the expert | replace by the message reading after its evaluation (kind "expert") |
| SES-43 | session.py:551 | _KIT_PAYMENT | payment/UPI/WhatsApp in a kit question stays with her (KB) | conversation_workaround | carve-out from _EXPERT_WORDS for kit questions | replace by the message reading after its evaluation |
| SES-44 | session.py:554 | _KIT_ORDER | "sample kit order करना है" is about the kit, not the order | conversation_workaround | carve-out inside needs_expert | replace by the message reading after its evaluation |
| SES-45 | session.py:556 | _ABOUT_THE_ORDER | a kit question that mentions pieces/bulk/pouch rate is about the order | conversation_workaround | literal "199" excluded (kit charge hardcoded; KB has kit_shipping_amount) | move number to knowledge base/settings |
| SES-46 | session.py:560 | _ONE_TIME_CHARGE | "development/cylinder cost" is answered from the MOQ section, not the expert | conversation_workaround | comment cites the MOQ & orders section | replace by the message reading after its evaluation |
| SES-47 | session.py:563 | _GST_WORDS | GST/bill words removed from the expert words for a general GST ask | conversation_workaround | carve-out | keep |
| SES-48 | session.py:564 | _GST | the line (or a KB section) mentions GST | business_invariant | routes GST asks to the MOQ section or the expert; also tests KB text (knows_gst in _turn_notes) | keep |
| SES-49 | session.py:566 | _GST_DETAIL | GST rate, invoice, input credit stay with the expert | conversation_workaround | "GST bill मिलेगा?" got "हाँ, मिलेगा" 3 of 3 (comment) | keep |
| SES-50 | session.py:581 | _GST_PAPERS | GST paperwork asked (asks_gst_detail) | duplicate | near-subset of _GST_DETAIL (session.py:566): invoice/bill/input/credit/itc/percent/slab/return/refund | merge with _GST_DETAIL |
| SES-51 | session.py:591 | _MINIMUM | they ask our MOQ: minimum_note with the KB numbers | business_invariant | numbers from moq_rule(cfg) (good); overlaps order_size._OUR_MINIMUM (97), _STATES_MINIMUM (178) | keep |
| SES-52 | session.py:593 | _WHY | a "why" word (with MOQ: the expert explains) | duplicate | same as order_size._ASKS_WHY (order_size.py:117); also overlaps _WHY_NOT (1098) | merge with order_size._ASKS_WHY |
| SES-53 | session.py:600 | inline "हज़ार\|1,?000\|thousand" (asks_why_minimum) | "why 1000?" counts as asking why the minimum | business_invariant | literal MOQ 1000 in code; call 99 (she invented a reason in 6 of 8) | move number to knowledge base/settings |
| SES-54 | session.py:606 | _COLOUR_MATCH | they ask for an exact colour match: COLOUR_NOTE | business_invariant | no exact-colour promise; gated on KB "as close as possible"; overlaps reply_guard._EXACT_COLOUR (reply_guard.py:61, her side) | keep |
| SES-55 | session.py:615 | _THEIR_DAYS | "25 दिन में मिल जाएगा?" names their deadline | business_invariant | date promise goes by the KB delivery section (DEADLINE_NOTE); she said yes 2 of 2 | replace by the message reading after its evaluation (topic "date") |
| SES-56 | session.py:619 | _GET_THEM | the deadline line is about getting the goods | conversation_workaround | component of asks_if_by_then | replace by the message reading after its evaluation |
| SES-57 | session.py:630 | _NOT_THE_ORDER | a call/quote/design-ready time is not an order deadline | conversation_workaround | exclusion in asks_if_by_then | replace by the message reading after its evaluation |
| SES-58 | session.py:638 | _ASKS_WHEN | "quote कब तक मिलेगा" asks when, not how much | conversation_workaround | exemption in needs_expert; overlaps endings._A_TIME (endings.py:379), _ASKS_TEAM_WHEN (813) | keep |
| SES-59 | session.py:651 | _ASKS_LOCATION | "आपकी company कहाँ है", "कौन से city में" gets our address | conversation_workaround | call 104 (asked 3 times), "address छपवाना" exclusion; literal "अहमदाबाद/gujarat" inside | replace by the message reading after its evaluation (about_us) |
| SES-60 | session.py:675 | _ASKS_DELETE | delete my recording/number/data: DELETE_REQUEST_NOTE, a person decides | safety_compliance | privacy/deletion (5.6, 2026-11-30); overlaps analysis.py:226 post-call "deletion_request" | keep |
| SES-61 | session.py:684 | _NO_DESIGN | "मेरे पास design नहीं है": NO_DESIGN_NOTE (design library) | conversation_workaround | opposite of call_memory._HAS_DESIGN (call_memory.py:326) | keep |
| SES-62 | session.py:693 | _REFUSED | gutka / pan masala: no quantity note, no pressing | business_invariant | products we refuse, literal in code (not from Boundaries, unlike refused.rule_on); refused.py:6 says these were refused here before | move number to knowledge base/settings (Boundaries) |
| SES-63 | session.py:694 | _KIT_NAMED | she has already named the sample kit: offered once | business_invariant | team rule kit once (kit_was_offered); overlaps _OFFERS_KIT (1433) | keep |
| SES-64 | session.py:736 | inline "हज़ार\|1,?000\|thousand" (_order_note) | her last line named the MOQ: "less?" gets asks_for_less_note | duplicate | same literal as SES-53 (session.py:600); MOQ 1000 hardcoded twice although rule[1] is in scope | merge with SES-53, use moq_rule(cfg) |
| SES-65 | session.py:765 | _TEAM_CONTACTS_THEM | she has said "team will contact you" | duplicate | same meaning as gives_next_step (session.py:1462) and _SAID_NEXT_STEP (1342) | merge with gives_next_step |
| SES-66 | session.py:768 | _ASKS_LESS | "थोड़ा कम नहीं हो सकता?" asks for a smaller quantity | conversation_workaround | answer number from rule[1] (KB) | keep |
| SES-67 | session.py:788 | _UNSURE | "पता नहीं / not sure / confused" | duplicate | same meaning as call_memory._SAYS_UNSURE (call_memory.py:269); overlaps line_talk._UNDECIDED (78) | merge with call_memory._SAYS_UNSURE |
| SES-68 | session.py:794 | _STYLE | the unsure-ness is about pouch type/style/design: kit helps | conversation_workaround | team 2026-11-30 rule (kit at any quantity), detection by words; overlaps order_size._TYPE_WORDS | keep |
| SES-69 | session.py:798 | _NOT_STYLE | size/quantity/date/price words: not about the type | conversation_workaround | exclusion in unsure_of_the_type | keep |
| SES-70 | session.py:813 | _ASKS_TEAM_WHEN | "आपकी team कब call करेगी": TEAM_WHEN_NOTE | conversation_workaround | phrasing list | keep |
| SES-71 | session.py:819 | _ASKS_NUMBER_SOURCE | "मेरा number कहाँ से मिला": Boundaries' own sentence | safety_compliance | privacy/TRAI answer; gated on Boundaries text; prompts.py:1096 | keep |
| SES-72 | session.py:824 | _ASKS_IF_AI | "क्या आप AI हो / robot": AI_QUESTION_NOTE | safety_compliance | AI disclosure; overlaps review/evidence.py:80 (post-call) | keep |
| SES-73 | session.py:831 | _ASKS_VISIT | "factory visit कर सकते हैं": visit_note from Settings | conversation_workaround | routes to KB/settings note | replace by the message reading after its evaluation (about_us) |
| SES-74 | session.py:848 | _ORDER_STATUS | "मेरा order कहाँ तक पहुँचा": their own order status | conversation_workaround | ORDER_STATUS_NOTE; also excluded from the location ask | keep |
| SES-75 | session.py:861 | inline exclusion in asks_when_team | "कब call करूँ?" / order or kit words: not our team's time | conversation_workaround | comment: them calling us is no promise | keep |
| SES-76 | session.py:868 | _GUJARAT (+ inline name match 893) | the customer is in Gujarat: kit days for Gujarat | business_invariant | geography literal, the days themselves from the Sample kit section (good) | keep |
| SES-77 | session.py:875 | _OUTSIDE | a named place outside Gujarat | business_invariant | geography literal; partial list (unknown cities give no note) | keep |
| SES-78 | session.py:881 | _DAYS_ASKED | the line asks how many days | conversation_workaround | kit_place gate; overlaps _ASKS_WHEN (638), _THEIR_DAYS (615) | keep |
| SES-79 | session.py:883 | _KIT_OR_DELIVERY | the line is about the kit or delivery | conversation_workaround | kit_place gate; overlaps _KIT_WORDS (193) | keep |
| SES-80 | session.py:906 | _OUR_AREA | she has said we are near Ahmedabad | legacy | company area literal in code; remnant of the area-then-place rule removed 2 Dec (location_note docstring) | move number to knowledge base/settings (derive from exact_address) |
| SES-81 | session.py:909 | _OUR_PLACE | she has given the exact place (GIDC/Mehsana) | legacy | company place literal; same two-step remnant (area_told/place_told -> where_next_note) | move number to knowledge base/settings (derive from exact_address) |
| SES-82 | session.py:923 | _WANTS_DETAIL | "explain / difference / क्यों": DETAIL_NOTE (longer reply) | conversation_workaround | two short sentences can't explain; overlaps _WHY (593) | replace by the message reading after its evaluation (topic "process") |
| SES-83 | session.py:942 | _TALKS_LATER | "आगे team से बात करूँगा": no connect request now | conversation_workaround | exclusion for _WANTS_EXPERT; overlaps endings._CALL_LATER (222), reading wants "later" | keep |
| SES-84 | session.py:951 | _WANTS_TO_SPEAK | "रुको, मेरी बात बाकी है": LET_THEM_TALK_NOTE | conversation_workaround | blind practice call (prompts.py:795) | keep |
| SES-85 | session.py:956 | WANTS_TO_SPEAK_WORDS (=8) | only lines of ≤8 words count | conversation_workaround | "in a longer line they are saying it already" | keep |
| SES-86 | session.py:976 | _NAMES_A_KIND | "flat bottom pouch बनाते हो?" asks about one kind, not what we make | conversation_workaround | real-model check 2026-11-30 (2 in 4 wrong); overlaps order_size._TYPE_WORDS (order_size.py:427) | merge with order_size._TYPE_WORDS |
| SES-87 | session.py:988 | _ASKS_ABOUT_OUR_COMPANY | "अपनी company के बारे में बताइए": COMPANY_INTRO_NOTE | conversation_workaround | real-model check (1 in 4 misread) | replace by the message reading after its evaluation (about_us) |
| SES-88 | session.py:1002 | _ASKS_IF_WE_DESIGN | "design बना देंगे?": DESIGN_NOTE (design library) | conversation_workaround | team 2026-11-25 | keep |
| SES-89 | session.py:1011 | _ASKS_PRINT_TECH | "कौन सी printing technology": only the KB line | conversation_workaround | model added claims 2 of 4 | replace by the message reading after its evaluation (topic "process") |
| SES-90 | session.py:1022 | _NAMES_OUR_TECH | "Hybrid LED क्या होता है" is not the tech question | business_invariant | our tech name literal in code (call 103); _turn_notes also tests "hybrid led" in KB text | move number to knowledge base/settings |
| SES-91 | session.py:1041 | _ASKS_WHICH_COMPANY | "आप कौन सी company से": intro with our name | conversation_workaround | call 104; overlaps _ASKS_WHO 3rd branch (1095) | replace by the message reading after its evaluation (about_us) |
| SES-92 | session.py:1049 | _NO_ACK_BEFORE | no "अच्छा" before her "माफ़/हाँ/नहीं/धन्यवाद..." | conversation_workaround | ack_fits | keep |
| SES-93 | session.py:1053 | _OWN_ACK | her own leading "अच्छा," is dropped when the ack clip played | conversation_workaround | nothing-said-twice for one word | keep |
| SES-94 | session.py:1054 | _ONLY_ACK | a first piece that is only "अच्छा" gets no ack clip | conversation_workaround | ack_fits | keep |
| SES-95 | session.py:1086 | inline strip "हाँ जी\|जी\|अच्छा," before our name | rewrites her opening when our name is put in front | conversation_workaround | with_our_name (user rule our name, call 104) | keep |
| SES-96 | session.py:1081 | with_our_name: literal "पाउचवाले" | our name counts as present when written in Hindi | business_invariant | brand spelling literal; the name otherwise comes from cfg | move number to knowledge base/settings |
| SES-97 | session.py:1092 | _ASKS_WHO | "आपका नाम", "कौन बोल रहा है", "who is this": say our name | conversation_workaround | call 104 / user rule our name; asks_who_we_are + asks_about_us | replace by the message reading after its evaluation (about_us) |
| SES-98 | session.py:1097 | _FOR_WHOM | "और किसकी करते हो?" asks about us | conversation_workaround | single phrasing | replace by the message reading after its evaluation |
| SES-99 | session.py:1098 | _WHY_NOT | "क्यों नहीं बनाते?" is not an about-us ask | conversation_workaround | exclusion; overlaps _WHY (593) | keep |
| SES-100 | session.py:1120 | is_cut_off: 2-4 words | a short fragment of little words asks nothing | conversation_workaround | with _CUT_OFF_WORDS | replace by the message reading after its evaluation |
| SES-101 | session.py:1286 | _CAN_YOU_HEAR | any "आवाज/सुनाई/hear": AI answers despite drug refusal | duplicate | line check is line_talk._CHECKS (line_talk.py:104) / prompts.hello_check (536), which refusal_reply already calls; this one also matches any "आवाज" | merge with line_talk.checks_line |
| SES-102 | session.py:1316 | breaks_refusal literal "ूँगी/ूंगी" | her "I will call" counts as a promise to a drug customer | safety_compliance | drug refusal: no call back | keep |
| SES-103 | session.py:1336 | _CLOSES | which endings get a goodbye straight away | business_invariant | only the customer ends a call: only their own endings (bye, no, wrong number, nothing more, call back settled) | keep |
| SES-104 | session.py:1341 | ANYTHING_ELSE_WORDS (=8) | a short "और कुछ?" is swapped for a steady check-in clip | conversation_workaround | _her_questions | keep |
| SES-105 | session.py:1342 | _SAID_NEXT_STEP | she has given the next step (team will call/send) | duplicate | same meaning as gives_next_step (session.py:1462) and _TEAM_CONTACTS_THEM (765) | merge with gives_next_step |
| SES-106 | session.py:1426 | _OUR_TEAM | her sentence names our team/expert | duplicate | same as pressing._EXPERT (pressing.py:414) and _TEAM_WORDS (194) | merge with pressing._EXPERT |
| SES-107 | session.py:1427 | _REACHES_THEM | her sentence says we will call / send the quote | business_invariant | next step said once; no call/quote under the MOQ (team 2026-11-30); also drug refusal | keep |
| SES-108 | session.py:1431 | _WILL | future-tense verb ending / "will" | duplicate | same as pressing._WILL (pressing.py:438, which adds "can") | merge with pressing._WILL |
| SES-109 | session.py:1432 | _SAMPLE | her sentence mentions sample/kit | duplicate | same alternation as call_memory._KIT (call_memory.py:585), pressing._KIT (166) | merge with call_memory._KIT |
| SES-110 | session.py:1433 | _OFFERS_KIT | her sentence offers the kit: left out after the first time | business_invariant | team rule kit once (not_needed) | keep |
| SES-111 | session.py:1436 | _FOR_A_POUCH | her sentence gives pouch advice: barred to a drug customer | safety_compliance | refuse illegal drugs (refused.py); breaks_refusal | keep |
| SES-112 | session.py:1439 | _ABOUT_KIT | they asked about the kit, so the offer may stay | business_invariant | exception to kit-once; literal "199" (kit charge) | move number to knowledge base/settings |
| SES-113 | session.py:1443 | _ABOUT_NEXT_STEP | they asked about the next step, so it stays | conversation_workaround | call 81 ("अभी तुरंत करवा दीजिए") | keep |
| SES-114 | session.py:1446 | _BARE_THANKS | a bare "धन्यवाद" after other sentences is dropped | conversation_workaround | one phrasing of nothing-said-twice; overlaps endings._THANKS (endings.py:81) | keep |
| SES-115 | session.py:1448 | _SORRY | a second "माफ़ कीजिए" in a row is dropped | conversation_workaround | practice call: 11 of 11 replies began with it | keep |
| SES-116 | session.py:1476 | inline "\b(?:am\|pm\|between)\b" (_when_said) | her sentence names a clock time | duplicate | same as _SAYS_A_TIME (session.py:209), called on the line before it | merge with _SAYS_A_TIME |
| SES-117 | session.py:1487 | not_needed: ≥3 words | an identical sentence of 3+ words is "repeated" | business_invariant | team rule nothing said twice | keep |
| SES-118 | session.py:1440 | _DAYS_SAID (missed by counter) | day / time-of-day words in her next-step sentence | duplicate | same meaning as endings._DAY (endings.py:200) | merge with endings._DAY |
| SES-119 | session.py:1528 | _WOW | "अरे वाह" opening becomes "अच्छा" | conversation_workaround | call 74; 20 of 492 replies (user taste) | keep |
| SES-120 | session.py:1551 | MIN_UNHEARD_WORDS (=3) | a cut that missed <3 words counts as heard | conversation_workaround | _note_cut | keep |
| SES-121 | session.py:1550 | SPEECH_WORDS_PER_SEC (=2.5) | estimates heard words when sentence audio length is unknown | unclear | an estimate, not a meaning rule; fits no class | keep |
| SES-122 | session.py:1588 | inline "[।.!]" (finish_cut_answer) | missed part that is only her question is not finished | conversation_workaround | measured 0 of 4 right with a note on the real model | keep |
| SES-123 | session.py:1591 | _HESITATIONS | hesitation sounds dropped when matching partial vs final (prefetch) | duplicate | purpose performance; same meaning as end_of_turn._HESITATION_END (end_of_turn.py:27) | merge with end_of_turn._HESITATION_END |
| SES-124 | session.py:1592 | _NUMBER_WORDS | Hindi number words as digits for partial/final match | duplicate | purpose performance (prefetch); same table as numbers._WORD_VALUE (numbers.py:75) | merge with numbers._WORD_VALUE |
| SES-125 | session.py:1694 | LEDGER_WINDOW (=6) | an open question older than 6 of their lines is not brought back | conversation_workaround | "no nagging"; only with ledger_policy (config.py:90, off by default) | move number to knowledge base/settings |
| SES-126 | session.py:290-292,418 | background_v2 thresholds KEEP_WORDS 3, KEEP_VOICE_SHARE 0.5, KEEP_REF_RATIO 0.6 | a quiet transcript of 3+ clear words at 60% of their usual level is the customer's, not background | conversation_workaround | audit S-2 (soft-spoken customer), call 104 noise drop; only via final_gate behind noise_gate_v2 | move number to knowledge base/settings |

Not a decision (counted, no row): `_PUNCT` (107, tokenizer; byte-identical to endings._SPLIT endings.py:27, duplicate tokenizer), `LINE_DISPOSITIONS` (301, metrics enum), `READING_SWITCHES` (1668, map of decision -> config switch), output text `ERROR_LINE` (320), `CUT_LINE` (321), `PRINT_TECH_NOTE` (1015) and the carry_on reply strings (1408-1419); inline splitters/clean-ups 627 (asks_if_by_then sentence split), 807 (unsure_of_the_type question split), 893 (kit_place name match built from SES-76/77), 1079 (with_our_name normalise), 1458 (_her_sentences split), 1504 (not_needed question split), 1523 (Devanagari test picks Hindi/English form of the trimmed apology), 3842 (_no_long_numbers whitespace collapse); state-code tuples in refusal_reply/told_already/pressed ("they are busy", "no_calls"...).
Out of scope here (module-level timing/audio constants, not text): HELLO_WAIT_SEC, INBOUND_HELLO_WAIT_SEC, GREETING_TAIL_SEC, OPENING_WAIT_SEC, UNFINISHED_GRACE_SEC, MAX_HISTORY_MESSAGES, FILLER_MAX_SEC, HEDGE_SEC, FIRST_TOKEN_SEC, ANSWER_WAIT_SEC, LINE_SORRY_SEC, LINE_BACK_WAIT_SEC, MAX_LINE_SORRIES, READ_MAX_SEC, READ_GRACE_SEC, VOICED_RMS, VOICE_BEFORE_SEC, SAME_BREATH_SEC, NO_VOICE_SHARE, NO_VOICE_MIN_FRAMES, NOISE_MAX_WORDS, MAX_DISCARDS_KEPT, MAX_LINES_KEPT, MAX_TRACE_KEPT, READING_WAIT_SEC, MAX_SAID_KEPT, NO_FINAL_SEC, ANSWER_AGAIN_SEC, MAX_FAILED_REPLIES, LISTENING_VOLUME, LISTEN_AFTER_SEC, LISTEN_GAP_SEC, LISTEN_PAUSE, QUICK_REPLY_LIMIT, QUICK_REPLY_ECHO_SEC, FALSE_START_HEARD_SEC, FALSE_START_FINAL_SEC, READING_DECIDES_SEC; silence_started's 4 s.
Literal KB facts found in code (flag "literal"): MOQ 1000 (SES-53, SES-64), kit charge 199 (SES-45, SES-112), Ahmedabad/GIDC/Mehsana (SES-59, SES-80, SES-81), "Hybrid LED" (SES-90), "पाउचवाले" (SES-96), gutka/pan masala refusal (SES-62).

## Appendix: class rules and notes used by each module group

<!-- rows-prompts-memory.md -->
Abbreviations used in the class column: BI = business_invariant, SC = safety_compliance, PERF = performance, CW = conversation_workaround, DUP = duplicate. MR = the planned message reading (message_reading.py, switched off). Line numbers are from the D:\Heer-dev-s1 working copy. session.py is modified there and sales_profile.py is untracked (another chat's work), so line numbers in those two files may move.

<!-- rows-endings-group.md -->
#### Group: endings group (endings, pressing, line_talk, question_ledger, message_reading, line_reader, ask_reader, end_reader)

Source: D:\Heer-dev-s1\backend\app\services (66ae5ea worktree; read only). Refs from refs.json, checked with grep.
Class rule used: a detector that directly carries a team/user rule (only the customer ends a call, Do-Not-Call, the
user's 3-ask closing rule, nothing said twice) = business_invariant / safety_compliance; an exception or word list added
for one call or phrasing = conversation_workaround; a word gate or number that only decides whether/how an AI request is
sent = performance. BI = business_invariant, SC = safety_compliance, PERF = performance, CW = conversation_workaround,
DUP = duplicate.

<!-- rows-order-group.md -->
#### Group: order group (order_size, order_reader, numbers, hindi_words, shipping_price, reply_guard)

Worktree D:\Heer-dev-s1 at 66ae5ea, read only. Line numbers are from that tree.
Rule for the order_size context patterns: numbers are read by code on purpose (verified fact), so the number reading
itself (_RANGE, _ONE, units, designs) is business_invariant. The many "does this sentence make it an order?" cues guess
meaning from particular phrasings (the docstring names the misreads they fix), so they are conversation_workaround. On
lines with a number of 1,000 or less they are cross-checked by order_reader (live AI, combine()), so "keep" is the usual
recommendation, not "replace by the message reading" (message_reading does not cover order sizes).

<!-- rows-order-group.md -->
#### Cross-module notes (order group)
- Literal MOQ "1,000" outside KB: OS-39, OS-45, RG-8, order_reader PROMPT examples; also session.py:600 and :736 (out of scope). KB reader: knowledge.moq_rule / special_types.
- Literal special-type list outside KB: OR-3 (TYPES + PROMPT), with a real failure path through combine().
- Number lexicon kept in 5 places: numbers (canonical), shipping_price SP-3/SP-4, reply_guard RG-9/RG-10, session._NUMBER_WORDS (session.py:1592), early_reply._ENGLISH_NUMBERS (early_reply.py:41).