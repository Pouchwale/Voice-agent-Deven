# Voice Agent — Backend API Contract

Backend: FastAPI at `http://localhost:8000` (env `NEXT_PUBLIC_API_URL`). All REST under `/api`.
WebSockets under `/ws`. Times are ISO-8601 UTC strings (`2026-11-02T10:15:30.123Z`). Display in IST (Asia/Kolkata).
Every day boundary (date filters, "today", per-day rows) is an IST calendar day.

## Shared types (TypeScript)

```ts
type Interest = "unknown" | "cold" | "warm" | "hot";        // "closed" was REMOVED
// Board column of a lead (derived): new = never called; no_answer = called but never reached / unscored;
// cold = picked up & cut, or not interested; warm = normal interest; hot = strong interest
type Stage = "new" | "no_answer" | "cold" | "warm" | "hot";
type LeadStatus = "new" | "queued" | "calling" | "called" | "failed" | "dnc";
type CallStatus = "queued" | "initiated" | "ringing" | "in_progress" | "completed"
                | "no_answer" | "busy" | "failed" | "canceled";
type EndReason = "agent_ended" | "user_hangup" | "connection_lost" | "silence_timeout" | "max_duration"
               | "manual_hangup" | "error" | "no_answer" | "busy"
               | "inbound_off"   // inbound call while inbound calling was off / the AI couldn't answer (missed)
               | "lines_busy"    // inbound call while every line was in use, or > 5 calls from the number in 10 min (missed)
               | "superseded"    // our outbound attempt was cancelled because the customer called us at that moment
               | "offline"       // inbound call that rang while the backend / tunnel was down (back-filled from the provider's call records)
               | null;
type Channel = "phone" | "browser";
type CallDirection = "inbound" | "outbound";
// Inbound calls only (null on outbound rows):
//   returning = the caller had a real conversation with us before (either direction)
//   known = the number was already a lead, but we never actually spoke
//   new = the lead was created by this call
//   international = foreign number while ALLOW_INTERNATIONAL is off (number kept on the call, no lead)
//   anonymous = hidden / unusable number (also: a call "from" our own number)
type CallerType = "returning" | "known" | "new" | "international" | "anonymous";
// Why an inbound caller called (post-call analysis; null on outbound calls)
type CallReason = "enquiry" | "callback_of_our_call" | "order_or_sample" | "complaint"
                | "vendor_or_job" | "wrong_number" | "other";
// Missed inbound calls only (null otherwise): see "Definitions"
type FollowUp = "pending" | "tried" | "done";
type CallOutcome = "answered" | "missed" | "live";

interface Lead {
  id: number; name: string; phone: string;
  company: string | null; city: string | null; email: string | null;
  source: string | null; notes: string | null;     // source "Inbound call" = created by an inbound call
  status: LeadStatus; interest: Interest; stage: Stage; rating: number | null;   // rating 1..10
  attempts: number;                // OUR dial attempts (inbound calls never change it)
  last_called_at: string | null;   // last contact in either direction (inbound calls set it, missed ones too)
  last_summary: string | null;
  // consent to be called (audit T-12): where and when the person agreed; checked only while Settings require_consent is
  // on. Set with POST/PATCH /api/leads or a CSV column ("consent source", "consent date": YYYY-MM-DD or DD/MM/YYYY, IST)
  consent_source: string | null; consent_at: string | null;
  is_test: boolean;                // a team member's lead for test calls (roadmap H-A): it and its calls stay out of the
                                   // dashboard, the PDF and the CSVs unless include_tests=true
  created_at: string; updated_at: string;
}

interface QualificationItem { question: string; answer: string | null; status: "answered" | "partial" | "not_asked"; }

interface CallListItem {
  uuid: string; lead_id: number | null; lead_name: string | null;
  lead_phone: string | null;       // the lead's phone; without a lead: the CUSTOMER's number (never our own DID)
  lead_company: string | null; campaign_id: number | null;
  direction: CallDirection;
  caller_type: CallerType | null;  // inbound only
  from_number: string | null;      // the caller on inbound calls (E.164 when derivable, raw digits, or ""); our DID on outbound
  to_number: string | null;        // the dialed number on outbound calls; our DID on inbound
  channel: Channel; status: CallStatus; end_reason: EndReason;
  started_at: string | null;
  answered_at: string | null;      // inbound: set when the audio stream starts (the caller hears the agent)
  ended_at: string | null;
  duration_sec: number | null; rating: number | null; interest: Interest;
  qualified: boolean | null; summary: string | null;
  next_action: string | null; callback_time: string | null;
  call_reason: CallReason | null;  // = metrics.call_reason
  follow_up: FollowUp | null;      // filled by GET /api/calls, GET /api/leads/{id} and the timeline; null in live events
  deletion_requested: boolean;     // = metrics.deletion_request: the customer asked us to delete their recording / number
  analysis_status: "pending" | "done" | "failed" | "skipped";
  has_recording: boolean; created_at: string;
  is_test: boolean;                // a test call: marked itself or made with a test lead (roadmap H-A)
  test_marked: boolean;            // marked itself (PATCH /api/calls/{uuid})
}

interface TranscriptTurn {
  id: number; role: "agent" | "user" | "system"; text: string;
  offset_ms: number;            // ms since call start (use for timestamps + seek in recording)
  interrupted: boolean;         // agent turn cut off by customer barge-in
  latency_ms: number | null;    // old measure: speech recognition's end of speech -> first audio
  heard_ms: number | null;      // the customer's voice ended -> her answer heard (newer agent turns; cut-off ones too)
  created_at: string;
}

interface CallDetail extends CallListItem {
  sentiment: "positive" | "neutral" | "negative" | null;
  qualification: QualificationItem[] | null;
  key_points: string[] | null; objections: string[] | null;
  metrics: {
    avg_latency_ms?: number;  // old measure (older calls)
    heard_ms_p50?: number; heard_ms_p95?: number; heard_turns?: number;  // the wait for her answer, over the call's replies
    turns?: number; user_words?: number; agent_words?: number; agent_audio_ms?: number;
    objection_tags?: string[];
    call_reason?: CallReason | null;         // inbound calls
    promised_to_customer?: string | null;    // what WE promised them (e.g. "Expert calls tomorrow 11 am with a quote")
    customer_phone?: string | null;          // a different number / WhatsApp the customer gave on the call
    settings_rev?: number;                   // the settings revision the call ran on (the review judges by it)
    no_calls?: boolean;                      // "don't call me" was heard on the call
    asked_not_to_be_called?: boolean;        // the analysis: "never call again" (not "later") -> the lead became "dnc"
    deletion_request?: boolean;              // asked us to delete their recording / number (heard on the call or found
                                             // by the analysis): a person decides, nothing is deleted automatically
    guard?: { turn: number; kind: "money" | "discount" | "order" | "colour" | "moq_reason" | "smell" | "untraceable_number" | "asked_again" | "busy_question" | "wrong_number" | "company_name" | "small_order" | "refused_product" | "repeated" | "repeated_handover" | "same_answer" | "kept_asking" | "early_goodbye";
              said: string; spoken: string }[];
                                             // sentences changed or left out before the voice: the reply guard's (moq_reason:
                                             // cut short; untraceable_number: a price, size, percentage or time in none of
                                             // her facts, Settings guard_numbers_traceable), a question about something settled, a goodbye nobody asked for,
                                             // "our expert will ..." again (left out, or said in other words). "kept_asking":
                                             // our own closing message, short reply or goodbye (`said`: "closing" | "short" |
                                             // "goodbye") to a customer who keeps asking for the same thing
    line_drops?: number;                     // phone calls: times the customer's sound stopped arriving (phone_line.py)
    line_gap_ms?: number;                    // ... the longest time without any
    line_packets?: number;                   // ... how many sound packets came
    sounds?: { at_ms: number; kind: "while they talk" | "while she thinks" | "before her answer" | "pause";
               word: string; pause_ms?: number }[];
                                             // her small sounds; "pause" = the silence between a filler and her answer
    kept_going?: number;                     // times the call went on when it would have ended without the customer wanting it
    discarded?: { at_ms: number; why: "near-silent" | "no voice"; text: string; level: number; voice?: number }[];
                                             // phone calls: transcripts not answered (at most 50), with the loudness that
                                             // decided it and how voice-like it was (0-1); the review agent sees them
  } | null;
  error: string | null;
  recording_url: string | null;     // relative: "/api/calls/{uuid}/recording" -> prefix with API base
  transcript: TranscriptTurn[];
  lead: Lead | null;
}

interface Page<T> { items: T[]; total: number; page: number; page_size: number; }

interface Campaign {
  id: number; name: string; status: "draft" | "running" | "paused" | "completed";
  concurrency: number; max_attempts: number; retry_delay_min: number;
  respect_call_window: boolean;    // no longer used: every campaign keeps to the calling window and days (kept for old rows)
  created_at: string; started_at: string | null; completed_at: string | null;
  counts: { total: number; pending: number; dialing: number; done: number; failed: number; skipped: number };
  interest_counts: { unknown: number; cold: number; warm: number; hot: number };
  active_calls: number;
  // Each number once, by its LATEST call (buckets add up to counts.total):
  outcomes: { waiting: number; ringing: number; talking: number; picked_up: number;
              no_answer: number; busy: number; failed: number; skipped: number };
  calls_placed: number;            // every dial attempt, retries included
}

interface AgentSettings {
  agent_name: string; company_name: string; agent_gender: "female" | "male";
  voice: string; language_code: string; tts_pace: number; tts_temperature: number;
  opening_line: string;            // supports {lead_name_ji} {lead_name} {agent_name} {company_name} {lead_company} {lead_city}
  call_purpose: string;
  qualification_questions: string[];
  // The Knowledge base page's 13 sections (GET /api/settings/knowledge-sections). Until 2026-11-29 the company facts
  // were one `knowledge_base` text; a PUT that still sends it gets 422 ("moved to the Knowledge base page").
  kb_company: string; kb_products: string; kb_moq_orders: string; kb_delivery: string; kb_sample_kit: string;
  kb_product_details: string;      // "Product: name" lines with details below; Heer gets only products that have some
  kb_design: string; kb_next_steps: string; objection_handling: string; kb_boundaries: string;
  interest_rules: string;          // Lead scoring: read only by the after-call analysis
  kb_calling_rules: string; kb_team_notes: string;   // team reference: no AI reads these
  closing_line: string;
  silence_timeout_sec: number;     // default 10: ask "are you on the call?"
  silence_prompt_text: string;
  silence_final_wait_sec: number;  // default 3: then goodbye + hang up
  silence_goodbye_text: string;
  fillers_enabled: boolean; filler_words: string[]; filler_delay_ms: number;
  pronunciations: string[];        // "written = spoken" rules for the voice only, e.g. "PouchWale = पाउचवाले"
  barge_in_enabled: boolean; max_call_sec: number;
  // ---- calling window: EVERY outbound call (Call now, campaigns, call-backs; services/compliance.py, audit T-12) ----
  call_window_start: string; call_window_end: string;   // "HH:MM" IST, inside 09:00-21:00, end after start (422 else)
  call_days: number[];             // days calls may go out, 0 = Monday .. 6 = Sunday, at least one; default all 7
  require_consent: boolean;        // on: only leads with consent_at no older than consent_valid_days; default false
  consent_valid_days: number;      // 1-365, default 7
  // when our sales team works (IST): Heer promises call-backs and quotes "today" inside these, else the next working
  // day (worked out per call by code); she herself still calls (window above) and answers every day
  team_days: number[];             // 0 = Monday .. 6 = Sunday, at least one; default [0,1,2,3,4]
  team_hours_start: string; team_hours_end: string;   // "HH:MM", end after start; default 09:00-18:00
  // ---- calling switches (both default true) ----
  outbound_enabled: boolean;       // off: "Call now" and campaigns place no calls (browser tests still work)
  inbound_enabled: boolean;        // off: callers get inbound_off_action, the call is logged as missed
  // ---- inbound calls ----
  inbound_greeting: string;        // everyone who never spoke with us ({lead_name_ji} = "Rahul जी" for a named lead, else "जी")
  inbound_greeting_known: string;  // ONLY callers who had a real conversation with us before
  inbound_purpose: string;         // the goal / call flow on inbound calls (like call_purpose for outbound)
  inbound_closing_line: string;    // said when an inbound call reaches inbound_max_call_sec
  inbound_max_call_sec: number;    // default 600 (60..3600)
  callback_greeting: string;       // OUR call back to a caller whose inbound call we missed (see "Callback mode")
  inbound_off_action: "message" | "reject";  // message = say inbound_unavailable_message, then hang up (answered, billed);
                                             // reject = busy tone (never answered, not billed)
  inbound_unavailable_message: string;       // company / agent placeholders only (no lead placeholders)
  // ---- tone & accent ----
  speaking_tone: "warm" | "professional" | "energetic" | "calm";
  language_mix: "hinglish" | "hindi" | "english";   // default style; the customer's own language still wins turn by turn
}

interface SystemInfo {           // GET /api/settings/system (read-only, from backend .env)
  llm_model: string; llm_max_tokens: number; llm_temperature: number;
  stt_model: string; stt_mode: string; tts_model: string;
  providers: { openai: boolean; sarvam: boolean; plivo: boolean; vobiz: boolean; telephony: boolean };
  telephony_provider: "plivo" | "vobiz"; telephony_name: "Plivo" | "Vobiz";  // the active phone provider
  public_base_url: string; public_url_ok: boolean;  // false if still localhost (the provider can't reach it)
}

interface Voice { id: string; name: string; gender: "female" | "male"; }
```

## Definitions (every screen, report and filter uses exactly these)

- **Phone call** = `channel` "phone". Browser test calls (`channel` "browser") never count in KPIs, analytics, reports'
  phone-only scopes or follow-ups, and never change lead fields. They are still listed (calls list, timeline).
- **Inbound outcome** (inbound summary, dashboard, analytics, timeline stats, calls `outcome` filter):
  `live` = status in queued / initiated / ringing / in_progress; `answered` = status `completed`;
  `missed` = ended with any other status (switched off, lines busy, offline, failed on our side, caller hung up
  before the agent spoke). Invariant: **calls = answered + missed + live**. (Outbound KPIs keep their meaning:
  *connected / picked up* = `answered_at` set.)
- **Conversation** = a phone call with status `completed` AND `metrics.user_words > 0` (either direction).
  **Analysed conversation** = a conversation whose `analysis_status` is `done`.
- **caller_type**: see `CallerType` above (decided when the call arrives; "returning" needs an earlier conversation).
- **Customer number** = `from_number` on inbound calls, `to_number` on outbound calls (our own DID is never shown or
  searched as a customer's number).
- **Calls of a lead** (lead page, timeline, follow-ups): every call with `lead_id` = the lead, PLUS inbound calls with
  no lead whose `from_number` = the lead's phone (a caller who rang before the lead existed, or while it was on another
  live call). Outbound rows that lost their lead are never matched by number (deleted lead / recycled number).
- **follow_up** (missed inbound phone calls from a callable number, i.e. not `anonymous` and a lead or a `+…` number;
  null for every other call): `done` = a LATER conversation exists with that customer; `tried` = a later outbound call
  exists (not a `superseded` one) but no conversation yet; `pending` = neither. **"To call back" = follow_up pending.**
  "That customer" = the same lead, or an inbound call from the same number, or, for a caller who had no lead, the
  lead that now has that number. A browser test never clears a missed call.

## Authentication (all `/api/*` except `/api/health` and `/api/auth/*`, all `/ws/*`)
- **Local use** (browser on the same computer → `localhost`): no login, everything works as before.
- **Remote use** (another PC, a server deployment): requests return **401** `{ detail }` until the user logs in.
  - `GET /api/auth/status` → `{ authenticated: boolean; local: boolean; password_set: boolean }`
    (`local` = this browser is exempt from login: direct use on the server's own computer, unless `REQUIRE_LOGIN_LOCAL=true`)
  - `POST /api/auth/login` `{ password }` → `{ ok: true }` and sets an HttpOnly session cookie (7 days). 401 wrong
    password, 429 too many attempts, 400 if no `DASHBOARD_PASSWORD` is configured on the server.
  - `POST /api/auth/logout` → clears the cookie.
  - All `fetch` calls must use `credentials: "include"` so the cookie is sent; WebSockets, `<audio src>` and
    download links carry it automatically.
- Requests whose browser `Origin` is not one of the configured dashboard origins get **403** (CSRF protection).
- Phone-provider webhooks (`/plivo/*`, `/vobiz/*`) use their own tokens (per call, or the static inbound secret) and
  are unaffected. The public ngrok tunnel only exposes `/plivo/*` and `/vobiz/*`.
- `GET /plivo/ping` and `GET /vobiz/ping` → `ok` (text, no token, no data): the pre-dial check requests it through the
  public link to prove the tunnel reaches this backend.

## REST endpoints

### Health / system
- `GET /api/health` → `{ status: "ok"; release: string; kind: "release" | "checkout" | "unknown"; sha: string | null;
  dirty: boolean | null; started_at: string; supervised: boolean; draining: boolean }` (audit T-5: which code runs.
  `release` = the release folder's id (`<git sha 12>` or `<sha 12>-dirty-<content hash 8>`, from its RELEASE.json) or, in a
  development checkout, the git commit plus `-dirty` with uncommitted changes; `supervised` = started by
  `ops\heer-supervisor.ps1`; `draining` = new calls are paused for an update. ops/deploy.ps1 waits for the new `release`.)
- Startup (no endpoint): the first log lines name the release and every path (data folder, database, keys file, and
  where each came from: `HEER_DATA_DIR` / `HEER_ENV_FILE`, the release's RELEASE.json, or next to the code). Outside a
  development checkout (a release, or `HEER_DATA_DIR` set) a missing or empty database file stops the start ("refusing to
  start: ..."): nothing is created.

### Updates (local only: this computer, no proxy headers; anything else gets 403. Used by ops/deploy.ps1 and ops/rollback.ps1)
- `GET /api/admin/drain` → `{ draining: boolean; since: string | null; reason: string | null; active_calls: number;
  calls: { uuid; direction; channel; status; started_at }[] }`
- `POST /api/admin/drain` body `{ reason?: string }` → the same. From now on: campaigns wait (no attempt used), Call now and
  browser tests get 409 "Heer is being updated: new calls are paused for a few minutes. Try again shortly.", inbound
  callers hear the unavailable message (or the busy tone, as for inbound-off) and are listed as missed calls
  (`end_reason "inbound_off"`, summary "Missed inbound call — Heer was being updated ..."). Calls in progress go on.
- `DELETE /api/admin/drain` → the same (calls allowed again).
- `POST /api/admin/restart` → `{ ok: true; release; supervised }`, only while drained with no call in progress (409
  otherwise) and when the supervisor started this backend (409 otherwise: nothing would start it again; `?unsupervised=true`
  overrides). Writes `planned_restart.txt` in the data folder, then shuts down cleanly half a second later; the supervisor
  starts it again at once from `D:\Heer-live`. Drain, resume and restart are in the activity log (area `calls`).
- `GET /api/settings/system` → `SystemInfo`

### Dashboard
- `GET /api/dashboard/stats?days=14` →
```ts
{
  totals: {
    leads: number;
    calls: number;            // OUTBOUND phone calls (all time)
    calls_today: number;      // OUTBOUND phone calls today (IST)
    connected: number;        // OUTBOUND phone calls picked up (answered_at set)
    connect_rate: number;     // 0..1 = connected / finished OUTBOUND calls
    avg_rating: number | null; avg_duration_sec: number | null; qualified: number;   // ALL phone calls
    active_calls: number;     // live right now (incl. browser tests)
    inbound_today: number;        // inbound phone calls today (IST), live ones included
    inbound_missed_today: number; // of those, missed (ended, not "completed")
  };
  interest: { unknown: number; cold: number; warm: number; hot: number };   // over LEADS
  rating_histogram: { rating: number; count: number }[];   // ratings 1..10, always 10 entries (ALL phone calls)
  // total/connected/hot = OUTBOUND phone calls (dialed / picked up / hot); inbound = inbound phone calls that day.
  // The last entry is today: calls_by_day[-1].total == totals.calls_today, calls_by_day[-1].inbound == totals.inbound_today
  calls_by_day: { date: string /* YYYY-MM-DD IST */; total: number; connected: number; hot: number; inbound: number }[];
  end_reasons: { reason: string; count: number }[];   // ALL ended phone calls; raw EndReason codes ("unknown" for null)
  recent_calls: CallListItem[];   // last 8 (follow_up null)
  top_leads: Lead[];              // up to 8 hot leads by rating desc, then last_called_at desc
  // test leads and test calls are left out of everything above unless include_tests=true (live calls always count);
  // how many there are: { calls: number; leads: number } (0 and 0 with include_tests)
  hidden_tests: { calls: number; leads: number };
}
```

### Leads
- `GET /api/leads?search=&status=&interest=&stage=&page=1&page_size=50&sort=-created_at`  (`stage` filters one board column; use it for "Load more" in a column)
  sort ∈ `created_at, -created_at, rating, -rating, last_called_at, -last_called_at, name, -name`
  → `Page<Lead>`
- `POST /api/leads` body `{ name, phone, company?, city?, email?, source?, notes? }` → `Lead` (409 if phone exists)
- `GET /api/leads/{id}` → `Lead & { calls: CallListItem[] }` — the last 50 **calls of the lead** (see Definitions:
  inbound calls from its number without a lead are included), newest first, with `follow_up` filled.
- `GET /api/leads/{id}/timeline` → `LeadTimeline` (404 `Lead not found` for an unknown lead):
```ts
interface TimelineCallEvent {
  id: string;            // "call-<uuid>"
  kind: "call";
  at: string;            // the call's started_at (created_at when missing)
  call: CallListItem;    // with follow_up for missed inbound calls
  next_action: string | null; callback_time: string | null;
  key_points: string[];  // at most 5
}
interface TimelineCampaignEvent {
  id: string;            // "campaign-<campaign id>" (one per campaign the lead is in)
  kind: "campaign_added";
  at: string;            // max(campaign.created_at, lead.created_at): a CSV campaign is saved a moment before the
                         // leads it creates, and "added" must never read as happening before "created"
  campaign_id: number; campaign_name: string; campaign_status: "draft" | "running" | "paused" | "completed";
}
interface TimelineLeadEvent { id: string /* "lead-<id>" */; kind: "lead_created"; at: string; source: string | null; }
interface LeadTimeline {
  lead: Lead;
  // Every call of the lead (both directions; browser tests included, channel "browser"), its campaigns and its
  // creation. Newest first; ties at the same instant: call > campaign_added > lead_created, then the newer row first.
  // At most 200 events, but lead_created is ALWAYS kept (it replaces the 200th when it would fall off).
  events: (TimelineCallEvent | TimelineCampaignEvent | TimelineLeadEvent)[];
  stats: {               // SQL totals over ALL the lead's PHONE calls (not just the 200 listed)
    calls: number; inbound: number; outbound: number;
    answered: number;    // status "completed" (the shared outcome predicate)
    talk_sec: number;    // sum of duration_sec of answered calls (whole seconds)
    first_contact_at: string | null; last_contact_at: string | null;   // earliest / latest phone call (any outcome)
  };
  // The newest ANALYSED CONVERSATION (phone) that left a next action or a callback time; null if none.
  next_step: { next_action: string | null; callback_time: string | null; call_uuid: string; at: string } | null;
}
```
- `PATCH /api/leads/{id}` partial `Lead` fields (name, phone, company, city, email, source, notes, status, interest, **stage**, is_test) → `Lead`
  Send only the fields that changed, plus `expected_status` / `expected_interest`: the values the form showed. A change
  made from an out-of-date view is refused with **412** and a message (roadmap H-A, R7), and so is any status change
  away from Do-Not-Call without `expected_status: "dnc"`. A person's interest change is kept even when a call that
  began before it is scored afterwards.
  Sending `{ "stage": "hot" }` is how a Kanban drag-and-drop moves a card (sales-team override; the next AI-scored call can move it again).
- `GET /api/leads/board?search=&limit=50` → `{ columns: { key: Stage; title: string; count: number; leads: Lead[] }[] }`
  Always 5 columns in order: new, no_answer, cold, warm, hot. `count` is the full column size; `leads` the first `limit`
  (hot/warm/cold sorted by rating desc then last_called_at desc; no_answer by last_called_at desc; new by created_at desc).
- `DELETE /api/leads/{id}` → `{ ok: true }`
- `POST /api/leads/bulk-delete` body `{ ids: number[] }` → `{ deleted: number }`
- `POST /api/leads/bulk-test` body `{ ids: number[]; is_test: boolean }` → `{ changed: number; ids: number[]; is_test }`:
  mark leads as team tests (their calls follow), or as real again; logged in the activity log
- `PATCH /api/calls/{uuid}` body `{ is_test: boolean }` → `CallListItem`: mark one call (e.g. a lead-less inbound test)
- `POST /api/leads/import` multipart `file` (.csv) → `{ imported: number; duplicates: number; invalid: number; errors: string[] }`
  Columns auto-detected (case-insensitive): name/full name/customer, phone/mobile/number/contact/phone number, company/business/brand, city/location, email, source, notes/remarks. Other columns kept in `extra`.
- `GET /api/leads/export?interest=hot&status=&include_tests=` → CSV file download (test leads only with include_tests=true)
- `GET /api/leads/template` → sample CSV download
- Leads created by inbound calls: `name ""`, `phone` = the caller's E.164 (Indian landlines included), `source "Inbound call"`,
  `status "new"`, `interest "unknown"`, `attempts 0`. A real-looking caller-ID name is kept in `extra.caller_id_name`
  (for the team, never spoken). After a phone conversation the analysis fills ONLY empty `name` / `company` / `city`
  (never what the team typed; never from browser tests).

### Calls
- `POST /api/calls` body `{ lead_id: number; callback_reason?: string }` → `CallListItem` (starts a real phone call via the active provider, Plivo or Vobiz).
  Compliance check first (`services/compliance.py`, audit T-12), before any row is written or any provider is asked:
  409 Do-Not-Call; 409 outside the calling days or window ("Outside the calling window (09:30 to 19:30 IST). Calls go out
  every day, 09:30 to 19:30 IST."); 409 no consent / consent too old while `require_consent` is on. `callback_reason`
  (max 200 characters: a call-back the customer asked for) lets the call go outside the calling days and window, never
  outside 09:00-21:00 IST; the activity log keeps the reason. Every decision is written to the backend log ("compliance: ...").
  400 with `detail` if the phone provider / AI is not configured, or **"Outbound calling is turned off in Settings."** when
  `outbound_enabled` is false; 404 unknown lead; 409 Do-Not-Call lead or a lead already on a live call (either direction).
  Also 400 **"Cannot place call: …"** when the pre-dial check (`services/preflight.py`) proves the customer would pick up
  a dead line: the voice provider answers 402 (no credit; asked only after a failure was seen) and/or the ngrok tunnel
  service answers `ERR_NGROK_3200` (tunnel offline). Nothing is stored and the lead is untouched; the dialer pauses a
  campaign on it (no attempt used). An unclear answer from either check never refuses a call.
  A phone call that ended with `end_reason "error"` while the voice provider had no credit gets
  `error: "The voice service (Sarvam) had no credits left, …"` on its `CallDetail`.
  *Callback mode*: when the lead's latest inbound call in the last 7 days was missed and nobody has spoken with them
  since, the agent opens with `callback_greeting` and follows `inbound_purpose` (direction stays "outbound"). Same for
  campaign dials.
- `GET /api/calls` → `Page<CallListItem>` (newest first; `follow_up` filled for missed inbound calls on the page). Query:
  | param | meaning |
  |---|---|
  | `search` | text match on lead name / phone / company and the call summary (unchanged). When the term has **≥ 4 digits** it also matches the **customer number** by digits (inbound `from_number`, outbound `to_number`) and the lead's phone; a typed trunk `0` or `00` prefix is ignored (`0261 2345678`, `98765 43210`, `+91 98765-43210` all work). Our own DID never matches. |
  | `status`, `interest` | comma lists (`status=no_answer,busy`) |
  | `channel` | `phone` \| `browser` (the Inbound page should pass `phone`: browser rehearsals never count in its KPIs) |
  | `direction` | `inbound` \| `outbound` (rows from before inbound calling are outbound) |
  | `caller_type` | comma list of `CallerType` |
  | `outcome` | comma list of `answered` \| `missed` \| `live` (the shared predicate, any direction) |
  | `follow_up` | `pending` = the "To call back" list (missed inbound calls nobody has spoken with or tried since) |
  | `deletion` | `true` = only calls where the customer asked us to delete their recording / number |
  | `from`, `to` | IST dates `YYYY-MM-DD`, inclusive, on `created_at`; either may be omitted |
  | `lead_id`, `campaign_id`, `page` (≥ 1), `page_size` (1..200) | as before |
  Invalid `direction` / `caller_type` / `outcome` / `follow_up` values, a bad date or `from` after `to` → **422**.
- `GET /api/calls/active` → `CallListItem[]` (calls in progress right now, both directions, incl. browser tests)
- `GET /api/calls/{uuid}` → `CallDetail`
- `POST /api/calls/{uuid}/hangup` → `{ ok: true }`
- `POST /api/calls/{uuid}/reanalyze` → `CallDetail` (re-runs summary/rating; a missed inbound call keeps its summary)
- `GET /api/calls/{uuid}/recording` → `audio/wav` (stereo: left = customer, right = agent). Supports Range requests.
- `DELETE /api/calls/{uuid}` → `{ ok: true }`

### Inbound calls
- `GET /api/inbound/summary?from=&to=` → `InboundSummary`. IST dates, inclusive, default **today..today**; `from` after
  `to`, a range longer than 366 days or a bad date → **422**. Counts inbound **phone** calls by `created_at`.
```ts
interface InboundSummary {
  from: string; to: string;          // YYYY-MM-DD (IST)
  totals: {
    calls: number;                   // per call; calls = answered + missed + live (in the range)
    answered: number;                // status "completed"
    missed: number;                  // ended any other way
    to_call_back: number;            // calls in the range whose follow_up is "pending" (later calls count, even after `to`)
    new_callers: number;             // DISTINCT callers (lead, else number) with a caller_type "new" call in the range
    returning_callers: number;       // DISTINCT callers with a caller_type "returning" call in the range
    anonymous: number;               // calls from hidden / unusable numbers
    avg_duration_sec: number | null; // answered calls only
    hot: number; warm: number; cold: number;   // call.interest of the inbound calls
  };
  by_day: { date: string; calls: number; answered: number; missed: number }[];   // one row per IST day, zeros included
  live: number;                      // inbound phone calls in progress right now (not limited to the range)
}
```
- `GET /api/inbound/setup?check=true` → `InboundSetup` (the provider part is cached ~60 s server-side; `check=false` never
  queries the provider: it returns the last cached provider state, or null provider fields with `checked=false` until one check has
  run since the backend started — treat that as "unknown", not "not connected"; use it for any periodic refresh).
  Never 500 on provider errors: they are listed in `problems`, whose last item is always the
  "answers only while this computer, the backend and the tunnel are running" note.
```ts
interface InboundSetup {
  enabled: boolean;               // inbound_enabled setting
  number: string | null;          // our number on the provider (E.164)
  answer_url: string; hangup_url: string;   // paste into the provider application: they contain a SECRET token
  public_url_ok: boolean;         // PUBLIC_BASE_URL is https
  provider: "plivo" | "vobiz";  provider_name: "Plivo" | "Vobiz";   // the active phone provider
  provider_ready: boolean;        // its keys + number configured
  vobiz_ready: boolean;           // old name of provider_ready (same value)
  ai_ready: boolean;              // OpenAI + Sarvam keys present (otherwise callers get the unavailable response)
  checked: boolean;               // the provider was queried
  app_id: string | null; app_name: string | null;   // our application "GP3-Voice-Agent-Inbound"
  app_urls_match: boolean | null; // its answer + hangup URLs equal ours (false after the tunnel URL changed)
  number_linked: boolean | null;  // our DID is attached to OUR application
  number_app_id: string | null; number_app_name: string | null;   // where calls to the DID go right now
  number_on_trunk: boolean | null; number_voice_enabled: boolean | null; number_status: string | null;
  previous_app_id: string | null; // the application the DID was on before we connected (Disconnect restores it)
  concurrency_max: number | null; // provider account concurrent-call limit (null on Plivo: not reported)
  last_inbound_at: string | null; // newest inbound call we received
  rejected_requests: number;      // inbound webhook calls with a wrong/old secret since startup
  last_rejected_at: string | null;
  problems: string[];             // plain English, e.g. "AI keys missing: callers are being turned away"
  ready: boolean;                 // enabled && public_url_ok && provider_ready && ai_ready && app_urls_match && number_linked
}
```
- `POST /api/inbound/setup?force=false` → `InboundSetup` (fresh check). Creates or updates our provider application
  (answer/hangup URLs, both methods POST) and attaches our DID to it. 400 when `PUBLIC_BASE_URL` is not https or the provider
  isn't configured; **409** with a detail naming the current routing ("Calls to +91… currently go to 'X'. Connecting
  moves them to the AI agent.") when the DID is attached to another application or a SIP trunk, unless `force=true`.
  The previous application id is remembered for Disconnect.
- `DELETE /api/inbound/setup` → `InboundSetup`: re-attaches the previous application when known, else detaches the DID.

### Campaigns (bulk auto-dialer)
- `GET /api/campaigns` → `Campaign[]`
- `POST /api/campaigns` body `{ name: string; lead_ids?: number[]; filter?: { status?: LeadStatus; interest?: Interest; search?: string }; concurrency?: number; max_attempts?: number; retry_delay_min?: number; respect_call_window?: boolean }` → `Campaign` (`max_attempts` defaults to 4: the team's 4 tries per number, 2026-11-30)
  (if `lead_ids` given, uses them; else all leads matching `filter`; leads with status `dnc` are skipped)
- `GET /api/campaigns/template` → sample CSV download (same columns as the lead import)
- `POST /api/campaigns/csv/preview` multipart `file` → read-only check, nothing is saved:
  `{ summary: { rows; unique; callable; new; existing; duplicate; invalid; dnc }; rows: { line: number; name: string; raw_phone: string; phone: string | null; company: string | null; city: string | null; status: "new" | "existing" | "duplicate" | "invalid" | "dnc"; problem: string | null; duplicate_of: number | null; lead_id: number | null }[]; truncated: boolean }`
  (first 5,000 rows listed; the summary covers the whole file. `line` = spreadsheet row, header = 1. Duplicates are matched after
  normalising, so `9876543210` and `+91 98765 43210` are the same number. Fully blank rows are ignored.)
- `POST /api/campaigns/csv` multipart `file` + form fields `name`, `concurrency`, `max_attempts`, `retry_delay_min`, `respect_call_window`
  → `Campaign & { upload: <summary as above> }` (201). New numbers become leads (source "Campaign: <name>"), numbers that are already
  leads are reused (only their blank name/company/city/email are filled in), duplicates / invalid / Do-Not-Call are left out,
  dialing follows file order. 400 when no callable number is left; nothing is saved then.
- `GET /api/campaigns/{id}?result=&page=1&page_size=500` → `Campaign & { items: CampaignItem[]; items_total: number; page: number; page_size: number }`
  where `CampaignItem = { lead: Lead; status: "pending" | "dialing" | "done" | "failed" | "skipped"; attempts: number; last_call_uuid: string | null;
  next_attempt_at: string | null; result: keyof Campaign["outcomes"];
  skip_reason: "dnc" | "no_consent" | "consent_expired" | "not_found" | "refused" | null;   // set on skipped items only
  last_call: { status: CallStatus; end_reason: EndReason; started_at; answered_at; ended_at; duration_sec } | null }`.
  `result` filter: `waiting | ongoing (= ringing + talking) | ringing | talking | picked_up | no_answer | busy | failed | skipped`; items in dial order.
- `POST /api/campaigns/{id}/start` → `Campaign` (400 "Outbound calling is turned off in Settings." while outbound is off)
- `POST /api/campaigns/{id}/pause` → `Campaign`
- `DELETE /api/campaigns/{id}` → `{ ok: true }`
- Dialer and the calling window: every campaign dials only inside the calling days and window (Settings); outside them
  its items wait, no attempt used. An item refused at dial time because the window just closed goes back to pending with
  its attempt refunded; one refused for Do-Not-Call or consent is `skipped` with its `skip_reason`.
- Dialer rules with inbound calling:
  - Outbound off: running campaigns stay `running` but place no calls; they resume by themselves when it is switched
    back on (an item caught mid-dial is re-queued without using an attempt; the campaign is never paused for it).
  - While inbound is on, the dialer leaves 2 lines free for callers (budget = 10 − 2 − active phone calls).
  - A number whose lead is on a call in either direction, or called us in the last 30 minutes, waits (no attempt used);
    a "lead already has a call in progress" race re-queues it (never "skipped").
  - `superseded` (the customer called us while we dialed them): the item goes back to pending, the attempt is refunded,
    and it never counts as a provider error (never pauses the campaign).
  - Courtesy: an inbound call that ends with a conversation settles that lead's PENDING items in running or paused
    campaigns as done (`last_call_uuid` = the inbound call, so the number shows as `picked_up` — "Answered, or called
    us"). Draft and completed campaigns are left alone.

### Settings
- `GET /api/settings` → `AgentSettings`
- `PUT /api/settings` body partial `AgentSettings` → `AgentSettings`. 422 on invalid values: enums (`speaking_tone`,
  `language_mix`, `inbound_off_action`, `agent_gender`, `language_code`, `voice`), numbers out of range
  (`inbound_max_call_sec` 60..3600, `max_call_sec` 30..1800, …), and the spoken lines `inbound_greeting`,
  `inbound_greeting_known`, `inbound_unavailable_message`, `callback_greeting`, `inbound_closing_line`
  (empty, or longer than 600 characters). Saving re-builds the cached inbound audio in the background.
- `POST /api/settings/reset` → `AgentSettings` (back to defaults)
- `GET /api/settings/voices` → `Voice[]` where `Voice = { id: string; name: string; gender: "female" | "male"; model: "bulbul:v3" | "bulbul:v4-flash" }`.
  v4 ids are persona ids (`aparna_hi_customer`); the backend picks the TTS model from the voice id and sends no temperature for v4.
- `POST /api/settings/preview-voice` body `{ text: string; voice?: string; pace?: number; temperature?: number; language_code?: string }`
  → `audio/wav`. `temperature` / `language_code` are UNSAVED form values (e.g. a tone preset) so the preview plays exactly
  what was just picked.
- `POST /api/settings/test-providers` → `Record<string, { ok: boolean; detail: string; latency_ms?: number }>` with keys
  `openai`, `sarvam_tts` (REST voice), `sarvam_tts_stream` (live streaming voice), `sarvam_stt` (realtime speech recognition), and the active phone provider: `plivo` or `vobiz`.
  Render every key returned (more may be added). Can take ~10 s.
- Review / history settings (part of `AgentSettings`, validated like the rest): `learned_rules` (text, max 4000
  characters, added to every call's instructions), `review_enabled` (bool), `review_every_calls` (3..50),
  `review_min_evidence` (1..5), `review_model` (OpenAI model name, `^[a-z0-9][a-z0-9.-]{1,62}$`),
  `review_include_inbound` (bool), `review_rubric` (text). Template texts (`opening_line`,
  greetings, closing lines, silence lines, purposes) are rejected with 422 when they contain an unknown `{placeholder}`.
  (`history_days` no longer exists: the history is kept forever. A client that still sends it is ignored.)
- `GET /api/settings/labels` → `Record<string, string>`: what each setting is called on the Settings page.
- `GET /api/settings/knowledge-sections` → `{ key, title, audience: "heer" | "scoring" | "team", word_refs: string[],
  hint, note, prompt_title }[]`: the Knowledge base page's 13 sections in order (backend `services/knowledge.py`).
  Heer reads the "heer" sections on every call (empty ones are left out); "scoring" only the after-call analysis;
  "team" no AI. `POST /api/settings/reset` (Settings) leaves all 12 unchanged.

### Who made a change: the `X-Actor` header
The dashboard sends `X-Actor: <percent-encoded name>` (`encodeURIComponent`; names may be in Hindi) with exactly three
requests: `PUT /api/settings`, `POST /api/settings/reset` and `POST /api/settings/history/{id}/undo`. Their confirm
popup on the Settings page and on the Knowledge base page (save and undo; the user's choice of 2026-11-29) asks for the
name and the word CONFIRM first. No other dashboard request carries a name and no other page asks for one (`request()`
in `lib/api.ts`: the `signed` option).
The backend decodes the header, drops control characters, collapses spaces and keeps at most 60 characters, and stores
it with the settings history entry and the activity-log entry of that change. A change that arrives without the header
is logged with an empty name. It is a label, not authentication.

### Settings change history (every save, reset, approved review suggestion, undo and version update; kept forever)
```ts
type SettingsChangeEntry = {
  // "upgrade" (since 2026-11-30): a version update replaced shipped texts the team had never changed, recorded once
  // when the backend first loads the settings after the update (undoable like any entry)
  id: number; created_at: string; source: "settings" | "review" | "undo" | "reset" | "upgrade"; label: string;
  actor: string;              // the name sent with the change ("" when none)
  ref_id: number | null;      // undo: the entry it undid · review: the suggestion it applied
  undone_by: number | null;   // set once undone (-1: nothing was left to put back)
  undoable: boolean;          // false when every setting it changed no longer exists (the old single knowledge box)
  skipped?: string[];         // on the entry an undo returns: labels of settings that could not be put back
  changes: { key: string; label: string; old: unknown; new: unknown }[];  // label = the Settings page label
};
```
- `GET /api/settings/history?limit=50&before_id=&keys=` (limit 1..200) → `{ items: SettingsChangeEntry[]; has_more:
  boolean; total: number }` (newest first; nothing is ever removed). `before_id` = the last id of the previous page loads
  the older entries. `keys` (comma-separated setting names) keeps only the changes that touched one of them, with
  `total` and `has_more` counted over those (the Knowledge base page's own history). A save that changes nothing
  creates no entry.
- `POST /api/settings/history/{id}/undo?force=false` → `{ settings: AgentSettings; change: SettingsChangeEntry }`. Puts back
  the old values of exactly the settings that entry changed (the undo is itself an entry, so it can be undone too).
  404 unknown entry · 409 `"This change was already undone."` · 409 when one of those settings changed again
  since, with `detail = { message, conflicts: { key, label, now, after_change, restore }[] }`: repeat with `force=true`
  · 409 for an entry that only changed the old single `knowledge_base` box (it can't come back). An entry that changed
  it together with other settings is undone for the others, and `change.skipped` names the part that couldn't.

### Activity log (every change made through the dashboard; read-only, append-only)
```ts
type ActivityEntry = {
  id: number; created_at: string;
  actor: string;                     // the name sent with the change: Settings saves / resets / undos; "" otherwise
  area: "settings" | "leads" | "campaigns" | "calls" | "inbound" | "review" | "other";
  action: string;                    // lead.create | lead.update | lead.delete | lead.bulk_delete | lead.import |
                                     // campaign.create | campaign.start | campaign.pause | campaign.delete |
                                     // call.start | call.hangup | call.reanalyze | call.delete |
                                     // inbound.connect | inbound.disconnect | review.start | suggestion.reject |
                                     // suggestion.approve | settings.save | settings.reset | settings.undo |
                                     // settings.review | other
  summary: string;                   // e.g. "Edited lead Asha Patel (+9196...): Company, Notes"
  target_type: string | null; target_id: string | null;
  details: {
    changes?: { key: string; label: string; old: unknown; new: unknown }[];  // edits, and every settings change
    data?: Record<string, unknown>;  // what was added or deleted (a deleted lead's fields stay readable here)
    items?: string[]; more?: number; // bulk delete: the names, and how many more there were
    change_id?: number;              // settings entries: the id in the settings history
  };
};
```
- `GET /api/activity?limit=50&before_id=&area=&q=` (limit 1..200) → `{ items: ActivityEntry[]; has_more: boolean;
  total: number }`, newest first. `area` narrows to one area (422 for an unknown one), `q` searches the summary and the
  name, `before_id` loads the entries older than that one. `total` counts the entries matching `area` / `q`.
- `GET /api/activity/export.csv` → the whole log, oldest first (`id, time_ist, person, area, action, what, details`).
- Entries are written by the backend when a POST / PUT / PATCH / DELETE under `/api/` succeeds (2xx) and changed
  something. Failed requests, requests that change nothing, `/api/auth/*`, `/api/settings/preview-voice`,
  `/api/settings/test-providers`, `/api/campaigns/csv/preview` and `/api/alerts/test` leave no entry. There is no
  endpoint that edits or deletes an entry.

### Alerts (messages to the team when something needs a person; read-only record)
```ts
type AlertEntry = {
  id: number; created_at: string;
  kind: "openai_down" | "sarvam_down" | "provider_errors" | "campaign_paused" | "tunnel_offline" | "unclean_restart" | "test";
  severity: "error" | "warning" | "info";
  text: string;                      // what happened and what to do; never customer names, numbers or words
  channels: string;                  // the channels tried, e.g. "email,webhook" ("" = none set)
  delivered: boolean;                // at least one channel took it
  error: string | null;              // why a channel failed, or "no alert channel is set"
};
```
- `GET /api/alerts?limit=50` (limit 1..200) → `{ channels: ("email" | "webhook")[]; items: AlertEntry[] }`, newest first.
- `POST /api/alerts/test` → `{ channels: string[]; results: { email?: string; webhook?: string } }` (each `"sent"` or
  `"failed: <reason>"`), or `{ channels: []; results: {}; detail: string }` when no channel is set or alerts are off.
- The backend sends alerts by itself, each subject at most once per `ALERT_REPEAT_MIN` (30 minutes): OpenAI or Sarvam
  out of credit or a key rejected; 3 calls ending in a provider error within 10 minutes (any line: campaign, manual,
  inbound); a campaign paused by its breaker, an outage or a pre-dial refusal; the ngrok tunnel offline when a call was
  about to be dialed; the backend starting after it stopped without a clean shutdown. Delivery runs in the background
  (10 s per channel) and never delays or ends a call.

### Call review (the review agent)
Reviews finished phone calls in which the customer spoke (outbound, plus inbound when `review_include_inbound`),
automatically every `review_every_calls` new calls (when `review_enabled`) or on demand. Nothing changes a setting
except an explicit approval.
```ts
type ReviewRunSummary = { id: number; created_at: string; finished_at: string | null; trigger: "auto" | "manual";
  status: "running" | "done" | "failed"; stage: string | null; model: string; call_count: number; tokens: number | null;
  error: string | null; summary: string | null; patterns: number; suggestions: number; pending: number };
type ReviewStatus = { enabled: boolean; openai_ready: boolean; every: number; min_evidence: number; model: string;
  include_inbound: boolean; new_calls: number; running: ReviewRunSummary | null; last_run: ReviewRunSummary | null;
  auto_paused_until: string | null;   // after a failed review, automatic reviews wait 30 min
  pending_suggestions: number };
type ReviewSuggestion = { id: number; run_id: number; created_at: string; field: string; field_label: string;
  title: string; rationale: string | null; expected_effect: string | null;
  evidence: { call: string; call_uuid: string; lead: string; call_at: string | null; turn: string; at: string;
              quote: string; finding?: string }[];
  base_value: unknown; proposed_value: unknown; status: "pending" | "approved" | "rejected" | "superseded";
  decided_at: string | null; decision_note: string | null; applied_value: unknown; change_id: number | null };
```
Full shapes (run detail, per-call evaluation, stats): `frontend/src/lib/types.ts` (`ReviewRunDetail`, `ReviewCall`,
`ReviewCallEvaluation`, `ReviewReport`, `ReviewMethod`, `CallReview`).
Since 2026-11-30 each call is judged against everything the agent was told on THAT call (the settings at its
`settings_rev`: Knowledge base, objection answers, call flow, questions, lead-scoring rules, built-in rules), toward an
order: categories `rule_break`, `missed_question`, `wrong_next_step`, `missed_signal`, `objection_missed` join the old
ones. A finding of `wrong_info` / `rule_break` / `missed_question` / `wrong_next_step` / `objection_missed` carries
`kb_quote` (the exact words it breaks, checked against that text) or, for `wrong_info` only, `not_in_kb: true`. Each
evaluation adds `deal_stage`, `next_step_fit`, `score_check: { expected, scored, rule, why, agrees } | null` (the rule
quote is checked against the lead-scoring rules) and `knowledge_gaps: { turn, at, quote, topic }[]` (customer words
checked against the call). The run report adds `score_mismatches[]` and `knowledge_gaps[]` (gathered by code), and
`stats` adds `deal_stages`, `next_step_fit`, `score_disagreements`, `guard_catches`. Older reviews lack these fields.
Since 2026-12-01 the reviews also check how well she listened. New categories: `missed_meaning` (she didn't take in
something the customer said at most 2 of her replies earlier; `earlier` + the customer's exact words in `earlier_text` are
required) and `repeated_handover` (needs the measured fact of that type at that turn). `repeated_question` is also backed
by an `asked_known` fact. Each finding may carry `better: string | null`, the line a good salesperson would have said,
dropped when our reply guard would stop it. New fact types: `asked_known`, `repeated_handover`, `kept_asking` (word
comparisons from `services/review/listening.py`; they back a call's finding but prove no pattern on their own) and
`our_rule` (our code said its closing message, short reply or goodbye on purpose). `stats` adds `asked_known_calls`,
`handed_over_3_times_calls`, `kept_asking_calls`.
- `GET /api/review/status` → `ReviewStatus`
- `GET /api/review/method` → `{ steps: string[]; rubric: string; default_rubric: string; categories: string[];
  fields: { key; label; how: string[]; help }[] }` (how a review works, for the Review page and Settings)
- `GET /api/review/models` → `{ models: { id; note; available: boolean | null }[] }` (`available` = this OpenAI key can
  use it; `null` = couldn't check; checked at most hourly)
- `GET /api/review/runs?limit=20` → `ReviewRunSummary[]` (newest first)
- `GET /api/review/runs/{id}` → `ReviewRunDetail` (summary + `report` + `calls` with each call's proof-checked verdict
  and timing facts + `suggestion_items`). 404 unknown.
- `POST /api/review/runs` body `{ limit?: number }` (1..15, default 10: the most recent reviewable calls) → 201
  `ReviewRunSummary` (runs in the background; progress arrives as `review.update`). 400 no OpenAI key / no calls ·
  409 a review is already running · 422 `limit` not a number.
- `GET /api/review/suggestions?status=&limit=100` → `ReviewSuggestion[]` (newest first)
- `POST /api/review/suggestions/{id}/approve` body `{ value?: unknown; force?: boolean }` → `ReviewSuggestion`. Writes the
  proposed (or edited `value`) into the setting with the same validation as `PUT /api/settings` and records it in the
  change history (`source: "review"`). 404 unknown · 409 already decided · 409 when the setting changed after the
  suggestion was made, with `detail = { message, stale: true, current }`: repeat with `force: true` · 422 invalid value.
- `POST /api/review/suggestions/{id}/reject` body `{ note?: string }` → `ReviewSuggestion` (nothing changes; the same
  change is never suggested again).
- `GET /api/calls/{uuid}` also returns `review: { run_id; reviewed_at; model; evaluation; facts } | null`: the latest
  finished review of that call.

## Phone-provider inbound webhooks (not under `/api`; for the provider application only)

`{p}` below is `plivo` or `vobiz`: the same router is mounted under both, and the URLs we hand out use the active
provider (`TELEPHONY_PROVIDER`). Static secret: `{token}` = HMAC of `INBOUND_TOKEN_SALT` (default `inbound-v1`) with
the active provider's auth token (`PLIVO_AUTH_TOKEN` / `VOBIZ_AUTH_TOKEN`). A wrong token → **403** (counted in
`InboundSetup.rejected_requests`); with no auth token every request is refused. To revoke a leaked URL, change
`INBOUND_TOKEN_SALT` and click "Connect inbound" again.
- `POST /{p}/inbound/{token}/answer` (also `GET` with query params; form-encoded or JSON body with `CallUUID`, `From`,
  `To`, `Direction`, `CallStatus`, `Event`, `HangupCause`, `HangupCauseCode`, `CallerName`) → provider XML, always **200**
  and valid XML (never a 500): the bidirectional `<Stream>` (the AI answers), `<Hangup reason="busy"/>` (reject, not
  billed), or `<Play>`/`<Speak>` of the unavailable message then `<Hangup/>`. A hangup posted to this URL (the provider does
  that when the application has no hangup URL) is handled as a hangup and creates nothing. One row per `CallUUID`:
  retries replay the first decision. `Direction` other than inbound or a missing `CallUUID` → 400.
- `POST /{p}/inbound/{token}/hangup` → `"ok"` immediately (processed in the background). A call that ends before its
  audio stream starts is missed: `no_answer` / `user_hangup` ("Caller hung up before the agent answered"), or `failed` /
  `error` for our-side causes 4010 / 7011 / 8011 ("Call failed on our side — call back").
- `GET /{p}/inbound/{token}/audio/{key}.wav` → `audio/wav` (8 kHz mono PCM16, `Content-Length`) of a cached
  unavailable-message clip; 404 for keys never generated.
- Inbound rows: `direction "inbound"`, `channel "phone"`, `provider_call_id` = the provider's CallUUID, `from_number` = the
  caller, `to_number` = our DID, `caller_type` set; `answered_at` is set when the audio stream starts. Missed rows
  carry a plain summary for the team ("Missed inbound call — inbound calling was switched off", "… all lines were busy",
  "Missed while the agent was offline — call back", …) and `analysis_status "skipped"`. Calls that rang while the
  backend or tunnel was down are back-filled from the provider's call records at startup and every 10 minutes (`end_reason
  "offline"`; env `INBOUND_CDR_SYNC=false` turns this off).

## WebSockets

### `WS /ws/live` — live monitor feed (server → client JSON text frames)
```ts
type LiveEvent =
  | { type: "snapshot"; calls: CallListItem[] }                                   // sent on connect
  | { type: "call.update"; call: CallListItem }                                   // status changes, start, end, analysis done
  | { type: "call.state"; uuid: string; state: "connecting" | "listening" | "thinking" | "speaking" | "ended" }
  | { type: "transcript"; uuid: string; role: "agent" | "user"; text: string; final: boolean; offset_ms: number; interrupted?: boolean }
  | { type: "level"; uuid: string; user: number; agent: number }                 // 0..1, ~8/sec
  | { type: "campaign.update"; campaign: Campaign }
  | { type: "review.update"; status: ReviewStatus };                              // review started / progressed / finished, suggestion decided
```
Client may send `{"type":"ping"}`; server replies `{"type":"pong"}`. Calls in events carry `direction`, `caller_type`,
`from_number`, `to_number` and `call_reason` (`follow_up` is always null in events: refetch the list for it). An inbound
call appears as soon as it is answered (status `in_progress`), and again when it ends (missed or answered).

### `WS /ws/listen/{uuid}` — listen in to a live call (server → client)
Binary frames: byte 0 = track (0 = customer, 1 = agent), bytes 1.. = PCM16 little-endian mono.
First text frame: `{"type":"format","sample_rate":8000}`. Text frame `{"type":"clear"}` = agent audio was interrupted (stop queued agent audio).
Customer audio arrives in real time; agent audio arrives in bursts — schedule each track sequentially on its own playhead.

### `WS /ws/browser-call` — talk to the agent from the browser mic (test mode, no phone cost)
1. Client sends JSON text: `{"type":"start","lead_id"?: number,"name"?: string,"company"?: string,"direction"?: "inbound" | "outbound"}`.
   `direction: "inbound"` rehearses a customer calling US: inbound greeting (returning / first-caller rules), inbound
   purpose and caller memory for the chosen lead (or a blank caller). The row is stored with `direction "inbound"` and
   `channel "browser"` (never counted in KPIs). A browser test never blocks (or is blocked by) a real phone call.
2. Server replies `{"type":"ready","uuid": string,"input_sample_rate":16000,"output_sample_rate":24000}`.
3. Client streams mic audio as **binary** frames: PCM16 LE mono @ 16000 Hz (~20–100 ms per frame).
4. Server sends agent audio as **binary** frames: PCM16 LE mono @ `output_sample_rate`. Play sequentially.
5. Server JSON events: `{"type":"transcript",...}`, `{"type":"state",...}` (same shapes as /ws/live without uuid), `{"type":"clear"}` (stop all queued agent audio immediately — barge-in), `{"type":"ended","reason": EndReason}`, `{"type":"error","detail": string}`.
6. Client sends `{"type":"hangup"}` to end. After end, call detail is at `GET /api/calls/{uuid}` (analysis arrives a few seconds later).


## Analytics, reports

All date params are IST calendar dates `YYYY-MM-DD`, inclusive. Default range = last 30 days (a reversed range is
swapped; more than a year → 422). Analytics and reports count **ended phone calls** only; pass `include_tests=true`
to also include browser test calls and team test calls (test leads' calls and marked calls, roadmap H-A).
`GET /api/reports/leads.csv` and `GET /api/inbound/summary` take `include_tests` too.

**Metric scopes.** OUTBOUND (direction not inbound): dialed, connected, connect_rate, all 5 funnel stages,
by_day.dialed/connected, by_hour, campaigns — an inbound call was never dialed and never changes them. ALL calls in
scope (both directions): conversations, talk_minutes, avg_duration_sec, avg_rating, hot/warm/cold, qualified,
interest, rating_histogram, duration_buckets, end_reasons, sentiment, objections, qualification, latency,
by_day.hot/warm/cold/avg_rating. INBOUND: totals.inbound / inbound_answered / inbound_missed, by_day.inbound.

### `GET /api/analytics?from=&to=&campaign_id=&include_tests=`
```ts
interface Analytics {
  range: { from: string; to: string; days: number };
  totals: {
    dialed: number; connected: number; connect_rate: number;      // OUTBOUND; 0..1 (connected / dialed)
    conversations: number;                                        // customer actually spoke (status completed, user_words > 0)
    talk_minutes: number; avg_duration_sec: number | null; avg_rating: number | null;
    hot: number; warm: number; cold: number; qualified: number;
    avg_latency_ms: number | null; p90_latency_ms: number | null; // old measure: speech recognition's end of speech -> first audio
    p50_heard_ms: number | null; p95_heard_ms: number | null;     // the wait for her answer: voice end -> answer heard (newer calls)
    heard_turns: number; heard_under_target_pct: number | null;   // replies with that measure; % heard within 1.5 s
    inbound: number; inbound_answered: number; inbound_missed: number;   // inbound = answered + missed (ended calls only)
  };
  // OUTBOUND, nested (never widens): dialed ⊇ picked up ⊇ had a conversation ⊇ warm or hot ⊇ hot
  funnel: { stage: "dialed" | "connected" | "conversation" | "warm_or_hot" | "hot"; label: string; count: number }[];
  by_day: { date: string; dialed: number; connected: number; hot: number; warm: number; cold: number; avg_rating: number | null;
            inbound: number }[];
  by_hour: { hour: number; dialed: number; connected: number }[];          // 24 entries, IST hour 0..23, OUTBOUND
  interest: { unknown: number; cold: number; warm: number; hot: number };  // calls in range
  rating_histogram: { rating: number; count: number }[];                   // 10 entries
  duration_buckets: { label: string; count: number }[];                    // "<30s","30s–1m","1–2m","2–5m","5m+"
  end_reasons: { reason: string; count: number }[];                        // human labels, e.g. "Missed (lines busy)"
  sentiment: { positive: number; neutral: number; negative: number };
  objections: { tag: string; label: string; count: number }[];             // sorted desc; tags: price, moq, existing_supplier, timeline, not_interested, call_later, need_details, other
  qualification: { question: string; answered: number; partial: number; not_asked: number }[];
  campaigns: { id: number; name: string; dialed: number; connected: number; hot: number; warm: number; cold: number; avg_rating: number | null }[];
  latency_by_day: { date: string; avg_ms: number | null; p50_heard_ms: number | null }[];  // old average + new median per day
}
```
End-reason labels: agent_ended "Agent ended", user_hangup "Customer hung up", connection_lost "Connection lost (our
side)" (reports; the dashboard shows "Connection lost"), silence_timeout "No response (silence)",
max_duration "Max length reached", manual_hangup "Hung up from dashboard", error "Error", no_answer "No answer",
busy "Busy", inbound_off "Missed (inbound off)", lines_busy "Missed (lines busy)", superseded "Cancelled (customer
called in)", offline "Missed (agent offline)", none "Unknown".

### Report downloads (plain GET links, `Content-Disposition: attachment` — use `<a href=... download>`)
- `GET /api/reports/summary.pdf?from=&to=&campaign_id=&include_transcripts=false&include_tests=` → PDF: KPIs (Dialed,
  Picked up, **Inbound calls** with the missed count, Conversations, Avg rating, Avg response, Hot / Warm / Cold),
  funnel (outbound), calls per day (dialed vs picked up, plus inbound), interest and end-reason bars (percent of ALL
  calls in the range, so never above 100%), best time to call (outbound), hot / warm lead tables (name, phone, rating,
  next action, **Last call**), all calls table with an **In/Out** column and the customer number (hidden callers print
  "Hidden number"; our own DID is never printed), optional transcripts appendix. Builds for inbound-only ranges too.
- `GET /api/reports/calls.csv?from=&to=&campaign_id=&include_transcripts=true&include_tests=` → one row per call with every field
  (call_id, date/time IST, **direction**, **caller_type**, lead name, phone (the lead's, else the customer number),
  **customer_number** (the number on this call: caller on inbound, dialed on outbound), company, city, campaign,
  channel, status, end reason, duration, interest, rating, qualified, sentiment, **call_reason**, summary, next action,
  callback time, key points, objections, objection tags, qualification Q&A, avg response ms, recording link,
  transcript). Cells starting with `+ = - @` are prefixed with `'` (Excel-safe; +91 numbers stay text).
- `GET /api/reports/leads.csv?from=&to=&stage=` → one row per lead (stage, interest, rating, attempts, last call, last summary…).
  With from/to: only leads whose last contact (`last_called_at`: our calls and inbound calls, missed ones included) is in that range.

## Configuration (backend `.env`) relevant to inbound calling
- `INBOUND_TOKEN_SALT` (default `inbound-v1`): part of the inbound webhook secret; change it to revoke a leaked URL.
- `INBOUND_CDR_SYNC` (default true): back-fill inbound calls missed while offline from the provider's call records.
- `ALLOW_INTERNATIONAL` (default false): foreign callers are logged (`caller_type "international"`) but get no lead.
- `PUBLIC_BASE_URL` must be https for inbound calls to be answered by the AI; the agent answers only while this
  computer, the backend and the tunnel are running.

## Configuration (backend `.env`) for alerts
- `ALERTS_ENABLED` (default true): false = nothing is sent; alerts are only logged.
- Email: `ALERT_EMAIL_TO` (comma-separated), `ALERT_EMAIL_FROM` (default `SMTP_USER`), `SMTP_HOST`, `SMTP_PORT`
  (587 = STARTTLS, 465 = TLS from the start), `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_STARTTLS` (default true).
- Team chat: `ALERT_WEBHOOK_URL` (a Google Chat or Slack incoming webhook; posts `{"text": ...}`).
- `ALERT_REPEAT_MIN` (default 30): the same alert is not sent again within this many minutes.
