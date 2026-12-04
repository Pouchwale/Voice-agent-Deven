"use client";

import { Download, FileSpreadsheet } from "lucide-react";
import { useEffect, useState } from "react";
import { useSWRConfig } from "swr";
import { Chip } from "@/components/ui/Badge";
import { Button, ButtonLink } from "@/components/ui/Button";
import { Field, TextInput } from "@/components/ui/Input";
import { Modal } from "@/components/ui/Modal";
import { useToast } from "@/components/ui/Toast";
import { getActorName, setActorName } from "@/lib/actor";
import { api, errorMessage } from "@/lib/api";
import { formatNumber } from "@/lib/format";
import type { OutcomeImportPlan } from "@/lib/types";
import { dayFirst, rupees } from "./SalesResultCard";

const SHOWN = 200;

/** A sheet of sales results (roadmap H-B): checked first, then added all or nothing. It never creates leads, and
 *  rows added before are never added twice, so the same sheet can be imported again safely. */
export function OutcomeImportModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const toast = useToast();
  const { mutate } = useSWRConfig();
  const [file, setFile] = useState<File | null>(null);
  const [name, setName] = useState("");
  const [plan, setPlan] = useState<OutcomeImportPlan | null>(null);
  const [busy, setBusy] = useState<"check" | "add" | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (open) setName(getActorName()); // shown, and checked by the person before anything is added
  }, [open]);

  function reset() {
    setFile(null);
    setPlan(null);
    setError(null);
    setName(getActorName());
  }

  function close() {
    if (busy) return;
    reset();
    onClose();
  }

  async function check(f: File) {
    setBusy("check");
    setError(null);
    setPlan(null);
    try {
      setPlan(await api.outcomes.preview(f, name));
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  async function add() {
    if (!file) return;
    setBusy("add");
    setError(null);
    try {
      const done = await api.outcomes.import(file, name);
      if (name.trim()) setActorName(name);
      await mutate((key) => typeof key === "string" && key.includes("/outcomes"));
      toast({
        tone: "success",
        title: done.added ? `Added ${formatNumber(done.added ?? 0)} sales results` : "Nothing new to add",
        description: done.counts.already ? `${formatNumber(done.counts.already)} were already in.` : undefined,
      });
      reset();
      onClose();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  }

  const rows = plan ? [...plan.rows].sort((a, b) => Number(b.status === "error") - Number(a.status === "error")) : [];
  const canAdd = !!plan && plan.counts.error === 0 && plan.counts.new > 0 && !!file;

  return (
    <Modal
      open={open}
      onClose={close}
      size="xl"
      title="Import sales results"
      description="A CSV with the columns phone, stage and date (day first), and optionally value, lost reason, note and by. It is checked first; nothing is added until you confirm, and then all of it or nothing."
      footer={
        <>
          <ButtonLink href={api.outcomes.templateUrl()} download icon={<Download />} variant="secondary">
            Template
          </ButtonLink>
          <Button variant="secondary" onClick={close} disabled={!!busy}>
            Cancel
          </Button>
          <Button variant="primary" onClick={() => void add()} loading={busy === "add"} disabled={!canAdd}>
            {plan && plan.counts.new ? `Add ${formatNumber(plan.counts.new)} results` : "Add results"}
          </Button>
        </>
      }
    >
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Sheet (.csv)" htmlFor="outcome-sheet">
          <input
            id="outcome-sheet"
            type="file"
            accept=".csv,text/csv"
            className="field py-1.5"
            onChange={(e) => {
              const f = e.target.files?.[0] ?? null;
              setFile(f);
              if (f) void check(f);
            }}
          />
        </Field>
        <Field label="Recorded by" htmlFor="outcome-import-by" hint="Your name, for rows without their own 'by'.">
          <TextInput id="outcome-import-by" value={name} maxLength={60} onChange={(e) => setName(e.target.value)} />
        </Field>
      </div>
      {busy === "check" ? <p className="mt-4 text-sm text-muted">Checking the sheet…</p> : null}
      {error ? (
        <p className="mt-4 rounded-lg border border-line bg-subtle px-3 py-2 text-sm font-medium" role="alert">
          {error}
        </p>
      ) : null}
      {plan ? (
        <div className="mt-4 space-y-3">
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <FileSpreadsheet className="size-4 text-muted" aria-hidden />
            <Chip color="primary">{formatNumber(plan.counts.new)} new</Chip>
            <Chip color="white">{formatNumber(plan.counts.already)} already in</Chip>
            <Chip color={plan.counts.error ? "danger" : "white"}>{formatNumber(plan.counts.error)} with problems</Chip>
            {plan.counts.error ? (
              <span className="text-[13px] text-muted">Fix those rows in the sheet and choose it again: nothing is added while one has a problem.</span>
            ) : null}
          </div>
          <div className="max-h-80 overflow-auto rounded-lg border border-line">
            <table className="w-full text-left text-[13px]">
              <thead className="sticky top-0 bg-subtle text-muted">
                <tr>
                  <th className="px-2 py-1.5 font-medium">Row</th>
                  <th className="px-2 py-1.5 font-medium">Lead</th>
                  <th className="px-2 py-1.5 font-medium">Stage</th>
                  <th className="px-2 py-1.5 font-medium">Day</th>
                  <th className="px-2 py-1.5 font-medium">Value</th>
                  <th className="px-2 py-1.5 font-medium">Check</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {rows.slice(0, SHOWN).map((r) => (
                  <tr key={r.line} className="align-top">
                    <td className="tabular px-2 py-1.5">{r.line}</td>
                    <td className="text-mixed px-2 py-1.5">{r.lead ?? r.phone}</td>
                    <td className="px-2 py-1.5">{r.stage_label ?? r.stage}</td>
                    <td className="tabular px-2 py-1.5">{r.happened_on ? dayFirst(r.happened_on) : r.date}</td>
                    <td className="tabular px-2 py-1.5">{rupees(r.value_inr) ?? "—"}</td>
                    <td className="px-2 py-1.5">
                      {r.status === "error" ? (
                        <span className="font-medium">{r.problems.join("; ")}</span>
                      ) : r.status === "already" ? (
                        <span className="text-muted">Already in</span>
                      ) : (
                        <span>New{r.warnings.length ? ` · ${r.warnings.join("; ")}` : ""}</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {rows.length > SHOWN ? (
            <p className="text-[12px] text-muted">Showing {SHOWN} of {formatNumber(rows.length)} rows (problems first).</p>
          ) : null}
        </div>
      ) : null}
    </Modal>
  );
}
