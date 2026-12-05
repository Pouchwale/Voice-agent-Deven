"use client";

import { ArrowLeft } from "lucide-react";
import Link from "next/link";
import useSWR from "swr";
import { Chip } from "@/components/ui/Badge";
import { Card, CardHeader } from "@/components/ui/Card";
import { PageHeader } from "@/components/ui/PageHeader";
import { errorMessage, scorecardKey } from "@/lib/api";

/** SUPER S3-1: one release's calls, scored from what the calls stored. A number no record supports is "NOT MEASURED". */
type Cell = { value: number | string; calls: number };
type Quantiles = { n: number; p50: number | string; p95: number | string; p99: number | string };
type Group = {
  release: string;
  kind: "real" | "test";
  calls: number;
  connected: number;
  turn_taking: Record<string, Cell>;
  conversation: Record<string, Cell>;
  sales: Record<string, Cell>;
  reliability: Record<string, Cell>;
  cost: Record<string, Cell>;
  latency: Record<string, Quantiles>;
  rates: Record<string, number | string>;
};
type Scorecard = {
  not_measured: string;
  metrics: Record<string, Record<string, { means: string; source: string }>>;
  groups: Group[];
  range: { from: string; to: string };
};

const SECTIONS: [keyof Group & string, string][] = [
  ["turn_taking", "Turn-taking"],
  ["conversation", "Conversation"],
  ["sales", "Sales"],
  ["reliability", "Reliability"],
  ["cost", "Cost"],
];

/** W3-3.2: what each number is called on the page (the backend's longer meaning shows on hover). */
const LABELS: Record<string, string> = {
  lines: "Customer lines",
  lines_lost: "Lines never answered",
  false_interruptions: "Her reply cut by a short noise",
  missed_interruptions: "They talked over her and she went on",
  held_replies: "Replies held back (they went on talking)",
  barge_ins: "They cut her off and she stopped",
  questions: "Questions they asked",
  answered: "Answered or handed to the expert",
  still_open: "Still open when the call ended",
  repeated_asks: "Times they had to ask again",
  corrections: "Questions they corrected",
  corrections_followed: "Corrections then answered",
  profile_fields_filled: "Sales facts learnt",
  next_action_present: "Calls with a next step",
  heard_ms: "Their voice ends -> hers starts",
  sent_ms: "End of speech -> her audio sent",
  ended_by_error: "Calls ended by a failure",
  dial_failed: "Calls that could not be placed",
  ai_failed: "AI requests that failed",
  ai_stopped: "AI requests stopped early",
  stt_failures: "Speech recognition failures",
  tts_failures: "Voice failures",
  line_drops: "Phone line dropped",
  retries: "Requests tried again",
  analysis_failed: "After-call analysis failed",
  ai_usd: "AI cost (US$)",
  ai_requests: "AI requests",
  voice_chars: "Characters she spoke",
  stt_sec: "Seconds sent to speech recognition",
};

function label(key: string) {
  return LABELS[key] ?? key.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
}

function releaseTitle(release: string) {
  return release === "before stamps" ? "Calls from before releases were recorded" : `Release ${release}`;
}

function CellValue({ cell, nm }: { cell: Cell; nm: string }) {
  if (cell.value === nm) return <span className="text-subtle-fg">{nm}</span>;
  return (
    <span>
      <span className="font-medium tabular-nums">{cell.value}</span>
      <span className="text-subtle-fg"> · {cell.calls} calls</span>
    </span>
  );
}

function ms(v: number | string, nm: string) {
  return v === nm ? <span className="text-subtle-fg">{nm}</span> : <span className="font-medium tabular-nums">{(Number(v) / 1000).toFixed(2)} s</span>;
}

export function ScorecardView() {
  const { data, error } = useSWR<Scorecard>(scorecardKey({}));
  const nm = data?.not_measured ?? "NOT MEASURED";
  return (
    <div className="space-y-5">
      <PageHeader
        title="Call quality scorecard"
        description="Each release's calls, scored only from what the calls stored: lines lost, interruptions, questions answered, reply waits, failures and cost. A number no record supports says NOT MEASURED (older calls stored less). Team test calls and browser rehearsals are scored apart from real calls."
        actions={
          <Link href="/review" className="inline-flex items-center gap-1 text-[13px] font-medium text-primary hover:underline [&_svg]:size-3.5">
            <ArrowLeft aria-hidden /> Call review
          </Link>
        }
      />
      <p className="text-[13px] text-subtle-fg">
        Ready for real customers?{" "}
        <Link href="/review/launch-gate" className="font-medium text-primary hover:underline">
          The launch gate
        </Link>{" "}
        shows each go-live criterion against these numbers.
      </p>
      {error && <p className="text-[13px] text-danger">Couldn&apos;t load the scorecard: {errorMessage(error)}</p>}
      {data && data.groups.length === 0 && <p className="text-[13px] text-subtle-fg">No finished calls in the last 30 days.</p>}
      {data?.groups.map((g) => (
        <Card key={`${g.release}-${g.kind}`}>
          <CardHeader
            title={
              <span className="flex flex-wrap items-center gap-2">
                {releaseTitle(g.release)}
                <Chip color={g.kind === "real" ? "primary" : "neutral"} size="xs">
                  {g.kind === "real" ? "Real calls" : "Test calls"}
                </Chip>
              </span>
            }
            subtitle={`${g.calls} calls, ${g.connected} connected (${data.range.from} to ${data.range.to})`}
          />
          <div className="grid gap-4 md:grid-cols-2">
            <section className="md:col-span-2">
              <h3 className="mb-1 text-[13px] font-semibold">Reply wait</h3>
              <table className="w-full text-[13px]">
                <tbody>
                  {Object.entries(g.latency).map(([k, q]) => (
                    <tr key={k} title={data.metrics.latency?.[k]?.means}>
                      <td className="py-0.5 pr-2 text-muted">{label(k)}</td>
                      <td className="py-0.5 pr-6 whitespace-nowrap">Usually {ms(q.p50, nm)}</td>
                      <td className="py-0.5 pr-6 whitespace-nowrap">1 in 20 over {ms(q.p95, nm)}</td>
                      <td className="py-0.5 pr-6 whitespace-nowrap">1 in 100 over {ms(q.p99, nm)}</td>
                      <td className="py-0.5 whitespace-nowrap text-subtle-fg">{q.n} replies</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </section>
            {SECTIONS.map(([section, title]) => (
              <section key={section}>
                <h3 className="mb-1 text-[13px] font-semibold">{title}</h3>
                <table className="w-full text-[13px]">
                  <tbody>
                    {Object.entries(g[section] as Record<string, Cell>).map(([k, cell]) => (
                      <tr key={k} title={`${data.metrics[section]?.[k]?.means ?? ""} (${data.metrics[section]?.[k]?.source ?? ""})`}>
                        <td className="w-3/5 py-0.5 pr-2 text-muted">{label(k)}</td>
                        <td className="py-0.5">
                          <CellValue cell={cell} nm={nm} />
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </section>
            ))}
          </div>
        </Card>
      ))}
    </div>
  );
}
