/**
 * The Knowledge base page: every company fact in 13 sections, one setting each (backend: services/knowledge.py, which
 * also serves titles, hints and Word-file numbers at GET /api/settings/knowledge-sections).
 * The keys are listed here too because the settings type and the save/undo rules need them.
 */
export const KNOWLEDGE_KEYS = [
  "kb_company",
  "kb_products",
  "kb_product_details",
  "kb_moq_orders",
  "kb_delivery",
  "kb_sample_kit",
  "kb_design",
  "kb_next_steps",
  "objection_handling",
  "kb_boundaries",
  "interest_rules",
  "kb_calling_rules",
  "kb_team_notes",
] as const;

export type KnowledgeKey = (typeof KNOWLEDGE_KEYS)[number];

/** The single box every fact sat in before the split (2026-11-29): only old history entries still name it. */
export const OLD_KNOWLEDGE_KEY = "knowledge_base";

const KEYS: readonly string[] = KNOWLEDGE_KEYS;
export function isKnowledgeKey(key: string): key is KnowledgeKey {
  return KEYS.includes(key);
}

/** Same limit as the backend (settings_rules: 12,000 characters per text setting). */
export const SECTION_MAX = 12_000;
/** Above this many characters in all of Heer's sections together, the page says replies may slow down a little. */
export const HEER_SOFT_MAX = 12_000;
