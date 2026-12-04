import type {
  ReviewDealStage,
  ReviewFindingCause,
  ReviewLossCause,
  ReviewNextStepFit,
  ReviewOutcome,
  ReviewSuggestionStatus,
  SettingsChangeSource,
} from "@/lib/types";

/** The review agent's mistake categories (backend: services/review/prompts.py ISSUE_CATEGORIES). */
export const CATEGORY_LABEL: Record<string, string> = {
  too_long: "Reply too long",
  many_questions: "Too many questions at once",
  ignored_question: "Ignored the customer's question",
  repeated_question: "Asked the same thing again",
  missed_meaning: "Didn't take in what the customer said",
  repeated_handover: "Left it to our expert again and again",
  pushy: "Too pushy",
  wrong_info: "Wrong or invented information",
  rule_break: "Broke one of our rules",
  missed_question: "Missed one of our questions",
  wrong_next_step: "Wrong next step for this lead",
  missed_signal: "Missed a buying signal",
  objection_missed: "Didn't use our objection answer",
  misheard: "Misheard the customer",
  unnatural: "Sounded robotic",
  slow_reply: "Slow reply",
  talked_over: "Talked over the customer",
  weak_opening: "Weak opening",
  no_next_step: "No clear next step",
  other: "Other",
};

export const categoryLabel = (c: string) => CATEGORY_LABEL[c] ?? c.replace(/_/g, " ");

export const OUTCOME_LABEL: Record<ReviewOutcome, string> = {
  converted: "Converted",
  interested: "Interested",
  neutral: "Neutral",
  lost: "Lost",
  not_a_fit: "Not a fit",
};

export const CAUSE_LABEL: Record<ReviewLossCause, string> = {
  agent: "Lost because of the agent",
  customer_side: "Customer's own reason",
  technical: "Technical problem",
  unclear: "Cause not proven",
};

export const SUGGESTION_STATUS_LABEL: Record<ReviewSuggestionStatus, string> = {
  pending: "Waiting for you",
  approved: "Approved",
  rejected: "Rejected",
  superseded: "Replaced by a newer suggestion",
};

export const SOURCE_LABEL: Record<SettingsChangeSource, string> = {
  settings: "Settings",
  review: "Review suggestion",
  undo: "Undo",
  reset: "Reset",
  upgrade: "Version update",
  proposal: "Proposal",
};

export const SEVERITY_LABEL: Record<1 | 2 | 3, string> = { 1: "Minor", 2: "Hurt the call", 3: "Lost the customer" };

/** How far a call took the lead (reviews since 2026-11-30). */
export const DEAL_STAGE_LABEL: Record<ReviewDealStage, string> = {
  no_conversation: "No conversation",
  pitched: "Pitched",
  qualifying: "Qualifying",
  qualified: "Qualified",
  next_step_agreed: "Next step agreed",
};

export const NEXT_STEP_FIT_LABEL: Record<ReviewNextStepFit, string> = {
  right: "Right next step",
  wrong: "Wrong next step",
  none: "No next step",
  not_applicable: "No next step needed",
};

/** Roadmap F3: why a finding happened, as checked by code (backend: services/review/causes.py). */
export const FINDING_CAUSE_LABEL: Record<ReviewFindingCause, string> = {
  missing_fact: "Fact missing from the Knowledge base",
  policy_blocks: "Our rules stop the answer",
  ignored: "AI ignored a fact or rule it had",
  invented: "AI invented it",
  code_rule: "Our code made her say it",
  speech_audio: "Speech recognition or the line",
  technical: "Speed or turn-taking",
  unclear: "Cause not proven",
};
