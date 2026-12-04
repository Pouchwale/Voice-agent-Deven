"use client";

import { ExternalLink, Lightbulb, Quote } from "lucide-react";
import Link from "next/link";
import { useState, type ReactNode } from "react";
import useSWR from "swr";
import { Chip } from "@/components/ui/Badge";
import { Drawer } from "@/components/ui/Modal";
import { Skeleton } from "@/components/ui/Skeleton";
import { ErrorState } from "@/components/ui/States";
import { useToast } from "@/components/ui/Toast";
import { getActorName } from "@/lib/actor";
import { api, errorMessage, keys } from "@/lib/api";
import { formatAiCost, formatDuration, formatNumber, formatShortDateTime, pluralize } from "@/lib/format";
import type { ReviewCall, ReviewRunDetail, ReviewStats } from "@/lib/types";
import { CAUSE_LABEL, categoryLabel, FINDING_CAUSE_LABEL, OUTCOME_LABEL, SEVERITY_LABEL, SUGGESTION_STATUS_LABEL } from "./labels";
import { BetterLine, DealChips, earlierLabel, KbQuote, KnowledgeGaps, ScoreCheck } from "./ReviewExtras";
import { EvidenceList } from "./SuggestionCard";
import { ValueChange } from "./ValueChange";

export function RunDrawer({ runId, onClose }: { runId: number | null; onClose: () => void }) {
  const { data, error, mutate } = useSWR<ReviewRunDetail>(runId ? keys.reviewRun(runId) : null, {
    revalidateOnFocus: false,
    // while it runs, the live review.update events refetch it; this is a fallback for a dropped socket
    refreshInterval: (latest) => (latest?.status === "running" ? 5000 : 0),
  });
  return (
    <Drawer
      open={runId !== null}
      onClose={onClose}
      title={runId ? `Review #${runId}` : undefined}
      description={
        data
          ? `${data.trigger === "auto" ? "Automatic" : "Run by hand"} · ${pluralize(data.call_count, "call")} · ${data.model} · ${formatShortDateTime(data.created_at)}${
              data.usage
                ? ` · ${formatNumber(data.usage.input_tokens + data.usage.output_tokens)} tokens · ${formatAiCost(data.usage)}`
                : ""
            }`
          : undefined
      }
      width="max-w-[760px]"
    >
      <div className="space-y-6 px-5 py-5">
        {error && !data ? (
          <ErrorState error={error} onRetry={() => void mutate()} title="Couldn't load this review" compact />
        ) : !data ? (
          <div className="space-y-3" role="status" aria-label="Loading the review">
            <Skeleton className="h-20 rounded-lg" />
            <Skeleton className="h-40 rounded-lg" />
          </div>
        ) : (
          <RunBody run={data} />
        )}
      </div>
    </Drawer>
  );
}

function RunBody({ run }: { run: ReviewRunDetail }) {
  const report = run.report ?? {};
  if (run.status === "running") {
    return (
      <p className="rounded-lg border border-line bg-canvas p-4 text-sm" role="status">
        <span className="font-semibold">Working: </span>
        {run.stage ?? "starting"}…
      </p>
    );
  }
  if (run.status === "failed") {
    return (
      <div className="rounded-lg border border-fg p-4 text-sm">
        <p className="font-semibold">This review failed</p>
        <p className="text-mixed mt-1">{run.error}</p>
      </div>
    );
  }
  const byUuid = new Map(run.calls.map((c) => [c.call_uuid, c]));
  return (
    <>
      {report.summary ? <p className="text-mixed text-sm leading-relaxed">{report.summary}</p> : null}
      {report.stats ? <StatsGrid stats={report.stats} /> : null}

      <Block title={`Problems proven in ${report.min_evidence ?? 2}+ calls`}>
        {report.patterns?.length ? (
          <ul className="space-y-4">
            {report.patterns.map((p) => (
              <li key={p.id} className="rounded-lg border border-line p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <p className="text-mixed font-semibold">{p.title}</p>
                  <Chip size="xs">{categoryLabel(p.category)}</Chip>
                  <span className="text-[12px] text-muted">{pluralize(new Set(p.evidence.map((e) => e.call_uuid)).size, "call")}</span>
                </div>
                {p.impact ? <p className="text-mixed mt-1 text-[13px] text-subtle-fg">{p.impact}</p> : null}
                <div className="mt-3">
                  <EvidenceList evidence={p.evidence} max={3} />
                </div>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-muted">No problem was proven in enough calls this time.</p>
        )}
      </Block>

      {run.suggestion_items.length ? (
        <Block title="Suggestions from this review">
          <ul className="space-y-3">
            {run.suggestion_items.map((s) => (
              <li key={s.id} className="rounded-lg border border-line p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <p className="text-mixed font-semibold">{s.title}</p>
                  <Chip size="xs" color="primary">
                    {s.field_label}
                  </Chip>
                  <Chip size="xs" color={s.status === "pending" ? "brand" : "white"}>
                    {SUGGESTION_STATUS_LABEL[s.status]}
                  </Chip>
                </div>
                <ValueChange before={s.base_value} after={s.status === "approved" ? s.applied_value : s.proposed_value} className="mt-2" />
                {s.decision_note ? <p className="mt-2 text-[12px] text-muted">Note: {s.decision_note}</p> : null}
              </li>
            ))}
          </ul>
        </Block>
      ) : null}

      {report.watch_list?.length ? (
        <Block title="Watching (not proven enough yet)">
          <ul className="space-y-2 text-[13px]">
            {report.watch_list.map((w, i) => (
              <li key={i} className="text-mixed">
                <span className="font-medium">{w.title}</span>
                {w.note ? <span className="text-muted"> · {w.note}</span> : null}
              </li>
            ))}
          </ul>
        </Block>
      ) : null}

      {report.team_notes?.length ? (
        <Block title="For the team">
          <ul className="space-y-2 text-[13px]">
            {report.team_notes.map((n, i) => (
              <li key={i} className="text-mixed flex gap-2">
                <Lightbulb className="mt-0.5 size-3.5 shrink-0 text-primary" aria-hidden />
                {n}
              </li>
            ))}
          </ul>
        </Block>
      ) : null}

      {report.replaced?.length ? (
        <Block title={`Waiting suggestions this review replaced (${report.replaced.length})`}>
          <p className="text-[13px] text-muted">Nobody had decided on these. A newer suggestion for the same setting took their place.</p>
          <ul className="text-mixed mt-2 list-disc space-y-1 pl-5 text-[13px]">
            {report.replaced.map((r) => (
              <li key={r.id}>
                #{r.id} {r.title} <span className="text-muted">({r.field_label}, from review #{r.run_id})</span>
              </li>
            ))}
          </ul>
        </Block>
      ) : null}

      {report.score_mismatches?.length ? (
        <Block title="Lead score vs our lead-scoring rules">
          <ul className="space-y-2 text-[13px]">
            {report.score_mismatches.map((m, i) => (
              <li key={i} className="text-mixed">
                <Link href={`/calls/${encodeURIComponent(m.call_uuid)}`} className="font-medium text-primary hover:underline">
                  {m.lead}
                </Link>
                : scored {m.scored}, our rules give {m.expected}.{" "}
                <span className="text-subtle-fg">
                  Rule: “{m.rule}”{m.why ? ` ${m.why}` : ""}
                </span>
              </li>
            ))}
          </ul>
        </Block>
      ) : null}

      {report.knowledge_gaps?.length ? (
        <Block title="Facts customers asked for that our knowledge base doesn't have">
          <ul className="space-y-1.5 text-[13px]">
            {report.knowledge_gaps.map((g, i) => (
              <li key={i} className="text-mixed">
                <span className="font-medium">{g.topic}</span>{" "}
                <span className="text-subtle-fg">
                  ({g.lead}: “{g.quote}”)
                </span>
              </li>
            ))}
          </ul>
          <p className="mt-2 text-[12px] text-muted">
            Add these on the{" "}
            <Link href="/knowledge" className="font-medium text-primary hover:underline">
              Knowledge base
            </Link>{" "}
            page; until then Heer passes these questions to our team.
          </p>
        </Block>
      ) : null}

      {report.impact_of_recent_changes ? (
        <Block title="Effect of recent settings changes">
          <p className="text-mixed text-[13px]">{report.impact_of_recent_changes}</p>
        </Block>
      ) : null}

      <Block title={`Each call (${run.calls.length})`}>
        <ul className="space-y-3">
          {(report.calls ?? []).map((ref) => {
            const call = byUuid.get(ref.call_uuid);
            return call ? <CallVerdict key={ref.call_uuid} call={call} /> : null;
          })}
          {/* calls not in the report index (e.g. an older report shape) */}
          {run.calls
            .filter((c) => !(report.calls ?? []).some((r) => r.call_uuid === c.call_uuid))
            .map((c) => (
              <CallVerdict key={c.call_uuid} call={c} />
            ))}
        </ul>
      </Block>

      {report.proof?.removed?.length ? (
        <details className="rounded-lg border border-line p-3 text-[13px]">
          <summary className="cursor-pointer font-medium">
            Removed by the proof check ({report.proof.removed.length})
          </summary>
          <ul className="text-mixed mt-2 list-disc space-y-1 pl-5 text-muted">
            {report.proof.removed.map((r, i) => (
              <li key={i}>{r}</li>
            ))}
          </ul>
        </details>
      ) : null}
    </>
  );
}

function Block({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section>
      <h3 className="mb-2 font-heading text-sm font-semibold">{title}</h3>
      {children}
    </section>
  );
}

function StatsGrid({ stats }: { stats: ReviewStats }) {
  const tiles: { label: string; value: string }[] = [
    { label: "Lost because of the agent", value: `${stats.lost_because_of_agent} of ${stats.calls}` },
    { label: "Customer's own reason", value: String(stats.lost_customer_side) },
    { label: "Cause not proven / technical", value: String(stats.lost_unclear_or_technical) },
    { label: "Hung up during an agent reply", value: String(stats.hung_up_during_agent_reply) },
    { label: "Words per agent reply (avg)", value: stats.avg_agent_words_per_reply == null ? "—" : String(stats.avg_agent_words_per_reply) },
    { label: "Replies over 35 words", value: stats.replies_over_35_words_pct == null ? "—" : `${stats.replies_over_35_words_pct}%` },
    { label: "Wait for an answer (avg)", value: stats.avg_reply_gap_s == null ? "—" : `${stats.avg_reply_gap_s} s` },
    { label: "Agent's share of talking", value: stats.avg_agent_talk_share == null ? "—" : `${Math.round(stats.avg_agent_talk_share * 100)}%` },
  ];
  // reviews since 2026-11-30: toward an order, not only where interest was lost
  if (stats.next_step_fit) {
    tiles.push({ label: "Right next step offered", value: `${stats.next_step_fit.right ?? 0} of ${stats.calls}` });
    tiles.push({ label: "Qualified or next step agreed", value: String((stats.deal_stages?.qualified ?? 0) + (stats.deal_stages?.next_step_agreed ?? 0)) });
  }
  if (stats.score_disagreements != null) {
    tiles.push({ label: "Lead score disagreed with our rules", value: String(stats.score_disagreements) });
  }
  // reviews since 2026-12-01: how well she listened
  if (stats.asked_known_calls != null) {
    tiles.push({ label: "Calls where she asked for something already said", value: `${stats.asked_known_calls} of ${stats.calls}` });
    tiles.push({
      label: "Calls with 3 or more hand-overs to our expert or team",
      value: `${stats.handed_over_3_times_calls ?? 0} of ${stats.calls}`,
    });
    tiles.push({ label: "Calls where the customer asked for the same thing 3 times", value: `${stats.kept_asking_calls ?? 0} of ${stats.calls}` });
  }
  if (stats.guard_catches) {
    tiles.push({ label: "Lines changed or stopped before she said them", value: String(stats.guard_catches) });
  }
  return (
    <dl className="grid grid-cols-2 gap-2 sm:grid-cols-4">
      {tiles.map((t) => (
        <div key={t.label} className="rounded-lg border border-line p-2.5">
          <dt className="text-[11px] leading-tight text-muted">{t.label}</dt>
          <dd className="tabular mt-1 font-heading text-lg font-semibold">{t.value}</dd>
        </div>
      ))}
    </dl>
  );
}

function CallVerdict({ call }: { call: ReviewCall }) {
  const ev = call.evaluation;
  const [open, setOpen] = useState(ev.loss_cause === "agent");
  return (
    <li className="rounded-lg border border-line p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <span className="font-medium">{call.lead}</span>
          <Chip size="xs" color={ev.outcome === "converted" || ev.outcome === "interested" ? "primary" : "neutral"}>
            {OUTCOME_LABEL[ev.outcome] ?? ev.outcome}
          </Chip>
          {ev.intent_lost && ev.loss_cause ? (
            <Chip size="xs" color={ev.loss_cause === "agent" ? "dark" : "white"}>
              {CAUSE_LABEL[ev.loss_cause]}
            </Chip>
          ) : null}
          <DealChips ev={ev} />
        </div>
        <span className="text-[12px] text-muted">
          {call.direction === "inbound" ? "Inbound" : "Outbound"} · {formatDuration(call.duration_sec)} · {formatShortDateTime(call.call_at)}
        </span>
      </div>
      {ev.verdict ? <p className="text-mixed mt-2 text-[13px]">{ev.verdict}</p> : null}
      <ScoreCheck ev={ev} />
      {ev.intent_lost && ev.lost_at ? (
        <p className="mt-1 text-[12px] text-subtle-fg">
          Customer lost at {ev.lost_at} ({ev.lost_at_time})
          {ev.loss_cause === "customer_side" && ev.customer_side_reason ? ` · ${ev.customer_side_reason}` : ""}
        </p>
      ) : null}
      <div className="mt-2 flex flex-wrap items-center gap-3">
        {ev.issues.length || ev.strengths.length ? (
          <button type="button" onClick={() => setOpen((o) => !o)} aria-expanded={open} className="text-[12px] font-medium text-primary hover:underline">
            {open ? "Hide details" : `Details (${pluralize(ev.issues.length, "mistake")})`}
          </button>
        ) : null}
        <Link
          href={`/calls/${encodeURIComponent(call.call_uuid)}`}
          className="inline-flex items-center gap-1 text-[12px] font-medium text-primary hover:underline [&_svg]:size-3"
        >
          Open call <ExternalLink aria-hidden />
        </Link>
      </div>
      {open ? (
        <div className="mt-3 space-y-3">
          {ev.issues.map((i, n) => (
            <div key={n} className="rounded-lg bg-canvas p-2.5 text-[13px]">
              <p className="flex flex-wrap items-center gap-2">
                <span className="font-semibold">{categoryLabel(i.category)}</span>
                <span className="text-[12px] text-muted">
                  {i.turn} · {i.at} · {SEVERITY_LABEL[i.severity] ?? ""}
                </span>
                {i.cause ? (
                  <Chip size="xs" color={i.cause === "unclear" ? "white" : "neutral"} title={i.cause_proof ?? undefined}>
                    {FINDING_CAUSE_LABEL[i.cause] ?? i.cause}
                  </Chip>
                ) : null}
              </p>
              {i.cause === "missing_fact" && i.missing ? (
                <p className="text-mixed mt-1 text-[12px] text-subtle-fg">Missing: {i.missing} (added to the data requests)</p>
              ) : null}
              {i.quote ? (
                <p className="text-mixed mt-1 flex gap-1.5">
                  <Quote className="mt-1 size-3 shrink-0 text-muted" aria-hidden />“{i.quote}”
                </p>
              ) : null}
              {i.facts.length ? (
                <ul className="mt-1 space-y-0.5 text-[12px] text-subtle-fg">
                  {i.facts.map((fid) => {
                    const f = call.facts.find((x) => x.id === fid);
                    return f ? <li key={fid}>Measured: {f.text}</li> : null;
                  })}
                </ul>
              ) : null}
              {i.earlier && i.earlier_text ? (
                <p className="text-mixed mt-1 text-[12px] text-subtle-fg">
                  {earlierLabel(i.category)} at {i.earlier}: “{i.earlier_text}”
                </p>
              ) : null}
              <KbQuote issue={i} />
              {i.why ? <p className="text-mixed mt-1 text-subtle-fg">{i.why}</p> : null}
              <BetterLine issue={i} />
              {call.report_id ? <FindingVote reportId={call.report_id} turn={i.turn} category={i.category} /> : null}
              {i.customer_reaction ? <p className="text-mixed mt-1 text-[12px] text-muted">Customer: {i.customer_reaction}</p> : null}
            </div>
          ))}
          <KnowledgeGaps ev={ev} />
          {ev.strengths.length ? (
            <div className="text-[13px]">
              <p className="font-semibold">What worked</p>
              <ul className="text-mixed mt-1 space-y-1">
                {ev.strengths.map((st, n) => (
                  <li key={n}>
                    “{st.quote}” <span className="text-muted">({st.at})</span> {st.why ? <span className="text-subtle-fg">· {st.why}</span> : null}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
          {ev.proof?.removed?.length ? (
            <p className="text-mixed text-[12px] text-muted">Removed by the proof check: {ev.proof.removed.join("; ")}</p>
          ) : null}
        </div>
      ) : null}
    </li>
  );
}

/** Roadmap F4: is this finding right? A named vote, counted into the reviewer's precision as the team sees it. */
function FindingVote({ reportId, turn, category }: { reportId: number; turn: string; category: string }) {
  const toast = useToast();
  const [voted, setVoted] = useState<"agree" | "disagree" | null>(null);
  async function vote(verdict: "agree" | "disagree") {
    const by = getActorName();
    if (by.length < 2) {
      toast({ tone: "error", title: "Your name is needed", description: "Type it once on the “Is the review agent right?” page." });
      return;
    }
    try {
      await api.review.findingFeedback(reportId, turn, category, verdict, by);
      setVoted(verdict);
    } catch (err) {
      toast({ tone: "error", title: "Couldn't save", description: errorMessage(err) });
    }
  }
  return (
    <p className="mt-1.5 flex items-center gap-2 text-[12px] text-muted">
      Is this right?
      <button type="button" aria-pressed={voted === "agree"} onClick={() => void vote("agree")} className={voted === "agree" ? "font-semibold text-primary" : "hover:underline"}>
        Yes
      </button>
      <button type="button" aria-pressed={voted === "disagree"} onClick={() => void vote("disagree")} className={voted === "disagree" ? "font-semibold text-danger" : "hover:underline"}>
        No
      </button>
    </p>
  );
}
