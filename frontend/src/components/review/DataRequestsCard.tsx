"use client";

import { useState } from "react";
import useSWR from "swr";
import { Chip } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card, CardHeader } from "@/components/ui/Card";
import { TextInput } from "@/components/ui/Input";
import { useToast } from "@/components/ui/Toast";
import { cleanActorName, getActorName } from "@/lib/actor";
import { api, errorMessage, keys } from "@/lib/api";
import { formatShortDateTime, pluralize } from "@/lib/format";
import type { DataRequest, DataRequestStatus } from "@/lib/types";

/** Roadmap F3: facts customers asked for that the Knowledge base doesn't have, for management to supply. One row per
 *  fact however it was worded, most-asked first. Marking one answered or dismissed needs a name (activity log). */
export function DataRequestsCard() {
  const toast = useToast();
  const { data, mutate } = useSWR<DataRequest[]>(keys.reviewDataRequests("open"));
  const [name, setName] = useState(() => getActorName()); // (pre-filled like the sales results' "Recorded by")
  const [busy, setBusy] = useState<number | null>(null);
  if (!data?.length) return null;

  async function decide(r: DataRequest, status: DataRequestStatus) {
    if (!name.trim()) {
      toast({ tone: "error", title: "Type your name first", description: "Each decision is kept in the activity log with your name." });
      return;
    }
    setBusy(r.id);
    try {
      await api.review.decideDataRequest(r.id, status, cleanActorName(name));
      toast({ tone: "success", title: status === "answered" ? "Marked answered" : "Dismissed", description: r.topic });
      await mutate();
    } catch (err) {
      toast({ tone: "error", title: "Couldn't save", description: errorMessage(err) });
    } finally {
      setBusy(null);
    }
  }

  return (
    <Card>
      <CardHeader
        title={`Data requests (${data.length})`}
        subtitle="Facts customers asked for that the Knowledge base doesn't have. Add the fact on the Knowledge base page, then mark it answered. It opens again if customers still ask for it on a later call."
      />
      <label className="mb-3 flex max-w-xs flex-col gap-1 text-[12px] text-muted">
        Decided by
        <TextInput value={name} onChange={(e) => setName(e.target.value)} maxLength={60} placeholder="Name" />
      </label>
      <ul className="divide-y divide-line">
        {data.map((r) => (
          <li key={r.id} className="py-2.5 text-[13px]">
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
              <span className="text-mixed min-w-0 flex-1 font-medium">{r.topic}</span>
              <Chip size="xs">{`asked on ${pluralize(r.asks, "call")}`}</Chip>
              <span className="text-[12px] text-muted">last {formatShortDateTime(r.updated_at)}</span>
              <Button size="sm" variant="secondary" loading={busy === r.id} onClick={() => void decide(r, "answered")}>
                Answered
              </Button>
              <Button size="sm" variant="ghost" disabled={busy === r.id} onClick={() => void decide(r, "dismissed")}>
                Dismiss
              </Button>
            </div>
            {r.note ? <p className="text-mixed mt-1 text-[12px] text-muted">{r.note}</p> : null}
            <ul className="text-mixed mt-1 space-y-0.5 text-[12px] text-subtle-fg">
              {r.examples.slice(0, 3).map((e, n) => (
                <li key={n}>
                  {e.lead}
                  {e.at ? ` at ${e.at}` : ""}: “{e.quote}”
                </li>
              ))}
            </ul>
          </li>
        ))}
      </ul>
    </Card>
  );
}
