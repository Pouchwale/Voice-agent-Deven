"use client";

import { MessageSquare } from "lucide-react";
import Link from "next/link";
import { useRef } from "react";
import { TextAreaField } from "@/components/ui/Input";
import { fillPlaceholders, PLACEHOLDERS, type SectionProps } from "./model";
import { SettingsSection } from "./SettingsSection";

function CharCount({ value }: { value: string }) {
  return <span className="tabular">{value.length.toLocaleString("en-IN")} chars</span>;
}

export function CallScriptSection({ form, set, errors }: SectionProps) {
  const openingRef = useRef<HTMLTextAreaElement>(null);

  function insertPlaceholder(token: string) {
    const el = openingRef.current;
    const value = form.opening_line;
    const start = el?.selectionStart ?? value.length;
    const end = el?.selectionEnd ?? value.length;
    const next = value.slice(0, start) + token + value.slice(end);
    set("opening_line", next);
    requestAnimationFrame(() => {
      if (!el) return;
      el.focus();
      const caret = start + token.length;
      el.setSelectionRange(caret, caret);
    });
  }

  return (
    <SettingsSection
      id="script"
      title="Call script"
      subtitle="Outbound calls: how the agent opens, why it is calling, and how it wraps up. Inbound calls are set up under Calling."
      icon={<MessageSquare />}
      tone="subtle"
    >
      <p className="rounded-lg bg-canvas px-3 py-2 text-[13px] text-subtle-fg">
        Company facts, objection answers and the lead scoring rules are on the{" "}
        <Link href="/knowledge" className="font-semibold text-primary hover:underline">
          Knowledge base
        </Link>{" "}
        page.
      </p>
      <div>
        <TextAreaField
          ref={openingRef}
          id="opening_line"
          label="Opening line"
          value={form.opening_line}
          onChange={(e) => set("opening_line", e.target.value)}
          error={errors.opening_line}
          rows={3}
          aside={<CharCount value={form.opening_line} />}
        />
        <div className="mt-2 flex flex-wrap items-center gap-2" role="group" aria-label="Insert placeholder">
          <span className="text-[12px] font-medium text-muted">Insert:</span>
          {PLACEHOLDERS.map((p) => (
            <button
              key={p}
              type="button"
              onClick={() => insertPlaceholder(p)}
              className="rounded-full border border-line bg-white px-2.5 py-0.5 font-mono text-[12px] font-medium shadow-sm transition-colors hover:bg-canvas active:translate-x-px active:translate-y-px"
            >
              {p}
            </button>
          ))}
        </div>
        {form.opening_line.trim() ? (
          <p className="text-mixed mt-2 text-[13px] font-normal text-muted">
            <span className="font-semibold text-fg">Sounds like: </span>
            {fillPlaceholders(form.opening_line, form)}
          </p>
        ) : null}
      </div>

      <TextAreaField
        label="Call purpose"
        hint="One or two lines: what the agent is trying to achieve on this call."
        value={form.call_purpose}
        onChange={(e) => set("call_purpose", e.target.value)}
        rows={3}
        aside={<CharCount value={form.call_purpose} />}
      />

      <TextAreaField
        id="closing_line"
        label="Closing line"
        hint="Said when an outbound call reaches the max call length (inbound calls have their own under Calling)."
        value={form.closing_line}
        onChange={(e) => set("closing_line", e.target.value)}
        rows={2}
        aside={<CharCount value={form.closing_line} />}
      />
    </SettingsSection>
  );
}

