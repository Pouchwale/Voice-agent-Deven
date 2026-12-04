"use client";

import { Lightbulb } from "lucide-react";
import { useState } from "react";
import useSWR from "swr";
import { Button, ButtonLink } from "@/components/ui/Button";
import { Card, CardHeader } from "@/components/ui/Card";
import { TextArea, TextInput } from "@/components/ui/Input";
import { Select } from "@/components/ui/Select";
import { useToast } from "@/components/ui/Toast";
import { cleanActorName, getActorName, setActorName } from "@/lib/actor";
import { api, errorMessage, keys } from "@/lib/api";
import type { ChangeProposal, ProposalTarget } from "@/lib/types";
import { useRefreshReview } from "./SuggestionCard";

const TICKET = "__ticket__";

/** Roadmap G2: feedback on one call becomes a proposal. It goes through the same checks, named approvals and test as
 *  a review's suggestion (Call review page, Proposals); nothing changes for Heer from here. A ticket for the developers
 *  is never applied. Her quoted words, when given, become the test's first case (the call up to that reply). */
export function SuggestChangeCard({ callUuid }: { callUuid: string }) {
  const toast = useToast();
  const refresh = useRefreshReview();
  const [open, setOpen] = useState(false);
  const { data: targets } = useSWR<ProposalTarget[]>(open ? keys.proposalTargets : null);
  const [key, setKey] = useState(TICKET);
  const [title, setTitle] = useState("");
  const [value, setValue] = useState("");
  const [quote, setQuote] = useState("");
  const [why, setWhy] = useState("");
  const [name, setName] = useState(() => getActorName());
  const [busy, setBusy] = useState(false);
  const [made, setMade] = useState<ChangeProposal | null>(null);
  const target = targets?.find((t) => t.key === key);

  function pick(k: string) {
    setKey(k);
    setValue(targets?.find((t) => t.key === k)?.value ?? "");
  }

  async function submit() {
    const by = cleanActorName(name);
    setBusy(true);
    try {
      const lines = value.split("\n").map((l) => l.trim()).filter(Boolean);
      const p = await api.review.createProposal({
        source: "call_feedback",
        target_kind: target ? target.kind : "code_ticket",
        target_key: target ? target.key : "",
        title,
        proposed_value: target ? (target.list ? lines : value) : undefined,
        rationale: why,
        source_ref: quote.trim() ? { call_uuid: callUuid, quote: quote.trim() } : { call_uuid: callUuid },
        by,
      });
      setActorName(by);
      setMade(p);
      await refresh();
      toast({ tone: "success", title: `Proposal #${p.id} made` });
    } catch (e) {
      toast({ tone: "error", title: "Couldn't make the proposal", description: errorMessage(e) });
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card className="mt-5">
      <CardHeader
        icon={<Lightbulb className="mt-0.5 size-5 text-primary" aria-hidden />}
        title="Suggest a change"
        subtitle="Something Heer should say or do differently after this call. It becomes a proposal: checked, approved by name and tested before it reaches Heer."
        actions={
          open ? null : (
            <Button size="sm" variant="secondary" onClick={() => setOpen(true)}>
              Suggest a change
            </Button>
          )
        }
      />
      {made ? (
        <div className="flex flex-wrap items-center gap-3 text-sm">
          <span>
            Proposal #{made.id}: {made.status === "ticket" ? "a ticket for the developers" : made.status === "checked" ? "passed its checks, waiting for approval" : "didn't pass its checks; edit it on the Call review page"}.
          </span>
          <ButtonLink href="/review" size="sm" variant="ghost">
            Open Call review
          </ButtonLink>
          <Button size="sm" variant="ghost" onClick={() => { setMade(null); setTitle(""); setQuote(""); setWhy(""); }}>
            Suggest another
          </Button>
        </div>
      ) : open ? (
        <div className="grid gap-3 text-[12px] text-muted">
          <label className="flex max-w-md flex-col gap-1">
            What should change
            <Select<string>
              value={key}
              onChange={pick}
              options={[
                { value: TICKET, label: "A ticket for the developers (never applied by itself)" },
                ...(targets ?? []).map((t) => ({ value: t.key, label: `${t.kind === "kb_section" ? "Knowledge base: " : ""}${t.label}` })),
              ]}
            />
          </label>
          <label className="flex flex-col gap-1">
            Title
            <TextInput value={title} onChange={(e) => setTitle(e.target.value)} maxLength={300} placeholder="e.g. Don't ask the quantity again" />
          </label>
          {target ? (
            <label className="flex flex-col gap-1">
              The new {target.list ? "list (one item a line)" : "text"}: today&apos;s is filled in, change it
              <TextArea value={value} onChange={(e) => setValue(e.target.value)} rows={6} />
            </label>
          ) : null}
          <label className="flex flex-col gap-1">
            Her words that were wrong (optional, copied from the transcript: at least 3 words; they become the test)
            <TextInput value={quote} onChange={(e) => setQuote(e.target.value)} maxLength={300} />
          </label>
          <label className="flex flex-col gap-1">
            Why
            <TextArea value={why} onChange={(e) => setWhy(e.target.value)} rows={2} maxLength={4000} />
          </label>
          <div className="flex flex-wrap items-end gap-3">
            <label className="flex max-w-xs flex-col gap-1">
              Your name
              <TextInput value={name} onChange={(e) => setName(e.target.value)} maxLength={60} />
            </label>
            <Button size="sm" onClick={submit} disabled={busy || !title.trim() || cleanActorName(name).length < 2}>
              {busy ? "Saving…" : "Make a proposal"}
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setOpen(false)}>
              Cancel
            </Button>
          </div>
        </div>
      ) : null}
    </Card>
  );
}
