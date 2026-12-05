"""S2-2: the words speech recognition may be told to expect (Sarvam's "keyterms"), grouped by kind. OFF (STT_KEYTERMS).

Why off: on 30 Nov (call 99) a key-term list made the recogniser swap "quad seal" for other listed terms and write listed
terms nobody had said; since then no key terms are sent, and hearing.py puts the clear sound-alikes right instead. This
module only BUILDS the list the team would send, so the STT benchmark (S2-3) can measure it on recordings before anyone
turns it on. With the switch off nothing is sent: RealtimeSTT sends what it sent before (SARVAM_STT_KEYTERMS, empty).

Where the words come from (never a literal list of the business's products):
- team:      Settings "stt_vocabulary", one term per line, exactly as the team wrote it (first: their choice wins the cap)
- company:   the company name from Settings
- packaging: every "<up to 3 words> pouch / bag / sachet" the knowledge base names (Products, Product details, MOQ)
- materials: finishes and materials, from a list of trade words, kept only when the knowledge base uses them (a word in
             capitals, such as PET, only in capitals: "Pet food" is no material)
- units:     how quantities are said (pieces, kg, gram, gsm, micron ...): universal, always offered
- products:  the "Product: ..." lines of Product details, split at "," and "&" (last: the long tail)

Sarvam's limits (sarvam.stt_hints): at most 50 terms of at most 64 characters, saaras:v4 only. A longer term is left out
(not cut: half a term is a term nobody says), duplicates go (case-insensitive; a plural "pouches" is the term "pouch"),
and the groups fill the 50 in the order above. What was left out, and why, is returned with the list.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

MAX_TERMS = 50
MAX_CHARS = 64
SETTING = "stt_vocabulary"
GROUPS = ("team", "company", "packaging", "materials", "units", "products")

# trade words for finishes and materials: offered only when the knowledge base uses them
MATERIAL_WORDS = ("matte", "gloss", "glossy", "spot UV", "metallic", "window", "kraft", "foil", "zipper", "zip lock",
                  "BOPP", "LDPE", "PET", "aluminium", "laminated", "high-barrier", "Hybrid LED", "3-layer", "4-layer")
UNIT_WORDS = ("pieces", "kg", "gram", "gsm", "micron", "ml", "litre")

_PACK_HEAD = r"(?:pouch|pouches|bag|bags|sachet|sachets)"
_PACK = re.compile(rf"((?:[A-Za-z0-9][A-Za-z0-9-]*\s+){{0,3}}){_PACK_HEAD}\b", re.IGNORECASE)
# words that start a sentence or join a list, never part of a pouch type's name
_NOT_A_NAME = {"a", "an", "the", "and", "or", "of", "for", "our", "we", "make", "makes", "also", "suggest", "with",
               "this", "that", "their", "its", "per", "each", "one", "two", "any", "every", "which", "what", "some",
               "these", "those", "to", "in", "on", "at", "is", "are", "be", "not", "don't", "no", "only", "use",
               "both", "keep", "say", "items", "like", "small", "big", "bigger", "much", "packs", "pack", "retail",
               "s"}
_SINGULAR = {"pouches": "pouch", "bags": "bag", "sachets": "sachet"}
_PRODUCT_LINE = re.compile(r"(?im)^[ \t]*(?:#+[ \t]*)?product[ \t]*:[ \t]*(\S[^\n]*?)[ \t\r]*$")
_KB_KEYS = ("kb_products", "kb_product_details", "kb_moq_orders")


@dataclass
class Vocabulary:
    groups: dict[str, list[str]]                       # by kind, as built (before the cap)
    terms: list[str]                                   # what would be sent, in order, at most MAX_TERMS
    left_out: list[tuple[str, str]] = field(default_factory=list)  # (term, why)


def _pack_names(text: str) -> list[str]:
    out = []
    for m in _PACK.finditer(text):
        words = m.group(1).split()
        if any(w.lower() in _NOT_A_NAME for w in words):
            words = words[max(i for i, w in enumerate(words) if w.lower() in _NOT_A_NAME) + 1:]
        if words:  # a bare "pouch" says nothing a recogniser doesn't know
            head = m.group(0).split()[-1].lower()
            out.append(" ".join([*words, _SINGULAR.get(head, head)]))
    return out


def _products(text: str) -> list[str]:
    out = []
    for m in _PRODUCT_LINE.finditer(text):
        out += [p.strip(" .") for p in re.split(r",|&|\band\b", m.group(1)) if p.strip(" .")]
    return out


def build(cfg: dict[str, Any]) -> Vocabulary:
    kb = "\n".join(str(cfg.get(k) or "") for k in _KB_KEYS)
    kb_lower = kb.lower()
    groups = {
        "team": [str(t).strip() for t in cfg.get(SETTING) or [] if str(t).strip()],
        "company": [str(cfg.get("company_name") or "").strip()] if str(cfg.get("company_name") or "").strip() else [],
        "packaging": _pack_names(kb),
        "products": _products(str(cfg.get("kb_product_details") or "")),
        "materials": [w for w in MATERIAL_WORDS if re.search(rf"(?<![\w-]){re.escape(w if w.isupper() else w.lower())}(?![\w-])",
                                                             kb if w.isupper() else kb_lower)],
        "units": list(UNIT_WORDS),
    }
    seen: set[str] = set()
    terms: list[str] = []
    left_out: list[tuple[str, str]] = []
    for name in GROUPS:
        kept = []
        for term in groups[name]:
            term = re.sub(r"\s+", " ", term)
            key = term.lower()
            if key in seen:
                continue
            seen.add(key)
            kept.append(term)
            if "," in term:
                left_out.append((term, "has a comma (the list is sent comma-separated)"))
            elif len(term) > MAX_CHARS:
                left_out.append((term, f"longer than {MAX_CHARS} characters"))
            elif len(terms) >= MAX_TERMS:
                left_out.append((term, f"over the {MAX_TERMS}-term limit"))
            else:
                terms.append(term)
        groups[name] = kept
    return Vocabulary({name: groups[name] for name in GROUPS}, terms, left_out)


def for_call() -> list[str]:
    """The terms for a call starting now, from the saved settings (only used with STT_KEYTERMS on). Never raises: with
    no settings the list is empty and the call goes on as with the switch off."""
    try:
        from .agent_config import load_agent_settings

        return build(load_agent_settings()).terms
    except Exception:  # noqa: BLE001
        return []
