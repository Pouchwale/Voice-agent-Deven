"use client";

import { Wallet } from "lucide-react";
import useSWR from "swr";
import { Chip } from "@/components/ui/Badge";
import { Skeleton } from "@/components/ui/Skeleton";
import { keys } from "@/lib/api";
import { formatUsd } from "@/lib/format";
import type { MonthSpend } from "@/lib/types";
import type { SectionProps } from "./model";
import { NumberField, SettingsSection } from "./SettingsSection";

/** Where a monthly limit stands: "near" from the warning share (an alert has gone out), "reached" at the limit. */
function standing(spent: number, cap: number, warn: number): "ok" | "near" | "reached" {
  if (spent >= cap) return "reached";
  return spent >= cap * warn ? "near" : "ok";
}

function SpendRow({ label, spent, cap, warn, stops }: { label: string; spent: number; cap: number; warn: number; stops: string }) {
  const where = standing(spent, cap, warn);
  return (
    <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 rounded-lg border border-line bg-white px-3 py-2">
      <div className="min-w-0">
        <p className="text-xs font-semibold text-muted">{label}</p>
        <p className="tabular text-[15px] font-semibold">
          {formatUsd(spent, "$0")} <span className="font-normal text-muted">of {formatUsd(cap)}</span>
        </p>
      </div>
      {where === "reached" ? (
        <Chip size="xs" color="danger" title={stops}>
          Limit reached
        </Chip>
      ) : where === "near" ? (
        <Chip size="xs" color="brand">
          {Math.round((spent / cap) * 100)}% used
        </Chip>
      ) : null}
    </div>
  );
}

export function SpendingSection({ form, set, errors }: SectionProps) {
  const { data, isLoading } = useSWR<MonthSpend>(keys.spend, { refreshInterval: 60_000 });
  return (
    <SettingsSection
      id="ai-spend"
      title="AI spending"
      subtitle="Hard limits on what the AI may spend, counted from the record of every AI request at the day's price. The month is OpenAI's own: it starts at 5:30 am India time on the 1st."
      icon={<Wallet />}
    >
      {data ? (
        <div className="space-y-2">
          <p className="text-[13px] font-semibold text-subtle-fg">This month ({data.month}), saved limits</p>
          <div className="grid gap-2 sm:grid-cols-2">
            <SpendRow
              label="All AI: calls, after-call analyses and reviews"
              spent={data.all_usd}
              cap={data.ai_month_cap_usd}
              warn={data.warn_share}
              stops="No new outbound or test call starts, and reviews stop."
            />
            <SpendRow
              label="Reviews"
              spent={data.reviews_usd}
              cap={data.review_month_cap_usd}
              warn={data.warn_share}
              stops="Reviews stop; calls go on."
            />
          </div>
          {data.uncounted_requests ? (
            <p className="text-[13px] text-muted">
              {data.uncounted_requests.toLocaleString("en-IN")} requests this month have no cost in the record (OpenAI never said their tokens, e.g. a reply cut off mid-stream), so they aren&apos;t counted.
            </p>
          ) : null}
          {data.call_model && data.call_model_priced === false ? (
            <p className="text-[13px] font-medium text-fg">
              The calls&apos; model ({data.call_model}) has no price, so no call is dialled: add its price in services/ai_prices.py.
            </p>
          ) : null}
          <p className="text-[13px] text-muted">
            {data.review_own_key
              ? "Reviews use their own OpenAI key (a separate project), so they can't use up the calls' credit."
              : "Reviews use the calls' OpenAI key. A separate OpenAI project and key for reviews (OPENAI_REVIEW_API_KEY in backend/.env), with its own monthly limit at OpenAI, keeps them apart."}
          </p>
        </div>
      ) : isLoading ? (
        <Skeleton className="h-16 rounded-lg" />
      ) : null}

      <div className="grid gap-4 sm:grid-cols-3">
        <NumberField
          label="All AI, per month"
          value={form.ai_month_cap_usd}
          onChange={(v) => set("ai_month_cap_usd", v)}
          min={1}
          max={10000}
          step={1}
          unit="US$"
          error={errors.ai_month_cap_usd}
          hint="At this limit no new outbound or test call starts and reviews stop. Calls in progress finish, and inbound callers are still answered."
        />
        <NumberField
          label="Reviews, per month"
          value={form.review_month_cap_usd}
          onChange={(v) => set("review_month_cap_usd", v)}
          min={1}
          max={10000}
          step={1}
          unit="US$"
          error={errors.review_month_cap_usd}
          hint="Within the limit above: reviews stop here and the calls go on. A review starts only while the month has room for a whole run."
        />
        <NumberField
          label="One review run"
          value={form.review_run_cap_usd}
          onChange={(v) => set("review_run_cap_usd", v)}
          min={0.5}
          max={1000}
          step={0.5}
          unit="US$"
          error={errors.review_run_cap_usd}
          hint="Every request of a run is checked first: one that could pass the limit isn't sent, the run stops, and automatic reviews wait until you run one."
        />
      </div>
      <p className="text-[13px] text-muted">
        The team gets an alert once a month when a monthly limit is 80% used, and when it is reached. Test tools have their own limits, approved per run.
      </p>
    </SettingsSection>
  );
}
