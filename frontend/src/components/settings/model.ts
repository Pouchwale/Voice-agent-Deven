import type { AgentSettings, InboundOffAction, LanguageMix, ReviewEffort, SpeakingTone } from "@/lib/types";

export type SetField = <K extends keyof AgentSettings>(key: K, value: AgentSettings[K]) => void;
export type FieldErrors = Partial<Record<keyof AgentSettings, string>>;

export interface SectionProps {
  form: AgentSettings;
  set: SetField;
  errors: FieldErrors;
}

export const PLACEHOLDERS = ["{lead_name_ji}", "{lead_name}", "{agent_name}", "{company_name}"] as const;
/** For lines played before we know who is calling (cached per settings, so no lead placeholders). */
export const COMPANY_PLACEHOLDERS = ["{company_name}", "{agent_name}"] as const;

export const SPEAKING_TONES: readonly SpeakingTone[] = ["warm", "professional", "energetic", "calm"];
export const LANGUAGE_MIXES: readonly LanguageMix[] = ["hinglish", "hindi", "english"];
export const INBOUND_OFF_ACTIONS: readonly InboundOffAction[] = ["message", "reject"];
export const REVIEW_EFFORTS: readonly ReviewEffort[] = ["none", "low", "medium", "high"];

/** Lines spoken word for word on the phone. Same rules as the backend: required, at most 600 characters (~40 s). */
export const SPOKEN_LINES = [
  "inbound_greeting",
  "inbound_greeting_known",
  "callback_greeting",
  "inbound_unavailable_message",
  "inbound_closing_line",
] as const satisfies readonly (keyof AgentSettings)[];
export const SPOKEN_LINE_MAX = 600;

/** Sample values used for previews of the opening line. */
export function fillPlaceholders(text: string, form: Pick<AgentSettings, "agent_name" | "company_name">): string {
  return text
    .replace(/\{lead_name_ji\}/g, "Rahul ji")
    .replace(/\{lead_name\}/g, "Rahul")
    .replace(/\{agent_name\}/g, form.agent_name.trim())
    .replace(/\{company_name\}/g, form.company_name.trim() || "our company")
    .replace(/\s{2,}/g, " ");
}

/**
 * What the phone line actually says, mirroring the backend's fill_template: {lead_name_ji} = "Rahul जी" for a
 * lead with a name, else just "जी" (unknown caller); {lead_name} = the name, else "जी".
 */
export function fillTemplate(
  text: string,
  form: Pick<AgentSettings, "agent_name" | "company_name">,
  leadName: string | null,
): string {
  const name = leadName?.trim() ?? "";
  return text
    .replace(/\{lead_name_ji\}/g, name ? `${name.split(/\s+/)[0]} जी` : "जी")
    .replace(/\{lead_name\}/g, name || "जी")
    .replace(/\{agent_name\}/g, form.agent_name.trim())
    .replace(/\{company_name\}/g, form.company_name.trim() || "our company")
    .replace(/\{lead_(company|city)\}/g, "")
    .replace(/[ \t]{2,}/g, " ")
    .trim();
}

/** Common Sarvam language codes. The current value is always kept even if it's not listed here. */
export const LANGUAGES: { value: string; label: string }[] = [
  { value: "hi-IN", label: "Hindi / Hinglish (hi-IN)" },
  { value: "en-IN", label: "English, India (en-IN)" },
  { value: "gu-IN", label: "Gujarati (gu-IN)" },
  { value: "mr-IN", label: "Marathi (mr-IN)" },
  { value: "bn-IN", label: "Bengali (bn-IN)" },
  { value: "ta-IN", label: "Tamil (ta-IN)" },
  { value: "te-IN", label: "Telugu (te-IN)" },
  { value: "kn-IN", label: "Kannada (kn-IN)" },
  { value: "ml-IN", label: "Malayalam (ml-IN)" },
  { value: "pa-IN", label: "Punjabi (pa-IN)" },
  { value: "od-IN", label: "Odia (od-IN)" },
];

const HHMM = /^([01]\d|2[0-3]):[0-5]\d$/;
/** No outbound call outside these hours, whatever the window says (backend services/compliance.py). */
export const LEGAL_START = "09:00";
export const LEGAL_END = "21:00";
export const ALL_DAYS = [0, 1, 2, 3, 4, 5, 6];
/** Same check as the backend (settings_rules._MODEL_NAME). */
const REVIEW_MODEL = /^[a-z0-9][a-z0-9.-]{1,62}$/;
export const LEARNED_RULES_MAX = 4000;
const TEXT_MAX = 12000;

function checkRange(v: number, min: number, max: number, unit: string): string | undefined {
  if (!Number.isFinite(v)) return "Required.";
  if (v < min || v > max) return `Use ${min}–${max} ${unit}.`;
  return undefined;
}

export function validate(f: AgentSettings): FieldErrors {
  const e: FieldErrors = {};
  if (!f.company_name.trim()) e.company_name = "Company name is required.";
  if (!f.voice) e.voice = "Pick a voice.";
  if (!f.opening_line.trim()) e.opening_line = "The opening line can't be empty.";
  const pace = checkRange(f.tts_pace, 0.5, 2, "x");
  if (pace) e.tts_pace = pace;
  // ranges mirror backend/app/routers/settings.py _NUMERIC_LIMITS (otherwise Save fails with a 422)
  const temp = checkRange(f.tts_temperature, 0.01, 1, "");
  if (temp) e.tts_temperature = temp;
  const silence = checkRange(f.silence_timeout_sec, 3, 60, "seconds");
  if (silence) e.silence_timeout_sec = silence;
  const finalWait = checkRange(f.silence_final_wait_sec, 1, 30, "seconds");
  if (finalWait) e.silence_final_wait_sec = finalWait;
  if (!f.silence_prompt_text.trim()) e.silence_prompt_text = "The agent needs something to say here.";
  if (!f.silence_goodbye_text.trim()) e.silence_goodbye_text = "The agent needs something to say here.";
  const delay = checkRange(f.filler_delay_ms, 200, 3000, "ms");
  if (delay) e.filler_delay_ms = delay;
  const maxCall = checkRange(f.max_call_sec, 30, 1800, "seconds");
  if (maxCall) e.max_call_sec = maxCall;
  const inboundMax = checkRange(f.inbound_max_call_sec, 60, 3600, "seconds");
  if (inboundMax) e.inbound_max_call_sec = inboundMax;
  for (const key of SPOKEN_LINES) {
    // Checked as saved (normalize trims), so stray spaces never count.
    const line = f[key].trim();
    if (!line) e[key] = "Callers would hear silence here - this can't be empty.";
    else if (line.length > SPOKEN_LINE_MAX) {
      e[key] = `Keep it under ${SPOKEN_LINE_MAX} characters: it's spoken on the phone (now ${line.length}).`;
    }
  }
  // Call review + history (ranges mirror backend/app/services/settings_rules.py)
  const every = checkRange(f.review_every_calls, 3, 50, "calls");
  if (every) e.review_every_calls = every;
  else if (!Number.isInteger(f.review_every_calls)) e.review_every_calls = "Use a whole number.";
  const proof = checkRange(f.review_min_evidence, 1, 5, "calls");
  if (proof) e.review_min_evidence = proof;
  else if (!Number.isInteger(f.review_min_evidence)) e.review_min_evidence = "Use a whole number.";
  if (!REVIEW_MODEL.test(f.review_model.trim())) e.review_model = "Use an OpenAI model name like gpt-4o-mini.";
  // AI spending limits, US$ (ranges mirror settings_rules: a limit is never off)
  const month = checkRange(f.ai_month_cap_usd, 1, 10000, "US$");
  if (month) e.ai_month_cap_usd = month;
  const reviewMonth = checkRange(f.review_month_cap_usd, 1, 10000, "US$");
  if (reviewMonth) e.review_month_cap_usd = reviewMonth;
  const run = checkRange(f.review_run_cap_usd, 0.5, 1000, "US$");
  if (run) e.review_run_cap_usd = run;
  if (!f.review_rubric.trim()) e.review_rubric = "The review agent needs these rules (Restore default brings them back).";
  else if (f.review_rubric.length > TEXT_MAX) e.review_rubric = `Keep it under ${TEXT_MAX.toLocaleString("en-IN")} characters.`;
  if (f.learned_rules.length > LEARNED_RULES_MAX) {
    e.learned_rules = `Keep it under ${LEARNED_RULES_MAX.toLocaleString("en-IN")} characters (now ${f.learned_rules.length.toLocaleString("en-IN")}): every call reads these rules.`;
  }
  const badRule = f.pronunciations
    .map((l) => l.trim())
    .find((l) => l && !(l.includes("=") && l.split("=").slice(0, 2).every((p) => p.trim())));
  if (badRule) e.pronunciations = `“${badRule}” must look like: word = how to say it`;
  if (!HHMM.test(f.call_window_start)) e.call_window_start = "Use HH:MM (24h).";
  else if (f.call_window_start < LEGAL_START || f.call_window_start > LEGAL_END) {
    e.call_window_start = `Keep it between ${LEGAL_START} and ${LEGAL_END}.`;
  }
  if (!HHMM.test(f.call_window_end)) e.call_window_end = "Use HH:MM (24h).";
  else if (f.call_window_end < LEGAL_START || f.call_window_end > LEGAL_END) {
    e.call_window_end = `Keep it between ${LEGAL_START} and ${LEGAL_END}.`;
  }
  if (!e.call_window_start && !e.call_window_end && f.call_window_start >= f.call_window_end) {
    e.call_window_end = "End time must be after the start time.";
  }
  if (f.call_days && !f.call_days.length) e.call_days = "Choose at least one calling day.";
  if (f.consent_valid_days !== undefined) {
    const valid = checkRange(f.consent_valid_days, 1, 365, "days");
    if (valid) e.consent_valid_days = valid;
    else if (!Number.isInteger(f.consent_valid_days)) e.consent_valid_days = "Use a whole number.";
  }
  if (!f.team_days.length) e.team_days = "Choose at least one working day.";
  if (!HHMM.test(f.team_hours_start)) e.team_hours_start = "Use HH:MM (24h).";
  if (!HHMM.test(f.team_hours_end)) e.team_hours_end = "Use HH:MM (24h).";
  if (!e.team_hours_start && !e.team_hours_end && f.team_hours_start >= f.team_hours_end) {
    e.team_hours_end = "End time must be after the start time.";
  }
  return e;
}

/** Changed fields only (for a partial PUT). */
export function diffSettings(next: AgentSettings, base: AgentSettings): Partial<AgentSettings> {
  const out: Record<string, unknown> = {};
  for (const k of Object.keys(next) as (keyof AgentSettings)[]) {
    if (JSON.stringify(next[k]) !== JSON.stringify(base[k])) out[k] = next[k];
  }
  return out as Partial<AgentSettings>;
}

/** Drop blank list entries and the stray spaces / newlines around spoken lines before saving. */
export function normalize(f: AgentSettings): AgentSettings {
  const out: AgentSettings = {
    ...f,
    qualification_questions: f.qualification_questions.map((q) => q.trim()).filter(Boolean),
    filler_words: f.filler_words.map((w) => w.trim()).filter(Boolean),
    pronunciations: f.pronunciations.map((l) => l.trim()).filter(Boolean),
    stt_vocabulary: f.stt_vocabulary.map((l) => l.trim()).filter(Boolean),
    learned_rules: f.learned_rules.trim(),
    review_model: f.review_model.trim(),
  };
  for (const key of SPOKEN_LINES) out[key] = f[key].trim();
  return out;
}

/** Days as sorted weekday numbers (0 = Monday .. 6 = Sunday); `fallback` (team: Monday-Friday) when unset. */
function weekdays(v: unknown, fallback: number[] = [0, 1, 2, 3, 4]): number[] {
  const days = Array.isArray(v) ? v.map(Number).filter((d) => Number.isInteger(d) && d >= 0 && d <= 6) : [];
  return days.length ? Array.from(new Set(days)).sort((a, b) => a - b) : fallback;
}

const TRUE_STRINGS = ["true", "1", "yes", "on"];
const FALSE_STRINGS = ["false", "0", "no", "off"];

/** Defensive: make server data safe for the form (null strings/lists, "HH:MM:SS" times, unknown choices). */
export function coerce(d: AgentSettings): AgentSettings {
  const s = (v: unknown) => (typeof v === "string" ? v : v === null || v === undefined ? "" : String(v));
  const list = (v: unknown) => (Array.isArray(v) ? v.map((x) => s(x)) : []);
  // Switches default ON (the backend default) when missing; "false" / 0 from a hand-edited row still reads as off.
  const bool = (v: unknown, fallback: boolean) => {
    if (typeof v === "boolean") return v;
    const key = s(v).trim().toLowerCase();
    return TRUE_STRINGS.includes(key) ? true : FALSE_STRINGS.includes(key) ? false : fallback;
  };
  const num = (v: unknown, fallback: number) => {
    const n = typeof v === "number" ? v : typeof v === "string" && v.trim() ? Number(v) : Number.NaN;
    return Number.isFinite(n) ? n : fallback;
  };
  const oneOf = <T extends string>(v: unknown, allowed: readonly T[], fallback: T): T =>
    (allowed as readonly unknown[]).includes(v) ? (v as T) : fallback;
  return {
    ...d,
    agent_name: s(d.agent_name),
    company_name: s(d.company_name),
    voice: s(d.voice),
    language_code: s(d.language_code),
    opening_line: s(d.opening_line),
    call_purpose: s(d.call_purpose),
    objection_handling: s(d.objection_handling),
    interest_rules: s(d.interest_rules),
    closing_line: s(d.closing_line),
    silence_prompt_text: s(d.silence_prompt_text),
    silence_goodbye_text: s(d.silence_goodbye_text),
    call_window_start: s(d.call_window_start).slice(0, 5),
    call_window_end: s(d.call_window_end).slice(0, 5),
    call_days: weekdays(d.call_days, ALL_DAYS),
    require_consent: bool(d.require_consent, false),
    consent_valid_days: num(d.consent_valid_days, 7),
    team_days: weekdays(d.team_days),
    team_hours_start: s(d.team_hours_start || "09:00").slice(0, 5),
    team_hours_end: s(d.team_hours_end || "18:00").slice(0, 5),
    qualification_questions: list(d.qualification_questions),
    filler_words: list(d.filler_words),
    pronunciations: list(d.pronunciations),
    outbound_enabled: bool(d.outbound_enabled, true),
    inbound_enabled: bool(d.inbound_enabled, true),
    inbound_greeting: s(d.inbound_greeting),
    inbound_greeting_known: s(d.inbound_greeting_known),
    inbound_purpose: s(d.inbound_purpose),
    inbound_closing_line: s(d.inbound_closing_line),
    inbound_max_call_sec: num(d.inbound_max_call_sec, 600),
    callback_greeting: s(d.callback_greeting),
    inbound_off_action: oneOf(d.inbound_off_action, INBOUND_OFF_ACTIONS, "message"),
    inbound_unavailable_message: s(d.inbound_unavailable_message),
    speaking_tone: oneOf(d.speaking_tone, SPEAKING_TONES, "warm"),
    language_mix: oneOf(d.language_mix, LANGUAGE_MIXES, "hinglish"),
    learned_rules: s(d.learned_rules),
    review_enabled: bool(d.review_enabled, true),
    review_every_calls: num(d.review_every_calls, 5),
    review_min_evidence: num(d.review_min_evidence, 2),
    review_model: s(d.review_model) || "gpt-4o-mini",
    review_reasoning_effort: oneOf(d.review_reasoning_effort, REVIEW_EFFORTS, "medium"),
    ai_month_cap_usd: num(d.ai_month_cap_usd, 50),
    review_month_cap_usd: num(d.review_month_cap_usd, 20),
    review_run_cap_usd: num(d.review_run_cap_usd, 5),
    review_include_inbound: bool(d.review_include_inbound, true),
    review_rubric: s(d.review_rubric),
    stt_vocabulary: list(d.stt_vocabulary),
  };
}
