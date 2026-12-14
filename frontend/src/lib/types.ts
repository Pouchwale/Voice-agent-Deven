/**
 * Types copied from docs/API_CONTRACT.md (source of truth).
 * Keep the "Shared types" block in sync with the contract; extra request/response
 * shapes for individual endpoints follow below it.
 */
import type { KnowledgeKey } from "./knowledge";

// ---------------------------------------------------------------------------
// Shared types (verbatim from the contract)
// ---------------------------------------------------------------------------

export type Interest = "unknown" | "cold" | "warm" | "hot"; // "closed" was removed
/** Board column of a lead (derived; the sales team can override it by dragging a card). */
export type Stage = "new" | "no_answer" | "cold" | "warm" | "hot";
export type LeadStatus = "new" | "queued" | "calling" | "called" | "failed" | "dnc";
export type CallStatus =
  | "queued"
  | "initiated"
  | "ringing"
  | "in_progress"
  | "completed"
  | "no_answer"
  | "busy"
  | "failed"
  | "canceled";
export type EndReason =
  | "agent_ended"
  | "user_hangup"
  | "silence_timeout"
  | "max_duration"
  | "manual_hangup"
  | "error"
  | "no_answer"
  | "busy"
  | "inbound_off" // inbound call arrived while inbound calling was switched off (missed)
  | "lines_busy" // inbound call arrived while every line was in use (missed)
  | "superseded" // outbound attempt cancelled because the customer called in at the same moment
  | "offline" // inbound call that rang while the backend / tunnel was offline (back-filled from the provider's call records)
  | null;
export type Channel = "phone" | "browser";
export type CallDirection = "inbound" | "outbound";
/**
 * Inbound only.
 * returning = the caller had a real conversation with us before (either direction);
 * known = the number was already a lead, but we never actually spoke;
 * new = lead created by this call; international = foreign number (no lead while ALLOW_INTERNATIONAL is off);
 * anonymous = hidden / unusable number.
 */
export type CallerType = "returning" | "known" | "new" | "international" | "anonymous";
/** Why an inbound caller called (post-call analysis). */
export type CallReason =
  | "enquiry"
  | "callback_of_our_call"
  | "order_or_sample"
  | "complaint"
  | "vendor_or_job"
  | "wrong_number"
  | "other";
/** Missed inbound calls only: pending = nobody has spoken with them since; tried = we called, no conversation yet; done = spoke since. */
export type FollowUp = "pending" | "tried" | "done";
/** Inbound outcome predicate used everywhere: answered = status "completed", missed = ended otherwise, live = active. */
export type CallOutcome = "answered" | "missed" | "live";

export interface Lead {
  id: number;
  name: string;
  phone: string;
  company: string | null;
  city: string | null;
  email: string | null;
  source: string | null;
  notes: string | null;
  status: LeadStatus;
  interest: Interest;
  stage: Stage;
  rating: number | null; // rating 1..10
  attempts: number;
  last_called_at: string | null;
  last_summary: string | null;
  /** Where and when the person agreed to be called (audit T-12). Optional: absent from an older backend. */
  consent_source?: string | null;
  consent_at?: string | null;
  /** A team member's lead for test calls (roadmap H-A): it and its calls stay out of the dashboard, PDF and CSVs. */
  is_test?: boolean;
  created_at: string;
  updated_at: string;
}

export interface QualificationItem {
  question: string;
  answer: string | null;
  status: "answered" | "partial" | "not_asked";
}

export type AnalysisStatus = "pending" | "done" | "failed" | "skipped";

export interface CallListItem {
  uuid: string;
  lead_id: number | null;
  lead_name: string | null;
  lead_phone: string | null;
  lead_company: string | null;
  campaign_id: number | null;
  direction: CallDirection;
  caller_type: CallerType | null;
  /** Caller's number on inbound calls (our number on outbound). */
  from_number: string | null;
  /** Dialed number on outbound calls (our number on inbound). */
  to_number: string | null;
  channel: Channel;
  status: CallStatus;
  end_reason: EndReason;
  started_at: string | null;
  answered_at: string | null;
  ended_at: string | null;
  duration_sec: number | null;
  rating: number | null;
  interest: Interest;
  qualified: boolean | null;
  summary: string | null;
  next_action: string | null;
  callback_time: string | null;
  call_reason: CallReason | null;
  /** Filled by GET /api/calls and the timeline for missed inbound calls; null elsewhere (e.g. live events). */
  follow_up: FollowUp | null;
  /** The customer asked us to delete their recording / number: a person decides (red flag). */
  deletion_requested?: boolean;
  analysis_status: AnalysisStatus;
  has_recording: boolean;
  /** A team test call (roadmap H-A): marked itself (test_marked) or made with a test lead. */
  is_test?: boolean;
  test_marked?: boolean;
  created_at: string;
}

export interface TranscriptTurn {
  id: number;
  role: "agent" | "user" | "system";
  text: string;
  offset_ms: number; // ms since call start (use for timestamps + seek in recording)
  interrupted: boolean; // agent turn cut off by customer barge-in
  latency_ms: number | null; // old measure: speech recognition's end of speech -> first audio
  heard_ms: number | null; // the customer's voice ended -> her answer heard (newer agent turns)
  created_at: string;
}

export type Sentiment = "positive" | "neutral" | "negative";

export interface CallMetrics {
  avg_latency_ms?: number; // old measure (from speech recognition's end of speech)
  heard_ms_p50?: number; // the wait for her answer: median over the call's replies (newer calls)
  heard_ms_p95?: number;
  heard_turns?: number;
  turns?: number;
  user_words?: number;
  agent_words?: number;
  agent_audio_ms?: number;
  // set by the post-call analysis
  call_reason?: CallReason | null;
  promised_to_customer?: string | null; // what WE promised the customer
  customer_phone?: string | null; // another number the customer gave
  customer_name?: string | null;
  customer_company?: string | null;
  customer_city?: string | null;
  /** "Never call me again" (the analysis): the lead was marked Do-Not-Call. */
  asked_not_to_be_called?: boolean;
  /** They asked us to delete their recording / number: a person decides. */
  deletion_request?: boolean;
  /** Sentences changed or left out before she said them: a claim the reply guard stopped, a question about something the
   *  customer had already told us, or a goodbye they hadn't asked for. */
  guard?: {
    turn: number;
    kind:
      | "money"
      | "discount"
      | "order"
      | "colour"
      | "moq_reason"
      | "smell"
      /** A price, size, percentage or time that is in none of her facts (Settings: guard_numbers_traceable). */
      | "untraceable_number"
      | "asked_again"
      | "busy_question"
      | "wrong_number"
      | "company_name"
      | "small_order"
      | "refused_product"
      | "repeated"
      | "repeated_handover"
      | "same_answer"
      /** Our closing message, short reply or goodbye to a customer who keeps asking for the same thing (`said`: which). */
      | "kept_asking"
      | "early_goodbye";
    said: string;
    spoken: string;
  }[];
  /** Times the call went on when it would have ended without the customer wanting it. */
  kept_going?: number;
}

/** What a call or a review run used (roadmap F1). The AI cost leaves out answered requests whose model has no price
 *  (ai_unpriced) and stopped ones, whose tokens OpenAI never tells. */
export interface Usage {
  ai_requests: number;
  ai_failed: number;
  /** Stopped before the end (a time limit, a reply cut off, the losing request of a race): OpenAI may still charge. */
  ai_stopped: number;
  input_tokens: number;
  cached_tokens: number;
  output_tokens: number;
  reasoning_tokens: number;
  ai_usd: number;
  ai_unpriced: number;
  /** Requests by what they were for: reply, line_reader, analysis, review, ... */
  by_kind: Record<string, number>;
  models: string[];
  /** Characters sent to the voice (Sarvam). Calls only. */
  voice_chars?: number | null;
  /** Seconds of sound sent to speech recognition (Sarvam). Calls only. */
  stt_sec?: number | null;
}

export interface CallDetail extends CallListItem {
  sentiment: Sentiment | null;
  qualification: QualificationItem[] | null;
  key_points: string[] | null;
  objections: string[] | null;
  metrics: CallMetrics | null;
  error: string | null;
  recording_url: string | null; // relative: "/api/calls/{uuid}/recording" -> prefix with API base
  transcript: TranscriptTurn[];
  lead: Lead | null;
  /** The call-review agent's latest verdict on this call (null: not reviewed yet). */
  review?: CallReview | null;
  /** What the call used: its AI requests (the after-call analysis too), speech seconds and voice characters (null:
   *  a call from before this was recorded). */
  usage?: Usage | null;
  /** Which versions made the call (roadmap H-C; null: a call from before stamps). */
  stamp?: CallStamp | null;
  /** The sales results that followed this call (roadmap H-B). */
  outcomes?: { stage: OutcomeStage; label: string; happened_on: string; value_inr: number | null; corrected: boolean }[];
}

/** A sales result (roadmap H-B): an append-only ledger, a correction being a new entry. */
export type OutcomeStage = "contacted" | "interested" | "quote_sent" | "sample_sent" | "won" | "lost" | "withdrawn";

export interface OutcomeItem {
  id: number;
  stage: OutcomeStage;
  label: string;
  /** YYYY-MM-DD, India time: the day it happened. */
  happened_on: string;
  value_inr: number | null;
  lost_reason: string | null;
  note: string | null;
  entered_by: string;
  source: "manual" | "import";
  /** The entry this one corrects. */
  corrects_id: number | null;
  /** A newer entry corrected this one. */
  corrected: boolean;
  created_at: string;
  /** The conversation it followed (its stamp names the versions that made it). */
  call: { uuid: string; at: string; release: string | null; settings_rev: number | null } | null;
}

export interface LeadOutcomes {
  lead_id: number;
  current: OutcomeItem | null;
  items: OutcomeItem[];
  stages: { value: OutcomeStage; label: string }[];
}

export interface OutcomeInput {
  stage: OutcomeStage;
  happened_on: string;
  value_inr?: number | string | null;
  lost_reason?: string | null;
  note?: string | null;
  entered_by: string;
  corrects_id?: number | null;
}

export interface OutcomeImportRow {
  line: number;
  phone: string;
  stage: string;
  date: string;
  status: "new" | "already" | "error";
  problems: string[];
  warnings: string[];
  lead_id?: number;
  lead?: string;
  stage_label?: string;
  happened_on?: string;
  value_inr?: number | null;
}

export interface OutcomeImportPlan {
  rows: OutcomeImportRow[];
  counts: { new: number; already: number; error: number };
  entered_by: string | null;
  /** After an import: how many were added. */
  added?: number;
}

/** Which versions made a call (roadmap H-C), read with its settings when it was dialled, answered or started. Every
 *  field may be missing: an older call that was only re-analysed has just the scoring part. */
export interface CallStamp {
  settings_rev?: number;
  release?: string;
  /** "release" (made by the deploy script), "checkout" (a development copy) or "unknown". */
  release_kind?: string;
  git_sha?: string | null;
  code_sha256?: string | null;
  ai_model?: string;
  reasoning_effort?: string | null;
  stt_model?: string;
  voice?: string;
  voice_model?: string;
  caller_memory?: boolean;
  direction?: string;
  purpose?: string;
  /** The hash of the prompt the call was given (absent: it never connected). */
  prompt_sha256?: string;
  /** The after-call scoring: the settings revision its rules came from. */
  scoring?: { settings_rev: number; release: string; ai_model: string; at: string };
  /** Scores earlier analyses gave, oldest first (a re-analysis keeps them). */
  earlier_scores?: {
    interest: string | null;
    rating: number | null;
    summary: string | null;
    settings_rev: number | null;
    release: string | null;
    at: string | null;
  }[];
}

export interface CallReview {
  run_id: number;
  reviewed_at: string | null;
  model: string;
  evaluation: ReviewCallEvaluation;
  facts: ReviewFact[];
}

export interface Page<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

export type CampaignStatus = "draft" | "running" | "paused" | "completed";

export interface CampaignCounts {
  total: number;
  pending: number;
  dialing: number;
  done: number;
  failed: number;
  skipped: number;
}

export type InterestCounts = Record<Interest, number>;

/**
 * Where each campaign number stands, judged by its latest call. Every number is in exactly one
 * bucket, so they add up to `counts.total`.
 */
export type CampaignResult =
  | "waiting"
  | "ringing"
  | "talking"
  | "picked_up"
  | "no_answer"
  | "busy"
  | "failed"
  | "skipped";
export type CampaignOutcomes = Record<CampaignResult, number>;
/** Filters for GET /api/campaigns/{id}?result= ("ongoing" = ringing + talking). */
export type CampaignResultFilter = CampaignResult | "ongoing";

export interface Campaign {
  id: number;
  name: string;
  status: CampaignStatus;
  concurrency: number;
  max_attempts: number;
  retry_delay_min: number;
  /** No longer used: every campaign keeps to the calling window and days (Settings). Kept for older records. */
  respect_call_window: boolean;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  counts: CampaignCounts;
  interest_counts: InterestCounts;
  active_calls: number;
  /** Per number, by its latest call. Optional: absent in events from an older backend. */
  outcomes?: CampaignOutcomes;
  /** Every dial attempt, retries included. */
  calls_placed?: number;
}

export interface AgentSettings {
  agent_name: string;
  company_name: string;
  agent_gender: "female" | "male";
  voice: string;
  language_code: string;
  tts_pace: number;
  tts_temperature: number;
  /** "written = spoken" rules applied to the voice only, e.g. "PouchWale = पाउचवाले". */
  pronunciations: string[];
  opening_line: string; // supports {lead_name_ji} {lead_name} {agent_name} {company_name}
  call_purpose: string;
  qualification_questions: string[];
  // The Knowledge base page's 13 sections (lib/knowledge.ts): company facts, objection answers, lead scoring.
  kb_company: string;
  kb_products: string;
  kb_product_details: string;
  kb_moq_orders: string;
  kb_delivery: string;
  kb_sample_kit: string;
  kb_design: string;
  kb_next_steps: string;
  objection_handling: string;
  kb_boundaries: string;
  interest_rules: string;
  kb_calling_rules: string;
  kb_team_notes: string;
  closing_line: string;
  silence_timeout_sec: number; // default 10: ask "are you on the call?"
  silence_prompt_text: string;
  silence_final_wait_sec: number; // default 3: then goodbye + hang up
  silence_goodbye_text: string;
  fillers_enabled: boolean;
  filler_words: string[];
  filler_delay_ms: number;
  barge_in_enabled: boolean;
  /** Human touches (all on by default). */
  caller_memory?: boolean; // off = every call is treated as a first call (for testing); nothing is deleted
  fast_replies?: boolean; // start writing the reply the moment the customer stops talking
  listening_sounds?: boolean; // soft "हम्म" / "जी" in the pauses of a long customer sentence
  natural_variation?: boolean; // slightly different pace per reply, short breaths between sentences
  mood_matching?: boolean; // shorter and calmer with a busy / irritated customer, warmer with a friendly one
  /** Phone calls: judge how loud a sentence is against the noise as it is now (audit S-2). Off = the older check. */
  noise_gate_v2?: boolean;
  /** A price, size, percentage, weight or time she says must be in her facts or the customer's words (audit N-3). */
  guard_numbers_traceable?: boolean;
  max_call_sec: number;
  /** "HH:MM" IST, inside 09:00-21:00: every outbound call (Call now, campaigns, call-backs) keeps to it. */
  call_window_start: string;
  call_window_end: string;
  /** Days outbound calls may go out (0 = Monday .. 6 = Sunday). Optional: absent from an older backend. */
  call_days?: number[];
  /** On: only leads with a recorded consent no older than consent_valid_days are phoned. */
  require_consent?: boolean;
  consent_valid_days?: number;
  /** When our sales team works (0 = Monday .. 6 = Sunday): Tara promises call-backs "today" or "next working day". */
  team_days: number[];
  team_hours_start: string; // "HH:MM" IST
  team_hours_end: string;
  /** Off: "Call now" and campaigns place no calls. Default true. */
  outbound_enabled: boolean;
  /** Off: callers hear the unavailable message (or a busy tone); the call is logged as missed. Default true. */
  inbound_enabled: boolean;
  /** Greeting for a first-time / unknown caller (placeholders like the opening line). */
  inbound_greeting: string;
  /** Greeting for a caller whose number is already a lead ({lead_name_ji} = their name). */
  inbound_greeting_known: string;
  /** What the agent should achieve on inbound calls (like call_purpose for outbound). */
  inbound_purpose: string;
  /** Said when an inbound call reaches inbound_max_call_sec. */
  inbound_closing_line: string;
  inbound_max_call_sec: number; // default 600
  /** Greeting when WE call back someone whose inbound call we missed. */
  callback_greeting: string;
  /** When inbound is off or every line is busy: "message" = play the unavailable message, "reject" = busy tone (not billed). */
  inbound_off_action: InboundOffAction;
  inbound_unavailable_message: string;
  speaking_tone: SpeakingTone;
  /** Default language style; the customer's own language still wins turn by turn. */
  language_mix: LanguageMix;
  /** Rules learned from call reviews (approved by the team); part of every call's instructions. Max 4000 chars. */
  learned_rules: string;
  /** Call-review agent: automatic reviews on/off (the "Run review now" button always works). */
  review_enabled: boolean;
  /** An automatic review runs once this many new reviewable calls are waiting (3-50). */
  review_every_calls: number;
  /** A problem must be proven in at least this many calls to become a suggestion (1-5). */
  review_min_evidence: number;
  /** OpenAI model used for reviews (not for live calls); only a model with a price can be saved (roadmap F2). */
  review_model: string;
  /** How much a model that thinks first (gpt-5 and later) thinks before each verdict. */
  review_reasoning_effort: ReviewEffort;
  /** Also review inbound calls (outbound calls are always reviewed). */
  review_include_inbound: boolean;
  /** How calls are judged: the review agent's rubric. */
  review_rubric: string;
  /** AI spending limits in US$ (roadmap F2): all AI per month, reviews per month, one review run. */
  ai_month_cap_usd: number;
  review_month_cap_usd: number;
  review_run_cap_usd: number;
  /** Words speech recognition may be told to expect (S2-2: sent only with STT_KEYTERMS on, which is off). */
  stt_vocabulary: string[];
}

export type ReviewEffort = "none" | "low" | "medium" | "high";

/** This month's AI spending and its limits (GET /api/settings/spend; the review status carries the same). */
export interface MonthSpend {
  /** "2026-12": OpenAI's month (it starts at 5:30 am India time on the 1st). */
  month: string;
  all_usd: number;
  reviews_usd: number;
  /** Everything that isn't a review: the calls, their after-call analyses, provider checks. */
  calls_usd: number;
  /** Requests this month with no cost (tokens never reported, e.g. a reply cut off mid-stream). */
  uncounted_requests: number;
  ai_month_cap_usd: number;
  review_month_cap_usd: number;
  review_run_cap_usd: number;
  /** The early warning (an alert) at this share of a monthly limit. */
  warn_share: number;
  /** Reviews use their own OpenAI key (a separate project, audit J-11). Settings page only. */
  review_own_key?: boolean;
  call_model?: string;
  /** Calls aren't dialled while the calls' model has no price. */
  call_model_priced?: boolean;
}

export type SpeakingTone = "warm" | "professional" | "energetic" | "calm";
export type LanguageMix = "hinglish" | "hindi" | "english";
export type InboundOffAction = "message" | "reject";

// ---------------------------------------------------------------------------
// Customer timeline (GET /api/leads/{id}/timeline)
// ---------------------------------------------------------------------------

export interface TimelineCallEvent {
  id: string; // "call-<uuid>"
  kind: "call";
  at: string; // ISO UTC: started_at (or created_at)
  call: CallListItem;
  next_action: string | null;
  callback_time: string | null;
  key_points: string[];
}

export interface TimelineLeadEvent {
  id: string; // "lead-<id>"
  kind: "lead_created";
  at: string;
  source: string | null;
}

export interface TimelineCampaignEvent {
  id: string; // "campaign-<id>"
  kind: "campaign_added";
  at: string; // max(campaign.created_at, lead.created_at): never "added" before the lead existed
  campaign_id: number;
  campaign_name: string;
  campaign_status: CampaignStatus;
}

export type TimelineEvent = TimelineCallEvent | TimelineLeadEvent | TimelineCampaignEvent;

export interface LeadTimeline {
  lead: Lead;
  /** Newest first, at most 200. Browser test calls are included (channel "browser"). */
  events: TimelineEvent[];
  stats: {
    calls: number; // phone calls only
    inbound: number;
    outbound: number;
    answered: number; // status "completed" (the shared outcome predicate)
    talk_sec: number;
    first_contact_at: string | null;
    last_contact_at: string | null;
  };
  /** From the latest analysed phone call that has a next action or a callback time. */
  next_step: { next_action: string | null; callback_time: string | null; call_uuid: string; at: string } | null;
}

// ---------------------------------------------------------------------------
// Inbound calling (GET /api/inbound/summary, GET|POST /api/inbound/setup)
// ---------------------------------------------------------------------------

export interface InboundSummary {
  from: string; // YYYY-MM-DD (IST)
  to: string;
  totals: {
    calls: number; // inbound calls (per call); calls = answered + missed + live
    answered: number; // status "completed": the caller talked with the agent
    missed: number; // ended any other way: switched off, lines busy, offline, failed, caller hung up first
    to_call_back: number; // missed calls nobody has spoken with since (follow_up "pending")
    new_callers: number; // DISTINCT callers whose lead was created by an inbound call in the range
    returning_callers: number; // DISTINCT callers who had spoken with us before
    anonymous: number; // calls from hidden / unusable numbers
    avg_duration_sec: number | null; // answered calls only
    hot: number;
    warm: number;
    cold: number;
  };
  by_day: { date: string; calls: number; answered: number; missed: number }[];
  /** Inbound calls in progress right now. */
  live: number;
}

export interface InboundSetup {
  enabled: boolean; // inbound_enabled setting
  number: string | null; // our phone number on the provider (E.164)
  answer_url: string; // paste into the provider's application (contains a secret token)
  hangup_url: string;
  public_url_ok: boolean; // PUBLIC_BASE_URL is https
  provider: "plivo" | "vobiz"; // the active phone provider (TELEPHONY_PROVIDER)
  provider_name: string; // "Plivo" | "Vobiz"
  provider_ready: boolean; // the active provider's keys + number are configured
  vobiz_ready?: boolean; // old name of provider_ready (same value)
  ai_ready: boolean; // OpenAI + Sarvam keys present (otherwise callers get the unavailable message)
  checked: boolean; // the provider was queried for the application / number (cached ~60 s)
  app_id: string | null; // our application "GP3-Voice-Agent-Inbound"
  app_name: string | null;
  app_urls_match: boolean | null; // the application's answer + hangup URLs equal ours
  number_linked: boolean | null; // our DID is attached to OUR application
  /** Where calls to our DID go right now (before connecting): another application's id/name, or a SIP trunk. */
  number_app_id: string | null;
  number_app_name: string | null;
  number_on_trunk: boolean | null;
  number_voice_enabled: boolean | null;
  number_status: string | null; // e.g. "active"
  previous_app_id: string | null; // the application the number was attached to before we connected (Disconnect restores it)
  concurrency_max: number | null; // provider account concurrent-call limit (not reported by Plivo)
  last_inbound_at: string | null; // newest inbound call we received (ISO)
  rejected_requests: number; // inbound webhook calls with a wrong/old secret since startup
  last_rejected_at: string | null;
  problems: string[];
  ready: boolean; // enabled && public_url_ok && provider_ready && ai_ready && app_urls_match && number_linked
}

export interface SystemInfo {
  llm_model: string;
  llm_max_tokens: number;
  llm_temperature: number;
  stt_model: string;
  stt_mode: string;
  tts_model: string;
  providers: { openai: boolean; sarvam: boolean; vobiz: boolean; plivo?: boolean; telephony?: boolean };
  telephony_provider?: "plivo" | "vobiz"; // the active phone provider
  telephony_name?: string; // "Plivo" | "Vobiz"
  public_base_url: string;
  public_url_ok: boolean; // false if still localhost (the phone provider can't reach it)
}

export interface Voice {
  id: string;
  name: string;
  gender: "female" | "male";
  /** "bulbul:v3" or "bulbul:v4-flash" (newer personas with a built-in style). */
  model?: string;
}

// ---------------------------------------------------------------------------
// Endpoint-specific shapes
// ---------------------------------------------------------------------------

export interface DashboardStats {
  totals: {
    leads: number;
    calls: number;
    calls_today: number;
    connected: number;
    connect_rate: number; // 0..1
    avg_rating: number | null;
    avg_duration_sec: number | null;
    qualified: number;
    active_calls: number;
    inbound_today: number; // inbound calls today (IST)
    inbound_missed_today: number; // of those, missed (not "completed")
  };
  interest: InterestCounts; // over LEADS
  rating_histogram: { rating: number; count: number }[]; // ratings 1..10, always 10 entries
  /** total/connected/hot = OUTBOUND calls (dialed / picked up); inbound = inbound calls that day. */
  calls_by_day: { date: string /* YYYY-MM-DD IST */; total: number; connected: number; hot: number; inbound: number }[];
  end_reasons: { reason: string; count: number }[];
  recent_calls: CallListItem[]; // last 8
  top_leads: Lead[]; // up to 8 hot leads by rating desc
  /** Test calls and leads left out of the numbers above (both 0 when include_tests is on). */
  hidden_tests?: { calls: number; leads: number };
}

export type LeadSort =
  | "created_at"
  | "-created_at"
  | "rating"
  | "-rating"
  | "last_called_at"
  | "-last_called_at"
  | "name"
  | "-name";

export interface LeadListParams {
  search?: string;
  status?: LeadStatus | "";
  interest?: Interest | "";
  stage?: Stage | "";
  page?: number;
  page_size?: number;
  sort?: LeadSort;
}

export interface LeadCreate {
  name: string;
  phone: string;
  company?: string | null;
  city?: string | null;
  email?: string | null;
  source?: string | null;
  notes?: string | null;
}

export type LeadPatch = Partial<
  Pick<Lead, "name" | "phone" | "company" | "city" | "email" | "source" | "notes" | "status" | "interest" | "stage" | "is_test">
> & {
  /** What the form showed: the server refuses a change made from an out-of-date view (412, roadmap H-A). */
  expected_status?: LeadStatus;
  expected_interest?: Interest;
};

export type LeadWithCalls = Lead & { calls: CallListItem[] };

export interface ImportResult {
  imported: number;
  duplicates: number;
  invalid: number;
  errors: string[];
}

export interface CallListParams {
  search?: string;
  status?: CallStatus | "";
  interest?: Interest | "";
  channel?: Channel | "";
  direction?: CallDirection | "";
  caller_type?: CallerType | "";
  /** Same predicate as the inbound KPIs (answered = completed, missed = ended otherwise, live = active). */
  outcome?: CallOutcome | "";
  /** "pending" = missed inbound calls nobody has spoken with since (the call-back list). */
  follow_up?: "pending" | "";
  /** Only calls where the customer asked us to delete their recording / number. */
  deletion?: boolean;
  /** IST dates (YYYY-MM-DD, inclusive) on created_at. */
  from?: string;
  to?: string;
  lead_id?: number;
  page?: number;
  page_size?: number;
}

export interface CampaignFilter {
  status?: LeadStatus;
  interest?: Interest;
  search?: string;
}

export interface CampaignCreate {
  name: string;
  lead_ids?: number[];
  filter?: CampaignFilter;
  concurrency?: number;
  max_attempts?: number;
  retry_delay_min?: number;
  /** Ignored by the backend now: every campaign keeps to the calling window (audit T-12). */
  respect_call_window?: boolean;
}

export interface CampaignItemCall {
  status: CallStatus;
  end_reason: EndReason;
  started_at: string | null;
  answered_at: string | null;
  ended_at: string | null;
  duration_sec: number | null;
}

export interface CampaignItem {
  lead: Lead;
  /** Queue state: pending | dialing | done | failed (gave up) | skipped */
  status: string;
  attempts: number;
  last_call_uuid: string | null;
  /** When a pending number will be retried (null = as soon as a line is free). */
  next_attempt_at: string | null;
  result: CampaignResult;
  /** Why a skipped number was skipped: dnc | no_consent | consent_expired | not_found | refused. */
  skip_reason?: string | null;
  last_call: CampaignItemCall | null;
}

export type CampaignDetail = Campaign & {
  items: CampaignItem[];
  /** Numbers matching the `result` filter (all numbers without one). */
  items_total: number;
  page: number;
  page_size: number;
};

/** Settings sent with a CSV when creating a campaign from it. */
export type CampaignCsvCreate = Omit<CampaignCreate, "lead_ids" | "filter">;

/** Verdict for one CSV row: callable (new / existing) or left out (duplicate / invalid / dnc). */
export type CsvRowStatus = "new" | "existing" | "duplicate" | "invalid" | "dnc";

export interface CsvPreviewRow {
  /** Spreadsheet row number (header = row 1). */
  line: number;
  name: string;
  raw_phone: string;
  /** Normalised +91 number, null when invalid. */
  phone: string | null;
  company: string | null;
  city: string | null;
  status: CsvRowStatus;
  problem: string | null;
  duplicate_of: number | null;
  lead_id: number | null;
}

export interface CsvSummary {
  rows: number;
  unique: number;
  callable: number;
  new: number;
  existing: number;
  duplicate: number;
  invalid: number;
  dnc: number;
}

export interface CsvPreview {
  summary: CsvSummary;
  /** First 5,000 rows (the summary covers the whole file). */
  rows: CsvPreviewRow[];
  truncated: boolean;
}

export type CampaignFromCsv = Campaign & { upload: CsvSummary };

export interface ProviderTest {
  ok: boolean;
  detail: string;
  latency_ms?: number;
}

/** Keys: openai, sarvam_tts, sarvam_tts_stream, sarvam_stt, plivo or vobiz (more may be added - render generically). */
export type TestProvidersResult = Record<string, ProviderTest>;

export interface PreviewVoiceBody {
  text: string;
  voice?: string;
  pace?: number;
  /** Unsaved form values, so a preview plays exactly what was just picked. */
  temperature?: number;
  language_code?: string;
}

// ---------------------------------------------------------------------------
// WebSockets
// ---------------------------------------------------------------------------

export type AgentState = "connecting" | "listening" | "thinking" | "speaking" | "ended";

export type LiveEvent =
  | { type: "snapshot"; calls: CallListItem[] } // sent on connect
  | { type: "call.update"; call: CallListItem } // status changes, start, end, analysis done
  | { type: "call.state"; uuid: string; state: AgentState }
  | {
      type: "transcript";
      uuid: string;
      role: "agent" | "user";
      text: string;
      final: boolean;
      offset_ms: number;
      interrupted?: boolean;
    }
  | { type: "level"; uuid: string; user: number; agent: number } // 0..1, ~8/sec
  | { type: "campaign.update"; campaign: Campaign }
  | { type: "review.update"; status: ReviewStatus } // a review started / progressed / finished, a suggestion was decided
  | { type: "pong" };

/** /ws/listen/{uuid} text frames */
export type ListenEvent = { type: "format"; sample_rate: number } | { type: "clear" };

/** /ws/browser-call client -> server */
export type BrowserCallClientMessage =
  /** direction "inbound" rehearses a customer calling US (inbound greeting, purpose and memory). */
  | { type: "start"; lead_id?: number; name?: string; company?: string; direction?: CallDirection }
  | { type: "hangup" };

/** /ws/browser-call server -> client (JSON frames) */
export type BrowserCallServerMessage =
  | { type: "ready"; uuid: string; input_sample_rate: number; output_sample_rate: number }
  | {
      type: "transcript";
      role: "agent" | "user";
      text: string;
      final: boolean;
      offset_ms: number;
      interrupted?: boolean;
    }
  | { type: "state"; state: AgentState }
  | { type: "clear" }
  | { type: "ended"; reason: EndReason }
  | { type: "error"; detail: string };

// ---------------------------------------------------------------------------
// Lead board (Kanban)
// ---------------------------------------------------------------------------

export interface BoardColumn {
  key: Stage;
  title: string;
  count: number; // full column size
  leads: Lead[]; // first `limit`
}

export interface BoardResponse {
  columns: BoardColumn[];
}

// ---------------------------------------------------------------------------
// Analytics + reports
// ---------------------------------------------------------------------------

export type FunnelStage = "dialed" | "connected" | "conversation" | "warm_or_hot" | "hot";

export interface Analytics {
  range: { from: string; to: string; days: number };
  totals: {
    dialed: number;
    connected: number;
    connect_rate: number; // 0..1 (connected / dialed)
    conversations: number; // customer actually spoke
    talk_minutes: number;
    avg_duration_sec: number | null;
    avg_rating: number | null;
    hot: number;
    warm: number;
    cold: number;
    qualified: number;
    avg_latency_ms: number | null; // old measure, kept for older calls
    p90_latency_ms: number | null;
    p50_heard_ms: number | null; // the wait for her answer (voice end -> heard), median over replies
    p95_heard_ms: number | null;
    heard_turns: number; // replies with the new measure in range (0 = only older calls)
    heard_under_target_pct: number | null;
    inbound: number; // inbound calls in range (dialed/connected/funnel above are OUTBOUND only)
    inbound_answered: number;
    inbound_missed: number;
  };
  funnel: { stage: FunnelStage; label: string; count: number }[]; // outbound only, non-increasing
  by_day: {
    date: string;
    dialed: number; // outbound
    connected: number; // outbound
    hot: number;
    warm: number;
    cold: number;
    avg_rating: number | null;
    inbound: number;
  }[];
  by_hour: { hour: number; dialed: number; connected: number }[]; // 24 entries, IST hour 0..23
  interest: InterestCounts; // calls in range
  rating_histogram: { rating: number; count: number }[];
  duration_buckets: { label: string; count: number }[];
  end_reasons: { reason: string; count: number }[];
  sentiment: { positive: number; neutral: number; negative: number };
  objections: { tag: string; label: string; count: number }[];
  qualification: { question: string; answered: number; partial: number; not_asked: number }[];
  campaigns: { id: number; name: string; dialed: number; connected: number; hot: number; warm: number; cold: number; avg_rating: number | null }[];
  latency_by_day: { date: string; avg_ms: number | null; p50_heard_ms: number | null }[];
}

export interface AnalyticsParams {
  from?: string; // YYYY-MM-DD (IST, inclusive)
  to?: string;
  campaign_id?: number | "";
  include_tests?: boolean;
}

// ---------------------------------------------------------------------------
// Settings change history (GET /api/settings/history, POST /api/settings/history/{id}/undo)
// ---------------------------------------------------------------------------

/** "upgrade": a version update replaced shipped texts the team had never changed (e.g. version 10, 2026-11-30). */
export type SettingsChangeSource = "settings" | "review" | "undo" | "reset" | "upgrade" | "proposal";

export interface SettingsChangeEntry {
  id: number;
  created_at: string;
  source: SettingsChangeSource;
  label: string;
  /** The name of the person who made it ("" when none was given). */
  actor: string;
  /** The change this one undid (source "undo") or the review suggestion it applied (source "review"). */
  ref_id: number | null;
  /** Set once undone: the id of the undo entry (-1 = undone, entry no longer kept). */
  undone_by: number | null;
  /** False when every setting it changed no longer exists (the old single Knowledge base box): can't be undone. */
  undoable?: boolean;
  /** On the entry an undo returns: settings of the undone change that couldn't be put back (they no longer exist). */
  skipped?: string[];
  changes: { key: string; label: string; old: unknown; new: unknown }[];
}

/** One section of the Knowledge base page (GET /api/settings/knowledge-sections). */
export interface KnowledgeSection {
  key: KnowledgeKey;
  title: string;
  /** Who reads it: Tara on every call, only the after-call lead scoring, or no AI (team reference). */
  audience: "heer" | "scoring" | "team";
  /** Question numbers of the "Data We Need (Round 2)" Word file this section answers. */
  word_refs: string[];
  hint: string;
  /** An honest caveat shown on the card ("" when none). */
  note: string;
  prompt_title: string;
}

/** One page of the history, newest first. Entries are kept forever. */
export interface SettingsHistory {
  items: SettingsChangeEntry[];
  /** Older entries exist: load them with before_id = the last id here. */
  has_more: boolean;
  total: number;
}

// ---------------------------------------------------------------------------
// Activity log (GET /api/activity): every change made in the dashboard
// ---------------------------------------------------------------------------

export type ActivityArea = "settings" | "leads" | "campaigns" | "calls" | "inbound" | "review" | "other";

export interface ActivityDetails {
  /** Old and new value of everything the change touched. */
  changes?: { key: string; label: string; old: unknown; new: unknown }[];
  /** Facts about what was added or deleted (label -> value). */
  data?: Record<string, unknown>;
  /** Names, when one action touched several things. */
  items?: string[];
  /** How many more there were than `items` lists. */
  more?: number;
}

export interface ActivityEntry {
  id: number;
  created_at: string;
  /** The name the person gave ("" when none). */
  actor: string;
  area: ActivityArea;
  /** e.g. lead.update, campaign.start, settings.save */
  action: string;
  summary: string;
  target_type: string | null;
  target_id: string | null;
  details: ActivityDetails;
}

export interface ActivityPage {
  items: ActivityEntry[];
  has_more: boolean;
  total: number;
}

/** 409 detail of an undo whose settings were changed again since. */
export interface UndoConflict {
  key: string;
  label: string;
  /** The value now (changed again after the entry). */
  now: unknown;
  /** The value the entry set. */
  after_change: unknown;
  /** The value an undo would put back. */
  restore: unknown;
}

// ---------------------------------------------------------------------------
// Call-review agent (/api/review/*)
// ---------------------------------------------------------------------------

export type ReviewRunStatus = "running" | "done" | "failed";
export type ReviewOutcome = "converted" | "interested" | "neutral" | "lost" | "not_a_fit";
export type ReviewLossCause = "agent" | "customer_side" | "technical" | "unclear";
export type ReviewSuggestionStatus = "pending" | "approved" | "rejected" | "superseded";

export interface ReviewRunSummary {
  id: number;
  created_at: string;
  finished_at: string | null;
  trigger: "auto" | "manual";
  status: ReviewRunStatus;
  stage: string | null;
  model: string;
  call_count: number;
  tokens: number | null;
  error: string | null;
  summary: string | null;
  patterns: number;
  suggestions: number;
  pending: number;
  /** What its requests used and cost (null: a run from before this was recorded). */
  usage?: Usage | null;
}

export interface ReviewStatus {
  enabled: boolean;
  openai_ready: boolean;
  every: number;
  min_evidence: number;
  model: string;
  include_inbound: boolean;
  /** Reviewable calls waiting for the next automatic review. */
  new_calls: number;
  running: ReviewRunSummary | null;
  last_run: ReviewRunSummary | null;
  /** After a failed review, automatic reviews wait until then ("Run review now" still works). */
  auto_paused_until: string | null;
  pending_suggestions: number;
  /** Why no review may start now (a spending limit, or a review model without a price). */
  blocked?: string | null;
  /** The last review was stopped by its limit per run: automatic reviews wait until one is run by hand. */
  auto_stopped?: string | null;
  spend?: MonthSpend;
}

export interface ReviewIssue {
  category: string;
  turn: string;
  at: string;
  quote: string;
  facts: string[];
  /** Repeated / ignored question, missed meaning: the earlier turn where it was already asked or answered (or the
   *  customer asked or said it), and its words. */
  earlier?: string;
  earlier_text?: string;
  /** What a good salesperson would have said there (read by the reply guard); reviews since 2026-12-01. */
  better?: string | null;
  customer_reaction: string | null;
  severity: 1 | 2 | 3;
  why: string;
  /** Mistakes judged against what the agent was told: the exact words of the fact or rule it broke (code-checked). */
  kb_quote?: string | null;
  /** wrong_info: the agent stated a fact the Knowledge base doesn't have at all (invented). */
  not_in_kb?: boolean;
  /** Roadmap F3: why it happened, checked by code (reviews since 4 Dec 2026), what proves it, and the missing fact. */
  cause?: ReviewFindingCause;
  cause_proof?: string | null;
  missing?: string;
}

export type ReviewDealStage = "no_conversation" | "pitched" | "qualifying" | "qualified" | "next_step_agreed";
export type ReviewNextStepFit = "right" | "wrong" | "none" | "not_applicable";

/** The after-call lead score next to what our lead-scoring rules give (the rule is quoted and code-checked). */
export interface ReviewScoreCheck {
  expected: Interest;
  scored: string;
  rule: string;
  why: string;
  agrees: boolean;
}

/** A customer question the agent couldn't answer because the Knowledge base lacks the fact. */
export interface ReviewKnowledgeGap {
  turn: string;
  at: string;
  quote: string;
  topic: string;
}

export interface ReviewCallEvaluation {
  outcome: ReviewOutcome;
  customer_intent: string;
  engagement: "rising" | "steady" | "falling" | "dropped";
  intent_lost: boolean;
  lost_at: string | null;
  lost_at_time: string | null;
  loss_cause: ReviewLossCause | null;
  customer_side_reason: string | null;
  verdict: string;
  issues: ReviewIssue[];
  strengths: { turn: string; at: string; quote: string; why: string }[];
  proof: { removed: string[] };
  /** Reviews since 2026-11-30 (older ones don't have these). */
  deal_stage?: ReviewDealStage | null;
  next_step_fit?: ReviewNextStepFit | null;
  score_check?: ReviewScoreCheck | null;
  knowledge_gaps?: ReviewKnowledgeGap[];
}

export interface ReviewFact {
  id: string;
  type: string;
  text: string;
  turn?: string;
  at?: string;
}

export interface ReviewCall {
  /** Roadmap F4: the call report's id (agree / disagree on its findings). */
  report_id?: number;
  call_uuid: string;
  lead: string;
  call_at: string | null;
  direction: CallDirection;
  duration_sec: number | null;
  evaluation: ReviewCallEvaluation;
  facts: ReviewFact[];
  timing: { recording: boolean; length_s?: number; agent_share?: number | null; avg_reply_gap_s?: number; max_reply_gap_s?: number };
}

export interface ReviewEvidence {
  call: string;
  call_uuid: string;
  lead: string;
  call_at: string | null;
  turn: string;
  at: string;
  quote: string;
  /** What was proven wrong at that moment (the call's verified finding or a measured fact). */
  finding?: string;
}

export interface ReviewPattern {
  id: string;
  title: string;
  category: string;
  calls: string[];
  evidence: ReviewEvidence[];
  impact: string;
}

export interface ReviewStats {
  calls: number;
  outcomes: Partial<Record<ReviewOutcome, number>>;
  lost_because_of_agent: number;
  lost_customer_side: number;
  lost_unclear_or_technical: number;
  calls_with_issue: Record<string, number>;
  hung_up_during_agent_reply: number;
  avg_reply_gap_s: number | null;
  avg_agent_talk_share: number | null;
  avg_agent_words_per_reply: number | null;
  replies_over_35_words_pct: number | null;
  deal_stages?: Partial<Record<ReviewDealStage, number>>;
  next_step_fit?: Partial<Record<ReviewNextStepFit, number>>;
  score_disagreements?: number;
  guard_catches?: number;
  /** How well she listened, in how many calls (word comparisons; reviews since 2026-12-01). */
  asked_known_calls?: number;
  handed_over_3_times_calls?: number;
  kept_asking_calls?: number;
}

export interface ReviewReport {
  summary?: string;
  patterns?: ReviewPattern[];
  watch_list?: { title: string; calls: string[]; note: string }[];
  team_notes?: string[];
  impact_of_recent_changes?: string | null;
  proof?: { removed: string[] };
  stats?: ReviewStats;
  min_evidence?: number;
  calls?: { id: string; call_uuid: string; lead: string; call_at: string | null; direction: CallDirection }[];
  /** Calls whose after-call score disagrees with our lead-scoring rules (gathered by code). */
  score_mismatches?: { call: string; call_uuid: string; lead: string; scored: string; expected: string; rule: string; why: string }[];
  /** Facts customers asked for that the Knowledge base doesn't have (gathered by code). */
  knowledge_gaps?: { call: string; call_uuid: string; lead: string; topic: string; quote: string; at?: string | null }[];
  /** Waiting suggestions this review replaced before anyone decided on them (roadmap G1). */
  replaced?: { id: number; run_id: number; title: string; field: string; field_label: string }[];
}

export interface ReviewSuggestion {
  id: number;
  run_id: number;
  created_at: string;
  field: string;
  field_label: string;
  title: string;
  rationale: string | null;
  expected_effect: string | null;
  evidence: ReviewEvidence[];
  /** The setting's value when the suggestion was made. */
  base_value: unknown;
  proposed_value: unknown;
  status: ReviewSuggestionStatus;
  decided_at: string | null;
  decision_note: string | null;
  applied_value: unknown;
  /** The settings history entry an approval created (undo it from Settings > Change history). */
  change_id: number | null;
}

export interface ReviewRunDetail extends ReviewRunSummary {
  report: ReviewReport;
  calls: ReviewCall[];
  suggestion_items: ReviewSuggestion[];
}

export interface ReviewMethod {
  steps: string[];
  rubric: string;
  default_rubric: string;
  categories: string[];
  fields: { key: string; label: string; how: string[]; help: string }[];
}

export interface ReviewModelChoice {
  id: string;
  note: string;
  /** null = couldn't check with OpenAI right now. */
  available: boolean | null;
  /** US$ per million tokens, and the day the price was read. */
  price: { input: number; cached: number; output: number; since: string } | null;
}

/** Roadmap F3: why a review finding happened (backend services/review/causes.py), "unclear" when not proven. */
export type ReviewFindingCause =
  | "missing_fact"
  | "policy_blocks"
  | "ignored"
  | "invented"
  | "code_rule"
  | "speech_audio"
  | "technical"
  | "unclear";

export type DataRequestStatus = "open" | "answered" | "dismissed";

/** Roadmap F3: a fact customers asked for that the Knowledge base lacks (one per fact, however worded). */
export interface DataRequest {
  id: number;
  topic: string;
  status: DataRequestStatus;
  /** Calls that asked for it (each call once). */
  asks: number;
  calls: string[];
  examples: { call_uuid: string; lead: string; quote: string; at: string | null; run_id: number }[];
  last_run_id: number | null;
  note: string | null;
  decided_by: string | null;
  decided_at: string | null;
  created_at: string | null;
  updated_at: string | null;
}

/** Roadmap F4: checking the review agent on a frozen set. */
export type ValidationRunRole = "primary" | "retest" | "second";

export interface ValidationSetSummary {
  id: number;
  name: string;
  created_by: string;
  created_at: string | null;
  items: number;
  labellers: string[];
}

/** The blind labelling view: transcripts in the set's order and the asking person's own labels only. */
export interface ValidationLabelling {
  set_id: number;
  labeller: string;
  categories: string[];
  items: {
    id: number;
    position: number;
    turns: { id: string; role: "agent" | "customer"; text: string }[];
    labels: Record<string, string[]> | null;
  }[];
}

export interface ValidationScore {
  tp: number;
  fp: number;
  fn: number;
  precision: number | null;
  precision_range: [number, number] | null;
  recall: number | null;
  recall_range: [number, number] | null;
}

export interface ValidationCheck {
  value: number | string | null;
  /** null: not enough data yet (never shown as a pass). */
  ok: boolean | null;
}

export interface ValidationReport {
  set_id: number;
  items: { total: number; call: number; planted: number; clean: number };
  labelled: Record<string, number>;
  cells: number;
  reference_positive: number;
  reference_known: number;
  labellers: { items: number; kappa: number | null; per_category: Record<string, number | null> };
  runs: {
    id: number;
    role: ValidationRunRole;
    model: string;
    scores: Record<string, ValidationScore>;
    planted_found: number;
    planted: number;
    serious_on_clean: number;
  }[];
  retest: { run: number; model: string; items: number; kappa: number | null } | null;
  second_model: { run: number; model: string; items: number; kappa: number | null } | null;
  checks: {
    kappa: ValidationCheck;
    precision: ValidationCheck;
    recall: ValidationCheck;
    planted_found: ValidationCheck;
    serious_on_clean: ValidationCheck;
    test_retest: ValidationCheck;
    enough_data: boolean;
    precision_bar: number;
  } | null;
  all_runs: {
    id: number;
    role: ValidationRunRole;
    model: string;
    status: "running" | "done" | "failed";
    created_at: string | null;
    tokens: number;
    error: string | null;
  }[];
}

export interface ValidationEstimate {
  requests: number;
  tokens: number;
  usd: number | null;
  model: string;
}

/** Roadmap G2: a change on its governed path. */
export type ProposalAction = "edit" | "approve" | "override" | "apply" | "undo" | "reject" | "close";
/** What a proposal may change, with today's value as text (a list: one item a line): the call page's box (G2). */
export interface ProposalTarget {
  key: string;
  label: string;
  kind: "setting" | "kb_section";
  list: boolean;
  value: string;
}

export interface ChangeProposal {
  id: number;
  source: "finding" | "suggestion" | "call_feedback" | "data_answer";
  source_ref: Record<string, unknown>;
  target_kind: "setting" | "kb_section" | "lesson" | "code_ticket";
  target_key: string;
  target_label: string;
  title: string;
  rationale: string | null;
  base_value: unknown;
  proposed_value: unknown;
  case: { history: { role: string; text: string }[]; line: string; must: string[]; must_not: string[] } | null;
  drafted_by: string;
  status: "draft" | "checked" | "approved" | "applied" | "undone" | "rejected" | "ticket" | "done";
  checks: { ok: boolean; valid: string | null; fact: string | null; guard: string[]; injection: string[] } | null;
  gate: {
    result?: "passed" | "failed";
    reasons?: string[];
    old?: { passed: number; n: number };
    new?: { passed: number; n: number };
    override?: { by: string; reason: string; at: string };
  } | null;
  approvals: { by: string; at: string }[];
  approvers_needed: number;
  change_id: number | null;
  note: string | null;
  created_by: string;
  created_at: string | null;
  blocked_by: string | null;
  effect?: { category: string; after_calls: number; ready: boolean; rate_before: number | null; rate_after: number | null } | null;
}

/** SUPER W3-2.1: the team's labelling page (GET /api/labels/...). */
export interface LabelChoice {
  value: string;
  label: string;
}
export interface LabelChoices {
  ticks: LabelChoice[];
  objections: LabelChoice[];
  roles: LabelChoice[];
  priorities: LabelChoice[];
  outcomes: LabelChoice[];
}
export interface ReadingLabel {
  skip?: boolean;
  asks?: boolean;
  tells?: boolean;
  told?: boolean;
  cant_hear?: boolean;
  line_check?: boolean;
  no_calls?: boolean;
  budget?: boolean;
  objections?: string[];
  role?: string;
  /** On a line with pushback: did her reply (LabelLine.after) handle it? Absent = can't tell. */
  reply_ok?: boolean;
}
export interface TranscriptLabel {
  skip?: boolean;
  text?: string;
}
export interface LeadLabel {
  priority: string;
  outcome: string;
}
export interface LabelCallItem {
  id: number;
  uuid: string;
  at: string | null;
  lead: string | null;
  channel: string;
  is_test: boolean;
  lines: number;
  mine: number;
  lead_labelled: boolean;
  labellers: number;
  split: "seen" | "held_out";
  has_recording: boolean;
}
export interface LabelKindSummary {
  items: number;
  labellers: number;
  two_or_more: number;
  agree: number;
  held_out: number;
}
export interface LabelCalls {
  calls: LabelCallItem[];
  summary: Record<"transcript" | "reading" | "lead" | "stt", LabelKindSummary>;
}
export interface LabelLine {
  turn_id: number;
  n: number;
  text: string;
  offset_ms: number;
  before: string;
  /** What she said right after this line (null: the customer spoke again first). */
  after: string | null;
  transcript: TranscriptLabel | null;
  reading: ReadingLabel | null;
  others: number;
}
export interface LabelCallTask {
  call: { id: number; uuid: string; at: string | null; lead: string | null; is_test: boolean; split: "seen" | "held_out"; has_recording: boolean };
  lines: LabelLine[];
  lead: LeadLabel | null;
  lead_others: number;
  recorded_outcome: string | null;
  choices: LabelChoices;
}
export interface SttLabelLine {
  n: string;
  heard: string;
  sec: string | null;
  label: TranscriptLabel | null;
}
export interface SttLabelTask {
  available: boolean;
  lines: SttLabelLine[];
}

/** SUPER W3-2.4: what each paid run unlocks (GET /api/labels/paid-runs). */
export interface PaidRunRow {
  name: string;
  row: string;
  title: string;
  requests: string;
  tokens: string;
  usd: [number, number];
  mode: "tool" | "app" | "calls" | "rides" | "free" | "done";
  labels: string | null;
  unlocks: string[];
  measured: string;
  note: string;
  validates: string[];
  not_validated: string[];
  command: string | null;
  ready: boolean;
  ready_why: string;
  judged: boolean;
  judged_why: string;
  done: boolean;
}
export interface PaidRunsStatus {
  hold: string;
  dry_run_on: string;
  runs: PaidRunRow[];
  rules: string[];
}

/** A behaviour the code bases on the Knowledge base's wording, which a save would switch off (phase 3). */
export interface CodeRuleOff {
  key: string;
  label: string;
  needs: string;
}
