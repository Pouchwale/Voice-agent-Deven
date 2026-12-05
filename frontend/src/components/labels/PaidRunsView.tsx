"use client";

import { ArrowLeft } from "lucide-react";
import Link from "next/link";
import useSWR from "swr";
import { Chip } from "@/components/ui/Badge";
import { Card, CardHeader } from "@/components/ui/Card";
import { PageHeader } from "@/components/ui/PageHeader";
import { paidRunsKey } from "@/lib/api";
import type { PaidRunRow, PaidRunsStatus } from "@/lib/types";

function cost(r: PaidRunRow): string {
  const [lo, hi] = r.usd;
  if (r.done) return "done";
  if (!lo && !hi) return "free";
  return lo === hi ? `~$${lo}` : `$${lo}–${hi}`;
}

/** SUPER W3-2.4: every paid run with its cost, what it can switch on, the labels it is judged on and whether it is
 *  ready. Read only: runs start from tools/paid_run.py (or the validation page) after the user's go. */
export function PaidRunsView() {
  const { data } = useSWR<PaidRunsStatus>(paidRunsKey);
  return (
    <div className="space-y-6">
      <PageHeader
        title="What each paid run unlocks"
        description="Each switched-off feature waits for one paid evaluation, judged on the team's labels. This page shows what each run costs, what it can switch on, which labels it needs and whether anything but the go is missing."
        actions={
          <div className="flex gap-3">
            <Link href="/review/labels" className="text-[13px] font-medium text-primary hover:underline">
              Team labels
            </Link>
            <Link href="/review" className="inline-flex items-center gap-1 text-[13px] font-medium text-primary hover:underline [&_svg]:size-3.5">
              <ArrowLeft aria-hidden /> Call review
            </Link>
          </div>
        }
      />
      {data ? (
        <>
          <Card>
            <p className="text-[13px] font-medium">{data.hold}</p>
            <p className="mt-1 text-[12px] text-muted">
              &quot;Ready&quot; means nothing else is missing. Measured counts come from the kit&apos;s dry run on {data.dry_run_on} (fake answers, the tools&apos; own plans).
            </p>
          </Card>
          <Card>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-[13px]">
                <thead className="text-[12px] text-muted">
                  <tr className="border-b border-line">
                    <th className="py-2 pr-3">Run</th>
                    <th className="py-2 pr-3">Cost</th>
                    <th className="py-2 pr-3">Can switch on</th>
                    <th className="py-2 pr-3">Labels it needs</th>
                    <th className="py-2 pr-3">Ready</th>
                  </tr>
                </thead>
                <tbody>
                  {data.runs.map((r) => (
                    <tr key={r.name} className="border-b border-line align-top">
                      <td className="py-2 pr-3">
                        <div className="font-medium">
                          {r.row}. {r.title}
                        </div>
                        {r.command ? <code className="mt-1 block text-[11px] text-muted">{r.command}</code> : null}
                        {r.note ? <div className="mt-1 text-[12px] text-muted">{r.note}</div> : null}
                        <details className="mt-1 text-[12px]">
                          <summary className="cursor-pointer text-primary">What it checks, and what it doesn&apos;t</summary>
                          <p className="mt-1 font-medium">Checks</p>
                          <ul className="list-disc pl-4">
                            {r.validates.map((v) => (
                              <li key={v}>{v}</li>
                            ))}
                          </ul>
                          <p className="mt-1 font-medium">Does NOT check</p>
                          <ul className="list-disc pl-4 text-muted">
                            {r.not_validated.map((v) => (
                              <li key={v}>{v}</li>
                            ))}
                          </ul>
                        </details>
                      </td>
                      <td className="py-2 pr-3">
                        <div>{cost(r)}</div>
                        <div className="text-[12px] text-muted">
                          estimate {r.requests} requests, {r.tokens} tokens
                        </div>
                        <div className="text-[12px] text-muted">measured: {r.measured}</div>
                      </td>
                      <td className="py-2 pr-3">
                        <ul className="space-y-0.5">
                          {r.unlocks.map((u) => (
                            <li key={u}>{u}</li>
                          ))}
                        </ul>
                      </td>
                      <td className="py-2 pr-3">
                        <div>{r.labels ?? "none"}</div>
                        <div className="text-[12px] text-muted">{r.judged_why}</div>
                      </td>
                      <td className="py-2 pr-3">
                        <Chip size="sm" color={r.done ? "neutral" : r.ready ? "primary" : "white"}>
                          {r.done ? "done" : r.ready ? "yes" : "no"}
                        </Chip>
                        <div className="mt-1 text-[12px] text-muted">{r.ready_why}</div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>
          <Card>
            <CardHeader title="The decision rules" subtitle="What a run's result must show before a switch may go on (defaults; the team may change the numbers)." />
            <ul className="list-disc space-y-1 pl-5 text-[13px]">
              {data.rules.map((x) => (
                <li key={x}>{x}</li>
              ))}
            </ul>
          </Card>
        </>
      ) : null}
    </div>
  );
}
