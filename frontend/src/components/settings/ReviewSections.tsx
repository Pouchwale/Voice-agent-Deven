"use client";

import { ClipboardCheck, GraduationCap, RotateCcw, ScrollText, TriangleAlert, Undo2 } from "lucide-react";
import Link from "next/link";
import { useMemo, useState } from "react";
import useSWR, { useSWRConfig } from "swr";
import { SOURCE_LABEL } from "@/components/review/labels";
import { ValueChange } from "@/components/review/ValueChange";
import { Chip } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Field, TextAreaField } from "@/components/ui/Input";
import { ConfirmDialog } from "@/components/ui/Modal";
import { Select, SelectField } from "@/components/ui/Select";
import { ErrorState } from "@/components/ui/States";
import { Skeleton } from "@/components/ui/Skeleton";
import { Switch } from "@/components/ui/Switch";
import { useToast } from "@/components/ui/Toast";
import { TypeConfirmDialog } from "@/components/ui/TypeConfirmDialog";
import { useLogPages } from "@/hooks/useLogPages";
import { ApiError, api, errorMessage, keys } from "@/lib/api";
import { formatShortDateTime, pluralize } from "@/lib/format";
import type {
  AgentSettings,
  ReviewEffort,
  ReviewMethod,
  ReviewModelChoice,
  SettingsChangeEntry,
  UndoConflict,
} from "@/lib/types";
import { LEARNED_RULES_MAX, type SectionProps } from "./model";
import { NumberField, SettingsSection } from "./SettingsSection";

// ---------------------------------------------------------------------------------------------- Learned rules

export function LearnedRulesSection({ form, set, errors }: SectionProps) {
  const lines = form.learned_rules.split("\n").filter((l) => l.trim()).length;
  return (
    <SettingsSection
      id="learned-rules"
      title="Learned rules"
      subtitle="Rules learned from reviews of your own calls. Approving a review suggestion adds its rule here; every call follows them."
      icon={<GraduationCap />}
      actions={
        <Link href="/review" className="text-[13px] font-medium text-primary hover:underline">
          Open Call review
        </Link>
      }
    >
      <TextAreaField
        id="learned_rules"
        label="Rules"
        value={form.learned_rules}
        onChange={(e) => set("learned_rules", e.target.value)}
        error={errors.learned_rules}
        rows={8}
        inputClassName="min-h-[160px] text-mixed"
        placeholder="- Keep the first pitch to one short sentence, then ask one question."
        aside={
          <span className="tabular">
            {form.learned_rules.length.toLocaleString("en-IN")} / {LEARNED_RULES_MAX.toLocaleString("en-IN")}
          </span>
        }
        hint={
          lines
            ? `${pluralize(lines, "rule")}. One rule per line; edit or delete any of them (every change can be undone under Change history).`
            : "Empty for now. Approve a suggestion on the Call review page, or write your own rules (one per line)."
        }
      />
    </SettingsSection>
  );
}

// ---------------------------------------------------------------------------------------------- Review agent

const EFFORTS: { value: ReviewEffort; label: string }[] = [
  { value: "none", label: "None: answers at once" },
  { value: "low", label: "Low" },
  { value: "medium", label: "Medium (what reviews did before)" },
  { value: "high", label: "High: most careful, costs most" },
];

/** A model that thinks before it answers (gpt-5 and later): the backend's ai_params.thinks(). */
function thinksFirst(model: string): boolean {
  return !/^(gpt-4|gpt-3\.5|chatgpt-)/.test(model.trim().toLowerCase());
}

function priceText(p: ReviewModelChoice["price"]): string {
  return p ? `$${p.input} in / $${p.output} out per million tokens` : "";
}

export function ReviewAgentSection({ form, set, errors }: SectionProps) {
  const { data: models } = useSWR<{ models: ReviewModelChoice[] }>(keys.reviewModels, { revalidateOnFocus: false });
  const { data: method } = useSWR<ReviewMethod>(keys.reviewMethod, { revalidateOnFocus: false });
  // Only models with a price are offered (roadmap F2), so what reviews cost can be limited
  const choices = useMemo(() => models?.models ?? [], [models]);
  const listed = choices.some((m) => m.id === form.review_model);
  const selected = choices.find((m) => m.id === form.review_model);
  const thinks = thinksFirst(form.review_model);
  const defaultRubric = method?.default_rubric ?? "";

  return (
    <SettingsSection
      id="review-agent"
      title="Review agent"
      subtitle="A second AI that reviews finished calls, finds where and why customers were lost (with quotes as proof) and suggests changes. Nothing changes until you approve it."
      icon={<ClipboardCheck />}
      actions={
        <Link href="/review" className="text-[13px] font-medium text-primary hover:underline">
          Open Call review
        </Link>
      }
    >
      <Switch
        checked={form.review_enabled}
        onChange={(v) => set("review_enabled", v)}
        label="Automatic reviews"
        description={`Reviews the calls by itself every ${Number.isFinite(form.review_every_calls) ? form.review_every_calls : "few"} calls. “Run review now” on the Call review page works either way.`}
      />

      <div className="grid gap-4 sm:grid-cols-2">
        <NumberField
          label="Review after every"
          value={form.review_every_calls}
          onChange={(v) => set("review_every_calls", v)}
          min={3}
          max={50}
          unit="calls"
          error={errors.review_every_calls}
          hint="Phone calls in which the customer spoke. Unanswered calls, voicemail and browser tests don't count."
        />
        <NumberField
          label="Proof needed"
          value={form.review_min_evidence}
          onChange={(v) => set("review_min_evidence", v)}
          min={1}
          max={5}
          unit="calls"
          error={errors.review_min_evidence}
          hint="A problem becomes a suggestion only when it is proven (quotes from the calls) in at least this many calls."
        />
      </div>

      <Switch
        checked={form.review_include_inbound}
        onChange={(v) => set("review_include_inbound", v)}
        label="Review inbound calls too"
        description="Outbound calls are always reviewed."
      />

      <Field
        label="Review model"
        htmlFor="review_model"
        error={errors.review_model}
        hint={
          selected?.available === false || (choices.length && !listed)
            ? undefined
            : "Used only for reviews (live calls keep their own model). Only models with a price are offered, so what reviews cost can be limited (AI spending, below)."
        }
      >
        <div className="grid gap-2 sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
          <Select
            id="review_model"
            aria-label="Review model"
            value={form.review_model}
            onChange={(v) => set("review_model", v)}
            options={[
              // the saved model, when it isn't offered (no price): shown so the page says so, never chosen anew
              ...(listed ? [] : [{ value: form.review_model, label: choices.length ? `${form.review_model} (no price)` : form.review_model }]),
              ...choices.map((m) => ({
                value: m.id,
                label: `${m.id}${m.available === false ? " (not on this OpenAI key)" : ""}`,
              })),
            ]}
          />
          <p className="self-center text-[13px] text-muted">
            {selected ? [selected.note, priceText(selected.price)].filter(Boolean).join(" · ") : ""}
          </p>
        </div>
        {choices.length && !listed ? (
          <p className="mt-2 flex items-start gap-1.5 text-[13px] font-medium text-fg">
            <TriangleAlert className="mt-0.5 size-3.5 shrink-0" aria-hidden />
            {form.review_model} has no price, so what its reviews cost can&apos;t be limited: no review starts until you choose a model from the list.
          </p>
        ) : null}
        {selected?.available === false ? (
          <p className="mt-2 flex items-start gap-1.5 text-[13px] font-medium text-fg">
            <TriangleAlert className="mt-0.5 size-3.5 shrink-0" aria-hidden />
            This OpenAI key can&apos;t use {selected.id} yet: reviews would fail. Pick another model or enable it in your OpenAI account.
          </p>
        ) : null}
      </Field>

      <SelectField
        label="Reasoning effort"
        value={form.review_reasoning_effort}
        onChange={(v) => set("review_reasoning_effort", v)}
        options={EFFORTS}
        disabled={!thinks}
        error={errors.review_reasoning_effort}
        hint={
          thinks
            ? "How much the model thinks before each verdict: more is more careful, slower and dearer (thinking is paid as answer tokens)."
            : "This model doesn't think before it answers: the setting is ignored."
        }
      />

      <TextAreaField
        id="review_rubric"
        label="How calls are judged"
        value={form.review_rubric}
        onChange={(e) => set("review_rubric", e.target.value)}
        error={errors.review_rubric}
        rows={14}
        inputClassName="min-h-[260px] font-mono !text-[13px]"
        hint="The review agent's rules: what counts as losing a customer because of the agent, which normal reasons never count, the mistake types and the proof it must give."
        aside={
          defaultRubric && form.review_rubric !== defaultRubric ? (
            <button
              type="button"
              onClick={() => set("review_rubric", defaultRubric)}
              className="inline-flex items-center gap-1 font-medium text-primary hover:underline [&_svg]:size-3"
            >
              <RotateCcw aria-hidden /> Restore default
            </button>
          ) : null
        }
      />
    </SettingsSection>
  );
}

// ---------------------------------------------------------------------------------------------- Change history

const PAGE = 15;

const HISTORY_SUBTITLE =
  "Every change to these settings, kept forever: who made it, when, and the old and new values (your saves, approved review suggestions, resets and undos). Undo puts the earlier values back.";

export function ChangeHistorySection({
  dirty,
  onApplied,
  filterKeys,
  undoKeys,
  undoElsewhere,
  title = "Change history",
  subtitle = HISTORY_SUBTITLE,
  emptyText = "No changes yet. Every change you save will be listed here.",
}: {
  dirty: boolean;
  onApplied: (settings: AgentSettings) => void;
  /** Only the changes that touched one of these settings (the Knowledge base page's own history). */
  filterKeys?: readonly string[];
  /** Undo is offered only for changes that touched these settings alone (others: undone where `undoElsewhere` says). */
  undoKeys?: readonly string[];
  undoElsewhere?: { label: string; href: string };
  title?: string;
  subtitle?: string;
  emptyText?: string;
}) {
  const toast = useToast();
  const { mutate: mutateGlobal } = useSWRConfig();
  // Kept forever: the newest entries arrive first, older ones are loaded as the list is opened further.
  const firstKey = filterKeys?.length ? keys.settingsHistoryFor(filterKeys) : keys.settingsHistory;
  const log = useLogPages<SettingsChangeEntry>(
    firstKey,
    (beforeId) => api.settings.history({ before_id: beforeId, limit: 50, keys: filterKeys }),
    { revalidateOnFocus: false },
  );
  const [shown, setShown] = useState(PAGE);
  const [busy, setBusy] = useState<number | null>(null);
  // The entry whose Undo is waiting for the "type CONFIRM" popup.
  const [asking, setAsking] = useState<SettingsChangeEntry | null>(null);
  const [conflict, setConflict] = useState<{ entry: SettingsChangeEntry; message: string; items: UndoConflict[] } | null>(null);
  const { items } = log;

  function askToUndo(entry: SettingsChangeEntry) {
    if (dirty) {
      toast({ tone: "info", title: "Save or discard your changes first", description: "Undo replaces settings, so unsaved edits would be lost." });
      return;
    }
    setAsking(entry);
  }

  async function undo(entry: SettingsChangeEntry, force = false) {
    setBusy(entry.id);
    try {
      const res = await api.settings.undo(entry.id, force);
      onApplied(res.settings);
      setConflict(null);
      log.patch(entry.id, { undone_by: "id" in res.change ? res.change.id : -1 });
      await Promise.all([
        log.mutate(),
        mutateGlobal(keys.settings, res.settings, { revalidate: false }),
        mutateGlobal(keys.isSettingsHistory), // the other page's history lists this undo too
      ]);
      const skipped = "skipped" in res.change && res.change.skipped?.length ? res.change.skipped : null;
      toast({
        tone: "success",
        title: "Undone",
        description: skipped
          ? `${entry.label}. ${skipped.join(", ")} no longer exists, so that part couldn't be put back.`
          : `${entry.label}. Changed your mind? Undo the undo below.`,
      });
    } catch (err) {
      const conflicts = err instanceof ApiError && err.status === 409 ? conflictsOf(err.data) : null;
      if (conflicts?.length && !force) {
        setConflict({ entry, message: errorMessage(err), items: conflicts });
      } else {
        toast({ tone: "error", title: "Couldn't undo", description: errorMessage(err) });
        void log.mutate();
      }
    } finally {
      setBusy(null);
      setAsking(null);
    }
  }

  async function showMore() {
    if (shown + PAGE > items.length && log.hasMore) {
      try {
        await log.loadOlder();
      } catch (err) {
        toast({ tone: "error", title: "Couldn't load older changes", description: errorMessage(err) });
        return;
      }
    }
    setShown((n) => n + PAGE);
  }

  return (
    <SettingsSection
      id="history"
      title={title}
      subtitle={subtitle}
      icon={<ScrollText />}
      actions={
        <Link href="/activity" className="text-[13px] font-medium text-primary hover:underline">
          Open Activity log
        </Link>
      }
    >
      {log.error && !items.length ? (
        <ErrorState error={log.error} onRetry={() => void log.mutate()} title="Couldn't load the change history" compact />
      ) : !log.loaded ? (
        <div className="space-y-2" role="status" aria-label="Loading the change history">
          {[0, 1, 2].map((i) => (
            <Skeleton key={i} className="h-14 rounded-lg" />
          ))}
        </div>
      ) : !items.length ? (
        <p className="rounded-lg border border-dashed border-line px-4 py-6 text-center text-sm text-muted">{emptyText}</p>
      ) : (
        <div>
          <ul className="divide-y divide-line rounded-lg border border-line">
            {items.slice(0, shown).map((entry) => (
              <HistoryRow
                key={entry.id}
                entry={entry}
                busy={busy === entry.id}
                disabled={busy !== null}
                onUndo={() => askToUndo(entry)}
                undoKeys={undoKeys}
                undoElsewhere={undoElsewhere}
              />
            ))}
          </ul>
          {log.total > shown ? (
            <div className="mt-3 flex justify-center">
              <Button variant="secondary" size="sm" onClick={() => void showMore()} loading={log.loadingOlder}>
                Show more ({log.total - shown})
              </Button>
            </div>
          ) : null}
        </div>
      )}

      <TypeConfirmDialog
        open={!!asking}
        onClose={() => setAsking(null)}
        onConfirm={() => asking && void undo(asking)}
        title="Undo this change?"
        confirmLabel="Undo"
        busy={busy !== null}
      >
        {asking ? (
          <>
            <p>The settings below go back to the values they had before this change:</p>
            <p className="text-mixed mt-1.5 font-medium break-words">{asking.label}</p>
            <p className="tabular mt-1 text-[13px] text-muted">
              {formatShortDateTime(asking.created_at)}
              {asking.actor ? ` · ${asking.actor}` : ""} · {pluralize((asking.changes ?? []).length, "setting")}
            </p>
          </>
        ) : null}
      </TypeConfirmDialog>

      <ConfirmDialog
        open={!!conflict}
        onClose={() => busy === null && setConflict(null)}
        onConfirm={() => conflict && void undo(conflict.entry, true)}
        title="Undo anyway?"
        body={
          conflict ? (
            <div className="space-y-3">
              <p>{conflict.message}</p>
              <ul className="space-y-2">
                {conflict.items.map((c) => (
                  <li key={c.key} className="rounded-lg border border-line p-2.5">
                    <p className="text-[13px] font-semibold">{c.label}</p>
                    <p className="mt-1 text-[12px] text-muted">Now → after the undo:</p>
                    <ValueChange before={c.now} after={c.restore} className="mt-1" />
                  </li>
                ))}
              </ul>
            </div>
          ) : null
        }
        confirmLabel="Undo anyway"
        busy={busy !== null}
      />
    </SettingsSection>
  );
}

function conflictsOf(data: unknown): UndoConflict[] | null {
  if (!data || typeof data !== "object" || !("conflicts" in data)) return null;
  const list = (data as { conflicts: unknown }).conflicts;
  return Array.isArray(list) ? (list as UndoConflict[]) : null;
}

function HistoryRow({
  entry,
  busy,
  disabled,
  onUndo,
  undoKeys,
  undoElsewhere,
}: {
  entry: SettingsChangeEntry;
  busy: boolean;
  disabled: boolean;
  onUndo: () => void;
  undoKeys?: readonly string[];
  undoElsewhere?: { label: string; href: string };
}) {
  const [open, setOpen] = useState(false);
  const undone = entry.undone_by !== null && entry.undone_by !== undefined;
  const changes = entry.changes ?? [];
  // false only for a change to the old single Knowledge base box (it no longer exists: nothing to put back)
  const undoable = entry.undoable !== false;
  // on a page that shows only some settings, a change that also touched others is undone where all of it is listed
  const mixed = !!undoKeys && changes.some((c) => !undoKeys.includes(c.key));
  const canUndo = !undone && changes.length > 0 && undoable && !mixed;
  return (
    <li className="px-3 py-3 sm:px-4">
      <div className="flex flex-wrap items-start gap-x-3 gap-y-2">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <Chip size="xs" color={entry.source === "review" ? "primary" : entry.source === "undo" ? "white" : "neutral"}>
              {SOURCE_LABEL[entry.source] ?? entry.source}
            </Chip>
            <span className="tabular text-[12px] text-muted">{formatShortDateTime(entry.created_at)}</span>
            {entry.actor ? <span className="text-mixed text-[12px] font-semibold break-words">{entry.actor}</span> : null}
            {undone ? (
              <Chip size="xs" color="white">
                Undone
              </Chip>
            ) : null}
          </div>
          <p className="text-mixed mt-1 text-sm font-medium break-words">{entry.label}</p>
          {changes.length ? (
            <button
              type="button"
              onClick={() => setOpen((o) => !o)}
              aria-expanded={open}
              className="mt-1 text-[12px] font-medium text-primary hover:underline"
            >
              {open ? "Hide details" : `What changed (${pluralize(changes.length, "setting")})`}
            </button>
          ) : null}
        </div>
        {canUndo ? (
          <Button variant="secondary" size="sm" icon={<Undo2 />} onClick={onUndo} loading={busy} disabled={disabled && !busy}>
            Undo
          </Button>
        ) : !undone && changes.length && !undoable ? (
          <span className="max-w-[16rem] text-right text-[12px] text-muted">
            Can&apos;t be undone: the single box it changed was split into sections.
          </span>
        ) : !undone && changes.length && mixed && undoElsewhere ? (
          <Link href={undoElsewhere.href} className="text-[12px] font-medium text-primary hover:underline">
            {undoElsewhere.label}
          </Link>
        ) : null}
      </div>
      {open ? (
        <ul className="mt-3 space-y-3">
          {changes.map((c) => (
            <li key={c.key} className="rounded-lg bg-canvas p-2.5">
              <p className="text-[12px] font-semibold text-subtle-fg">{c.label}</p>
              <ValueChange before={c.old} after={c.new} className="mt-1" />
            </li>
          ))}
        </ul>
      ) : null}
    </li>
  );
}
