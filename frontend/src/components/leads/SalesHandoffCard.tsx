"use client";

import { Briefcase } from "lucide-react";
import Link from "next/link";
import useSWR from "swr";
import { Chip, type ChipColor } from "@/components/ui/Badge";
import { Card, CardHeader } from "@/components/ui/Card";
import { Skeleton } from "@/components/ui/Skeleton";
import { ErrorState } from "@/components/ui/States";

/** The sales handoff (SUPER S1-3): what the call proved for the sales team, and the lead engine's next step, every value
 *  with the customer's own words. Read only; the after-call AI's view is shown beside it, never replaced. */

type Slot = { field: string; value: string; status: string; line: number | null; quote: string; source: string };
type Note = { kind: string; line: number | null; quote: string; source: string };
type Reason = { rule: string; text: string; lines: number[] };
export type SalesHandoff = {
  call_uuid: string | null;
  recorded: boolean;
  fields: Record<string, string>;
  priorities: Record<string, string>;
  profile: {
    slots: Slot[];
    objections: Note[];
    signals: Note[];
    missing: string[];
    open_questions: { line: number | null; text: string; topic: string; kind: string }[];
  } | null;
  engine: { priority: string; label: string; action: string; status: string; reasons: Reason[] } | null;
  analysis: { next_action: string | null; interest: string | null } | null;
};

const PRIORITY_COLOR: Record<string, ChipColor> = {
  do_not_call: "danger",
  bde_now: "brand",
  follow_up: "primary",
  nurture: "neutral",
  close: "white",
};

const STATUS_NOTE: Record<string, string> = {
  told: "",
  settled: "",
  earlier: "from an earlier call",
  mentioned: "mentioned",
  unsure: "they don't know yet",
  corrected: "corrected later",
};

const OBJECTION_LABEL: Record<string, string> = {
  not_interested: "Not interested",
  call_later: "Busy / call later",
  do_not_call: "Asked not to be called",
  price: "Price",
  moq: "Quantity / MOQ",
  existing_supplier: "Already has a supplier",
  quality: "Quality",
  trust: "Trust",
  timeline: "Timeline",
};

function lineRef(line: number | null | undefined): string {
  return typeof line === "number" ? `line ${line}` : "";
}

export function SalesHandoffCard({ leadId, callUuid }: { leadId?: number; callUuid?: string }) {
  const key = callUuid ? `/api/calls/${encodeURIComponent(callUuid)}/sales` : `/api/leads/${leadId}/sales`;
  const { data, error, isLoading, mutate } = useSWR<SalesHandoff>(key);

  return (
    <Card data-anim>
      <CardHeader
        title="Sales handoff"
        subtitle="What the call proved, in the customer's own words, and the next step our rules suggest."
        icon={<Briefcase className="mt-0.5 size-5 text-muted" aria-hidden />}
      />
      {error && !data ? (
        <ErrorState error={error} onRetry={() => void mutate()} title="Couldn't load the sales handoff" compact />
      ) : isLoading || !data ? (
        <Skeleton className="h-24 rounded-lg" />
      ) : !data.recorded || !data.profile ? (
        <p className="rounded-lg border border-dashed border-line px-4 py-5 text-center text-sm text-muted">
          {data.call_uuid
            ? "This call ended before sales profiles were recorded, so there is nothing proved to show."
            : "No call yet."}
        </p>
      ) : (
        <div className="space-y-4">
          {data.engine ? (
            <div className="rounded-lg bg-canvas px-3 py-2.5">
              <div className="flex flex-wrap items-center gap-2">
                <Chip color={PRIORITY_COLOR[data.engine.priority] ?? "neutral"}>{data.engine.label}</Chip>
                <span className="text-mixed text-sm">{data.engine.action}</span>
              </div>
              {data.engine.reasons.length ? (
                <ul className="mt-2 space-y-0.5 text-[13px] text-muted">
                  {data.engine.reasons.map((r) => (
                    <li key={r.rule}>
                      {r.text}
                      {r.lines.length ? ` (line ${r.lines.join(", ")})` : ""}
                    </li>
                  ))}
                </ul>
              ) : null}
            </div>
          ) : null}

          <dl className="grid grid-cols-1 gap-x-4 gap-y-2 sm:grid-cols-2">
            {data.profile.slots.map((s) => (
              <div key={s.field} className="min-w-0">
                <dt className="field-label">
                  {data.fields[s.field] ?? s.field}
                  {STATUS_NOTE[s.status] ? <span className="ml-1 font-normal text-muted">· {STATUS_NOTE[s.status]}</span> : null}
                </dt>
                <dd className="text-mixed text-sm">
                  {s.value || "answered"}
                  {s.quote && s.quote !== s.value ? (
                    <span className="block text-[13px] text-muted" title={lineRef(s.line)}>
                      “{s.quote}”
                    </span>
                  ) : null}
                </dd>
              </div>
            ))}
          </dl>

          {data.profile.objections.length || data.profile.signals.length ? (
            <div className="flex flex-wrap gap-1.5">
              {data.profile.objections.map((o, i) => (
                <Chip key={`o${i}`} color="dark" size="sm">
                  {OBJECTION_LABEL[o.kind] ?? o.kind}
                </Chip>
              ))}
              {data.profile.signals.map((s, i) => (
                <Chip key={`s${i}`} color="white" size="sm">
                  {s.kind}
                </Chip>
              ))}
            </div>
          ) : null}

          {data.profile.open_questions.length ? (
            <div>
              <p className="field-label">Their questions still open</p>
              <ul className="text-mixed mt-1 space-y-0.5 text-sm">
                {data.profile.open_questions.map((q, i) => (
                  <li key={i}>“{q.text}”</li>
                ))}
              </ul>
            </div>
          ) : null}

          {data.profile.missing.length ? (
            <p className="text-[13px] text-muted">
              Not learnt yet: {data.profile.missing.map((m) => (data.fields[m] ?? m).toLowerCase()).join(", ")}.
            </p>
          ) : null}

          {data.analysis?.next_action ? (
            <p className="border-t border-line pt-3 text-[13px] text-muted">
              After-call AI suggested: <span className="text-mixed">{data.analysis.next_action}</span>
            </p>
          ) : null}
          {!callUuid && data.call_uuid ? (
            <Link href={`/calls/${data.call_uuid}`} className="text-[13px] font-medium text-primary hover:underline">
              Open the call
            </Link>
          ) : null}
        </div>
      )}
    </Card>
  );
}
