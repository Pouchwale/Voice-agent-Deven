# Voice Agent — AI Outbound Calling in Hinglish

The voice agent calls your lead lists in natural **Hinglish** (Indian accent, Hindi + English), asks your qualification questions, and sorts every lead into **Cold / Warm / Hot** with a **1–10 rating**, so your BDE team only spends time on the hot ones. Every call's **recording and transcript** is saved for review. It also **answers inbound calls** to your number: it recognises the caller by their number, greets known customers by name and remembers what they needed on earlier calls. Every customer has a **timeline** of all calls in both directions.

```
Lead list ──► Campaign dialer ──► Plivo (or Vobiz) ──► customer's phone
                                      │  live audio (μ-law 8 kHz, both ways)
                                      ▼
            Sarvam Saaras v3 realtime STT ──► GPT-4o-mini ──► Sarvam Bulbul v3 TTS
                                      │
                                      ▼
     SQLite: transcript + recording ──► post-call AI summary, rating /10, Cold / Warm / Hot
                                      │
                                      ▼
   Next.js dashboard: Lead board (Kanban), Analytics, PDF/CSV reports, Live monitor, Settings
```

| Part | Tech |
|---|---|
| Backend | Python 3.13, FastAPI, SQLAlchemy 2 + SQLite (WAL), Prisma-compatible schema |
| Frontend | Next.js 15 (React 19), Tailwind, anime.js, three.js, SWR. Fonts Inter + Hanken Grotesk, blue/white theme from the PouchWale logo; optional **PouchWale design** (switch in the top bar, Mada + Mulish) |
| Telephony | Plivo (active) or Vobiz, switched with `TELEPHONY_PROVIDER`: outbound and inbound calls, bidirectional media stream, call recording |
| Speech-to-text | Sarvam **Saaras v4** realtime streaming (`saaras:v4`, `codemix` = Hindi in Devanagari + English words in English), chosen on 2026-11-25 over `saaras:v3-realtime`: word errors 12.8% -> 9.5% (`stt-benchmark/2026-11-25`, measured with `backend/tools/stt_benchmark.py`). **Keep `SARVAM_STT_KEYTERMS` empty**: on a real call (30 Nov) a list of key terms never let "quad seal" through (0 of 7) and put listed words in customers' mouths ("decide नहीं किया" became "side seal pouch"). Without it the sound-alikes ("cord seal", "code seal") are put right by `services/hearing.py`. A transcript with no human voice behind it (traffic, rumble) is not answered |
| Text-to-speech | Sarvam **Bulbul** streaming. The voice chosen in **Settings → Voice** decides the model: the "(v4)" voices (e.g. Sarika · conversational) use **Bulbul v4** (`bulbul:v4-flash`), the older voices use **Bulbul v3** (`SARVAM_TTS_MODEL`, default voice `suhani`) |
| Brain | OpenAI **gpt-4.1-mini** (`OPENAI_MODEL`), max 120 tokens, temperature 0.6. Chosen on 2026-11-20 over gpt-4o-mini: same reply quality, first sentence ~0.2 s sooner (`backend/tools/llm_compare.py` compares models on the real prompt) |

---

## 1. Run it locally

Ports **8100** (backend) and **3100** (frontend) are used so this runs next to your other projects.

Easiest: double-click **`start-all.bat`**. It starts the backend, the tunnel and the dashboard, each in its own window, and only the parts that are not running yet (so after a computer restart, or when one window was closed, just run it again). Or one by one:

```powershell
.\start-backend.ps1     # creates the venv on first run, then http://localhost:8100
.\start-tunnel.ps1      # ngrok: https://enjoyable-cubbyhole-straw.ngrok-free.dev -> :8100
.\start-frontend.ps1    # http://localhost:3100
```

Manual equivalent:
```powershell
cd backend; python -m venv .venv; .\.venv\Scripts\pip install -r requirements.txt
copy .env.example .env                                   # fill in the keys below
.\.venv\Scripts\python -m uvicorn app.main:app --host 0.0.0.0 --port 8100
cd ..\frontend; npm install; npm run dev                 # :3100
```

### Keys (`backend/.env`, never in `.env.example`)
| Variable | What |
|---|---|
| `OPENAI_API_KEY` | OpenAI key (live calls use `OPENAI_MODEL`, gpt-4.1-mini) |
| `SARVAM_API_KEY` | Sarvam AI subscription key (STT + TTS) |
| `TELEPHONY_PROVIDER` | `plivo` (default) or `vobiz`: which phone provider places and receives calls |
| `PLIVO_AUTH_ID`, `PLIVO_AUTH_TOKEN` | Plivo console → Overview → Auth ID / Auth Token |
| `PLIVO_FROM_NUMBER` | Your Plivo Indian number (caller ID), e.g. `+918071387423` |
| `VOBIZ_AUTH_ID`, `VOBIZ_AUTH_TOKEN`, `VOBIZ_FROM_NUMBER` | Only when `TELEPHONY_PROVIDER=vobiz` (kept so you can switch back) |
| `PUBLIC_BASE_URL` | Public HTTPS URL of this backend (your ngrok URL) |

Then open **Settings → Test providers**: OpenAI, Sarvam voice (REST + live streaming), Sarvam speech recognition and the active phone provider (Plivo or Vobiz) each show pass/fail with latency.

**Try it without a phone:** **Test agent** (top bar) → Start. You talk to the agent through your browser mic with the same brain, voice and silence rules as a real call. Use headphones.

**Voice samples:** `voice-samples/` has the same greeting in 8 Sarvam female voices. `voice-samples/compare/` puts the current voice (Bulbul v3 Suhani) next to Sarvam's newer **Bulbul v4** female personas made for customer and sales calls (Aparna, Aarti, Ritu, Simran, Ishita, Sarika), all saying the same greeting. Pick one in **Settings → Voice** (the "(v4)" entries) and use **Preview voice**; v4 voices stream just as fast on calls (~220 ms to first audio, measured).

---

## 2. Going live with phone calls (Plivo, or Vobiz)

The phone provider is chosen by `TELEPHONY_PROVIDER` in `backend/.env` (`plivo` or `vobiz`). Both read the same XML and stream the same call audio, so everything else (agent, recordings, inbound, reports) works the same with either; switching is one word plus a backend restart. Plivo's webhooks live under `/plivo/*`, Vobiz's under `/vobiz/*`.

1. **Public HTTPS URL:** `start-tunnel.ps1` (ngrok) and `PUBLIC_BASE_URL` in `backend/.env`. The provider calls the webhooks and opens the audio WebSocket on it.
2. **Production hosting must be in India** (e.g. AWS `ap-south-1` Mumbai). Indian call audio has to stay in India ("media anchoring", hangup cause 2070 otherwise). It also lowers reply latency.
3. **Provider account:** India-registered business with KYC approved and a rented Indian number as caller ID. On Plivo the account must be in the India data region, the number's compliance application must be *accepted*, and a trial account can only call its verified (sandbox) numbers. Promotional calls need a 140-series number.
4. **Compliance (TRAI):** one check before every outbound call (`services/compliance.py`): **DNC** leads are never dialed; **Call now**, campaigns and call-backs all keep to the calling days and window in Settings → Calling window (default every day, 09:30–19:30 IST), which can never reach outside 09:00–21:00 IST. A call-back the customer asked for (`callback_reason` on `POST /api/calls`) may go outside the days and window, never outside 09:00–21:00, and the activity log keeps its reason. **Consent required** (off until the rule is confirmed) phones only leads whose consent (`consent_at`, from the lead or a CSV "consent date" column) is no older than the days set. Every decision is in the backend log (`compliance: ...`); a campaign item refused for Do-Not-Call or consent shows why. The 09:00–21:00 bounds and the consent rule are for counsel to confirm.
5. Place one call from **Leads → Call now**, watch it on **Live**, then start campaigns.

Every call is recorded twice: a local stereo WAV (left = customer, right = agent, `backend/data/recordings/`) and the provider's own recording as a backup.

**A call that would go dead is not dialed.** Two problems make a call ring and then drop at once: the voice service (Sarvam) has no credit left, or the ngrok tunnel is not running (the phone company then can't reach the agent). Just before dialing, the backend checks for both. When one is proven, the customer's phone never rings and **Call now** says why: *"Cannot place call: Sarvam (the voice service) has no credits left. Add credits in the Sarvam dashboard, then call again."* or *"Cannot place call: The ngrok tunnel is not running. Run start-all.bat, then call again."* Nothing is saved and the lead is not touched. A running campaign pauses instead of using up its list; resume it once the problem is fixed.
- The credit check runs only after something failed (a call that ended with an error, a greeting the voice service refused), so a normal call is not slowed down. It costs two characters of Sarvam credit, and the first good answer switches it off again.
- The tunnel check asks the public link (`/plivo/ping`) at most once a minute.
- A check that gets no clear answer never holds a call back.
- A call that ended with an error while Sarvam had no credit says so on its call page.

### Inbound calls (customers calling your number)
1. Open **Inbound** → **Connect inbound on Plivo** (or Vobiz). This creates (or updates) the provider application `GP3-Voice-Agent-Inbound` with this backend's answer + hangup URLs and attaches your number to it. If the number currently goes somewhere else (an IVR app or a SIP trunk) you are shown where, and asked before it is moved; **Disconnect** puts the previous routing back.
2. Call your number from a mobile to test. The card shows the last inbound call received.
3. If the ngrok URL ever changes, the card says so: click **Connect** again. To revoke a leaked inbound URL, change `INBOUND_TOKEN_SALT` in `backend/.env` and connect again.

Notes: trial numbers and 140/160-series numbers can't receive inbound calls. The agent answers only while this computer, the backend and the tunnel are running; calls that ring while it is offline are added later as **missed** calls (from the provider's call records, every 10 minutes), so the team can call back.

| Situation | What happens |
|---|---|
| Known customer calls | Number matched (mobile or landline, any format) → greeted by name; the agent remembers earlier calls (product, quantity, what we promised, call-back time) and confirms instead of re-asking |
| New number calls | A lead is created (source "Inbound call"); the agent asks their name; after the call name/company/city are filled in from the conversation |
| Hidden / international number | Answered normally; no lead is created for hidden numbers (or foreign numbers unless `ALLOW_INTERNATIONAL=true`) |
| Inbound switched off, all lines busy, or AI keys missing | The caller hears the unavailable message (or a busy tone, see Settings → Calling) and the call is logged as **missed** for call-back |
| Caller hangs up before the agent speaks | Logged as missed, shown under **To call back** |
| A campaign is dialing the same person while they call us | Our dial is cancelled (no attempt used); after an inbound conversation their pending campaign items are marked done, so they aren't cold-called right after |
| We call back a missed caller | The agent opens with "आपने हमें call किया था…" instead of the cold-call opener |

Two lines are always kept free for inbound callers while campaigns run. Both **Inbound calling** and **Outbound calling** can be switched off in Settings → Calling (both are on by default).

### Security
- **The tunnel exposes only phone-provider paths.** `start-tunnel.ps1` uses `ngrok-policy.yml`: anyone opening the ngrok URL sees 404 for the dashboard, API and docs; only `/plivo/*` and `/vobiz/*` (with per-call secret tokens, and a separate secret for the inbound URLs) gets through.
- **Inbound privacy.** Caller ID can be faked, so on inbound calls the agent greets by name but shares specifics (quantities, quotes) only after the caller brings them up, never reads out internal notes, and stops if the caller says they are someone else. More than 5 calls from one number in 10 minutes get a busy tone.
- **Dashboard login.** On this computer (`localhost`) no login is needed. From any other machine the dashboard asks for `DASHBOARD_PASSWORD` (set it in `backend/.env`; empty = local only). `REQUIRE_LOGIN_LOCAL=true` asks for it on this computer too. Login attempts are rate-limited; requests from other websites are blocked.
- **Toll-fraud guard.** Only Indian `+91` numbers can be stored or dialed unless `ALLOW_INTERNATIONAL=true`.
- **Data safety.** CSV exports are protected against spreadsheet formula injection; recording downloads send provider credentials only to that provider's own hosts; uploads and audio frames are size-capped.
- Keep real keys only in `backend/.env` (never in `.env.example`).

### Alerts (who is told when something breaks)
The backend emails the team and/or posts to a team chat when OpenAI or Sarvam runs out of credit or rejects its key, when 3 calls fail on the provider side within 10 minutes, when a campaign is paused, when the ngrok tunnel is offline at dial time, and when the backend starts again after it stopped without a clean shutdown (a closed terminal, a crash, the PC switched off). Each alert goes at most once every 30 minutes, never carries customer details, and never delays a call. Set it up in `backend/.env` (`ALERT_EMAIL_TO` with `SMTP_*`, and/or `ALERT_WEBHOOK_URL`; see `.env.example`), restart the backend, then send a test with `POST /api/alerts/test` (or from `http://localhost:8100/docs`). Every alert is kept in the `alerts` table (`GET /api/alerts`). A PC that is off or asleep can't alert by itself: that needs an outside uptime check.

### Staying up without anyone at the PC (supervisor)
`ops\install-tasks.ps1` (elevated Windows PowerShell; try `-WhatIf` first) makes Heer's backend and ngrok tunnel start at boot, before anyone logs in, and keeps them running: two Task Scheduler tasks (`\Heer\Heer backend`, `\Heer\Heer tunnel`) run `ops\heer-supervisor.ps1`, which restarts a part that exits (within seconds) or stops answering its health check (3 checks, 30 s apart), never starts a second copy, and alerts the team when a part fails to start 3 times in a row or the tunnel had to be restarted. It also sets "never sleep / never hibernate" on mains power (the old values are saved in `backend\data\power-before-heer.json`). `ops\uninstall-tasks.ps1` undoes all of it. Logs: `backend\data\logs\supervisor-backend.log`, `supervisor-tunnel.log`, and the parts' own console output next to them. `start-all.bat` still works and skips whatever already runs, so with the tasks installed it only starts the dashboard. `ops\check-supervisor.py` re-checks the supervisor on port 8101 with throwaway data (a copy of the project without `backend\.env`).

### Deploying a new version safely (releases)
The live Heer never runs a folder that is being edited, and an update cuts no call (audit T-5):
- **Releases:** `ops\deploy.ps1 -Source <a checkout>` copies the code git knows (no `.env`, no data, no tests) to
  `D:\Heer-releases\<id>` (id = the git commit, plus `-dirty-<hash>` with uncommitted changes), checks that the backend
  code loads and builds the dashboard there. `D:\Heer-live` is a junction to the release that runs; the supervisor tasks
  start the backend, tunnel and dashboard from it. Data and keys never move: the release's `RELEASE.json` names them
  (`D:\GP3 Voice Agent\backend\data` and `backend\.env`; the shared `backend\.venv` and `frontend\node_modules` are linked,
  so releases and `node_modules` must be on the same drive).
- **Deploy:** add `-DryRun` first (builds and checks, changes nothing live). Then without it: new calls pause
  (`POST /api/admin/drain`), the script waits until no call is in progress (up to 15 minutes, else it calls the update off
  and nothing changes), switches `D:\Heer-live`, restarts the backend cleanly through the supervisor and waits until
  `/api/health` names the new release. If the new release doesn't come up within 3 minutes it goes back to the old one by
  itself. Finally the dashboard restarts from the new release.
- **Rollback:** `D:\Heer-live\ops\rollback.ps1` (the release before the last deploy, or `-To <id>`); `deploy.ps1 -List` shows
  the releases; every deploy and rollback is in `D:\Heer-releases\history.log`.
- **First time:** `ops\deploy.ps1 -Source <checkout>` only builds the first release and creates `D:\Heer-live`; then install
  the supervisor tasks from there (`D:\Heer-live\ops\install-tasks.ps1`, elevated). From then on the backend reports its
  release on `/api/health` and refuses to start without its database (a wrong data folder can't start an empty Heer).
- `ops\check-deploy.py` rehearses all of it on spare ports with throwaway data (a deploy during a call, a broken release,
  the automatic rollback, `rollback.ps1`, the dashboard).

---

## 3. How a call behaves

| Moment | What the agent does |
|---|---|
| Customer picks up | Waits ~1 s in case they say "Hello?", then the **permission-first** greeting (synthesised while ringing): "नमस्ते राहुल जी! मैं PouchWale से बोल रही हूँ। बस दो minute लूँगी, अभी बात कर सकते हैं?" (the company name is always spoken "पाउच वाले", however it is written: "PouchWale", "Pouch Wale", "pouchwale", "पाउच वाले"… in Hindi and English calls alike. This is built into `speakable()` in `services/sarvam.py`, not a Settings rule; other words are fixed in Settings → Pronunciation fixes) |
| "Haan, boliye" | One-line reason for the call, then the qualification questions, one at a time |
| Busy / call later | Asks a convenient time, confirms it, ends politely (callback time saved) |
| Customer talks | Live transcription; **350 ms** of silence = "done talking" |
| Customer pauses mid-sentence | "हमें pouch चाहिए, और…": the agent waits a moment instead of jumping in |
| A line that needs an answer but doesn't look like a question ("अच्छा अब पन्नी बनाते हैं", "Hybrid LED तो पहली बार सुना", a word they put right, a worry, a request for help) | For every full statement, the AI first decides what it needs by its meaning (`THEIR_LINE_NOTE`, no extra request). It answers or clears that up with what it really knows and leaves its own next question for later. Plain answers go on as before. Anything it doesn't know, it says honestly; it never makes up how we produce, what our layers are or why something takes longer (calls 103 and 104) |
| "थोड़ा explain करेंगे?", "क्या अलग होता है?" | Three or four short sentences with concrete points (`DETAIL_NOTE`, and more room for that reply in `llm.reply_limit`). A question for our expert still goes to our expert |
| "आप कौन सी company से बोल रहे हैं?", "आपका कुछ नाम तो होगा?", "who is this?" | **Our name is always in the answer**: when the AI leaves it out, code puts it in ("जी, हम Pouch Wale हैं।", "मैं Heer हूँ, Pouch Wale से।") |
| Small sounds | While they talk: only "हम्म". **"अच्छा" comes only after they have finished** telling her something longer, with her answer right behind it (the clip plays as her first words go to the voice). It never fills a gap, and is left out for a question, a worry, a problem or a "no", before a goodbye or "माफ़ कीजिए", and twice in a row. Each sound and the pause after a filler are saved for the review agent |
| A sound stops a reply she hasn't begun to say, and turns out to be noise | Their question is answered after all. Three or more words are never taken for noise (call 104: "regular pouch से" was, and a question got no answer for 10 s) |
| Slow reply | A short, plainly spoken Hindi filler so the line never goes dead: "हम्म" after a question or a longer message, "जी" after a short statement. Never the same one twice in a row, not before every reply, never before a goodbye, and skipped once the answer is already with the voice engine (it would only make the answer wait) |
| AI slow to start | No first word from the AI after 1.2 s (normally 0.6-0.9 s; a rare stall lasts 5+ s): a second, identical request races the first and whichever answers first is used. Every answered turn writes a `timing on <call>, turn N` line to the backend log (speech end, final transcript, first word, first audio, filler) |
| Customer asks something | She answers **as a packaging expert** (pouch types, materials, finishes, design ideas, which pouch suits what and why) and **waits**: no next question in the same breath. Company facts come only from the **Knowledge base** (where we are, the usual delivery time said as "usually", export, colours, the whole sample kit). Only an exact price, exact size or specs, payment terms, complex custom work or a company fact she was not given goes to our expert, with no number or promise from her. When they react ("हाँ", "ठीक है") she goes on with her next question. If they stay quiet for 6 s she gently asks once "और कुछ जानना है आपको?"; after that the normal silence steps apply |
| Asked where we are | **The exact place at once** (the user, 2026-12-02; it used to be the general area first): the "Exact address:" line, kept out of her prompt and handed to her when they ask, also in words like "कौन से city में?", "Ahmedabad के पास कहाँ?" or the PIN code. A sentence in quotes on that line is what she says; the full address only if they ask for it. She never says or guesses a PIN code. Without that line: "Where we are" |
| "When will your team call / send the quote?" | One answer per call, worked out by code from **Settings → Team working hours**: "today" inside the team's days and hours, else the next working day by name. She herself keeps calling and answering every day |
| "Delete my recording / number" | She says she will pass the request to our team (never that it is deleted); the call gets a red **Deletion request** flag on the Calls page and a person decides |
| "Don't call me" | (Not "if it takes that long, don't call": that is a worry, and it is answered first.) Sorry, goodbye, end of call; the after-call analysis marks the lead **Do-Not-Call** when they meant never (not "call later"), and the Activity log says why |
| Customer says how many pieces they need | Code reads the number (words, digits, ranges like "दो तीन सौ") and the pouch type over the whole call, compares them with the rules in **MOQ & orders**, and tells the AI the result: 500 to 999 accepted, fewer than 500 not possible (the sample kit is offered once, and for either no call and no quote is promised at any point of the call; only a call back they ask for themselves), and for the types listed there (sachet, spout, special shape, center seal) 1,000 or fewer is not possible and our team contacts the customer. Prices of one pouch, monthly volumes, pack sizes, past orders and other suppliers' offers are not orders. On the few lines where such a number can change the answer (about 1 in 40, roughly 1 s), a second small AI check says which number is the order and which type they want; the number itself always comes from the code. If the two disagree she decides nothing and asks; if the check fails or takes over 1.8 s the code decides alone. She is also told a quantity the customer already gave, so she doesn't ask again |
| Customer is annoyed at a repeated question ("कितनी बार बताऊँ", "सब तो बता दिया", "ये तो आपने अभी पूछा था") | She says sorry, uses their answer and asks something new; it is never treated as a goodbye. But when what they told her is that they don't want it, can't talk now or want no calls ("बोला ना नहीं चाहिए", "अभी तो बताया busy हूँ", "मना किया था ना phone करने को"), she doesn't go on with her questions: the rules for a refusal, a busy customer and "don't call me" decide, and an unclear refusal is read by a small AI check first. Wordings no rule knows are left to the main AI (tested with lines from somebody who never saw the rules: `tests/told_lines.json`). Annoyed with somebody else ("पुराने printer ने परेशान कर दिया") isn't annoyed with us, the extra-careful manner ends once they talk on, and code takes out a second "माफ़ कीजिए" in a row |
| English or Hindi | A whole English sentence gets an English reply, two in a row switch the call to English, and so does asking for it ("हिंदी कम समझ आती है, English please"). A name, a phrase or a thank-you in English letters ("Morning Griddle Foods", "three side seal", "Okay, thank you") never does, and neither does "मेरे label English में हैं": each used to change her language and her tone in the middle of a Hindi call |
| Said once is enough | Our next step ("हमारी team आज call करेगी…"), the sample kit, one question in a reply and a "धन्यवाद!" at the end of a reply aren't repeated: in long practice calls they came up to six times and sounded like a goodbye. Stays: what they ask about, a new day or time, and the end of a sentence she has begun (`session.not_needed`, counted as "repeated" for the review agent). "रुको, मेरी बात बाकी है" gets only "जी, बोलिए।" |
| Customer tells several things in one message | **She takes in all of it before she answers** (`services/line_reader.py`). "I run a spices brand called Chiltur, I have chilli and turmeric": the brand, the product, and two products, so normally two designs. She says that in a few words ("यानी दोनों के लिए अलग-अलग pouch"), so they can correct her, and her next question builds on it; she never asks how many designs, and never says the brand. A long message (8+ words, about 1 real line in 8, while a question of hers is open), or a short list of products while the product isn't known, is read by a small AI request that starts when they stop talking. Her reply is written meanwhile, and is used when the reading changes nothing. Otherwise it is written again with what was found (one more request). A reply that has begun waits 0.6 s more for the reading, and with no words yet 2 s at most; a later reading counts from her next reply on. Only what the message itself proves is kept. The notes aren't read again after such a message until the next one. Without an answer, code uses plain lists of products it knows. Not counted: one product's ingredients ("रागी और गुड़ की cookies"), an open list ("वगैरह", "बहुत सारे products"), a question about what we make. The designs are only what she understood: the minimum-order rules use numbers the customer said, and their own number wins |
| Customer says in their own words that they can't talk, don't want it or have told her already | The same request also says what they want of the call now (`line_reader.WANTS`): talk, **later** ("train में हूँ, घर पहुँचूँगा तब करना"), **no** ("हमें interest होता तो पहली बार में ही हाँ बोलते"), **no more calls**, or **told** ("पूरी रामायण सुना दी, अब पूछ रही हो सीता कौन थी"). It counts only when the words that show it really are in the message; otherwise the word rules decide. Later: the busy note, and none of her questions until they talk on. No or no more calls: none of her questions, and a goodbye only when a second small AI check agrees (`end_reader`). Told: she says sorry and goes on. That they want to stop always comes before "I told you". Word rules alone missed 15 of 27 people who wanted to stop, in lines from somebody who never saw the rules. Reading adds no request, except for a complaint when none of her questions is open; a "no" adds the second check |
| Customer keeps asking for the same thing | **The closing message at the third ask** (`services/pressing.py`) for the rate, for a delivery date, or for a number or where to send their design. Each counts on its own, once for each time they speak. Twice she answers as usual, the second time never in nearly the same words. The third time: "ठीक है जी, मैंने आपकी requirement और urgency note कर दी है, और मैं जल्द ही हमारे team expert को दे दूँगी। इसके आगे बताइए, आपकी कोई और need है?", once in a call; after it none of her questions, until they bring up another product or ask what she needs from them. If they only ask for the same again: one short reply; directly after that (or after two short replies): a goodbye, and the call ends. This is the only goodbye the customer didn't ask for. Anything new (a question, a detail, another product or quantity) is answered as usual, also in the same line, and before the closing message. These lines are said by code, without the AI, and contain no promise of a call to somebody under our minimum quantity. Not for a customer who wants to stop, can't talk now, may be turning us down, asks for a person or a call, or wants a product we refuse. "Our expert will tell you" is also left out of replies about something else once she has said it, and "इतने सवाल क्यों" gets no question. Counted by word patterns; lines they aren't sure about are read by a small AI check (`services/ask_reader.py`, 1.8 s at most) only when they can make it the third ask: 6 requests in 70 real calls. For the review agent: kinds "kept_asking", "same_answer", "repeated_handover" |
| Customer has told or agreed to something | She never asks for it again (`services/call_memory.py`): code keeps her questions with the customer's own answers, the quantity and the pouch type (also one she suggested and they didn't turn down); after each exchange a small background AI request adds what they mentioned on their own, and only what their own line proves is kept (something it claims without proof is never brought up by code). What a line says is not asked in the same reply either, and a company or brand named in passing counts ("मेरा dog treats का brand है …"), like what they pack in now ("अभी कागज़ के लिफ़ाफ़े में देते हैं"). Company, brand and supplier names are never said back; a brand of two or more English words is also taken out of her reply by code. Before a sentence is spoken, a question about something settled becomes the next open question of your list (or is dropped). A question is asked at most twice, a third time only when she couldn't hear the answer. A monthly quantity is never asked |
| Reply guard (before every sentence is spoken) | A rupee amount other than the sample kit's charge, a discount, an order claimed as confirmed or an exact colour match is never said, whatever the AI wrote (a reason she adds after our minimum is cut off): the sentence becomes a true line ("Exact rate हमारे expert … बता देंगे") and the call records it for the review agent. A pack the customer named by its price ("एक रुपये वाली पुड़िया") may be said back |
| Aroma and smell | **Never mentioned** (`services/no_smell.py`): not "aroma" or "खुशबू", and never that a pouch keeps a smell in or out. A customer who asks ("चाय की खुशबू बाहर तो नहीं जाएगी?") hears that our expert will explain it. On every sentence of hers, code takes out only the smell ("moisture और aroma से बचाता है" → "moisture से बचाता है"), or uses that expert line when nothing else is left (kind "smell" for the review agent). Freshness, moisture and oxygen stay. A product with a fragrance ("दो fragrance हैं", "खुशबू वाली अगरबत्ती") is not a question about smell |
| Illegal drugs (ganja, charas, opium, heroin, cocaine, ...) | **No packaging, no advice** (`services/refused.py`, call 90): "माफ़ कीजिए, गांजे की packaging हम नहीं बनाते। किसी और product के लिए pouches चाहिए हों, तो बताइए।" Code writes these answers (three wordings in turn), so the AI can't suggest a pouch, the sample kit, a quote or a call back. It lasts for the lines after it too ("कौन सा pouch लगेगा?", "1000") and ends when they name another product, correct her ("गांजा नहीं, खाजा बोला") or say it was a joke. A goodbye, a line check or a question about us ("आपका नाम क्या है?") still goes to the AI, and code checks every sentence (kind "refused_product" for the review agent). She doesn't end the call. Works only while **Knowledge base → Boundaries** names drugs: undo it there to turn it off. Not poppy seeds, hemp, brown sugar, medicines, de-addiction products or भांग, and not "weed" or "नशे का सामान": speech recognition can write those for wheat and for "नाश्ते का सामान" |
| How people describe a pouch | Everyday words count like our trade names: "टोंटी / ढक्कन वाला" (spout), "चेन वाला" (zipper), "खड़ा रहने वाला" (standup), "पुड़िया" (sachet), "पीछे या बीच में seal / जोड़" (center seal, also as "जिसमें पीछे जोड़ आता है"), "तीन तरफ से seal" (3-side seal), "चारों कोनों पर seal" (quad seal), "… के shape / आकार वाली" (special shape) (`services/order_size.py`, `_TYPE_WORDS`). "थैली" and "पुड़िया" count as pouches. Sound-alikes from speech recognition ("cord seal") are put right first (`services/hearing.py`). A number word the code doesn't know in front of "हजार" is never read as 1,000 |
| Customer can't talk now | "Busy", "shop में भीड़ है", "call करो कल शाम", "अब बात नहीं हो पाएगी, कल पूछ लीजिए" and the like: she asks none of her questions, only when to call. Their "ठीक है" to the agreed time closes the call. When they talk about something else again, she carries on normally |
| Goodbyes | **The customer ends the call, never Heer** (`services/endings.py`; one exception: a customer who only repeats the same request, see above): a goodbye or a hang-up the customer's own words don't ask for is not spoken and the call goes on; never after a question of hers, and never over words she hasn't answered. Wanting to stop is: "phone रखो", bye, "thank you" with nothing else, "don't call me", turning the whole thing down, a wrong number, busy with the call back settled, "I'll let you know", or "नहीं, बस" / "यही पूछना था" after she asked whether there is anything else. A bye for somebody near them ("bye बेटा … हाँ, आप बोलिए") and "1000 का order रखते हैं" are no goodbyes, and a bye inside a longer line is read by the AI first. A plain "ठीक है" is no goodbye (only "ठीक है" - "जी, ठीक है।" - "ठीक है" with nothing left is). Two small AI checks help (`services/end_reader.py`, yes or no, 1.8 s at most, no answer = the call goes on): one before she answers a line that may be a refusal in words the code doesn't know (about 1 line in 1,000), and one when the AI wrote a goodbye and the customer's words say nothing either way. The call's `kept_going` metric counts the saves |
| First words over her greeting | Her greeting is not cut off (only by someone who wants to stop). Unclear words said over it are not answered: she waits, and after 2.5 s (or a "Hello?") asks how she can help. A clear request is answered right after the greeting |
| Her voice | One speed and one low expressiveness (0.1 for the v4 voices) for the greeting, the fillers and every reply: no small changes per reply or per mood. She slows down only when asked to speak slower |
| Her questions and fixed lines | **Each in one calm take** (`services/steady_voice.py`). Sarvam's voice raises a question 2 to 9 semitones at random (measured 2026-11-30, every v4 voice, any expressiveness), and she asks one in most replies, so her tone seemed to change on every line. The team's questions, "और कुछ जानना है आपको?", the fillers and the line checks are made 4 times each; the take closest to her normal pitch is kept in `backend/data/voice_clips`. The typical change from a sentence to its question fell from 3.2 to about 1 semitone (real people on our calls: 1.5). Made in the background a minute after a start and after a settings save, never during a call: about Rs 6 for the whole set, again only when a question's words, the voice or the speed changes. On a call these lines play at once and cost nothing. A question is said in the team's words from the list the first time she asks it; a second time, about something special ("भिंडी और लोबिया के अलग-अलग…"), in English or at a slower speed it is streamed as before. **Greetings:** the inbound one is in the set. An outbound one has the customer's name in it, so it is made while the phone rings and checked: more than 2 semitones off her normal pitch, it is made once more and the closer take is used |
| Voice returns silence | Bulbul sometimes adds many seconds of pure silence to a line (a 1 s filler came back as 30 s). Any silent stretch is cut to 0.7 s before it reaches the call |
| Remember earlier calls | Settings switch (`caller_memory`, on by default). Off, for testing: every call starts as a first call (name and number only, new-caller greeting, no call-back apology). All calls, transcripts, recordings and lead details stay saved. Turn it back on before calling real customers |
| Customer interrupts | Stops instantly (barge-in). "haan" / "ji" / "ok" do **not** interrupt |
| Both start talking at once (false start) | A short sound from the customer in the first 1.5 s of the agent's reply can cut the agent off, and speech recognition then labels the fragment "ठीक है?" / "हाँ" / "Okay". That is not counted as the customer's words: the agent answers what they really said again, once (the call's `false_starts` metric counts it). Real words ("रुकिए…") and an acknowledgement later in the sentence are handled as before |
| Asked "which types / products do you have?" | Names two or three in one sentence, never a list. If the AI writes a bullet or numbered list anyway, it is spoken (and saved in the transcript) as one sentence with at most three items plus "वगैरह": a five-line list took 16 s on a live call, now about 9 s |
| Customer can't hear her ("आवाज़ clear नहीं", "क्या?") | That answers nothing (`services/line_talk.py`): she says sorry and says it again. A line that also tells something counts as that, and so does a doubt of their own ("समझ नहीं आ रहा कौन सा pouch लूँ"): that gets an answer. After her "मेरी आवाज़ आ रही है?", a "हाँ जी, आ रही है" doesn't answer the question before it. **Known limit:** word rules only. In lines from somebody who never saw them they knew 6 of 28 complaints, and 10 of 16 replies to her check |
| Nothing arrives from the phone any more | A dead line, not a silent customer (`services/phone_line.py`): no line check and no goodbye. Only once this call has sent 3 s of quiet sound without a break. After 1 s without sound she waits; after 2.5 s the line counts as down; after 30 s the call ends as **Connection lost**. If it comes back after 4 s or more and nobody speaks for 2 s: "माफ़ कीजिए, line में थोड़ी problem आ गई थी। मेरी आवाज़ आ रही है आपको?" (twice in a call at most). With Plivo, 10 s or more without any sound at all is Connection lost too. Plivo's end code settles a "customer hung up" (4000 a person, 4010 our stream). A customer who said nothing on a lost call is never scored cold. If OpenAI can't be reached, scoring is tried again after 30 s, 2 min and 10 min; a failed hang-up up to 5 more times |
| **10 s silence** | "हेलो…? मेरी आवाज़ आ रही है आपको?" |
| **3 s more silence** | "लगता है line पर आवाज़ नहीं आ रही है। कोई बात नहीं, आपका दिन अच्छा रहे। Thank you!" → hangs up | (someone who speaks during it keeps the call)
| Customer wants to stop (see Goodbyes above) | Short goodbye → hangs up |
| Max call length (default 5 min) | Closing line, said to the end → hangs up |

All lines and timings are editable in **Settings**. The agent talks like a warm Indian tele-caller: always feminine Hindi forms (बोल रही हूँ, समझ गई), everyday Hinglish instead of formal Hindi, a short natural reaction before answering ("अच्छा", "जी", "समझ गई"), key details repeated back, and never "ओह / OK / got it". It mirrors the customer's language, stays on your business topic, never invents prices or MOQs (offers an expert call-back), uses no personal name unless you set one, and says honestly it is an AI assistant if asked.

### Reply speed (target under 1.5 s)
Measured on 354 answered replies, 24 Nov – 1 Dec 2026, from the `timing on …` log lines: time after the customer's voice ends, median (P95 in brackets). An earlier table here (~0.9–1.2 s) came from benchmarks of older models and did not hold on real calls.

| Step | Median (P95) |
|---|---|
| Speech recognition reports the end of speech (Saaras v4, 350 ms of quiet) | 0.65 s (1.00 s) |
| Final transcript | 0.85 s (1.18 s) |
| Reply starts | 0.91 s (1.62 s) |
| AI first word (checks before the reply + gpt-4.1-mini) | 2.08 s (3.30 s) |
| First audio from the voice (Bulbul v4 on a ready socket) = **her answer heard** | **2.65 s (3.86 s)** |

The phone network in both directions comes on top (not measured). While the answer is written a filler ("हम्म", "जी") plays, at a median 1.40 s.

Every call page shows the **wait for answer**: the median, over the call's replies, of the time from the customer's voice ending to her answer being heard (replies they cut off included). **Analytics** charts the daily median against the 1.5 s target. Calls recorded before this measure existed only have the old one, which started at speech recognition's end of speech (about 0.65 s later; median 1.93 s for the same period); it stays visible as "old measure". For the full picture, including up-time and sentences thrown away as noise, run `backend\.venv\Scripts\python.exe backend\tools\baseline_report.py --since 2026-11-24` (read-only; it writes `report.md` and `report.json`).

### Lead scoring after each call (3–5 s)
The rules are the **Knowledge base → Lead scoring** section (editable by the team; the review agent never changes them).
Since 2026-11-30 (the head's answers):
- **Hot** needs all four: we make their product (not gutka, pan masala or illegal drugs), 1,000+ pieces per design, a need-by date at least 25 days away, and they asked for a price, a sample or a visit on their own.
- **Warm**: 500-999 pieces per design, comparing suppliers, "I'll think about it", samples first or only the ₹199 kit, busy / call later, or open to more but undecided.
- **Cold**: under 500 per design after hearing the MOQ, no design and no date, a deadline we can't meet, gutka / pan masala, only an illegal drug (always cold, whatever else they ask for, also on inbound calls), or no interest.
- Rating 1–10 follows the section's own rating rule (10 = hot with a ready design, 1,000+ per design and already buying from another supplier), plus summary, next action for sales, callback time, key points, objection categories, qualification checklist, "never call again" (→ Do-Not-Call) and deletion requests.

---

## 4. The dashboard

| Page | What it's for |
|---|---|
| **Dashboard** | Today's numbers, live calls, top hot leads |
| **Analytics** | Custom date range: funnel (dialed → picked up → conversation → warm/hot → hot), calls per day, best time to call, interest split, ratings, durations, end reasons, objections, qualification coverage, campaign comparison, response-time trend |
| **Export report** (on Analytics) | **PDF** (KPIs, charts, hot/warm lead tables, all calls, optional full transcripts, Hindi rendered correctly) · **Calls CSV** (every field + transcript) · **Leads CSV** (with board stage). Any custom date range |
| **Leads** | Import CSV (columns auto-detected, Indian numbers normalised, Excel-mangled numbers caught), add/edit, export |
| **Lead board** | Kanban: **New → No answer → Cold → Warm → Hot**. Cards move automatically after each call; your team can drag them (or use the card menu) |
| **Campaigns** | Auto-dialer: concurrency, retries for no-answer/busy, calling window, pause/resume |
| **Calls** | Every call (filter by direction and outcome): rating ring, interest meter, summary, next action, qualification, recording player, clickable transcript, the review agent's verdict (its times jump the recording there), and the customer's timeline |
| **Inbound** | Phone-provider connection status + one-click connect; today / 7 / 30-day numbers (inbound calls, answered, missed, to call back, new and returning callers); live inbound calls; the inbound call list with a **To call back** tab, caller type, reason for calling and next step; click a call for its summary, a Call back button and the caller's timeline. A notice pops up when a call is missed |
| **Customer timeline** (lead page, call page, inbound drawer) | Every call in both directions grouped by day with IST time, outcome, talk time, summary and next step, plus "added to campaign" and "lead created"; the next promised step on top |
| **Live** | Ongoing calls (marked Inbound / Outbound, returning or new caller) with live transcript, levels, listen-in, hang-up |
| **Call review** | The **review agent** (a second AI): every few calls it reviews the finished calls and shows where and why customers were lost, with quotes and timings from the calls as proof, plus suggested script changes to **Approve**, **Edit & approve** or **Reject**. Also: every review with each call's verdict, decided suggestions, and how it evaluates. The sidebar badge counts suggestions waiting for you |
| **Activity log** | Every change anyone makes in the dashboard, newest first: **when** and **what**, with the old and new values; changes to Settings also show **who** made them. Search by person or change, filter by area (Settings, Leads, Campaigns, Calls, Inbound, Call review), **Download CSV**. Entries are kept forever and can't be edited or deleted |
| **Knowledge base** | Every company fact in **13 sections**, one box each: Company, Products, Product details (one "Product: name" line each, its details below; Heer gets only products that have details, the review agent also sees which have none), MOQ & orders, Delivery & capacity, Sample kit, Design, Quotes & next steps, Objection answers, Boundaries (Heer reads these on every call), **Lead scoring** (read only by the after-call scoring), Calling & data rules and Team notes (no AI reads them). Each section shows the questions of the "Data We Need (Round 2)" Word file it answers, and its own **change history** with **Undo**. Saving and undoing ask for your name and the word **CONFIRM** first |
| **Settings** | Voice, **tone & accent** (warm / professional / energetic / calm, Hinglish / mostly Hindi / mostly English), script, questions, **learned rules**, silence timings, fillers, pronunciation fixes, **calling switches + inbound greetings**, calling window, **review agent**, and **change history** (every change kept forever, with who made it, each with **Undo**). Saving, resetting and undoing ask for your name and the word **CONFIRM** first. Reset leaves the Knowledge base alone |

### Confirm popup and activity log
- **Type CONFIRM:** on the Settings page, **Save** (both buttons and Ctrl/Cmd + S), **Reset to defaults** and **Undo** open a popup that lists what is about to change. The button stays off until the person has given their name and typed `CONFIRM` (capitals not required). Cancel or Esc sends nothing.
- **The name, in Settings and the Knowledge base only:** changing a setting or a company fact directly changes how the voice agent behaves on calls, so only those changes are made under a name. The dashboard has no user accounts: the popup asks for the name, remembers it on that computer (browser storage) to pre-fill the popup next time, and it can be corrected there every time. **No other page asks for a name or for CONFIRM**, and no other request carries one. It is a label, not a login: nothing checks that the name is true.
- **What is logged:** every successful change made through the dashboard: settings (save, reset, undo, approved review suggestion), leads (add, edit, board move, delete, bulk delete, CSV import), campaigns (create, start, pause, delete), calls (start, hang up, re-analyse, delete), inbound connect / disconnect, review runs and rejected suggestions. Settings saves, resets and undos carry the person's name; everything else is logged with what changed and when, without a name. Requests that fail or change nothing leave no entry. A deleted lead's or call's details stay readable in the log.
- **What is not:** what the system does by itself (dialing, call results, automatic reviews: the Calls and Call review pages are their record), previews and tests that change nothing, and sign-in.
- **Where:** table `activity_log` (append-only); settings changes also keep their full old → new values in `settings_changes`. Code: `backend/app/services/audit.py` (one middleware records every change, so the calling and campaign code is untouched; a route nobody described still gets a plain entry) and `routers/activity.py`; dashboard: `lib/actor.ts`, `components/ui/TypeConfirmDialog.tsx`, `components/activity/`.

### Two designs: Original and PouchWale
The switch in the top bar (**Original | PouchWale**; on phones and tablets a round switch with the PouchWale colour dot) changes only how the dashboard looks: same pages, data and buttons. The choice is remembered per browser (not a server setting) and applied before the page is drawn, so a reload never flashes the other design; other open tabs follow. Switching plays a **melt** (about 1.5 s): the design on screen melts away from the top like a thick layer, with molten drips and a soft shadow under its edge, throwing off sparks, ash and paper flakes and falling molten drops, and uncovers the other design underneath; it is skipped when the computer asks for reduced motion.
- **Original:** `frontend/src/app/globals.css`, unchanged.
- **PouchWale:** `frontend/src/app/pouchwale.css`, every rule scoped to `<html data-design="pouchwale">`. Calm for long sessions: charcoal-black sidebar, soft blue page, white cards with navy frames and soft grey shadows, deep PouchWale pink for the main action, Mada headings and Mulish text; every text colour passes WCAG AA. The animated blue logo stays as it is, and the theme's blue is that logo blue. Logic: `lib/design.ts` (applies the saved choice before the first paint) and `lib/design-switch.ts` (switch + melt); the switch is `components/shell/DesignToggle.tsx`. Chart colours in `lib/theme.ts` are CSS variables with the original colour as fallback.

### The review agent (Call review page; settings under Settings → Review agent)
1. **Which calls:** phone calls in which the customer spoke (outbound, plus inbound if switched on). Unanswered calls, voicemail and browser tests never count. Automatic reviews start every *N* new calls (default 5) and only look at calls made after the review agent was installed; **Run review now** takes the latest 5, 10 or 15 calls.
2. **Measure (no AI, free):** numbered transcript turns plus timing facts from the stereo recording: slow replies, monologues, talking over the customer, dead air, hanging up during an agent reply, customers asking to repeat, questions asked twice. And how well she listened (`services/review/listening.py`): she asks for something the customer's own words already gave, leaves something to our expert or team for the third time or more, or the customer asks for the same thing for the third time or more.
3. **Judge each call** (`review_model`, default gpt-4o-mini) like a sales head, toward an order: outcome, how far the call took the lead (`deal_stage`), whether the next step fit our rules, whether / where / why the customer was lost, the agent's mistakes and missed chances (also: broke one of our rules, missed one of our questions, wrong next step for this lead, missed a buying signal, didn't use our objection answer). It goes through every customer message and works out what an attentive person takes from all of it, then checks her replies: did she ask for something they had said (or that clearly follows), miss part of it or what it means ("Didn't take in what the customer said"), or leave things to our expert again and again? For each mistake it writes the **better line** a good salesperson would have said, dropped when our reply guard would stop it. What our own code says on purpose (the closing message and its goodbye) is no mistake. The judge gets **everything Heer was told on that call**: the Knowledge base, objection answers, call flow, questions, lead-scoring rules and her built-in rules, **as they were when the call was made** (rebuilt from the settings history), so a call is never judged by facts added later. **Proof check in code:** every quote must really be in the cited agent turn, every timing fact must exist, and a finding about our facts or rules must quote the exact words it breaks (checked against what she was told; "not in the knowledge base at all" for an invented fact). Something she didn't take in must quote the customer's own words, at most two of her replies earlier, and a repeated hand-over needs its measurement. Word comparisons alone prove no pattern across calls. It also checks the after-call **lead score** against the Lead scoring rules (quoting the rule) and lists the **facts customers asked for that the Knowledge base doesn't have**; both reach the team as lists in the review. "Lost because of the agent" needs a proven mistake at or before the moment the customer was lost. Normal reasons (not interested, wrong number, busy) never count against the agent.
4. **Patterns:** a problem becomes a suggestion only when it is proven in at least *N* calls (default 2), each piece of evidence backed by that call's verified finding. A suggestion is one small change to one script setting (opening / closing lines, call purpose, objections, rewording of a Knowledge base section Heer reads, questions, silence lines, or a **learned rule**), validated like the Settings page. It may never touch the voice, switches or timings, and never invents company facts (those become notes for the team).
5. **You decide:** only **Approve** writes a setting, recorded in **Settings → Change history** where it can be undone. Rejected changes are never suggested again. If the setting was edited after the suggestion, approval first shows what would be replaced and lets you edit (for added rules, starting from the current text with the new lines added).

Business metrics count real phone calls only; browser test calls are kept out (toggle "Include test calls" in Analytics). "Dialed", "picked up", the funnel and "best time to call" count **outbound** calls only; inbound calls have their own numbers. The browser **Test agent** can rehearse both directions ("Customer calls us").

---

## 5. Before the first real campaign

- The **Knowledge base** page holds the company facts. A section left empty means Heer says our expert will cover it; she never invents a number that isn't written there.
- After changing the Knowledge base, run the real-model fact check before it goes live: `backend\.venv\Scripts\python.exe backend\tools\heer_fact_check.py` (94 questions × 4 replies on the live AI model: up to about 584 requests and 3.55 million tokens, about $0.80 to $1.50; `--only chiltur,seed,press,wants` checks only the cases of 1 Dec: whole messages, the closing message and what a customer wants of the call, 115 requests at most; it only shows its plan until `--max-requests` and `--max-usd` (what the user approved) are given, keeps under a requests and tokens limit per minute, stops on the first credit or rate-limit error, and records every request in `llm-samples/openai-usage.csv`; see the record with `tools\ai_budget.py`; `--patch file.json` tests a change before it is saved). `tools\ask_check.py` checks how well the AI reads what customers ask for, on 81 of the 330 lines in `tests/asks_lines.json`: 81 requests, about 61,000 tokens, under $0.05. `tools/make_kb_fill_2026_11_30.py` built the 30 Nov fill from the head's answers, and `tools/make_golive_2026_12_01.py` the settings for the 1 Dec go-live (starting-line pauses, speed 1.10, illegal drugs refused).
- Run the **UAT**: `docs/UAT_Test_Cases.xlsx` — 296 test cases across 26 areas (telephony, STT, TTS, conversation, latency, scoring, leads, board, campaigns, analytics, reports, settings, database, security, UI, reliability, compliance, **inbound calls, memory & timeline**, **calling on/off switches**, **voice tone, accent & fillers**). Fill in Status/Tester/Date/Notes; the Summary sheet shows the go-live verdict.

---

## 6. Data, Prisma, tests

- Database: `backend/data/voice_agent.db` (SQLite, WAL). Tables are created/migrated on start.
- **Prisma:** `frontend/prisma/schema.prisma` mirrors the tables (verified with `prisma db pull`). `DATABASE_URL="file:../../backend/data/voice_agent.db" npx prisma generate`. Don't run `prisma migrate`; the backend owns the schema.
- API: `docs/API_CONTRACT.md` and `http://localhost:8100/docs`.
- Automated tests: `cd backend; .\.venv\Scripts\python -m pytest` — simulated calls (greeting → conversation → end, barge-in, fillers, 10 s + 3 s silence hang-up, recording, scoring, picked-up-and-cut → cold), simulated Plivo and Vobiz media streams, browser calls, CSV import edge cases, board moves, analytics numbers, PDF/CSV reports, dialer concurrency and retries.

## Project layout
```
backend/app/
  main.py                    FastAPI app, startup (DB + migration, dialer, watchdog)
  services/session.py        real-time conversation engine (STT → LLM → TTS, barge-in, false starts, fillers, silence, spare TTS socket)
  services/sarvam.py         Saaras v3 realtime STT + Bulbul v3 streaming/REST TTS
  services/llm.py            GPT-4o-mini streaming, early first-clause chunking, prompt cache
  services/prompts.py        agent prompt (static part first for caching) + scoring prompt
  services/telephony.py      active phone provider (TELEPHONY_PROVIDER)   routers/telephony.py  webhooks + media stream (/plivo, /vobiz)
  services/plivo.py          Plivo REST                 services/vobiz.py  Vobiz REST + shared answer XML
  services/call_manager.py   call lifecycle             services/dialer.py  campaign auto-dialer
  services/preflight.py      checks before dialing: voice credit (after a failure), ngrok tunnel up (/plivo/ping)
  services/analysis.py       post-call scoring (cold/warm/hot, rating, objections)
  services/knowledge.py      the Knowledge base's 13 sections: who reads each, Heer's business-knowledge text
  services/hearing.py        pouch names speech recognition wrote wrong, put right ("cord seal" -> "quad seal")
  services/call_memory.py    what they have told us on this call: never asked again, and which question comes next
  services/phone_line.py     is the customer's sound still arriving? (a dead line, not a silent customer)
  services/line_talk.py      what they say about the line itself ("I can't hear you") is no answer to her question
  services/line_reader.py    a long message, read before she answers: every topic it gives, each product it names, and what
                             they want of the call (talk, later, no, no more calls, "I told you")
  services/pressing.py       a customer who keeps asking for the rate, a date or a number: the closing message and after it
  services/ask_reader.py     the AI check for asks in words the patterns don't know, only when it can be the third one
  services/endings.py        when a call may end (the customer's words decide) and which sentences are goodbyes
  services/end_reader.py     a yes-or-no AI check for the few endings the words don't decide
  services/steady_voice.py   her questions and fixed lines, each in one calm take (files in data/voice_clips)
  services/order_size.py     reads the order quantity and pouch type from the customer's words (no AI)
  services/order_reader.py   the second reading: a small AI check that only picks one of the numbers the code found
  services/reply_guard.py    the last check before her voice: no price, discount, "order confirmed", exact colour match or smell
  services/no_smell.py       she never talks about aroma or smell: what a customer asks, and taking it out of her sentence
  services/refused.py        no packaging for illegal drugs: when a customer's product is one, and what she says
  services/review/           review agent: lessons.py (how the team lead finds mistakes, for the judge; nothing in it
                             learns by itself), evidence.py (recording + transcript facts, no AI), listening.py (how well she
                             listened, no AI), prompts.py (rubric use, JSON formats), agent.py (runs, proof checks, suggestions, approval)   routers/review.py
  services/settings_rules.py settings validation (Settings page, review approvals)
  services/agent_config.py   settings + change history (kept forever) + undo
  services/audit.py          activity log: who changed what, for every change made in the dashboard   routers/activity.py
  services/reporting.py      date ranges + analytics    services/pdf_report.py  PDF report
  routers/leads.py           leads, CSV import, Kanban board
  routers/analytics.py       analytics + PDF/CSV report downloads
  assets/                    logo + fonts for the PDF (Inter, Hanken Grotesk, Noto Sans Devanagari; OFL)
frontend/src/                Next.js dashboard
frontend/prisma/             Prisma schema (same SQLite DB)
docs/                        API_CONTRACT.md, UAT_Test_Cases.xlsx
voice-samples/               Sarvam female voice samples
```
