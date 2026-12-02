"use client";

import { BookOpen, CircleHelp, Gauge, MessageSquareQuote } from "lucide-react";
import type { ReactNode } from "react";
import { Chip } from "@/components/ui/Badge";
import type { ReviewCallEvaluation, ReviewIssue } from "@/lib/types";
import { DEAL_STAGE_LABEL, NEXT_STEP_FIT_LABEL } from "./labels";

/** What the "earlier" turn of a finding is. */
export function earlierLabel(category: string): string {
  if (category === "ignored_question") return "The customer had asked";
  if (category === "missed_signal") return "The customer's buying signal";
  if (category === "missed_meaning") return "The customer had said";
  return "Already asked or answered";
}

/** The words of the Knowledge base (or rule) a finding breaks, checked by code against what the agent was told. */
export function KbQuote({ issue }: { issue: ReviewIssue }) {
  if (issue.kb_quote) {
    return (
      <p className="text-mixed mt-1 flex gap-1.5 text-[12px] text-subtle-fg">
        <BookOpen className="mt-0.5 size-3 shrink-0 text-muted" aria-hidden />
        <span>
          Our knowledge base / rules say: “{issue.kb_quote}”
        </span>
      </p>
    );
  }
  if (issue.not_in_kb) {
    return (
      <p className="mt-1 flex gap-1.5 text-[12px] text-subtle-fg">
        <BookOpen className="mt-0.5 size-3 shrink-0 text-muted" aria-hidden />
        <span>Not in our knowledge base: the agent made this fact up.</span>
      </p>
    );
  }
  return null;
}

/** What a good salesperson would have said there. */
export function BetterLine({ issue }: { issue: ReviewIssue }) {
  if (!issue.better) return null;
  return (
    <p className="text-mixed mt-1 flex gap-1.5 text-[12px]">
      <MessageSquareQuote className="mt-0.5 size-3 shrink-0 text-muted" aria-hidden />
      <span>
        Better: “{issue.better}” <span className="text-muted">(an example by the reviewer: check its facts)</span>
      </span>
    </p>
  );
}

/** How far the call took the lead, and whether the next step offered matched our rules. */
export function DealChips({ ev }: { ev: ReviewCallEvaluation }) {
  return (
    <>
      {ev.deal_stage ? (
        <Chip size="sm" color="white">
          {DEAL_STAGE_LABEL[ev.deal_stage] ?? ev.deal_stage}
        </Chip>
      ) : null}
      {ev.next_step_fit && ev.next_step_fit !== "not_applicable" ? (
        <Chip size="sm" color={ev.next_step_fit === "right" ? "primary" : "neutral"}>
          {NEXT_STEP_FIT_LABEL[ev.next_step_fit] ?? ev.next_step_fit}
        </Chip>
      ) : null}
    </>
  );
}

function Line({ icon, children }: { icon: ReactNode; children: ReactNode }) {
  return <p className="text-mixed mt-2 flex gap-1.5 text-[13px]">{icon}<span>{children}</span></p>;
}

/** The after-call lead score next to what our lead-scoring rules give for this call. */
export function ScoreCheck({ ev }: { ev: ReviewCallEvaluation }) {
  const sc = ev.score_check;
  if (!sc) return null;
  const icon = <Gauge className="mt-0.5 size-3.5 shrink-0 text-muted" aria-hidden />;
  if (sc.agrees) {
    return (
      <Line icon={icon}>
        <span className="text-subtle-fg">Lead score follows our rules ({sc.scored}).</span>
      </Line>
    );
  }
  return (
    <Line icon={icon}>
      <span className="font-semibold">
        Lead score: scored {sc.scored}, our rules give {sc.expected}.
      </span>{" "}
      <span className="text-subtle-fg">
        Rule: “{sc.rule}”{sc.why ? ` ${sc.why}` : ""}
      </span>
    </Line>
  );
}

/** Customer questions the agent couldn't answer because the Knowledge base doesn't have the fact. */
export function KnowledgeGaps({ ev }: { ev: ReviewCallEvaluation }) {
  const gaps = ev.knowledge_gaps ?? [];
  if (!gaps.length) return null;
  return (
    <div className="mt-3 text-[13px]">
      <p className="flex items-center gap-1.5 font-semibold">
        <CircleHelp className="size-3.5 text-muted" aria-hidden /> Asked, but not in our knowledge base
      </p>
      <ul className="text-mixed mt-1 space-y-1">
        {gaps.map((g, n) => (
          <li key={n}>
            {g.topic} <span className="text-subtle-fg">({g.at}: “{g.quote}”)</span>
          </li>
        ))}
      </ul>
    </div>
  );
}
