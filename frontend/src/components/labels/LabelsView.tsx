"use client";

import { ArrowLeft } from "lucide-react";
import Link from "next/link";
import { useRef, useState } from "react";
import useSWR from "swr";
import { Chip } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card, CardHeader } from "@/components/ui/Card";
import { TextInput } from "@/components/ui/Input";
import { PageHeader } from "@/components/ui/PageHeader";
import { Segmented, Select } from "@/components/ui/Select";
import { useToast } from "@/components/ui/Toast";
import { cleanActorName, getActorName, setActorName } from "@/lib/actor";
import { errorMessage, labelKeys, labelsApi } from "@/lib/api";
import { apiUrl } from "@/lib/config";
import { formatShortDateTime } from "@/lib/format";
import type { LabelCallTask, LabelCalls, LabelLine, LeadLabel, ReadingLabel, SttLabelTask } from "@/lib/types";

type Tab = "stt" | "calls";

/** SUPER W3-2.1: the team says what is right, so switched-off features are judged on the team's answers. Blind: you
 *  see only your own labels, never another person's, the lead engine's priority or the AI's reading. Private: the
 *  lines and recordings stay on this PC. */
export function LabelsView() {
  const [name, setName] = useState(() => getActorName());
  const [tab, setTab] = useState<Tab>("stt");
  const who = cleanActorName(name);
  return (
    <div className="space-y-6">
      <PageHeader
        title="Team labels"
        description="Say what is right on real lines: what was really said, what each customer line asks or tells, and the right next step for the lead. Each switched-off feature is judged against these answers before it may go on. You only ever see your own labels. Private: recordings and lines stay on this PC."
        actions={
          <div className="flex gap-3">
            <Link href="/review/paid-runs" className="text-[13px] font-medium text-primary hover:underline">
              What each paid run unlocks
            </Link>
            <Link href="/review" className="inline-flex items-center gap-1 text-[13px] font-medium text-primary hover:underline [&_svg]:size-3.5">
              <ArrowLeft aria-hidden /> Call review
            </Link>
          </div>
        }
      />
      <Card>
        <div className="flex flex-wrap items-end gap-3">
          <label className="flex flex-col gap-1 text-[12px] text-muted">
            Your name (on every label)
            <TextInput value={name} onChange={(e) => setName(e.target.value)} onBlur={() => name.trim() && setActorName(name)} maxLength={60} placeholder="Name" />
          </label>
          <Segmented<Tab>
            label="Task"
            value={tab}
            onChange={setTab}
            options={[
              { value: "stt", label: "1. Speech lines (40)" },
              { value: "calls", label: "2. Calls" },
            ]}
          />
        </div>
      </Card>
      {who.length < 2 ? <Card>Type your name above to start.</Card> : tab === "stt" ? <SttTask who={who} /> : <CallsTask who={who} />}
    </div>
  );
}

/* ------------------------------------------------------------------------------------------- the STT bench lines */
function SttTask({ who }: { who: string }) {
  const toast = useToast();
  const { data, mutate } = useSWR<SttLabelTask>(labelKeys.stt(who));
  const [index, setIndex] = useState(0);
  const [text, setText] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  if (!data) return null;
  if (!data.available) return <Card>The 40 speech benchmark lines are not on this PC.</Card>;
  const line = data.lines[Math.min(index, data.lines.length - 1)];
  const value = text ?? line.label?.text ?? "";
  const done = data.lines.filter((l) => l.label).length;

  async function save(skip: boolean) {
    setSaving(true);
    try {
      await labelsApi.saveStt(line.n, who, skip ? { skip: true } : { text: value });
      setText(null);
      await mutate();
      setIndex((i) => Math.min(i + 1, data!.lines.length - 1));
    } catch (err) {
      toast({ tone: "error", title: "Couldn't save", description: errorMessage(err) });
    } finally {
      setSaving(false);
    }
  }

  return (
    <Card>
      <CardHeader
        title={`Speech line ${index + 1} of ${data.lines.length}`}
        subtitle={`${done} done by ${who}. Listen, then write exactly what the customer said, in the script they spoke (Hindi in Devanagari, English words in English, numbers as digits). This measures how often speech recognition gets words wrong.`}
      />
      <audio key={line.n} controls preload="none" src={apiUrl(labelKeys.sttAudio(line.n))} className="mb-3 w-full" />
      <p className="text-mixed mb-2 text-[13px] text-muted">
        Heard on the call: <span className="text-fg">{line.heard || "(nothing)"}</span>
      </p>
      <TextInput value={value} onChange={(e) => setText(e.target.value)} placeholder="What was really said" className="w-full" maxLength={1000} />
      <div className="mt-3 flex flex-wrap gap-2">
        <Button variant="ghost" disabled={index === 0} onClick={() => { setText(null); setIndex((i) => i - 1); }}>
          Previous
        </Button>
        <Button variant="primary" loading={saving} disabled={!value.trim()} onClick={() => void save(false)}>
          Save and next
        </Button>
        <Button variant="secondary" loading={saving} onClick={() => void save(true)}>
          Can&apos;t make it out
        </Button>
        {line.label ? <Chip color="primary" size="sm">{line.label.skip ? "marked unclear" : "saved"}</Chip> : null}
      </div>
    </Card>
  );
}

/* ------------------------------------------------------------------------------------------- calls */
function CallsTask({ who }: { who: string }) {
  const { data } = useSWR<LabelCalls>(labelKeys.calls(who));
  const [callId, setCallId] = useState<number | null>(null);
  if (!data) return null;
  const s = data.summary;
  if (callId !== null) return <CallLabelling callId={callId} who={who} onBack={() => setCallId(null)} />;
  return (
    <Card>
      <CardHeader
        title="Calls to label"
        subtitle={`So far: ${s.reading.items} lines ticked (${s.reading.held_out} held out), ${s.transcript.items} lines corrected, ${s.lead.items} calls given a priority; ${s.reading.two_or_more} lines by two people (${s.reading.agree} agree). "Seen" calls are the ones the rules were built on; "held out" calls judge them fairly.`}
      />
      {data.calls.length === 0 ? <p className="text-[13px] text-muted">No finished call with a customer line yet.</p> : null}
      <ul className="divide-y divide-line">
        {data.calls.map((c) => (
          <li key={c.id} className="flex flex-wrap items-center gap-3 py-2 text-[13px]">
            <span className="w-14 text-muted">#{c.id}</span>
            <span className="min-w-40 flex-1">{c.lead ?? (c.channel === "browser" ? "Browser test call" : "Unknown lead")}</span>
            <span className="text-muted">{formatShortDateTime(c.at)}</span>
            <span className="text-muted">
              {c.mine}/{c.lines} lines{c.lead_labelled ? ", priority given" : ""}
            </span>
            <Chip size="sm" color={c.split === "held_out" ? "primary" : "neutral"}>{c.split === "held_out" ? "held out" : "seen"}</Chip>
            <Button variant="secondary" onClick={() => setCallId(c.id)}>
              Label
            </Button>
          </li>
        ))}
      </ul>
    </Card>
  );
}

function CallLabelling({ callId, who, onBack }: { callId: number; who: string; onBack: () => void }) {
  const toast = useToast();
  const { data, mutate } = useSWR<LabelCallTask>(labelKeys.call(callId, who));
  const audio = useRef<HTMLAudioElement>(null);
  if (!data) return null;
  const done = data.lines.filter((l) => l.reading).length;

  async function saveLead(label: LeadLabel) {
    try {
      await labelsApi.saveLead(callId, who, label);
      await mutate();
      toast({ tone: "success", title: "Priority saved" });
    } catch (err) {
      toast({ tone: "error", title: "Couldn't save", description: errorMessage(err) });
    }
  }

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader
          title={`Call #${data.call.id}${data.call.lead ? `: ${data.call.lead}` : ""}`}
          subtitle={`${done} of ${data.lines.length} customer lines ticked by ${who}. ${data.call.split === "held_out" ? "Held out: these labels judge the features fairly." : "Seen: the rules were built on this call."}`}
          actions={<Button variant="ghost" onClick={onBack}>All calls</Button>}
        />
        {data.call.has_recording ? (
          <audio ref={audio} controls preload="none" src={apiUrl(`/api/calls/${encodeURIComponent(data.call.uuid)}/recording`)} className="w-full" />
        ) : (
          <p className="text-[13px] text-muted">No recording for this call: label from the transcript.</p>
        )}
      </Card>
      {data.lines.map((line) => (
        <LineCard
          key={line.turn_id}
          line={line}
          task={data}
          who={who}
          onSaved={() => void mutate()}
          onPlay={() => {
            if (audio.current) {
              audio.current.currentTime = Math.max(0, line.offset_ms / 1000 - 1);
              void audio.current.play();
            }
          }}
        />
      ))}
      <LeadCard task={data} onSave={(l) => void saveLead(l)} />
    </div>
  );
}

const EMPTY: ReadingLabel = { objections: [], role: "unknown" };

function LineCard({ line, task, who, onSaved, onPlay }: { line: LabelLine; task: LabelCallTask; who: string; onSaved: () => void; onPlay: () => void }) {
  const toast = useToast();
  const [draft, setDraft] = useState<ReadingLabel | null>(null);
  const [said, setSaid] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const reading = draft ?? line.reading ?? EMPTY;
  const text = said ?? line.transcript?.text ?? "";
  const c = task.choices;

  async function save(skip = false) {
    setSaving(true);
    try {
      const body: { reading: ReadingLabel; transcript?: { text: string } } = { reading: skip ? { skip: true } : reading };
      if (!skip && said !== null && said.trim() && said.trim() !== line.text.trim()) body.transcript = { text: said };
      await labelsApi.saveLine(task.call.id, line.turn_id, who, body);
      setDraft(null);
      setSaid(null);
      onSaved();
    } catch (err) {
      toast({ tone: "error", title: "Couldn't save", description: errorMessage(err) });
    } finally {
      setSaving(false);
    }
  }

  const tick = (k: keyof ReadingLabel) => setDraft({ ...reading, skip: false, [k]: !reading[k] });
  const objection = (k: string) => {
    const now = reading.objections ?? [];
    const next = now.includes(k) ? now.filter((o) => o !== k) : [...now, k];
    const { reply_ok, ...rest } = reading;
    setDraft({ ...rest, skip: false, objections: next, ...(next.length && reply_ok !== undefined ? { reply_ok } : {}) });
  };
  const replyOk = (v: boolean | undefined) => {
    const rest = { ...reading };
    delete rest.reply_ok;
    setDraft({ ...rest, skip: false, ...(v === undefined ? {} : { reply_ok: v }) });
  };
  const pill = (on: boolean) => `rounded-full border px-2 py-0.5 text-[11px] ${on ? "border-primary bg-primary text-white" : "border-line text-subtle-fg"}`;

  return (
    <Card>
      {line.before ? <p className="text-mixed mb-1 text-[12px] text-muted">Tara: {line.before}</p> : null}
      <p className="text-mixed text-[14px]">
        <span className="mr-2 text-[12px] text-muted">Line {line.n}</span>
        {line.text}
        {task.call.has_recording ? (
          <button type="button" onClick={onPlay} className="ml-2 text-[12px] text-primary hover:underline">
            play
          </button>
        ) : null}
      </p>
      {line.after ? <p className="text-mixed mt-1 text-[12px] text-muted">Tara replied: {line.after}</p> : null}
      <label className="mt-2 flex flex-col gap-1 text-[12px] text-muted">
        Really said (only if the line above is wrong)
        <TextInput value={text} onChange={(e) => setSaid(e.target.value)} placeholder={line.text} maxLength={1000} />
      </label>
      <div className="mt-2 flex flex-wrap gap-1">
        {c.ticks.map((t) => (
          <button key={t.value} type="button" aria-pressed={!!reading[t.value as keyof ReadingLabel]} onClick={() => tick(t.value as keyof ReadingLabel)} className={pill(!!reading[t.value as keyof ReadingLabel])}>
            {t.label}
          </button>
        ))}
      </div>
      <div className="mt-1.5 flex flex-wrap items-center gap-1">
        <span className="mr-1 text-[11px] text-muted">Pushback:</span>
        {c.objections.map((o) => (
          <button key={o.value} type="button" aria-pressed={(reading.objections ?? []).includes(o.value)} onClick={() => objection(o.value)} className={pill((reading.objections ?? []).includes(o.value))}>
            {o.label}
          </button>
        ))}
      </div>
      {(reading.objections ?? []).length ? (
        <div className="mt-1.5 flex flex-wrap items-center gap-1">
          <span className="mr-1 text-[11px] text-muted">Her reply handled the pushback:</span>
          {line.after ? (
            ([["Yes", true], ["No", false], ["Can't tell", undefined]] as const).map(([label, v]) => (
              <button key={label} type="button" aria-pressed={reading.reply_ok === v} onClick={() => replyOk(v)} className={pill(reading.reply_ok === v)}>
                {label}
              </button>
            ))
          ) : (
            <span className="text-[11px] text-muted">no reply (the customer spoke again first)</span>
          )}
        </div>
      ) : null}
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <span className="text-[11px] text-muted">The speaker</span>
        <Select<string> value={reading.role ?? "unknown"} onChange={(v) => setDraft({ ...reading, skip: false, role: v })} options={c.roles} />
        <Button variant="primary" loading={saving} onClick={() => void save()}>
          Save line
        </Button>
        <Button variant="ghost" loading={saving} onClick={() => void save(true)}>
          Can&apos;t judge
        </Button>
        {line.reading ? <Chip color="primary" size="sm">{line.reading.skip ? "marked can't judge" : "saved"}</Chip> : null}
        {line.others ? <span className="text-[11px] text-muted">also labelled by {line.others} other</span> : null}
      </div>
    </Card>
  );
}

function LeadCard({ task, onSave }: { task: LabelCallTask; onSave: (l: LeadLabel) => void }) {
  const [priority, setPriority] = useState(task.lead?.priority ?? "");
  const [outcome, setOutcome] = useState(task.lead?.outcome ?? "unknown");
  const recorded = task.choices.outcomes.find((o) => o.value === task.recorded_outcome)?.label;
  return (
    <Card>
      <CardHeader
        title="The whole call"
        subtitle={`What should happen with this lead now, judged from the call? ${recorded ? `Sales result recorded after this call: ${recorded}.` : "No sales result recorded after this call."}`}
      />
      <div className="flex flex-wrap items-end gap-3">
        <label className="flex flex-col gap-1 text-[12px] text-muted">
          Right priority
          <Select<string> value={priority} onChange={setPriority} options={[{ value: "", label: "Choose" }, ...task.choices.priorities]} />
        </label>
        <label className="flex flex-col gap-1 text-[12px] text-muted">
          Real outcome (if you know it)
          <Select<string> value={outcome} onChange={setOutcome} options={task.choices.outcomes} />
        </label>
        <Button variant="primary" disabled={!priority} onClick={() => onSave({ priority, outcome })}>
          Save
        </Button>
        {task.lead ? <Chip color="primary" size="sm">saved</Chip> : null}
      </div>
    </Card>
  );
}
