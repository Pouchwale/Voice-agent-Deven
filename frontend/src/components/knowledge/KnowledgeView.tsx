"use client";

import {
  Ban,
  Boxes,
  Building2,
  ClipboardList,
  Flame,
  Gift,
  Info,
  NotebookPen,
  Package,
  Palette,
  PhoneCall,
  Save,
  ScrollText,
  Send,
  ShieldCheck,
  Truck,
  type LucideIcon,
} from "lucide-react";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import useSWR, { useSWRConfig } from "swr";
import { ChangeHistorySection } from "@/components/settings/ReviewSections";
import { SectionNav, type NavItem } from "@/components/settings/SectionNav";
import { SettingsSection } from "@/components/settings/SettingsSection";
import { Chip, type ChipColor } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { TextAreaField } from "@/components/ui/Input";
import { ConfirmDialog } from "@/components/ui/Modal";
import { PageHeader } from "@/components/ui/PageHeader";
import { Skeleton } from "@/components/ui/Skeleton";
import { ErrorState } from "@/components/ui/States";
import { useToast } from "@/components/ui/Toast";
import { TypeConfirmDialog } from "@/components/ui/TypeConfirmDialog";
import { useEntrance } from "@/hooks/useEntrance";
import { api, errorMessage, keys } from "@/lib/api";
import { cn } from "@/lib/cn";
import { formatNumber, pluralize } from "@/lib/format";
import { HEER_SOFT_MAX, isKnowledgeKey, KNOWLEDGE_KEYS, OLD_KNOWLEDGE_KEY, SECTION_MAX, type KnowledgeKey } from "@/lib/knowledge";
import type { CodeRuleOff, AgentSettings, KnowledgeSection } from "@/lib/types";

type KbForm = Record<KnowledgeKey, string>;
type Audience = KnowledgeSection["audience"];

const ICONS: Record<KnowledgeKey, LucideIcon> = {
  kb_company: Building2,
  kb_products: Package,
  kb_product_details: ClipboardList,
  kb_moq_orders: Boxes,
  kb_delivery: Truck,
  kb_sample_kit: Gift,
  kb_design: Palette,
  kb_next_steps: Send,
  objection_handling: ShieldCheck,
  kb_boundaries: Ban,
  interest_rules: Flame,
  kb_calling_rules: PhoneCall,
  kb_team_notes: NotebookPen,
};

const AUDIENCE: Record<Audience, { group: string; badge: string; color: ChipColor; field: string; empty: string }> = {
  heer: {
    group: "Tara reads on every call",
    badge: "Tara reads this",
    color: "primary",
    field: "What Tara knows",
    empty: "Empty: Tara says our expert will cover this.",
  },
  scoring: {
    group: "After-call lead scoring",
    badge: "Lead scoring only",
    color: "neutral",
    field: "How calls are scored",
    empty: "Empty: calls can't be scored hot, warm or cold.",
  },
  team: {
    group: "Team only (no AI reads it)",
    badge: "No AI reads this",
    color: "white",
    field: "Team reference",
    empty: "Nothing written yet.",
  },
};

/** Changes on this page may be undone here only when they touched the Knowledge base alone. */
const HISTORY_KEYS: readonly string[] = [...KNOWLEDGE_KEYS, OLD_KNOWLEDGE_KEY];

function pick(s: AgentSettings): KbForm {
  const out = {} as KbForm;
  for (const k of KNOWLEDGE_KEYS) {
    const v = (s as unknown as Record<string, unknown>)[k];
    out[k] = typeof v === "string" ? v : "";
  }
  return out;
}

function changedKeys(next: KbForm, base: KbForm): KnowledgeKey[] {
  return KNOWLEDGE_KEYS.filter((k) => next[k] !== base[k]);
}

function rowsFor(text: string): number {
  const lines = text.split("\n").length + Math.ceil(text.length / 110);
  return Math.min(18, Math.max(5, lines));
}

function PageSkeleton() {
  return (
    <div className="space-y-6" role="status" aria-label="Loading the knowledge base">
      {[0, 1, 2].map((i) => (
        <div key={i} className="rounded-xl border border-line bg-white p-6">
          <div className="mb-5 flex items-center gap-3">
            <Skeleton className="size-11 rounded-full" />
            <Skeleton className="h-6 w-48" />
          </div>
          <Skeleton className="h-32 rounded-lg" />
        </div>
      ))}
    </div>
  );
}

export function KnowledgeView() {
  const toast = useToast();
  const router = useRouter();
  const { mutate: mutateGlobal } = useSWRConfig();
  const { data, error, mutate } = useSWR<AgentSettings>(keys.settings, { revalidateOnFocus: false });
  const { data: allSections, error: sectionsError, mutate: retrySections } = useSWR<KnowledgeSection[]>(keys.knowledgeSections, {
    revalidateOnFocus: false,
  });
  // A section this page doesn't know yet (the backend was updated first) has no text here: it would crash the page.
  const sections = useMemo(() => allSections?.filter((s) => isKnowledgeKey(s.key)), [allSections]);
  // What is saved (base) and what is typed (form) live in ONE state, so fresh server data and an edit can never overwrite
  // each other, whatever order they arrive in: with two states, an edit typed just after an undo was lost.
  const [kb, setKb] = useState<{ base: KbForm; form: KbForm } | null>(null);
  const base = kb?.base ?? null;
  const form = kb?.form ?? null;
  const [saving, setSaving] = useState(false);
  // The "type CONFIRM" popup of a save is open.
  const [confirmSave, setConfirmSave] = useState(false);
  // The code rules this save would switch off (asked from the server when the popup opens; phase 3)
  const [wouldSwitchOff, setWouldSwitchOff] = useState<CodeRuleOff[]>([]);
  // An in-app link was clicked with unsaved edits: where it leads, until the person decides.
  const [leaveTo, setLeaveTo] = useState<string | null>(null);

  const changed = useMemo(() => (form && base ? changedKeys(form, base) : []), [form, base]);
  const dirty = changed.length > 0;
  const errors = useMemo(() => {
    const e: Partial<Record<KnowledgeKey, string>> = {};
    if (!form) return e;
    for (const k of KNOWLEDGE_KEYS) {
      if (form[k].length > SECTION_MAX) {
        e[k] = `Keep it under ${formatNumber(SECTION_MAX)} characters (now ${formatNumber(form[k].length)}).`;
      }
    }
    return e;
  }, [form]);
  const errorCount = Object.keys(errors).length;
  const byKey = useMemo(() => new Map((sections ?? []).map((s) => [s.key, s])), [sections]);
  const titleOf = (k: KnowledgeKey) => byKey.get(k)?.title ?? k;
  // What Tara reads before every reply: her sections and the objection answers.
  const heerChars = useMemo(
    () => (form && sections ? sections.filter((s) => s.audience === "heer").reduce((n, s) => n + form[s.key].trim().length, 0) : 0),
    [form, sections],
  );

  // Adopt server data whenever it changes - unless there are unsaved edits (decided inside the update, so an edit
  // queued in the same moment is always seen).
  useEffect(() => {
    if (!data) return;
    const safe = pick(data);
    setKb((s) => (!s || !changedKeys(s.form, s.base).length ? { base: safe, form: safe } : s));
  }, [data]);

  const set = useCallback((key: KnowledgeKey, value: string) => {
    setKb((s) => (s ? { ...s, form: { ...s.form, [key]: value } } : s));
  }, []);

  // Arriving via a link like /knowledge#kb_delivery: the sections exist only once everything has loaded.
  const ready = !!form && !!sections;
  const jumped = useRef(false);
  useEffect(() => {
    if (!ready || jumped.current) return;
    jumped.current = true;
    const id = window.location.hash.slice(1);
    if (id) document.getElementById(id)?.scrollIntoView({ block: "start" });
  }, [ready]);

  // Warn before closing the tab with unsaved edits...
  useEffect(() => {
    if (!dirty) return;
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = "";
    };
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, [dirty]);

  // ...and before following a link to another page of the dashboard (the sidebar, a link in a hint). A layout effect,
  // so the guard is in place in the same moment the edit shows (a passive effect left a few milliseconds' gap).
  useLayoutEffect(() => {
    if (!dirty) return;
    const onClick = (e: MouseEvent) => {
      if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      const link = (e.target as Element | null)?.closest?.("a[href]");
      if (!(link instanceof HTMLAnchorElement) || link.target === "_blank" || link.hasAttribute("download")) return;
      const url = new URL(link.href, window.location.href);
      if (url.origin !== window.location.origin || url.pathname === window.location.pathname) return;
      e.preventDefault();
      e.stopPropagation();
      setLeaveTo(`${url.pathname}${url.search}${url.hash}`);
    };
    document.addEventListener("click", onClick, true);
    return () => document.removeEventListener("click", onClick, true);
  }, [dirty]);

  /** What a save would send: only the sections that changed. With errors in the form it points at them instead. */
  const pendingChanges = useCallback((): Partial<AgentSettings> | null => {
    if (!form || !base || saving) return null;
    if (errorCount) {
      toast({ tone: "error", title: "Fix the highlighted sections first", description: `${pluralize(errorCount, "section")} too long.` });
      const firstInvalid = document.querySelector<HTMLElement>('#main [aria-invalid="true"]');
      firstInvalid?.scrollIntoView({ block: "center" });
      firstInvalid?.focus({ preventScroll: true });
      return null;
    }
    const keysNow = changedKeys(form, base);
    if (!keysNow.length) return null;
    return Object.fromEntries(keysNow.map((k) => [k, form[k]])) as Partial<AgentSettings>;
  }, [form, base, saving, errorCount, toast]);

  // Every way of saving (both Save buttons, Ctrl/Cmd + S) opens the popup first: name + CONFIRM, then the save.
  const askToSave = useCallback(() => {
    const body = pendingChanges();
    if (!body) return;
    setWouldSwitchOff([]);
    setConfirmSave(true);
    api.settings
      .check(body)
      .then((r) => setWouldSwitchOff(r.switched_off))
      .catch(() => setWouldSwitchOff([])); // the save itself still refuses an unconfirmed switch-off
  }, [pendingChanges]);

  const save = useCallback(async () => {
    const body = pendingChanges();
    if (!body || !form) {
      setConfirmSave(false);
      return;
    }
    setSaving(true);
    const sent = form;
    try {
      const res = await api.settings.update(body, wouldSwitchOff.map((r) => r.key));
      const saved = pick(res);
      // Sections edited while the save was on its way stay as typed (and stay unsaved).
      setKb((cur) => {
        if (!cur) return { base: saved, form: saved };
        const merged = { ...saved };
        for (const k of KNOWLEDGE_KEYS) if (cur.form[k] !== sent[k]) merged[k] = cur.form[k];
        return { base: saved, form: merged };
      });
      await mutate(res, { revalidate: false });
      void mutateGlobal(keys.isSettingsHistory);
      toast({ tone: "success", title: "Knowledge base saved", description: "Tara uses it from the next call." });
    } catch (err) {
      toast({ tone: "error", title: "Couldn't save the knowledge base", description: errorMessage(err) });
    } finally {
      setSaving(false);
      setConfirmSave(false);
    }
  }, [pendingChanges, form, toast, mutate, mutateGlobal, wouldSwitchOff]);

  // An undo from the Change history replaced sections on the server: show them (only offered without unsaved edits).
  const applyServerSettings = useCallback((s: AgentSettings) => {
    const safe = pick(s);
    setKb({ base: safe, form: safe });
  }, []);

  const discard = useCallback(() => setKb((s) => (s ? { ...s, form: s.base } : s)), []);

  // Ctrl/Cmd + S asks to save (never while a popup is already open).
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
        e.preventDefault();
        if (dirty && !document.querySelector("[data-dialog-panel]")) askToSave();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [dirty, askToSave]);

  function leaveWithoutSaving() {
    const to = leaveTo;
    setLeaveTo(null);
    discard();
    if (to) router.push(to);
  }

  const nav: NavItem[] = useMemo(
    () => [
      ...(sections ?? []).map((s, i) => ({
        id: s.key,
        label: `${i + 1}. ${s.title}`,
        icon: ICONS[s.key] ?? Info,
        group: AUDIENCE[s.audience]?.group,
      })),
      { id: "history", label: "Change history", icon: ScrollText, group: "History" },
    ],
    [sections],
  );

  const rootRef = useEntrance<HTMLDivElement>(ready || !!error || !!sectionsError);
  const company = data?.company_name?.trim() || "our company";
  const loadError = error && !data ? error : sectionsError && !sections ? sectionsError : null;

  return (
    <div ref={rootRef}>
      <PageHeader
        title="Knowledge base"
        description={`Everything Tara knows about ${company}, in ${KNOWLEDGE_KEYS.length} sections. Changes apply from the next call.`}
        actions={
          <Button variant="primary" icon={<Save />} onClick={askToSave} loading={saving} disabled={!dirty}>
            Save
          </Button>
        }
      />

      <div className="grid gap-6 lg:grid-cols-[230px_minmax(0,1fr)]">
        <aside className="min-w-0">{ready ? <SectionNav key="ready" items={nav} label="Knowledge base sections" /> : null}</aside>

        <div className="min-w-0 space-y-6">
          {loadError ? (
            <ErrorState
              error={loadError}
              onRetry={() => {
                void mutate();
                void retrySections();
              }}
              title="Couldn't load the knowledge base"
            />
          ) : !ready || !form || !sections ? (
            <PageSkeleton />
          ) : (
            <>
              <section className="rounded-xl border border-line bg-white p-4 text-[13px] sm:p-5" aria-label="Who reads what">
                <p>
                  <span className="font-semibold">Tara reads {formatNumber(heerChars)} characters of this before every reply.</span>{" "}
                  Sections marked <span className="font-semibold">Tara reads this</span> are her facts on every call;{" "}
                  <span className="font-semibold">Lead scoring</span> is read only when a call is scored after it ends;{" "}
                  <span className="font-semibold">Team only</span> sections reach no AI. The numbers on each section are the questions
                  of the &ldquo;Data We Need (Round 2)&rdquo; file it answers.
                </p>
                {heerChars > HEER_SOFT_MAX ? (
                  <p className="mt-2 flex items-start gap-1.5 text-muted">
                    <Info className="mt-0.5 size-3.5 shrink-0" aria-hidden />
                    That is a lot to read before every reply: very long text can make her answers a little slower. Keep only what she
                    needs to say.
                  </p>
                ) : null}
              </section>

              {sections.map((s, i) => {
                const meta = AUDIENCE[s.audience] ?? AUDIENCE.team;
                const Icon = ICONS[s.key] ?? Info;
                const value = form[s.key];
                return (
                  <SettingsSection
                    key={s.key}
                    id={s.key}
                    title={`${i + 1}. ${s.title}`}
                    subtitle={s.hint}
                    icon={<Icon />}
                    tone={s.audience === "heer" ? "primary" : "subtle"}
                    actions={
                      <Chip size="sm" color={meta.color}>
                        {meta.badge}
                      </Chip>
                    }
                  >
                    <div className="flex flex-wrap items-center gap-1.5" aria-label="Questions of the Word file this section answers">
                      <span className="text-[12px] font-medium text-muted">Word file:</span>
                      {s.word_refs.map((ref) => (
                        <Chip key={ref} size="xs" color="white">
                          {ref}
                        </Chip>
                      ))}
                    </div>
                    {s.note ? (
                      <p className="-mt-2 flex items-start gap-1.5 text-[12px] text-muted">
                        <Info className="mt-0.5 size-3.5 shrink-0" aria-hidden />
                        {s.note}
                      </p>
                    ) : null}
                    <TextAreaField
                      id={`${s.key}-text`}
                      label={meta.field}
                      value={value}
                      onChange={(e) => set(s.key, e.target.value)}
                      error={errors[s.key]}
                      rows={rowsFor(value)}
                      placeholder={meta.empty}
                      aside={
                        <span className={cn("tabular", value.length > SECTION_MAX && "font-semibold text-fg")}>
                          {formatNumber(value.length)} / {formatNumber(SECTION_MAX)}
                        </span>
                      }
                    />
                  </SettingsSection>
                );
              })}

              <ChangeHistorySection
                dirty={dirty}
                onApplied={applyServerSettings}
                filterKeys={HISTORY_KEYS}
                undoKeys={KNOWLEDGE_KEYS}
                undoElsewhere={{ label: "Undo it in Settings → Change history", href: "/settings#history" }}
                subtitle="Every change to the knowledge base, kept forever: who made it, when, and the old and new text (saves on this page, approved review suggestions and undos). Undo puts the earlier text back."
                emptyText="No changes yet. Every section you save will be listed here."
              />

              <div className="sticky bottom-4 z-20" role="region" aria-label="Save changes">
                <div
                  className={cn(
                    "flex flex-wrap items-center gap-3 rounded-xl border border-line px-4 py-3 ",
                    dirty ? "bg-canvas" : "bg-white",
                  )}
                >
                  <p className="min-w-0 flex-1 text-sm font-semibold" aria-live="polite">
                    {dirty ? `Unsaved changes · ${pluralize(changed.length, "section")}` : "All changes saved"}
                    {errorCount ? (
                      <span className="ml-2 rounded-full border border-line bg-subtle px-2 py-0.5 text-xs">{errorCount} to fix</span>
                    ) : null}
                  </p>
                  <Button variant="secondary" size="sm" onClick={discard} disabled={!dirty || saving}>
                    Discard
                  </Button>
                  <Button variant="primary" size="sm" icon={<Save />} onClick={askToSave} loading={saving} disabled={!dirty}>
                    Save changes
                  </Button>
                </div>
              </div>
            </>
          )}
        </div>
      </div>

      <TypeConfirmDialog
        open={confirmSave}
        onClose={() => setConfirmSave(false)}
        onConfirm={() => void save()}
        title="Save these changes?"
        confirmLabel="Save changes"
        busy={saving}
      >
        <p>
          You are about to change {pluralize(changed.length, "section")} of the knowledge base. Tara uses them from the next call, and the
          change is recorded with your name.
        </p>
        <ul className="mt-2.5 flex flex-wrap gap-1.5" aria-label="Sections that will change">
          {changed.map((k) => (
            <li key={k}>
              <Chip size="sm">{titleOf(k)}</Chip>
            </li>
          ))}
        </ul>
        {wouldSwitchOff.length ? (
          <div role="alert" className="mt-3 rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800">
            <p className="font-semibold">This change switches off what Tara&apos;s code does with these sections:</p>
            <ul className="mt-1.5 list-disc space-y-1 pl-5">
              {wouldSwitchOff.map((r) => (
                <li key={r.key}>
                  {r.label}. <span className="text-red-700">It needs {r.needs}.</span>
                </li>
              ))}
            </ul>
            <p className="mt-1.5">Save only if that is what you want; otherwise put the wording back first.</p>
          </div>
        ) : null}
      </TypeConfirmDialog>

      <ConfirmDialog
        open={leaveTo !== null}
        onClose={() => setLeaveTo(null)}
        onConfirm={leaveWithoutSaving}
        title="Leave without saving?"
        body={`${pluralize(changed.length, "section")} of the knowledge base ${changed.length === 1 ? "has" : "have"} unsaved changes. If you leave now, they are lost.`}
        confirmLabel="Leave without saving"
        danger
      />
    </div>
  );
}
