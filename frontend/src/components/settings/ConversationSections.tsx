"use client";

import { CalendarClock, Clock, Sparkles, X } from "lucide-react";
import { useId, useState } from "react";
import { Switch } from "@/components/ui/Switch";
import { cn } from "@/lib/cn";
import { formatDuration } from "@/lib/format";
import { ALL_DAYS, LEGAL_END, LEGAL_START, type SectionProps } from "./model";
import { NumberField, SettingsSection, TimeField } from "./SettingsSection";

/** Removable word chips + an input that adds on Enter (commas stay: "जी, समझ गई" is one filler). */
function WordChips({
  label,
  words,
  onChange,
  disabled,
}: {
  label: string;
  words: string[];
  onChange: (w: string[]) => void;
  disabled?: boolean;
}) {
  const [draft, setDraft] = useState("");
  const id = useId();

  function commit(raw: string) {
    const parts = raw
      .split("\n")
      .map((s) => s.trim())
      .filter(Boolean)
      .filter((s, i, arr) => arr.indexOf(s) === i && !words.includes(s));
    if (parts.length) onChange([...words, ...parts]);
    setDraft("");
  }

  return (
    <div className={cn(disabled && "opacity-60")}>
      <label htmlFor={id} className="field-label">
        {label}
      </label>
      <div className="field flex min-h-[48px] flex-wrap items-center gap-1.5 !py-1.5 focus-within:border-primary focus-within:ring-3 focus-within:ring-primary-tint-strong">
        {words.map((w, i) => (
          <span
            key={`${w}-${i}`}
            className="text-mixed inline-flex items-center gap-1 rounded-full border border-line bg-canvas py-0.5 pr-1 pl-2.5 text-[13px] font-medium"
          >
            {w}
            <button
              type="button"
              onClick={() => onChange(words.filter((_, k) => k !== i))}
              aria-label={`Remove ${w}`}
              disabled={disabled}
              className="rounded-full p-0.5 hover:bg-canvas [&_svg]:size-3.5"
            >
              <X aria-hidden className="" />
            </button>
          </span>
        ))}
        <input
          id={id}
          value={draft}
          disabled={disabled}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              commit(draft);
            } else if (e.key === "Backspace" && !draft && words.length) {
              onChange(words.slice(0, -1));
            }
          }}
          onBlur={() => draft.trim() && commit(draft)}
          placeholder={words.length ? "Add…" : "e.g. हम्म, जी, अच्छा"}
          className="text-mixed min-w-[120px] flex-1 bg-transparent py-1 text-[15px] font-normal outline-none placeholder:font-medium placeholder:text-muted"
        />
      </div>
      <p className="mt-1.5 text-[13px] font-normal text-muted">Press Enter to add (commas are fine inside a filler). Backspace removes the last one.</p>
    </div>
  );
}

export function ConversationSection({ form, set, errors }: SectionProps) {
  return (
    <SettingsSection
      id="feel"
      title="Conversation feel"
      subtitle="Small touches that make the agent sound natural on a phone line."
      icon={<Sparkles />}
      tone="subtle"
    >
      <Switch
        label="Filler words"
        description="Natural Hindi sounds (“हम्म”, “जी, समझ गई”) when a reply takes a moment, so the line never feels dead. Thinking sounds follow questions, acknowledgements follow statements, and the same one never plays twice in a row. Keep them neutral: they play before the reply is known."
        checked={form.fillers_enabled}
        onChange={(v) => set("fillers_enabled", v)}
      />
      <div className="grid gap-4 sm:grid-cols-[1fr_200px]">
        <WordChips
          label="Filler words"
          words={form.filler_words}
          onChange={(w) => set("filler_words", w)}
          disabled={!form.fillers_enabled}
        />
        <NumberField
          label="Filler delay"
          unit="ms"
          min={200}
          max={3000}
          step={50}
          value={form.filler_delay_ms}
          onChange={(v) => set("filler_delay_ms", v)}
          error={errors.filler_delay_ms}
          hint="Wait this long before a filler. 800 ms feels natural; shorter can delay a reply that was nearly ready."
        />
      </div>
      <div className="border-t border-line pt-5">
        <Switch
          label="Barge-in"
          description="Let the customer interrupt. The agent stops talking as soon as they speak."
          checked={form.barge_in_enabled}
          onChange={(v) => set("barge_in_enabled", v)}
        />
      </div>
      <div className="space-y-4 border-t border-line pt-5">
        <Switch
          label="Remember earlier calls"
          description="On: she remembers past calls with this customer. Off: every call is treated as a first call, for testing. Nothing is deleted. Turn it back on before calling real customers."
          checked={form.caller_memory ?? true}
          onChange={(v) => set("caller_memory", v)}
        />
        <Switch
          label="Fast replies"
          description="Start writing the reply the moment the customer stops talking, before the transcript is final. Hindi calls only."
          checked={form.fast_replies ?? true}
          onChange={(v) => set("fast_replies", v)}
        />
        <Switch
          label="Listening sounds"
          description="A soft “हम्म” or “जी” in the pauses of a long customer sentence, so they hear someone is listening."
          checked={form.listening_sounds ?? true}
          onChange={(v) => set("listening_sounds", v)}
        />
        <Switch
          label="Natural voice variation"
          description="Short breaths between sentences, a little different each time. Her speed and tone stay the same on every reply."
          checked={form.natural_variation ?? true}
          onChange={(v) => set("natural_variation", v)}
        />
        <Switch
          label="Match the customer's mood"
          description="Shorter, calmer words with a busy or irritated customer, a little warmer with a friendly one. Her voice stays the same."
          checked={form.mood_matching ?? true}
          onChange={(v) => set("mood_matching", v)}
        />
        <Switch
          label="Hear voices over noise"
          description="On: each sentence is measured against the background noise as it is right now, so a customer talking over a fan or traffic is answered. A TV or a voice far away is still ignored. Off: the older check, which dropped some real answers when the line was noisy."
          checked={form.noise_gate_v2 ?? true}
          onChange={(v) => set("noise_gate_v2", v)}
        />
        <Switch
          label="Numbers only from our facts"
          description="On: a price, size, thickness, percentage, weight or delivery time she says must come from the Knowledge base, her script or the customer's own words. Any other number is replaced by “our expert will tell you”. Off: only rupee amounts and discounts are checked, as before."
          checked={form.guard_numbers_traceable ?? true}
          onChange={(v) => set("guard_numbers_traceable", v)}
        />
      </div>
      <div className="grid gap-4 border-t border-line pt-5 sm:grid-cols-[200px_1fr] sm:items-end">
        <NumberField
          label="Max outbound call length"
          unit="sec"
          min={30}
          max={1800}
          step={30}
          value={form.max_call_sec}
          onChange={(v) => set("max_call_sec", v)}
          error={errors.max_call_sec}
        />
        <p className="pb-3 text-[13px] font-normal text-muted">
          {Number.isFinite(form.max_call_sec)
            ? `Outbound calls are wrapped up politely at ${formatDuration(form.max_call_sec)} (m:ss). Inbound calls have their own limit under Calling.`
            : "Set a hard limit for call length."}
        </p>
      </div>
    </SettingsSection>
  );
}

const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"] as const;

/** When our sales team works: Tara promises call-backs and quotes "today" inside these hours and "on the next working
 * day" outside them, and tells callers visits are in these hours. She herself still calls and answers every day. */
export function TeamHoursSection({ form, set, errors }: SectionProps) {
  const toggle = (day: number) =>
    set(
      "team_days",
      form.team_days.includes(day) ? form.team_days.filter((d) => d !== day) : [...form.team_days, day].sort((a, b) => a - b),
    );
  return (
    <SettingsSection
      id="team-hours"
      title="Team working hours"
      subtitle="When our sales team works (IST). Tara promises call-backs and quotes “today” inside these hours and “on the next working day” outside them. She herself keeps calling and answering every day."
      icon={<CalendarClock />}
      tone="subtle"
    >
      <fieldset>
        <legend className="field-label">Working days</legend>
        <div className="mt-1 flex flex-wrap gap-2" role="group" aria-label="Working days">
          {WEEKDAYS.map((name, day) => {
            const on = form.team_days.includes(day);
            return (
              <button
                key={name}
                type="button"
                aria-pressed={on}
                onClick={() => toggle(day)}
                className={cn(
                  "rounded-full border px-3 py-1 text-[13px] font-medium",
                  on ? "border-primary-tint-strong bg-primary-tint text-primary" : "border-line bg-white text-muted hover:bg-canvas",
                )}
              >
                {name}
              </button>
            );
          })}
        </div>
        {errors.team_days ? (
          <p className="mt-1.5 text-[13px] text-fg" role="alert">
            {errors.team_days}
          </p>
        ) : null}
      </fieldset>
      <div className="mt-4 grid gap-4 sm:grid-cols-2">
        <TimeField
          label="Start (IST)"
          value={form.team_hours_start}
          onChange={(v) => set("team_hours_start", v)}
          error={errors.team_hours_start}
        />
        <TimeField
          label="End (IST)"
          value={form.team_hours_end}
          onChange={(v) => set("team_hours_end", v)}
          error={errors.team_hours_end}
        />
      </div>
    </SettingsSection>
  );
}

/** Every outbound call keeps to these days and hours: Call now, campaigns and call-backs (backend
 * services/compliance.py, audit T-12). Consent is checked only while "Consent required" is on. */
export function CampaignWindowSection({ form, set, errors }: SectionProps) {
  const days = form.call_days ?? ALL_DAYS;
  const toggle = (day: number) =>
    set("call_days", days.includes(day) ? days.filter((d) => d !== day) : [...days, day].sort((a, b) => a - b));
  return (
    <SettingsSection
      id="window"
      title="Calling window"
      subtitle={`Every outbound call keeps to these days and hours (IST): Call now, campaigns and call-backs. Never before ${LEGAL_START} or after ${LEGAL_END}. A call-back the customer asked for may go outside the days and hours with its reason written, never outside ${LEGAL_START} to ${LEGAL_END}. Browser tests ignore it.`}
      icon={<Clock />}
      tone="subtle"
    >
      <fieldset>
        <legend className="field-label">Calling days</legend>
        <div className="mt-1 flex flex-wrap gap-2" role="group" aria-label="Calling days">
          {WEEKDAYS.map((name, day) => {
            const on = days.includes(day);
            return (
              <button
                key={name}
                type="button"
                aria-pressed={on}
                onClick={() => toggle(day)}
                className={cn(
                  "rounded-full border px-3 py-1 text-[13px] font-medium",
                  on ? "border-primary-tint-strong bg-primary-tint text-primary" : "border-line bg-white text-muted hover:bg-canvas",
                )}
              >
                {name}
              </button>
            );
          })}
        </div>
        {errors.call_days ? (
          <p className="mt-1.5 text-[13px] text-fg" role="alert">
            {errors.call_days}
          </p>
        ) : null}
      </fieldset>
      <div className="mt-4 grid gap-4 sm:grid-cols-2">
        <TimeField
          label="Start (IST)"
          value={form.call_window_start}
          onChange={(v) => set("call_window_start", v)}
          error={errors.call_window_start}
        />
        <TimeField
          label="End (IST)"
          value={form.call_window_end}
          onChange={(v) => set("call_window_end", v)}
          error={errors.call_window_end}
        />
      </div>
      <div className="mt-5 grid gap-4 border-t border-line pt-5 sm:grid-cols-[1fr_200px]">
        <Switch
          label="Consent required"
          description="On: only leads with a recorded consent to be called are phoned, while it is recent enough. Record it on the lead or with a CSV column such as “consent date” and “consent source”. Leave off until the rule is confirmed: no lead has consent recorded yet, so on would stop every call."
          checked={form.require_consent ?? false}
          onChange={(v) => set("require_consent", v)}
        />
        <NumberField
          label="Consent valid for"
          unit="days"
          min={1}
          max={365}
          step={1}
          value={form.consent_valid_days ?? 7}
          onChange={(v) => set("consent_valid_days", v)}
          error={errors.consent_valid_days}
          hint="An older consent no longer counts."
        />
      </div>
    </SettingsSection>
  );
}
