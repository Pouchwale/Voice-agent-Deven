"use client";

import { Plus, Trophy } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";
import useSWR from "swr";
import { Chip, type ChipColor } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card, CardHeader } from "@/components/ui/Card";
import { Field, TextAreaField, TextInput } from "@/components/ui/Input";
import { Modal } from "@/components/ui/Modal";
import { SelectField } from "@/components/ui/Select";
import { Skeleton } from "@/components/ui/Skeleton";
import { ErrorState } from "@/components/ui/States";
import { useToast } from "@/components/ui/Toast";
import { getActorName, setActorName } from "@/lib/actor";
import { api, errorMessage, keys } from "@/lib/api";
import type { LeadOutcomes, OutcomeItem, OutcomeStage } from "@/lib/types";

/** Sales results (roadmap H-B): what really happened with this lead after the calls. The ledger only grows: a wrong
 *  result is corrected by a new one, never edited. */

export const STAGE_COLOR: Record<OutcomeStage, ChipColor> = {
  contacted: "white",
  interested: "neutral",
  quote_sent: "primary",
  sample_sent: "primary",
  won: "brand",
  lost: "dark",
  withdrawn: "white",
};

export function rupees(value: number | null | undefined): string | null {
  return value === null || value === undefined ? null : `₹${value.toLocaleString("en-IN")}`;
}

/** "2026-12-04" -> "04/12/2026" (day first, as the team writes it). */
export function dayFirst(isoDay: string): string {
  const [y, m, d] = isoDay.split("-");
  return `${d}/${m}/${y}`;
}

function todayIst(): string {
  return new Date().toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" }); // YYYY-MM-DD
}

export function SalesResultCard({ leadId }: { leadId: number }) {
  const { data, error, isLoading, mutate } = useSWR<LeadOutcomes>(keys.leadOutcomes(leadId));
  const [form, setForm] = useState<{ corrects: OutcomeItem | null } | null>(null);
  const current = data?.current ?? null;

  return (
    <Card data-anim>
      <CardHeader
        title="Sales result"
        subtitle="What really happened after the calls: entered by the team, never changed (a correction is a new entry)."
        icon={<Trophy className="mt-0.5 size-5 text-muted" aria-hidden />}
        actions={
          <Button size="sm" icon={<Plus />} onClick={() => setForm({ corrects: null })}>
            Record result
          </Button>
        }
      />
      {error && !data ? (
        <ErrorState error={error} onRetry={() => void mutate()} title="Couldn't load the sales results" compact />
      ) : isLoading || !data ? (
        <Skeleton className="h-16 rounded-lg" />
      ) : !data.items.length ? (
        <p className="rounded-lg border border-dashed border-line px-4 py-5 text-center text-sm text-muted">
          No result yet. Record what happened (a quote, a sample, an order, or why it was lost) so the team can see
          which calls lead to sales.
        </p>
      ) : (
        <div className="space-y-3">
          {current ? (
            <div className="flex flex-wrap items-center gap-2 rounded-lg bg-canvas px-3 py-2.5">
              <Chip color={STAGE_COLOR[current.stage]}>{current.label}</Chip>
              {rupees(current.value_inr) ? <span className="tabular font-semibold">{rupees(current.value_inr)}</span> : null}
              <span className="tabular text-[13px] text-muted">
                {dayFirst(current.happened_on)} · by {current.entered_by}
              </span>
            </div>
          ) : null}
          <ul className="divide-y divide-line rounded-lg border border-line">
            {data.items.map((item) => (
              <li key={item.id} className="flex flex-wrap items-start gap-x-3 gap-y-1.5 px-3 py-2.5">
                <div className={item.corrected ? "min-w-0 flex-1 text-muted line-through" : "min-w-0 flex-1"}>
                  <div className="flex flex-wrap items-center gap-2">
                    <Chip size="xs" color={STAGE_COLOR[item.stage]}>
                      {item.label}
                    </Chip>
                    <span className="tabular text-[13px] font-medium">{dayFirst(item.happened_on)}</span>
                    {rupees(item.value_inr) ? <span className="tabular text-[13px]">{rupees(item.value_inr)}</span> : null}
                    {item.corrected ? <span className="text-[12px] no-underline">Corrected</span> : null}
                  </div>
                  {item.lost_reason || item.note ? (
                    <p className="text-mixed mt-1 text-[13px] break-words">
                      {[item.lost_reason ? `Why lost: ${item.lost_reason}` : null, item.note].filter(Boolean).join(" · ")}
                    </p>
                  ) : null}
                  <p className="mt-1 text-[12px] text-muted">
                    by {item.entered_by}
                    {item.source === "import" ? " (from a sheet)" : ""}
                    {item.call ? (
                      <>
                        {" · after "}
                        <Link href={`/calls/${item.call.uuid}`} className="font-medium text-primary hover:underline">
                          this call
                        </Link>
                        {item.call.release ? ` (release ${item.call.release}, settings #${item.call.settings_rev})` : ""}
                      </>
                    ) : null}
                  </p>
                </div>
                {!item.corrected && item.stage !== "withdrawn" ? (
                  <Button size="sm" variant="secondary" onClick={() => setForm({ corrects: item })}>
                    Correct
                  </Button>
                ) : null}
              </li>
            ))}
          </ul>
        </div>
      )}
      <OutcomeFormModal
        open={!!form}
        leadId={leadId}
        corrects={form?.corrects ?? null}
        stages={data?.stages ?? []}
        onClose={() => setForm(null)}
        onSaved={(next) => {
          void mutate(next, { revalidate: false });
          setForm(null);
        }}
      />
    </Card>
  );
}

function OutcomeFormModal({
  open,
  leadId,
  corrects,
  stages,
  onClose,
  onSaved,
}: {
  open: boolean;
  leadId: number;
  corrects: OutcomeItem | null;
  stages: { value: OutcomeStage; label: string }[];
  onClose: () => void;
  onSaved: (next: LeadOutcomes) => void;
}) {
  const toast = useToast();
  const [stage, setStage] = useState<OutcomeStage>("contacted");
  const [day, setDay] = useState(todayIst());
  const [value, setValue] = useState("");
  const [reason, setReason] = useState("");
  const [note, setNote] = useState("");
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setStage(corrects ? corrects.stage : "contacted");
    setDay(corrects ? corrects.happened_on : todayIst());
    setValue(corrects?.value_inr !== null && corrects?.value_inr !== undefined ? String(corrects.value_inr) : "");
    setReason(corrects?.lost_reason ?? "");
    setNote(corrects?.note ?? "");
    setName(getActorName()); // shown, never sent unseen: the person checks it (another person may have used this computer)
    setError(null);
  }, [open, corrects]);

  const options = [
    ...stages.map((s) => ({ value: s.value, label: s.label })),
    ...(corrects ? [{ value: "withdrawn" as OutcomeStage, label: "Withdrawn: it was entered by mistake" }] : []),
  ];

  async function save() {
    setBusy(true);
    setError(null);
    try {
      const next = await api.outcomes.add(leadId, {
        stage,
        happened_on: day,
        value_inr: value.trim() ? value.trim() : null,
        lost_reason: stage === "lost" ? reason.trim() || null : null,
        note: note.trim() || null,
        entered_by: name,
        corrects_id: corrects?.id ?? null,
      });
      setActorName(name);
      toast({ tone: "success", title: corrects ? "Result corrected" : "Result recorded" });
      onSaved(next);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      open={open}
      onClose={() => !busy && onClose()}
      title={corrects ? "Correct a sales result" : "Record a sales result"}
      description={
        corrects
          ? `The entry of ${dayFirst(corrects.happened_on)} (${corrects.label}) stays in the list, marked as corrected.`
          : "What happened with this lead: the stage it reached, the day, and the value of a quote or an order."
      }
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button variant="primary" onClick={() => void save()} loading={busy}>
            {corrects ? "Save correction" : "Save result"}
          </Button>
        </>
      }
    >
      <div className="grid gap-4 sm:grid-cols-2">
        <SelectField label="Stage" value={stage} onChange={(v) => setStage(v)} options={options} />
        <Field label="Day it happened" htmlFor="outcome-day">
          <TextInput id="outcome-day" type="date" value={day} max={todayIst()} onChange={(e) => setDay(e.target.value)} />
        </Field>
        <Field label="Value (₹)" htmlFor="outcome-value" hint="A quote or an order. Optional.">
          <TextInput
            id="outcome-value"
            inputMode="numeric"
            value={value}
            onChange={(e) => setValue(e.target.value)}
            placeholder="45000"
          />
        </Field>
        {stage === "lost" ? (
          <Field label="Why it was lost" htmlFor="outcome-reason">
            <TextInput
              id="outcome-reason"
              value={reason}
              maxLength={200}
              onChange={(e) => setReason(e.target.value)}
              placeholder="Price too high"
            />
          </Field>
        ) : null}
      </div>
      <TextAreaField
        id="outcome-note"
        label="Note"
        value={note}
        maxLength={1000}
        rows={3}
        onChange={(e) => setNote(e.target.value)}
        className="mt-4"
      />
      <Field label="Recorded by" htmlFor="outcome-by" hint="Your name: every result says who entered it." className="mt-4">
        <TextInput id="outcome-by" value={name} maxLength={60} onChange={(e) => setName(e.target.value)} />
      </Field>
      {error ? (
        <p className="mt-4 rounded-lg border border-line bg-subtle px-3 py-2 text-sm font-medium" role="alert">
          {error}
        </p>
      ) : null}
    </Modal>
  );
}
