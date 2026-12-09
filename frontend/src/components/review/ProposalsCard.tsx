"use client";

import { useState } from "react";
import useSWR from "swr";
import { Chip } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card, CardHeader } from "@/components/ui/Card";
import { TextInput } from "@/components/ui/Input";
import { useToast } from "@/components/ui/Toast";
import { cleanActorName, getActorName, setActorName } from "@/lib/actor";
import { api, errorMessage, keys } from "@/lib/api";
import { formatShortDateTime } from "@/lib/format";
import type { ChangeProposal, ProposalAction } from "@/lib/types";
import { useRefreshReview } from "./SuggestionCard";
import { ValueChange } from "./ValueChange";

const STATUS_LABEL: Record<ChangeProposal["status"], string> = {
  draft: "Didn't pass its checks",
  checked: "Waiting for approval",
  approved: "Approved",
  applied: "Live",
  undone: "Undone",
  rejected: "Rejected",
  ticket: "Ticket (never applied by the system)",
  done: "Ticket done",
};

/** Roadmap G2: every change on its way to Tara, with its checks, named approvals, test (or a named override with a
 *  reason), apply and undo. The name+CONFIRM popup stays on Settings and the Knowledge base (decision 8): here, a name. */
export function ProposalsCard() {
  const { data } = useSWR<ChangeProposal[]>(keys.proposals());
  const [name, setName] = useState(() => getActorName());
  const open = (data ?? []).filter((p) => !["rejected", "undone", "done"].includes(p.status));
  if (!data?.length) return null;
  return (
    <Card>
      <CardHeader
        title={`Proposals (${open.length} open)`}
        subtitle="Nothing reaches Tara until a named person approves it (two for a fact) and its test passes: the case fails on today's settings and passes on the new ones. A failed or missing test can be overridden by a named person with a reason."
      />
      <label className="mb-3 flex max-w-xs flex-col gap-1 text-[12px] text-muted">
        Your name
        <TextInput value={name} onChange={(e) => setName(e.target.value)} onBlur={() => name.trim() && setActorName(name)} maxLength={60} />
      </label>
      <ul className="space-y-3">
        {data.slice(0, 20).map((p) => (
          <ProposalItem key={p.id} p={p} who={cleanActorName(name)} />
        ))}
      </ul>
    </Card>
  );
}

function ProposalItem({ p, who }: { p: ChangeProposal; who: string }) {
  const toast = useToast();
  const refresh = useRefreshReview();
  const [busy, setBusy] = useState<ProposalAction | null>(null);
  const [reason, setReason] = useState("");

  async function act(action: ProposalAction, extra: Record<string, unknown> = {}) {
    if (who.length < 2) {
      toast({ tone: "error", title: "Type your name first" });
      return;
    }
    setBusy(action);
    try {
      await api.review.proposalAction(p.id, action, { by: who, ...extra });
      await refresh();
    } catch (err) {
      toast({ tone: "error", title: "Couldn't do that", description: errorMessage(err) });
    } finally {
      setBusy(null);
    }
  }

  const c = p.checks;
  const problems = c ? [c.valid, ...(c.guard ?? []), ...(c.injection ?? [])].filter(Boolean) : [];
  const gate = p.gate;
  return (
    <li className="rounded-lg border border-line p-3 text-[13px]">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">#{p.id}</span>
        <span className="text-mixed min-w-0 flex-1 font-medium">{p.title}</span>
        <Chip size="xs" color={p.status === "applied" ? "primary" : p.status === "draft" ? "danger" : "neutral"}>
          {STATUS_LABEL[p.status]}
        </Chip>
      </div>
      <p className="mt-1 text-[12px] text-muted">
        {p.target_label || p.target_kind} · from {p.source.replace("_", " ")} · {p.created_by} · {formatShortDateTime(p.created_at)}
      </p>
      {p.target_kind === "setting" || p.target_kind === "kb_section" ? (
        <div className="mt-2">
          <ValueChange before={p.base_value} after={p.proposed_value} />
        </div>
      ) : p.rationale ? (
        <p className="text-mixed mt-2">{p.rationale}</p>
      ) : null}
      {problems.length ? (
        <ul className="text-mixed mt-2 list-disc pl-5 text-[12px] text-danger">
          {problems.map((x, i) => <li key={i}>{x}</li>)}
        </ul>
      ) : null}
      {c?.fact ? <p className="mt-1 text-[12px] text-subtle-fg">Changes a fact ({c.fact}): two different people must approve.</p> : null}
      <p className="mt-1 text-[12px] text-subtle-fg">
        Approved by {p.approvals.length ? p.approvals.map((a) => a.by).join(", ") : "nobody yet"} ({p.approvals.length} of {p.approvers_needed}).{" "}
        {gate?.override
          ? `Test overridden by ${gate.override.by}: ${gate.override.reason}`
          : gate?.result
            ? `Test ${gate.result}: old kept ${gate.old?.passed ?? "?"}/${gate.old?.n ?? "?"}, new kept ${gate.new?.passed ?? "?"}/${gate.new?.n ?? "?"}.${gate.reasons?.length ? " " + gate.reasons.join("; ") : ""}`
            : p.case
              ? `Test not run yet (paid: run tools/proposal_gate.py --proposal ${p.id} after agreeing its cost).`
              : "No test case yet."}
      </p>
      {p.effect ? (
        <p className="mt-1 text-[12px] text-subtle-fg">
          {p.effect.ready
            ? `Effect: “${p.effect.category}” per reviewed call went from ${p.effect.rate_before ?? "?"} to ${p.effect.rate_after}.`
            : `Effect: waiting for 20 reviewed calls on it (${p.effect.after_calls} so far).`}
        </p>
      ) : null}
      <div className="mt-2 flex flex-wrap items-center gap-2">
        {p.status === "checked" || (p.status === "approved" && p.approvals.length < p.approvers_needed) ? (
          <Button size="sm" variant="primary" loading={busy === "approve"} onClick={() => void act("approve")}>Approve</Button>
        ) : null}
        {p.status === "approved" ? (
          <Button size="sm" variant="primary" loading={busy === "apply"} disabled={!!p.blocked_by} onClick={() => void act("apply")}>
            Apply
          </Button>
        ) : null}
        {p.status === "approved" || p.status === "checked" ? (
          <>
            <TextInput className="max-w-xs" value={reason} onChange={(e) => setReason(e.target.value)} placeholder="Why override the test?" />
            <Button size="sm" variant="secondary" loading={busy === "override"} disabled={reason.trim().length < 10} onClick={() => void act("override", { reason })}>
              Override test
            </Button>
          </>
        ) : null}
        {p.status === "applied" ? (
          <Button size="sm" variant="secondary" loading={busy === "undo"} onClick={() => void act("undo")}>Undo</Button>
        ) : null}
        {p.status === "ticket" ? (
          <Button size="sm" variant="secondary" loading={busy === "close"} onClick={() => void act("close", { note: "done" })}>Mark done</Button>
        ) : null}
        {["draft", "checked", "approved", "ticket"].includes(p.status) ? (
          <Button size="sm" variant="ghost" loading={busy === "reject"} onClick={() => void act("reject")}>Reject</Button>
        ) : null}
        {p.blocked_by && p.status === "approved" ? <span className="text-[12px] text-muted">Not yet: {p.blocked_by}.</span> : null}
      </div>
    </li>
  );
}
