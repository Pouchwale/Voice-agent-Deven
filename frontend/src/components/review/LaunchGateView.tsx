"use client";

import { ArrowLeft } from "lucide-react";
import Link from "next/link";
import useSWR from "swr";
import { Chip } from "@/components/ui/Badge";
import { Card, CardHeader } from "@/components/ui/Card";
import { PageHeader } from "@/components/ui/PageHeader";
import { errorMessage, launchGateKey } from "@/lib/api";

/** SUPER S3-6: each go-live criterion with its live value from the stored calls, or NOT MEASURED (never "met"). */
type Item = { key: string; name: string; target: string; value: number | string; status: string; source: string };
type Gate = {
  not_measured: string;
  items: Item[];
  calls: { calls: number; connected: number; test: number };
  ready: boolean;
  range: { from: string; to: string };
};

const SHARE_KEYS = new Set(["dispositions", "questions_answered"]);
const MS_KEYS = new Set(["latency_p50", "latency_p95"]);

function shown(item: Item, nm: string) {
  if (item.value === nm) return <span className="text-subtle-fg">{nm}</span>;
  if (typeof item.value === "number" && SHARE_KEYS.has(item.key)) return `${Math.round(item.value * 1000) / 10}%`;
  if (typeof item.value === "number" && MS_KEYS.has(item.key)) return `${(item.value / 1000).toFixed(2)} s`;
  return String(item.value);
}

function StatusChip({ status, nm }: { status: string; nm: string }) {
  if (status === "met") return <Chip color="primary" size="xs">Met</Chip>;
  if (status === nm) return <Chip color="neutral" size="xs">Not measured</Chip>;
  return <Chip color="danger" size="xs">Not met</Chip>;
}

export function LaunchGateView() {
  const { data, error } = useSWR<Gate>(launchGateKey({}));
  const nm = data?.not_measured ?? "NOT MEASURED";
  return (
    <div className="space-y-5">
      <PageHeader
        title="Launch gate"
        description="What must be true before Heer calls real customers, each with its value from the stored calls of the last 30 days. A criterion no record supports says NOT MEASURED and is never counted as met."
        actions={
          <Link href="/review/scorecard" className="inline-flex items-center gap-1 text-[13px] font-medium text-primary hover:underline [&_svg]:size-3.5">
            <ArrowLeft aria-hidden /> Scorecard
          </Link>
        }
      />
      <p className="text-[13px] text-subtle-fg">
        Several criteria wait for a paid evaluation run.{" "}
        <Link href="/review/paid-runs" className="font-medium text-primary hover:underline">
          What each paid run unlocks
        </Link>{" "}
        (nothing runs without the user&apos;s OK).
      </p>
      {error && <p className="text-[13px] text-danger">Couldn&apos;t load the launch gate: {errorMessage(error)}</p>}
      {data && (
        <Card>
          <CardHeader
            title={
              <span className="flex flex-wrap items-center gap-2">
                {data.ready ? "Ready to launch" : "Not ready to launch"}
                <Chip color={data.ready ? "primary" : "danger"} size="xs">
                  {data.items.filter((i) => i.status === "met").length} of {data.items.length} met
                </Chip>
              </span>
            }
            subtitle={`${data.calls.calls} calls (${data.calls.connected} connected, ${data.calls.test} of them test calls), ${data.range.from} to ${data.range.to}`}
          />
          <table className="w-full text-[13px]">
            <thead>
              <tr className="text-left text-subtle-fg">
                <th className="py-1 pr-2 font-medium">Criterion</th>
                <th className="py-1 pr-2 font-medium">Target</th>
                <th className="py-1 pr-2 font-medium">Now</th>
                <th className="py-1 font-medium">Status</th>
              </tr>
            </thead>
            <tbody>
              {data.items.map((item) => (
                <tr key={item.key} className="border-t border-line align-top" title={item.source}>
                  <td className="py-1.5 pr-2">
                    {item.name}
                    <div className="text-[12px] text-subtle-fg">{item.source}</div>
                  </td>
                  <td className="py-1.5 pr-2 text-muted">{item.target}</td>
                  <td className="py-1.5 pr-2 tabular-nums">{shown(item, nm)}</td>
                  <td className="py-1.5">
                    <StatusChip status={item.status} nm={nm} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}
    </div>
  );
}
