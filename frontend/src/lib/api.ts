import { actorHeader, getActorName } from "./actor";
import { notifyUnauthorized, type AuthStatus } from "./auth";
import { apiUrl } from "./config";
import type { CodeRuleOff,
  ActivityArea,
  ActivityPage,
  AgentSettings,
  Campaign,
  CampaignCreate,
  CampaignCsvCreate,
  CampaignDetail,
  CampaignFromCsv,
  CampaignResultFilter,
  CsvPreview,
  CallDetail,
  CallListItem,
  CallListParams,
  DashboardStats,
  ImportResult,
  InboundSetup,
  InboundSummary,
  Lead,
  LeadTimeline,
  LeadCreate,
  LeadListParams,
  LeadPatch,
  LeadWithCalls,
  Page,
  Analytics,
  AnalyticsParams,
  BoardResponse,
  PreviewVoiceBody,
  ReviewMethod,
  ReviewModelChoice,
  MonthSpend,
  LeadOutcomes,
  OutcomeImportPlan,
  OutcomeInput,
  ReviewRunDetail,
  ReviewRunSummary,
  ReviewStatus,
  ReviewSuggestion,
  ReviewSuggestionStatus,
  SettingsChangeEntry,
  SettingsHistory,
  KnowledgeSection,
  SystemInfo,
  TestProvidersResult,
  Voice,
  DataRequest,
  DataRequestStatus,
  ValidationRunRole,
  ChangeProposal,
  ProposalAction,
  LeadLabel,
  ReadingLabel,
  TranscriptLabel,
} from "./types";

/** Error thrown for non-2xx responses and network failures. `status` 0 = network/offline. */
export class ApiError extends Error {
  status: number;
  detail: string;
  /** The raw `detail` of the error body when it carries more than a message (e.g. an undo's conflicts). */
  data?: unknown;

  constructor(status: number, detail: string, data?: unknown) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
    this.data = data;
  }

  get isNetwork(): boolean {
    return this.status === 0;
  }
}

type Query = Record<string, string | number | boolean | null | undefined>;

/** Builds "?a=1&b=2", skipping empty values. Returns "" when nothing is set. */
export function qs(query?: Query): string {
  if (!query) return "";
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === null || value === "") continue;
    params.set(key, String(value));
  }
  const s = params.toString();
  return s ? `?${s}` : "";
}

/** FastAPI errors look like {detail: "..."}, {detail: [{msg, loc}]} or {detail: {message, ...more}}. */
function extractDetail(body: unknown, fallback: string): string {
  if (body && typeof body === "object" && "detail" in body) {
    const detail = (body as { detail: unknown }).detail;
    if (typeof detail === "string") return detail;
    if (detail && typeof detail === "object" && !Array.isArray(detail) && "message" in detail) {
      return String((detail as { message: unknown }).message);
    }
    if (Array.isArray(detail)) {
      return detail
        .map((d) => {
          if (d && typeof d === "object" && "msg" in d) {
            const loc = "loc" in d && Array.isArray(d.loc) ? `${d.loc.slice(1).join(".")}: ` : "";
            return `${loc}${String((d as { msg: unknown }).msg)}`;
          }
          return String(d);
        })
        .join("; ");
    }
  }
  return fallback;
}

function statusFallback(status: number): string {
  if (status === 401) return "Please sign in to continue.";
  if (status === 403) return "This request was blocked (origin not allowed).";
  if (status === 429) return "Too many attempts. Wait a minute and try again.";
  if (status === 404) return "Not found.";
  if (status === 409) return "That already exists.";
  if (status === 422) return "Some fields are invalid.";
  if (status >= 500) return "The server hit an error. Please try again.";
  return `Request failed (${status}).`;
}

interface RequestOptions {
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  query?: Query;
  body?: unknown;
  signal?: AbortSignal;
  /** "json" (default), "blob" or "text" */
  as?: "json" | "blob" | "text";
  /** Give up after this many ms (0 = never). A hung backend must surface as an error, not an endless skeleton. */
  timeoutMs?: number;
  /**
   * Send the name of the person making the change (X-Actor). Only the Settings changes do (save, reset, undo): their
   * confirm popup has just asked for it. No other request carries a name, and nothing else ever asks for one.
   */
  signed?: boolean;
}

const DEFAULT_TIMEOUT_MS = 30_000;
const isAbort = (err: unknown) => err instanceof DOMException && err.name === "AbortError";

export async function request<T>(path: string, opts: RequestOptions = {}): Promise<T> {
  const { method = "GET", query, body, signal, as = "json", timeoutMs = DEFAULT_TIMEOUT_MS, signed = false } = opts;
  const headers: Record<string, string> = {};
  let payload: BodyInit | undefined;
  if (body instanceof FormData) {
    payload = body;
  } else if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }
  if (as === "json") headers.Accept = "application/json";
  if (signed) {
    const actor = actorHeader(getActorName()); // the Settings confirm popup stored it a moment ago
    if (actor) headers["X-Actor"] = actor;
  }

  // One controller for the caller's signal and the timeout; it also covers reading the body.
  const ctrl = new AbortController();
  let timedOut = false;
  const timer =
    timeoutMs > 0
      ? setTimeout(() => {
          timedOut = true;
          ctrl.abort();
        }, timeoutMs)
      : null;
  const relay = () => ctrl.abort();
  if (signal?.aborted) ctrl.abort();
  else signal?.addEventListener("abort", relay, { once: true });
  const timeoutError = () => new ApiError(0, "The backend took too long to respond. Check that it is running and try again.");

  try {
    let res: Response;
    try {
      // credentials: the backend session cookie (remote use) must travel with every request.
      res = await fetch(apiUrl(path) + qs(query), { method, headers, body: payload, signal: ctrl.signal, credentials: "include" });
    } catch (err) {
      if (timedOut) throw timeoutError();
      if (isAbort(err)) throw err;
      throw new ApiError(0, "Can't reach the backend. Check that it is running and try again.");
    }

    if (!res.ok) {
      let parsed: unknown = null;
      try {
        parsed = await res.json();
      } catch {
        /* non-JSON error body */
      }
      const detail = extractDetail(parsed, statusFallback(res.status));
      // Session missing/expired: let the AuthProvider send the user to /login. /api/auth/* handles its own 401s
      // (e.g. a wrong password on the login form must not trigger a redirect).
      if (res.status === 401 && !path.startsWith("/api/auth/")) notifyUnauthorized(detail);
      const raw = parsed && typeof parsed === "object" && "detail" in parsed ? (parsed as { detail: unknown }).detail : undefined;
      throw new ApiError(res.status, detail, raw);
    }

    try {
      if (as === "blob") return (await res.blob()) as T;
      if (as === "text") return (await res.text()) as T;
      if (res.status === 204) return undefined as T;
      return (await res.json()) as T;
    } catch (err) {
      if (timedOut) throw timeoutError();
      if (isAbort(err)) throw err;
      // Empty / truncated / non-JSON 200 body (proxy error page, backend crash mid-response).
      throw new ApiError(res.status, "The backend sent an unreadable response. Please try again.");
    }
  } finally {
    if (timer) clearTimeout(timer);
    signal?.removeEventListener("abort", relay);
  }
}

/** SWR fetcher: the key is the API path (already including its query string). The health probe fails fast. */
export const fetcher = <T,>(path: string): Promise<T> =>
  request<T>(path, path === keys.health ? { timeoutMs: 8000 } : undefined);

/** Human message for any thrown value. */
export function errorMessage(err: unknown): string {
  if (err instanceof ApiError) return err.detail;
  if (err instanceof Error) return err.message;
  return "Something went wrong.";
}

// ---------------------------------------------------------------------------
// SWR keys (paths). Keeping them here means mutate() calls stay consistent.
// ---------------------------------------------------------------------------

export const keys = {
  health: "/api/health",
  authStatus: "/api/auth/status",
  system: "/api/settings/system",
  spend: "/api/settings/spend",
  stats: (days: number, includeTests = false) =>
    `/api/dashboard/stats${qs({ days, include_tests: includeTests ? "true" : undefined })}`,
  leads: (p: LeadListParams) =>
    `/api/leads${qs({
      search: p.search,
      status: p.status,
      interest: p.interest,
      stage: p.stage,
      page: p.page ?? 1,
      page_size: p.page_size ?? 50,
      sort: p.sort ?? "-created_at",
    })}`,
  lead: (id: number) => `/api/leads/${id}`,
  calls: (p: CallListParams) =>
    `/api/calls${qs({
      search: p.search,
      status: p.status,
      interest: p.interest,
      channel: p.channel,
      direction: p.direction,
      caller_type: p.caller_type,
      outcome: p.outcome,
      follow_up: p.follow_up,
      deletion: p.deletion ? "true" : undefined,
      from: p.from,
      to: p.to,
      lead_id: p.lead_id,
      page: p.page ?? 1,
      page_size: p.page_size ?? 50,
    })}`,
  activeCalls: "/api/calls/active",
  leadTimeline: (id: number) => `/api/leads/${id}/timeline`,
  leadOutcomes: (id: number) => `/api/leads/${id}/outcomes`,
  inboundSummary: (p: { from?: string; to?: string } = {}) => `/api/inbound/summary${qs({ from: p.from, to: p.to })}`,
  inboundSetup: "/api/inbound/setup",
  call: (uuid: string) => `/api/calls/${encodeURIComponent(uuid)}`,
  campaigns: "/api/campaigns",
  campaign: (id: number) => `/api/campaigns/${id}`,
  campaignItems: (id: number, p: { result?: CampaignResultFilter | ""; page?: number; page_size?: number } = {}) =>
    `/api/campaigns/${id}${qs({ result: p.result, page: p.page ?? 1, page_size: p.page_size ?? 50 })}`,
  settings: "/api/settings",
  settingsHistory: "/api/settings/history",
  /** The history of some settings only (the Knowledge base page's own Change history). */
  settingsHistoryFor: (settingKeys: readonly string[]) => `/api/settings/history${qs({ keys: settingKeys.join(",") })}`,
  settingsLabels: "/api/settings/labels",
  knowledgeSections: "/api/settings/knowledge-sections",
  /** Matches every settings-history list (all changes, or one page's own): refresh them all after a change. */
  isSettingsHistory: (key: unknown) => typeof key === "string" && key.startsWith("/api/settings/history"),
  activity: (p: { area?: ActivityArea; q?: string; before_id?: number; limit?: number } = {}) =>
    `/api/activity${qs({ area: p.area, q: p.q, before_id: p.before_id, limit: p.limit })}`,
  voices: "/api/settings/voices",
  reviewStatus: "/api/review/status",
  reviewMethod: "/api/review/method",
  reviewModels: "/api/review/models",
  reviewRuns: "/api/review/runs",
  reviewRun: (id: number) => `/api/review/runs/${id}`,
  reviewSuggestions: (status?: ReviewSuggestionStatus) => `/api/review/suggestions${qs({ status })}`,
  reviewDataRequests: (status?: DataRequestStatus) => `/api/review/data-requests${qs({ status })}`,
  validationSets: "/api/review/validation/sets",
  proposals: (status?: string) => `/api/review/proposals${qs({ status })}`,
  proposalTargets: "/api/review/proposals/targets",
  validationLabelling: (setId: number, by: string) => `/api/review/validation/sets/${setId}/label${qs({ by })}`,
  validationReport: (setId: number, bar: number) => `/api/review/validation/sets/${setId}/report${qs({ bar: String(bar) })}`,
  validationEstimate: (setId: number, model: string) => `/api/review/validation/sets/${setId}/estimate${qs({ model })}`,
  board: (search: string, limit = 50) => `/api/leads/board${qs({ search, limit })}`,
  analytics: (p: AnalyticsParams) =>
    `/api/analytics${qs({ from: p.from, to: p.to, campaign_id: p.campaign_id, include_tests: p.include_tests ? "true" : undefined })}`,
} as const;

// ---------------------------------------------------------------------------
// Typed endpoint helpers
// ---------------------------------------------------------------------------

export const api = {
  health: () => request<{ status: string }>(keys.health),

  auth: {
    status: () => request<AuthStatus>(keys.authStatus, { timeoutMs: 10_000 }),
    login: (password: string) => request<{ ok: true }>("/api/auth/login", { method: "POST", body: { password }, timeoutMs: 15_000 }),
    logout: () => request<{ ok: true }>("/api/auth/logout", { method: "POST", timeoutMs: 10_000 }),
  },
  system: () => request<SystemInfo>(keys.system),
  stats: (days = 14, includeTests = false) => request<DashboardStats>(keys.stats(days, includeTests)),

  leads: {
    list: (p: LeadListParams) => request<Page<Lead>>(keys.leads(p)),
    get: (id: number) => request<LeadWithCalls>(keys.lead(id)),
    create: (body: LeadCreate) => request<Lead>("/api/leads", { method: "POST", body }),
    update: (id: number, body: LeadPatch) => request<Lead>(keys.lead(id), { method: "PATCH", body }),
    remove: (id: number) => request<{ ok: true }>(keys.lead(id), { method: "DELETE" }),
    bulkDelete: (ids: number[]) =>
      request<{ deleted: number }>("/api/leads/bulk-delete", { method: "POST", body: { ids }, timeoutMs: 60_000 }),
    /** Mark leads as team tests (their calls follow), or as real again (roadmap H-A). */
    bulkTest: (ids: number[], isTest: boolean) =>
      request<{ changed: number; ids: number[]; is_test: boolean }>("/api/leads/bulk-test", {
        method: "POST",
        body: { ids, is_test: isTest },
        timeoutMs: 60_000,
      }),
    import: (file: File) => {
      const form = new FormData();
      form.append("file", file);
      return request<ImportResult>("/api/leads/import", { method: "POST", body: form, timeoutMs: 120_000 });
    },
    exportUrl: (q: { interest?: string; status?: string; include_tests?: string } = {}) => apiUrl(`/api/leads/export${qs(q)}`),
    board: (search = "", limit = 50) => request<BoardResponse>(keys.board(search, limit)),
    templateUrl: () => apiUrl("/api/leads/template"),
    timeline: (id: number) => request<LeadTimeline>(keys.leadTimeline(id)),
  },
  /** Sales results (roadmap H-B). */
  outcomes: {
    list: (leadId: number) => request<LeadOutcomes>(keys.leadOutcomes(leadId)),
    add: (leadId: number, body: OutcomeInput) =>
      request<LeadOutcomes>(keys.leadOutcomes(leadId), { method: "POST", body }),
    preview: (file: File, enteredBy: string) => {
      const form = new FormData();
      form.append("file", file);
      form.append("entered_by", enteredBy);
      return request<OutcomeImportPlan>("/api/outcomes/import/preview", { method: "POST", body: form, timeoutMs: 120_000 });
    },
    import: (file: File, enteredBy: string) => {
      const form = new FormData();
      form.append("file", file);
      form.append("entered_by", enteredBy);
      return request<OutcomeImportPlan>("/api/outcomes/import", { method: "POST", body: form, timeoutMs: 120_000 });
    },
    templateUrl: () => apiUrl("/api/outcomes/template"),
  },

  inbound: {
    summary: (p: { from?: string; to?: string } = {}) => request<InboundSummary>(keys.inboundSummary(p)),
    /** Reads the provider's application / number status (live provider check, cached ~60 s server-side; check=false skips it). */
    setup: (check = true) => request<InboundSetup>(`${keys.inboundSetup}${check ? "" : "?check=false"}`, { timeoutMs: 30_000 }),
    /**
     * Creates/updates our provider application (answer + hangup URLs) and attaches our number to it.
     * 409 when the number is currently routed somewhere else, unless force=true (owner confirmed the takeover).
     */
    connect: (force = false) =>
      request<InboundSetup>(`${keys.inboundSetup}${force ? "?force=true" : ""}`, { method: "POST", timeoutMs: 45_000 }),
    /** Detaches our number from our application (re-attaches the previous application when we know it). */
    disconnect: () => request<InboundSetup>(keys.inboundSetup, { method: "DELETE", timeoutMs: 45_000 }),
  },

  calls: {
    start: (lead_id: number) => request<CallListItem>("/api/calls", { method: "POST", body: { lead_id } }),
    list: (p: CallListParams) => request<Page<CallListItem>>(keys.calls(p)),
    active: () => request<CallListItem[]>(keys.activeCalls),
    get: (uuid: string) => request<CallDetail>(keys.call(uuid)),
    hangup: (uuid: string) => request<{ ok: true }>(`${keys.call(uuid)}/hangup`, { method: "POST" }),
    reanalyze: (uuid: string) => request<CallDetail>(`${keys.call(uuid)}/reanalyze`, { method: "POST", timeoutMs: 90_000 }),
    remove: (uuid: string) => request<{ ok: true }>(keys.call(uuid), { method: "DELETE" }),
    /** Mark one call as a team test call, or as real again (roadmap H-A). */
    markTest: (uuid: string, isTest: boolean) =>
      request<CallListItem>(keys.call(uuid), { method: "PATCH", body: { is_test: isTest } }),
    recordingUrl: (relative: string) => apiUrl(relative),
  },

  analytics: (p: AnalyticsParams) => request<Analytics>(keys.analytics(p)),

  /** Report download URLs (plain links; the backend sends Content-Disposition: attachment). */
  reports: {
    summaryPdf: (p: AnalyticsParams & { include_transcripts?: boolean }) =>
      apiUrl(
        `/api/reports/summary.pdf${qs({
          from: p.from,
          to: p.to,
          campaign_id: p.campaign_id,
          include_transcripts: p.include_transcripts ? "true" : "false",
          include_tests: p.include_tests ? "true" : undefined,
        })}`,
      ),
    callsCsv: (p: AnalyticsParams & { include_transcripts?: boolean }) =>
      apiUrl(
        `/api/reports/calls.csv${qs({
          from: p.from,
          to: p.to,
          campaign_id: p.campaign_id,
          include_transcripts: p.include_transcripts ? "true" : "false",
          include_tests: p.include_tests ? "true" : undefined,
        })}`,
      ),
    leadsCsv: (p: { from?: string; to?: string; stage?: string }) => apiUrl(`/api/reports/leads.csv${qs(p)}`),
  },

  campaigns: {
    list: () => request<Campaign[]>(keys.campaigns),
    get: (id: number) => request<CampaignDetail>(keys.campaign(id)),
    create: (body: CampaignCreate) => request<Campaign>("/api/campaigns", { method: "POST", body, timeoutMs: 60_000 }),
    /** Read-only check of a CSV: every number with its verdict. Nothing is saved. */
    previewCsv: (file: File, signal?: AbortSignal) => {
      const form = new FormData();
      form.append("file", file);
      return request<CsvPreview>("/api/campaigns/csv/preview", { method: "POST", body: form, signal, timeoutMs: 120_000 });
    },
    /** Creates the campaign (and any new leads) from the CSV in one step. */
    createFromCsv: (file: File, settings: CampaignCsvCreate) => {
      const form = new FormData();
      form.append("file", file);
      for (const [k, v] of Object.entries(settings)) if (v !== undefined) form.append(k, String(v));
      return request<CampaignFromCsv>("/api/campaigns/csv", { method: "POST", body: form, timeoutMs: 120_000 });
    },
    templateUrl: () => apiUrl("/api/campaigns/template"),
    /** waiting: the number of leads the person was shown; the server refuses another number (security S2). */
    start: (id: number, waiting: number) =>
      request<Campaign>(`${keys.campaign(id)}/start?confirm_count=${waiting}`, { method: "POST" }),
    pause: (id: number) => request<Campaign>(`${keys.campaign(id)}/pause`, { method: "POST" }),
    remove: (id: number) => request<{ ok: true }>(keys.campaign(id), { method: "DELETE" }),
  },

  settings: {
    get: () => request<AgentSettings>(keys.settings),
    // Save, Reset and Undo (Settings and Knowledge base pages) are the only requests sent with the person's name.
    /** confirmOff: the code rules (CodeRuleOff keys) the person agreed to switch off; the server refuses any other. */
    update: (body: Partial<AgentSettings>, confirmOff: readonly string[] = []) =>
      request<AgentSettings>(`${keys.settings}${qs({ confirm_off: confirmOff.length ? confirmOff.join(",") : undefined })}`, {
        method: "PUT",
        body,
        signed: true,
      }),
    /** What a save would switch off (code rules that read the Knowledge base's wording). Saves nothing. */
    check: (body: Partial<AgentSettings>) =>
      request<{ switched_off: CodeRuleOff[] }>(`${keys.settings}/check`, { method: "POST", body }),
    reset: () => request<AgentSettings>("/api/settings/reset", { method: "POST", signed: true }),
    voices: () => request<Voice[]>(keys.voices),
    previewVoice: (body: PreviewVoiceBody, signal?: AbortSignal) =>
      request<Blob>("/api/settings/preview-voice", { method: "POST", body, as: "blob", signal, timeoutMs: 60_000 }),
    testProviders: () => request<TestProvidersResult>("/api/settings/test-providers", { method: "POST", timeoutMs: 60_000 }),
    /** This month's AI spending and its limits (roadmap F2). */
    spend: () => request<MonthSpend>(keys.spend),
    /** Newest first, kept forever. `before_id` loads the entries older than that one; `keys` keeps only the changes
     *  that touched one of those settings. */
    history: (p: { before_id?: number; limit?: number; keys?: readonly string[] } = {}) =>
      request<SettingsHistory>(
        `${keys.settingsHistory}${qs({ before_id: p.before_id, limit: p.limit, keys: p.keys?.length ? p.keys.join(",") : undefined })}`,
      ),
    /** What each setting is called on the Settings page. */
    labels: () => request<Record<string, string>>(keys.settingsLabels),
    /** The Knowledge base page's sections: title, who reads it, Word-file numbers, hint. */
    knowledgeSections: () => request<KnowledgeSection[]>(keys.knowledgeSections),
    /** Puts back what that change replaced. 409 with detail.conflicts when a setting changed again since: repeat with force. */
    undo: (id: number, force = false) =>
      request<{ settings: AgentSettings; change: SettingsChangeEntry | Record<string, never> }>(
        `${keys.settingsHistory}/${id}/undo${force ? "?force=true" : ""}`,
        { method: "POST", signed: true },
      ),
  },

  /** Every change made in the dashboard: who, when, what. Read-only. */
  activity: {
    list: (p: { area?: ActivityArea; q?: string; before_id?: number; limit?: number } = {}) => request<ActivityPage>(keys.activity(p)),
    /** The whole log as a CSV file (a plain link; the backend sends Content-Disposition: attachment). */
    exportUrl: () => apiUrl("/api/activity/export.csv"),
  },

  review: {
    status: () => request<ReviewStatus>(keys.reviewStatus),
    method: () => request<ReviewMethod>(keys.reviewMethod),
    models: () => request<{ models: ReviewModelChoice[] }>(keys.reviewModels, { timeoutMs: 20_000 }),
    runs: () => request<ReviewRunSummary[]>(keys.reviewRuns),
    run: (id: number) => request<ReviewRunDetail>(keys.reviewRun(id)),
    /** Reviews the `limit` most recent reviewable calls in the background (progress arrives as review.update). */
    start: (limit: number) => request<ReviewRunSummary>(keys.reviewRuns, { method: "POST", body: { limit } }),
    suggestions: (status?: ReviewSuggestionStatus) => request<ReviewSuggestion[]>(keys.reviewSuggestions(status)),
    /** 409 when the setting changed after the suggestion was made: repeat with force. 422: the value isn't valid. */
    approve: (id: number, body: { value?: unknown; force?: boolean } = {}) =>
      request<ReviewSuggestion>(`/api/review/suggestions/${id}/approve`, { method: "POST", body }),
    reject: (id: number, note?: string) =>
      request<ReviewSuggestion>(`/api/review/suggestions/${id}/reject`, { method: "POST", body: { note } }),
    /** Roadmap F3: mark a data request answered / dismissed / open again; `by` is required (activity log). */
    decideDataRequest: (id: number, status: DataRequestStatus, by: string, note?: string) =>
      request<DataRequest>(`/api/review/data-requests/${id}`, { method: "POST", body: { status, by, note } }),
    /** Roadmap F4: freeze a validation set (the newest `calls` rehearsal calls plus the 30 written transcripts). */
    createValidationSet: (name: string, by: string, calls: number) =>
      request<{ id: number; name: string; items: number }>(keys.validationSets, { method: "POST", body: { name, by, calls } }),
    saveValidationLabel: (itemId: number, by: string, moments: Record<string, string[]>) =>
      request<{ item_id: number }>(`/api/review/validation/items/${itemId}/label`, { method: "POST", body: { by, moments } }),
    /** Paid: needs confirmed = true after the estimate was shown. */
    startValidationRun: (setId: number, model: string, role: ValidationRunRole, by: string) =>
      request<{ id: number }>(`/api/review/validation/sets/${setId}/runs`, {
        method: "POST",
        body: { model, role, by, confirmed: true },
      }),
    /** Roadmap G2: a review suggestion becomes a proposal (optionally with an edited value). */
    propose: (id: number, by: string, value?: unknown) =>
      request<ChangeProposal>(`/api/review/suggestions/${id}/propose`, { method: "POST", body: value === undefined ? { by } : { by, value } }),
    /** Roadmap G2: a proposal from feedback on a call (or a ticket for the developers). */
    createProposal: (body: Record<string, unknown>) =>
      request<ChangeProposal>("/api/review/proposals", { method: "POST", body }),
    proposalAction: (id: number, action: ProposalAction, body: Record<string, unknown>) =>
      request<ChangeProposal>(`/api/review/proposals/${id}/${action}`, { method: "POST", body }),
    findingFeedback: (reportId: number, turn: string, category: string, verdict: "agree" | "disagree", by: string) =>
      request<unknown>(`/api/review/reports/${reportId}/feedback`, { method: "POST", body: { turn, category, verdict, by } }),
  },
};

/** SUPER S3-1: the call quality scorecard (GET /api/scorecard), per release, real and test calls apart. */
export const scorecardKey = (p: { from?: string; to?: string }) => `/api/scorecard${qs({ from: p.from, to: p.to })}`;
/** SUPER S3-6: the launch gate (GET /api/scorecard/launch-gate). */
export const launchGateKey = (p: { from?: string; to?: string }) => `/api/scorecard/launch-gate${qs({ from: p.from, to: p.to })}`;

/** SUPER W3-2.1: the team's labelling page (routers/labels.py). Every save carries the labeller's name (`by`). */
export const labelKeys = {
  calls: (by: string) => `/api/labels/calls${qs({ by })}`,
  call: (id: number, by: string) => `/api/labels/calls/${id}${qs({ by })}`,
  stt: (by: string) => `/api/labels/stt${qs({ by })}`,
  sttAudio: (n: string) => `/api/labels/stt/${encodeURIComponent(n)}/audio`,
};
export const labelsApi = {
  saveLine: (callId: number, turnId: number, by: string, body: { transcript?: TranscriptLabel; reading?: ReadingLabel }) =>
    request<unknown>(`/api/labels/calls/${callId}/lines/${turnId}`, { method: "POST", body: { by, ...body } }),
  saveLead: (callId: number, by: string, label: LeadLabel) =>
    request<unknown>(`/api/labels/calls/${callId}/lead`, { method: "POST", body: { by, ...label } }),
  saveStt: (n: string, by: string, body: { text?: string; skip?: boolean }) =>
    request<unknown>(`/api/labels/stt/${encodeURIComponent(n)}`, { method: "POST", body: { by, ...body } }),
};

/** SUPER W3-2.4: what each paid run unlocks (read only). */
export const paidRunsKey = "/api/labels/paid-runs";
