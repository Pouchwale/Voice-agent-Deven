"""The Knowledge base: every company fact in 13 sections, one settings key each (edited on the Knowledge base page).

Until 2026-11-29 all facts sat in one "Knowledge base" text box in Settings. The team asked for one place where each
detail has its own section, so one fact can be changed without touching the others. Each section says who reads it:

- "heer":    the voice agent reads it on every call. All of hers but the objection answers become her "# Business
             knowledge" (one "## title" each, empty ones left out); the objection answers keep their own
             "# Objection handling" block. Of Product details she gets only the products that have details.
- "scoring": only the after-call lead scoring reads it (prompts.build_analysis_prompt).
- "team":    reference for the team; no AI ever reads it.

The section list below is the single source for the prompts, the call-review agent and the dashboard page
(GET /api/settings/knowledge-sections). Each section lists the questions of the "Data We Need (Round 2)" Word file
it answers, so the head's answers go straight into the right box.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any

from .order_size import types_named

HEER, SCORING, TEAM = "heer", "scoring", "team"


@dataclass(frozen=True)
class KbSection:
    key: str
    title: str
    audience: str            # HEER | SCORING | TEAM
    word_refs: tuple[str, ...]
    hint: str                # what to write here (shown on the card)
    note: str = ""           # an honest caveat shown on the card
    prompt_title: str = ""   # heading in Tara's prompt when it differs from the title


KB_SECTIONS: tuple[KbSection, ...] = (
    KbSection("kb_company", "Company", HEER, ("3.9", "3.10", "2.3"),
              "Who we are: our name and the intro Tara says, where we are and visits, years in business, proof "
              "points and why customers choose us, our one-line pitch. Keep the label \"Exact address:\" at the start "
              "of the address line: Tara gives it (the sentence in quotes, if there is one) whenever a caller asks where we are.",
              note="Questions about years in business, clients or machines still go to our expert: Tara answers "
                   "only what this section says."),
    KbSection("kb_products", "Products", HEER, ("3.1", "3.2", "3.3"),
              "Pouch types we make and don't make, add-ons and finishes, materials, printing, and which pouch suits "
              "which product."),
    KbSection("kb_product_details", "Product details", HEER, ("3.3",),
              "What to know about each product in depth: its varieties, how big the pack is at each common weight (500 g "
              "of makhana needs a much bigger pouch than 500 g of tea), the pouch, layers and shelf life that suit it, "
              "and what its customers usually ask. Start each product with its own line, \"Product: Makhana\", and write "
              "its details on the lines below.",
              note="Tara reads only the products that have details, so she never fills a gap herself. The review agent "
                   "also sees which products have none.",
              prompt_title="Product details (use only those of the customer's own product, never another product's)"),
    KbSection("kb_moq_orders", "MOQ & orders", HEER, ("3.4", "3.14", "1.3"),
              "MOQ rules (per design or per order, below the MOQ), price rules and one-time charges, help for "
              "first-time buyers, and what Tara says to someone who needs fewer pieces. Keep the two numbers in this "
              "form, because Tara's code compares the caller's number with them: a line \"MOQ: 1,000 pieces per "
              "design\" and the range we accept, \"500 to 999 pieces\". Keep these two too: a line \"Types with their "
              "own minimum: sachet, spout pouch, ...\" and, below it, \"1,000 pieces or fewer\"."),
    KbSection("kb_delivery", "Delivery & capacity", HEER, ("3.5", "3.13"),
              "Delivery time (first order, repeat, urgent), monthly capacity and the largest order, where we "
              "deliver, export and freight.",
              note="Questions about capacity or rush orders still go to our expert: Tara answers only what this "
                   "section says."),
    KbSection("kb_sample_kit", "Sample kit", HEER, ("3.6", "4.4"),
              "What is in the kit, its shipping charge, how customers pay and how long it takes, any limit, and what "
              "happens after the kit."),
    KbSection("kb_design", "Design", HEER, ("3.7",),
              "Whether we make designs, the design library, customers with no design or logo, label text, file "
              "formats and proofs."),
    KbSection("kb_next_steps", "Quotes & next steps", HEER, ("3.8", "3.12", "4.1", "4.2", "4.3", "4.6"),
              "How fast quotes go out and what the team needs for one, call-backs, what we send on WhatsApp, talking "
              "to a person, order-status and complaint calls, and the one next step Tara should aim for. Our team's "
              "working days and hours are set in Settings -> Team working hours: Tara is told them on every call."),
    KbSection("objection_handling", "Objection answers", HEER, ("3.11", "2.3"),
              "How Tara answers pushback: price, MOQ, an existing supplier, 'I'll think about it', and the best "
              "answers your sales team uses."),
    KbSection("kb_boundaries", "Boundaries", HEER, ("5.1", "5.2", "5.3", "5.4", "5.5", "5.8", "5.9"),
              "Products we refuse, promises Tara must never make, saying she is an AI, the answer to 'where did you "
              "get my number?', 'don't call me', live ads and offers, languages. Tara's built-in safety rules always "
              "apply on top of these.",
              prompt_title="Boundaries (always follow these)"),
    KbSection("interest_rules", "Lead scoring", SCORING, ("1.1", "1.2", "1.3", "1.4", "1.5", "1.7", "1.8"),
              "When a lead is hot, warm or cold. The questions Tara asks on the call (1.6) are in Settings -> "
              "Qualification questions."),
    KbSection("kb_calling_rules", "Calling & data rules", TEAM, ("4.5", "5.2", "5.6", "5.7"),
              "Team process: where lead numbers come from and consent, the DND check, recordings, the calling plan, "
              "and how sales records what happened to each lead. The calling hours the dialer uses are set in "
              "Settings."),
    KbSection("kb_team_notes", "Team notes", TEAM, ("2.1", "2.2", "2.4-2.7"),
              "Anything the team wants to keep here, such as where the enquiry sheet or customer list is kept. Tara "
              "never reads this."),
)

KB_KEYS: tuple[str, ...] = tuple(s.key for s in KB_SECTIONS)
BY_KEY: dict[str, KbSection] = {s.key: s for s in KB_SECTIONS}
# The new keys of 2026-11-29 (objection_handling and interest_rules existed before and keep their names).
NEW_KB_KEYS: tuple[str, ...] = tuple(k for k in KB_KEYS if k.startswith("kb_"))
# Tara's business knowledge, in prompt order (the objection answers have their own block in the prompt).
BUSINESS_KEYS: tuple[str, ...] = tuple(s.key for s in KB_SECTIONS if s.audience == HEER and s.key != "objection_handling")
# The settings key that held all facts in one box before the split (kept only to read old saved rows).
OLD_KEY = "knowledge_base"

# A typed line that starts with "# " would open a new top-level section of the prompt (and the call-review agent
# splits the prompt on such lines): it is shown to Tara as a sub-sub-heading instead.
_TOP_HEADING = re.compile(r"(?m)^#(?=\s)")
# The exact address is given whenever a caller asks where we are (the user, 2026-12-02; until then only on a second
# ask). The line is kept out of Tara's prompt and session._turn_notes hands it to her with the words to use
# (exact_address), so she doesn't bring it up on her own. The call-review agent sees it, to judge the answer.
_ADDRESS_LINE = re.compile(r"(?im)^[ \t]*exact address[ \t]*:[ \t]*(.*?)[ \t]*$")


def _demote(text: str) -> str:
    return _TOP_HEADING.sub("###", text)


def _without_address(text: str) -> str:
    return re.sub(r"\n{3,}", "\n\n", _ADDRESS_LINE.sub("", text)).strip()


def section_text(cfg: dict[str, Any], key: str) -> str:
    return str(cfg.get(key) or "").strip()


# Product details: every product starts with its own line, "Product: Makhana", and what we know about it stands below.
# The team's list began with names only (2026-12-01). A bare name in her knowledge would look like a fact with nothing
# to say, and she'd fill it in herself, so those stay out of her prompt; the call-review agent gets their names.
_PRODUCT_LINE = re.compile(r"(?im)^[ \t]*(?:#+[ \t]*)?product[ \t]*:[ \t]*(\S[^\n]*?)[ \t\r]*$")
_PRODUCT_NAME_WORDS = 6  # a longer "name", or one with a number in it, says something about the product already


def _says_something(lines: str) -> bool:
    """Some line holds more than a dash or an empty label ("Shelf life:")."""
    return any(line.strip(" \t\r-•*–—.") and not line.rstrip().endswith((":", "：")) for line in lines.split("\n"))


def product_details(text: str) -> tuple[str, list[str]]:
    """(the Product details text without the products that have no details yet, the names of those products)."""
    found = list(_PRODUCT_LINE.finditer(text))
    if not found:
        return text.strip(), []
    kept, names = [text[:found[0].start()].strip()], []
    for m, following in zip(found, [*found[1:], None]):
        name = m.group(1)
        below = text[m.end():following.start() if following else len(text)]
        if _says_something(below) or len(name.split()) > _PRODUCT_NAME_WORDS or re.search(r"\d", name):
            kept.append(text[m.start():m.end()].strip() + "\n" + below.strip())
        else:
            names.append(name)
    return "\n\n".join(part.strip() for part in kept if part.strip()), names


def heer_text(cfg: dict[str, Any], key: str) -> str:
    """What Tara gets of one of her sections: without the exact address, and without products that have no details."""
    text = _without_address(section_text(cfg, key))
    return product_details(text)[0] if key == "kb_product_details" else text


def render_business_knowledge(cfg: dict[str, Any], *, for_agent: bool = True) -> str:
    """Tara's business knowledge: each non-empty section of hers as "## title" + its text, in page order.
    for_agent=False (the call-review agent) keeps the "Exact address:" line that Tara only gets when they ask where we are, and
    names the products that have no details yet."""
    parts = []
    for key in BUSINESS_KEYS:
        text = heer_text(cfg, key)
        if not for_agent:
            text = section_text(cfg, key)
            if key == "kb_product_details":
                text, names = product_details(text)
                if names:
                    text += "\n\nNo details yet (she was told nothing about these): " + ", ".join(names)
        text = text.strip()
        if text:
            s = BY_KEY[key]
            parts.append(f"## {s.prompt_title or s.title}\n{_demote(text)}")
    return "\n\n".join(parts)


# The MOQ rule's numbers, as the team writes them in the MOQ & orders section: "MOQ: 1,000 pieces per design" and the
# range accepted when the customer asks ("500 to 999 pieces of a design"). Code compares the customer's number with
# them (session.quantity_note): the AI model applied a written number rule to the wrong side of it in 16 of 16 tries.
_MOQ_LINE = re.compile(r"(?im)^[ \t]*moq[ \t]*:[ \t]*(\d[\d,]*)")
_ACCEPTED_RANGE = re.compile(r"(?i)(\d[\d,]*)\s*(?:to|-|–)\s*(\d[\d,]*)\s*pieces")


def moq_rule(cfg: dict[str, Any]) -> tuple[int, int] | None:
    """(the smallest number we accept when the customer asks, the MOQ per design), from the MOQ & orders section; None
    when the section doesn't state both the usual way (then the model goes by the text alone)."""
    text = section_text(cfg, "kb_moq_orders")
    moq, accepted = _MOQ_LINE.search(text), _ACCEPTED_RANGE.search(text)
    if not moq or not accepted:
        return None
    low, top = (int(accepted.group(i).replace(",", "")) for i in (1, 2))
    full = int(moq.group(1).replace(",", ""))
    return (low, full) if 0 < low <= top < full else None


# The types our normal minimum doesn't fit: "Types with their own minimum: sachet, spout pouch, ..." and, below it, the
# quantity that is never enough for them ("1,000 pieces or fewer").
_SPECIAL_TYPES = re.compile(r"(?im)^[ \t-]*types with their own minimum[ \t]*:[ \t]*([^.\n]+)")
_NEVER_ENOUGH = re.compile(r"(?i)(\d[\d,]*)\s*pieces\s+or\s+(?:fewer|less)")


def special_types(cfg: dict[str, Any]) -> tuple[frozenset[str], int] | None:
    """(the pouch types with their own minimum, the quantity that is not enough for them), from the MOQ & orders
    section; None when it doesn't list them the usual way. A name the code doesn't know is left to the text."""
    text = section_text(cfg, "kb_moq_orders")
    listed = _SPECIAL_TYPES.search(text)
    limit = _NEVER_ENOUGH.search(text, listed.end()) if listed else None
    if not limit:
        return None
    names: set[str] = set()
    for part in re.split(r",|\band\b|/", listed.group(1)):
        names |= types_named(part)
    return (frozenset(names), int(limit.group(1).replace(",", ""))) if names else None


def exact_address(cfg: dict[str, Any]) -> str:
    """The "Exact address:" line of Tara's sections (normally Company), without its label; "" when there is none."""
    for key in BUSINESS_KEYS:
        m = _ADDRESS_LINE.search(section_text(cfg, key))
        if m and m.group(1).strip():
            return m.group(1).strip()
    return ""


def sample_kit_text(cfg: dict[str, Any]) -> str:
    """Where the sample kit's shipping charge is written: the Sample kit section, else anywhere in Tara's facts."""
    return section_text(cfg, "kb_sample_kit") or render_business_knowledge(cfg)


# Her script in Settings: the lines she says as they are written, the call's purpose and flow she follows, and the rules
# the team approved from call reviews (a fact written there is one she was given). Not the texts she never reads (the
# review agent's rubric and model, the pronunciation table) and not the hours.
SCRIPT_KEYS: tuple[str, ...] = (
    "company_name", "agent_name", "opening_line", "call_purpose", "inbound_purpose", "qualification_questions",
    "closing_line", "silence_prompt_text", "silence_goodbye_text", "filler_words", "inbound_greeting",
    "inbound_greeting_known", "inbound_closing_line", "callback_greeting", "inbound_unavailable_message",
    "learned_rules")


def facts_text(cfg: dict[str, Any]) -> str:
    """Audit N-3: everything Tara was given to say on this call: the Knowledge base sections she reads (as she gets them)
    and her script lines (SCRIPT_KEYS). A number she says as a price, a size, a percentage, a weight or a time span must
    come from here, the customer's words or the code's notes for that turn (reply_guard.allowed_numbers). The sections
    only the team or the lead scoring read don't count."""
    texts = [heer_text(cfg, s.key) for s in KB_SECTIONS if s.audience == HEER]
    for key in SCRIPT_KEYS:
        value = cfg.get(key)
        texts += [v for v in (value if isinstance(value, (list, tuple)) else [value]) if isinstance(v, str)]
    return "\n".join(t for t in texts if t)


def sections_out() -> list[dict[str, Any]]:
    """The section list for the dashboard (titles, who reads each, Word-file numbers, hints)."""
    return [{**asdict(s), "word_refs": list(s.word_refs)} for s in KB_SECTIONS]


# ---------------------------------------------------------------- splitting the old single box (one-time upgrade)
# Each labelled line of the old box ("MOQ: ...") goes to one section. Lines without a label of their own (the
# product list's bullets, blank lines) stay with the label above them; anything before the first label goes to
# Company. Nothing is dropped, reordered within a section, or reworded.
_LABELS: tuple[tuple[str, str], ...] = (
    ("company intro", "kb_company"),
    ("company:", "kb_company"),
    ("what we do", "kb_company"),
    ("why us", "kb_company"),
    ("certifications", "kb_company"),
    ("printing technology", "kb_products"),
    ("size / dimensions", "kb_products"),
    ("which pouch for which product", "kb_products"),
    ("development cost", "kb_moq_orders"),
    ("moq", "kb_moq_orders"),
    ("price / rate", "kb_moq_orders"),
    ("free sample kit", "kb_sample_kit"),
    ("design:", "kb_design"),
)


def _label_of(line: str) -> str | None:
    low = line.strip().lower()
    for label, key in _LABELS:
        if low.startswith(label):
            return key
    return None


def split_old_knowledge(text: str) -> dict[str, str]:
    """The old single box's text, split by its labelled lines into the new sections (every new key present,
    empty ones as "")."""
    lines: dict[str, list[str]] = {k: [] for k in NEW_KB_KEYS}
    current = "kb_company"
    for line in str(text or "").split("\n"):
        key = _label_of(line) if line.strip() and not line.lstrip().startswith("-") else None
        if key:
            current = key
        lines[current].append(line)
    return {k: "\n".join(v).strip() for k, v in lines.items()}


# ---------------------------------------------------------------- code rules that read the Knowledge base's wording
# Phase 3 (14 Dec 2026): these behaviours work only while a section says its fact the usual way. A Knowledge base edit
# that rewords it used to switch the behaviour off without a word (9 Dec, settings #46 cut the drug sentence from
# Boundaries; #49 put it back). Saving now names every behaviour an edit would switch off and needs it confirmed
# (routers/settings.py), and the Knowledge base page shows them before the save.
CODE_RULES: dict[str, dict[str, str]] = {
    "moq_rule": {"label": "Minimum-order check (code compares the customer's quantity with our minimum)",
                 "needs": "MOQ & orders: a line \"MOQ: 1,000 pieces per design\" and a range such as \"500 to 999 pieces\""},
    "special_types": {"label": "Pouch types with their own minimum",
                      "needs": "MOQ & orders: \"Types with their own minimum: ...\" and \"N pieces or fewer\""},
    "exact_address": {"label": "Our exact address, given when a caller asks for it",
                      "needs": "Company: a line \"Exact address: ...\""},
    "kit_price": {"label": "Sample-kit shipping price kept right in her replies",
                  "needs": "Sample kit: the amount written as \"₹199 shipping\""},
    "drug_refusal": {"label": "Refusing illegal drugs (code, not the AI)",
                     "needs": "Boundaries: the sentence naming the drugs we never pack"},
}


def code_rules(cfg: dict[str, Any]) -> dict[str, bool]:
    """Whether each behaviour in CODE_RULES can work with these settings."""
    from . import refused  # noqa: PLC0415  (refused imports this module)
    from .shipping_price import kit_shipping_amount  # noqa: PLC0415

    return {"moq_rule": moq_rule(cfg) is not None, "special_types": special_types(cfg) is not None,
            "exact_address": bool(exact_address(cfg)),
            "kit_price": kit_shipping_amount(sample_kit_text(cfg)) is not None,
            "drug_refusal": bool(refused.rule_on(cfg))}


def switched_off(before: dict[str, Any], after: dict[str, Any]) -> list[dict[str, str]]:
    """The behaviours that work with `before` and would stop with `after`."""
    was, now = code_rules(before), code_rules(after)
    return [{"key": key, **CODE_RULES[key]} for key in CODE_RULES if was.get(key) and not now.get(key)]
