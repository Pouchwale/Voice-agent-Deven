"use client";

import { ArrowLeft } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import useSWR from "swr";
import { Chip } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card, CardHeader } from "@/components/ui/Card";
import { TextInput } from "@/components/ui/Input";
import { PageHeader } from "@/components/ui/PageHeader";
import { Select } from "@/components/ui/Select";
import { useToast } from "@/components/ui/Toast";
import { cleanActorName, getActorName, setActorName } from "@/lib/actor";
import { api, errorMessage, keys } from "@/lib/api";
import { formatShortDateTime, pluralize } from "@/lib/format";
import type {
  ReviewModelChoice,
  ValidationEstimate,
  ValidationLabelling,
  ValidationReport,
  ValidationRunRole,
  ValidationSetSummary,
} from "@/lib/types";
import { categoryLabel } from "./labels";

const ROLE_LABEL: Record<ValidationRunRole, string> = {
  primary: "Main run",
  retest: "Same model again (test-retest)",
  second: "Blind second model",
};

/** Roadmap F4: is the review agent right? A frozen set, blind labels from two people, the reviewer's runs and the
 *  numbers. Nothing here changes the agent; runs are paid and start only after their estimate is confirmed. */
export function ValidationView() {
  const toast = useToast();
  const sets = useSWR<ValidationSetSummary[]>(keys.validationSets);
  const [name, setName] = useState(() => getActorName());
  const [setId, setSetId] = useState<number | null>(null);
  const [mode, setMode] = useState<"report" | "label">("report");
  const [creating, setCreating] = useState(false);
  const who = cleanActorName(name);
  const current = setId ?? sets.data?.[0]?.id ?? null;

  async function createSet() {
    if (who.length < 2) {
      toast({ tone: "error", title: "Type your name first" });
      return;
    }
    setCreating(true);
    try {
      const s = await api.review.createValidationSet(`Set of ${new Date().toLocaleDateString()}`, who, 30);
      toast({ tone: "success", title: "Set frozen", description: `${pluralize(s.items, "transcript")}, shuffled.` });
      setSetId(s.id);
      await sets.mutate();
    } catch (err) {
      toast({ tone: "error", title: "Couldn't freeze a set", description: errorMessage(err) });
    } finally {
      setCreating(false);
    }
  }

  return (
    <div className="space-y-6">
      <PageHeader
        title="Is the review agent right?"
        description="A frozen set of rehearsal calls, 20 transcripts with one planted mistake each and 10 clean ones. Two people label every agent reply without seeing the reviewer's findings; the reviewer judges the same set; the numbers show how often it is right. Nothing here changes the agent."
        actions={
          <Link href="/review" className="inline-flex items-center gap-1 text-[13px] font-medium text-primary hover:underline [&_svg]:size-3.5">
            <ArrowLeft aria-hidden /> Call review
          </Link>
        }
      />
      <Card>
        <div className="flex flex-wrap items-end gap-3">
          <label className="flex flex-col gap-1 text-[12px] text-muted">
            Your name
            <TextInput value={name} onChange={(e) => setName(e.target.value)} onBlur={() => name.trim() && setActorName(name)} maxLength={60} placeholder="Name" />
          </label>
          {sets.data?.length ? (
            <label className="flex flex-col gap-1 text-[12px] text-muted">
              Set
              <Select<string>
                value={String(current ?? "")}
                onChange={(v) => setSetId(Number(v))}
                options={sets.data.map((s) => ({ value: String(s.id), label: `#${s.id} ${s.name} (${s.items})` }))}
              />
            </label>
          ) : null}
          <Button variant="secondary" loading={creating} onClick={() => void createSet()}>
            Freeze a new set
          </Button>
          {current ? (
            <div className="ml-auto flex gap-2">
              <Button variant={mode === "report" ? "primary" : "ghost"} onClick={() => setMode("report")}>
                Numbers
              </Button>
              <Button variant={mode === "label" ? "primary" : "ghost"} onClick={() => setMode("label")}>
                Label
              </Button>
            </div>
          ) : null}
        </div>
      </Card>
      {current && mode === "label" ? <Labelling setId={current} who={who} /> : null}
      {current && mode === "report" ? <Numbers setId={current} who={who} /> : null}
    </div>
  );
}

function Labelling({ setId, who }: { setId: number; who: string }) {
  const toast = useToast();
  const { data, mutate } = useSWR<ValidationLabelling>(who.length >= 2 ? keys.validationLabelling(setId, who) : null);
  const [index, setIndex] = useState(0);
  const [draft, setDraft] = useState<Record<string, string[]>>({});
  const [saving, setSaving] = useState(false);
  if (who.length < 2) return <Card>Type your name above to label.</Card>;
  if (!data) return null;
  const item = data.items[Math.min(index, data.items.length - 1)];
  const done = data.items.filter((i) => i.labels).length;
  const labels = { ...(item.labels ?? {}), ...draft };
  const agents = item.turns.filter((t) => t.role === "agent").map((t) => t.id);

  function toggle(turn: string, cat: string) {
    const now = labels[turn] ?? [];
    setDraft({ ...labels, [turn]: now.includes(cat) ? now.filter((c) => c !== cat) : [...now, cat] });
  }

  async function save() {
    setSaving(true);
    try {
      await api.review.saveValidationLabel(item.id, who, Object.fromEntries(agents.map((t) => [t, labels[t] ?? []])));
      setDraft({});
      await mutate();
      setIndex((i) => Math.min(i + 1, data!.items.length - 1));
    } catch (err) {
      toast({ tone: "error", title: "Couldn't save", description: errorMessage(err) });
    } finally {
      setSaving(false);
    }
  }

  return (
    <Card>
      <CardHeader
        title={`Transcript ${item.position} of ${data.items.length}`}
        subtitle={`${done} labelled by ${who}. For every agent reply, tick the mistakes you see; leave it empty when the reply is fine. You never see the reviewer's findings or anyone else's labels.`}
      />
      <ol className="space-y-2">
        {item.turns.map((t) => (
          <li key={t.id} className={t.role === "agent" ? "rounded-lg bg-canvas p-2.5" : "px-2.5"}>
            <p className="text-mixed text-[13px]">
              <span className="mr-2 text-[12px] text-muted">
                {t.id} {t.role === "agent" ? "Agent" : "Customer"}
              </span>
              {t.text}
            </p>
            {t.role === "agent" ? (
              <div className="mt-1.5 flex flex-wrap gap-1">
                {data.categories.map((c) => {
                  const on = (labels[t.id] ?? []).includes(c);
                  return (
                    <button
                      key={c}
                      type="button"
                      aria-pressed={on}
                      onClick={() => toggle(t.id, c)}
                      className={`rounded-full border px-2 py-0.5 text-[11px] ${on ? "border-primary bg-primary text-white" : "border-line text-subtle-fg"}`}
                    >
                      {categoryLabel(c)}
                    </button>
                  );
                })}
              </div>
            ) : null}
          </li>
        ))}
      </ol>
      <div className="mt-3 flex flex-wrap gap-2">
        <Button variant="ghost" disabled={index === 0} onClick={() => { setDraft({}); setIndex((i) => i - 1); }}>
          Previous
        </Button>
        <Button variant="primary" loading={saving} onClick={() => void save()}>
          Save and next
        </Button>
        <Button
          variant="ghost"
          disabled={index >= data.items.length - 1}
          onClick={() => { setDraft({}); setIndex((i) => i + 1); }}
        >
          Skip
        </Button>
      </div>
    </Card>
  );
}

function pct(v: number | null | undefined) {
  return v === null || v === undefined ? "–" : `${Math.round(v * 100)}%`;
}

function Numbers({ setId, who }: { setId: number; who: string }) {
  const toast = useToast();
  const [bar, setBar] = useState<"0.9" | "0.8">("0.9");
  const { data, mutate } = useSWR<ValidationReport>(keys.validationReport(setId, Number(bar)), { refreshInterval: 5000 });
  const models = useSWR<{ models: ReviewModelChoice[] }>(keys.reviewModels, { revalidateOnFocus: false });
  const [model, setModel] = useState("gpt-5.5");
  const [role, setRole] = useState<ValidationRunRole>("primary");
  const estimate = useSWR<ValidationEstimate>(keys.validationEstimate(setId, model));
  const [confirm, setConfirm] = useState(false);
  const [starting, setStarting] = useState(false);
  if (!data) return null;
  const main = data.runs.find((r) => r.role === "primary");
  const c = data.checks;

  async function start() {
    setStarting(true);
    try {
      await api.review.startValidationRun(setId, model, role, who);
      toast({ tone: "success", title: "Run started", description: `${ROLE_LABEL[role]} with ${model}.` });
      setConfirm(false);
      await mutate();
    } catch (err) {
      toast({ tone: "error", title: "Couldn't start", description: errorMessage(err) });
    } finally {
      setStarting(false);
    }
  }

  const rows: [string, string, boolean | null][] = c
    ? [
        ["Two people agree (kappa ≥ 0.6)", c.kappa.value === null ? "not labelled yet" : String(c.kappa.value), c.kappa.ok],
        [`Precision ≥ ${c.precision_bar}`, pct(c.precision.value as number | null), c.precision.ok],
        ["Recall ≥ 0.8", pct(c.recall.value as number | null), c.recall.ok],
        ["Planted mistakes found (18 of 20)", String(c.planted_found.value), c.planted_found.ok],
        ["Serious findings on clean calls (0)", String(c.serious_on_clean.value), c.serious_on_clean.ok],
        ["Same model twice (kappa)", c.test_retest.value === null ? "no re-run yet" : String(c.test_retest.value), null],
      ]
    : [];

  return (
    <>
      <Card>
        <CardHeader
          title="The numbers"
          subtitle={`${data.items.total} transcripts: ${data.items.call} calls, ${data.items.planted} planted, ${data.items.clean} clean. Labelled: ${
            Object.entries(data.labelled).map(([n, k]) => `${n} ${k}`).join(", ") || "nobody yet"
          }.`}
        />
        <div className="mb-3 flex items-center gap-2 text-[12px] text-muted">
          Precision bar (decision 11)
          <Select<"0.9" | "0.8"> value={bar} onChange={setBar} options={[{ value: "0.9", label: "0.9" }, { value: "0.8", label: "0.8" }]} />
        </div>
        {c ? (
          <>
            {!c.enough_data ? (
              <p className="mb-2 text-[13px] text-subtle-fg" role="note">
                Not enough labelled data yet: no check is shown as passed until there is.
              </p>
            ) : null}
            <table className="w-full text-[13px]">
              <tbody>
                {rows.map(([label, value, ok]) => (
                  <tr key={label} className="border-b border-line">
                    <td className="py-1.5">{label}</td>
                    <td className="py-1.5 text-right font-medium">{value}</td>
                    <td className="w-24 py-1.5 text-right">
                      {ok === null ? <Chip size="xs">open</Chip> : <Chip size="xs" color={ok ? "primary" : "danger"}>{ok ? "met" : "not met"}</Chip>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            {main ? (
              <details className="mt-3 text-[13px]">
                <summary className="cursor-pointer font-medium">Per mistake (main run, {main.model})</summary>
                <table className="mt-2 w-full">
                  <tbody>
                    {Object.entries(main.scores).map(([cat, s]) => (
                      <tr key={cat} className="border-b border-line">
                        <td className="py-1">{cat === "all" ? "All" : categoryLabel(cat)}</td>
                        <td className="py-1 text-right">
                          precision {pct(s.precision)}
                          {s.precision_range ? ` (${pct(s.precision_range[0])}–${pct(s.precision_range[1])})` : ""}
                        </td>
                        <td className="py-1 text-right">
                          recall {pct(s.recall)}
                          {s.recall_range ? ` (${pct(s.recall_range[0])}–${pct(s.recall_range[1])})` : ""}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </details>
            ) : null}
          </>
        ) : (
          <p className="text-[13px] text-subtle-fg">No finished run yet. The reviewer judges the set when someone starts a run below.</p>
        )}
      </Card>
      <Card>
        <CardHeader title="Run the reviewer on this set" subtitle="Paid: each transcript is one request to the review model, within the review spending limits." />
        <div className="flex flex-wrap items-end gap-3">
          <Select<string>
            aria-label="Model"
            value={model}
            onChange={(v) => { setModel(v); setConfirm(false); }}
            options={(models.data?.models ?? [{ id: "gpt-5.5" } as ReviewModelChoice]).map((m) => ({ value: m.id, label: m.id }))}
          />
          <Select<ValidationRunRole>
            aria-label="Kind of run"
            value={role}
            onChange={(v) => setRole(v)}
            options={(Object.keys(ROLE_LABEL) as ValidationRunRole[]).map((r) => ({ value: r, label: ROLE_LABEL[r] }))}
          />
          {estimate.data ? (
            <label className="flex items-center gap-2 text-[13px]">
              <input type="checkbox" checked={confirm} onChange={(e) => setConfirm(e.target.checked)} />
              {`${estimate.data.requests} requests, about ${Math.round(estimate.data.tokens / 1000)}K tokens, at most ${
                estimate.data.usd === null ? "price not set" : `$${estimate.data.usd.toFixed(2)}`
              }: I agree to this cost`}
            </label>
          ) : null}
          <Button variant="primary" disabled={!confirm || who.length < 2} loading={starting} onClick={() => void start()}>
            Start
          </Button>
        </div>
        {data.all_runs.length ? (
          <ul className="mt-3 divide-y divide-line text-[13px]">
            {data.all_runs.map((r) => (
              <li key={r.id} className="flex flex-wrap gap-3 py-1.5">
                <span className="font-medium">#{r.id}</span>
                <span>{ROLE_LABEL[r.role]}</span>
                <span>{r.model}</span>
                <Chip size="xs" color={r.status === "failed" ? "danger" : "neutral"}>{r.status}</Chip>
                <span className="text-muted">{formatShortDateTime(r.created_at)}</span>
                {r.error ? <span className="text-mixed w-full text-[12px] text-muted">{r.error}</span> : null}
              </li>
            ))}
          </ul>
        ) : null}
      </Card>
    </>
  );
}
