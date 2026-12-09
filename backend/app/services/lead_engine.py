"""What the sales team should do with a call (SUPER S1-2): a qualification status, a priority and one next best action,
decided by code from the call's sales profile, every reason naming the customer lines behind it.

Before: the next action was a free sentence the after-call AI wrote ("Packaging expert to contact Deven with exact
pricing"), and hot / warm / cold was its guess (it rated 51% of role-play conversations hot). The engine is the
deterministic half of the hybrid: the profile says what the customer proved, these rules apply the business's own
numbers to it. The MOQ and the pouch types with their own minimum come from the knowledge base (knowledge.moq_rule,
special_types), exactly as the call itself uses them; no number is written here.

Priorities, most urgent first:
- do_not_call: they asked not to be called. Nothing else matters.
- bde_now: a real requirement the team can serve (a quantity we accept, a product) and a sign they mean it now (they
  asked the price or the delivery time, gave a date, buy regularly, have a design ready, or use a supplier now).
- follow_up: something is open that a person should close: a call back they asked for, a quantity only our expert can
  judge (a pouch type with its own minimum), their questions still unanswered, a sample kit they talked about, or a
  real requirement with no sign of timing yet.
- nurture: below what we can make now: keep in touch.
- close: not interested and no sign of buying, or nothing was learnt on a call that ended early.

Measurement only: the result is stored beside the after-call AI's next action (call metrics "lead_engine") and changes
nothing Tara says or what the dashboard decides.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from .sales_profile import SalesProfile

PRIORITIES = ("do_not_call", "bde_now", "follow_up", "nurture", "close")
LABELS = {"do_not_call": "Do not call", "bde_now": "BDE call now", "follow_up": "Follow up", "nurture": "Nurture",
          "close": "Close"}
INTENT_SIGNALS = frozenset({"asked the price", "asked the delivery time", "has a date", "buys regularly",
                            "design is ready", "asked where to send a design"})


@dataclass(frozen=True)
class Reason:
    rule: str                  # which rule fired (stable id, for reports)
    text: str                  # for the BDE, plain
    lines: tuple[int, ...]     # the customer lines it rests on


@dataclass(frozen=True)
class Decision:
    status: str                # do_not_call | qualified | open | below_minimum | not_interested | unknown
    priority: str              # one of PRIORITIES
    action: str                # the one next step, for a person
    quantity_check: str        # meets_moq | accepted_below_moq | below_minimum | special_type | no_quantity | no_rule
    reasons: tuple[Reason, ...]

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["label"] = LABELS[self.priority]
        return out


def _lines(*slots_or_notes: Any) -> tuple[int, ...]:
    return tuple(sorted({x.line for x in slots_or_notes if x is not None and isinstance(getattr(x, "line", None), int)}))


def quantity_check(profile: SalesProfile, cfg: dict[str, Any]) -> tuple[str, Reason | None]:
    """Their quantity against the knowledge base's minimum, per design (as the call compares it)."""
    from .knowledge import moq_rule, special_types
    from .order_size import Pieces, per_design, types_named

    qty = profile.get("quantity")
    if qty is None or qty.low is None or qty.high is None or qty.status == "corrected":
        return "no_quantity", None
    rule, special = moq_rule(cfg), special_types(cfg)
    kind = profile.get("pouch_type")
    types = types_named(kind.value) if kind is not None else frozenset()
    if special and types & special[0] and qty.low <= special[1]:
        return "special_type", Reason("special_type", f"{' / '.join(sorted(types & special[0]))} has its own minimum: "
                                      f"our expert decides on {qty.value} pieces", _lines(qty, kind))
    if not rule:
        return "no_rule", Reason("no_rule", "The knowledge base states no MOQ in the usual form: the quantity was not "
                                 "checked", _lines(qty))
    low, full = rule
    each, designs, known = per_design(qty.quote, Pieces(qty.low, qty.high))
    note = "" if known else " (per design unclear)"
    if each.high < low:
        return "below_minimum", Reason("below_minimum", f"{qty.value} pieces{note} is below the {low:,} we can make",
                                       _lines(qty))
    if each.high < full:
        return "accepted_below_moq", Reason("accepted_below_moq", f"{qty.value} pieces{note} is under the MOQ of "
                                            f"{full:,} but we accept it", _lines(qty))
    return "meets_moq", Reason("meets_moq", f"{qty.value} pieces{note} meets the MOQ of {full:,}", _lines(qty))


def decide(profile: SalesProfile, cfg: dict[str, Any]) -> Decision:
    """The engine's decision for one call's profile. Pure: the same profile and settings always give the same result."""
    reasons: list[Reason] = []
    objections = {o.kind: o for o in profile.objections}
    if profile.do_not_call:
        o = objections.get("do_not_call")
        return Decision("do_not_call", "do_not_call", "Do not call again: they asked not to be called.", "not_checked",
                        (Reason("do_not_call", "They asked not to be called", _lines(o)),))

    check, why = quantity_check(profile, cfg)
    if why is not None:
        reasons.append(why)
    intent = [s for s in profile.signals if s.kind in INTENT_SIGNALS]
    if intent:
        reasons.append(Reason("intent", "Signs they mean it now: " + ", ".join(dict.fromkeys(s.kind for s in intent)),
                              _lines(*intent)))
    supplier = profile.get("supplier")
    switching = supplier is not None and supplier.value.startswith("named one") and profile.known("packaging_now")
    if switching:
        reasons.append(Reason("supplier", "They buy packaging from a supplier now", _lines(supplier)))
    product = profile.get("product")
    has_product = profile.known("product")
    expert_open = [q for q in profile.open_questions if q.get("kind") == "expert"]
    if profile.open_questions:
        reasons.append(Reason("open_questions", f"{len(profile.open_questions)} of their questions still open"
                              + (f" ({len(expert_open)} for our expert)" if expert_open else ""),
                              tuple(sorted(q["line"] for q in profile.open_questions if isinstance(q.get("line"), int)))))
    callback = profile.get("callback")
    sample = profile.get("sample")
    not_interested = "not_interested" in objections and not intent and check not in ("meets_moq", "accepted_below_moq")

    what = _what_they_need(profile)
    if not_interested:
        reasons.append(Reason("not_interested", "They said they are not interested", _lines(objections["not_interested"])))
        return Decision("not_interested", "close", "Close: no follow-up unless they get in touch.", check, tuple(reasons))
    if check in ("meets_moq", "accepted_below_moq") and (intent or switching):
        extra = [x for x in (("ask what product it is for" if not has_product else ""),
                             ("answer their open questions" if profile.open_questions else "")) if x]
        action = f"BDE to call with a quote for {what}" + (": " + " and ".join(extra) if extra else "") + "."
        return Decision("qualified", "bde_now", action, check, tuple(reasons))
    if callback is not None:
        reasons.append(Reason("callback", "They asked to be called later", _lines(callback)))
        return Decision("open", "follow_up", "Call back at the time they asked.", check, tuple(reasons))
    if check == "special_type" or expert_open:
        return Decision("open", "follow_up", f"Our expert to call about {what}"
                        + (": answer their open questions." if expert_open else "."), check, tuple(reasons))
    if check == "below_minimum":
        action = ("Send the sample kit details; keep in touch until their quantity grows." if sample is not None
                  else "Keep in touch until their quantity reaches what we can make.")
        return Decision("below_minimum", "nurture", action, check, tuple(reasons))
    if check in ("meets_moq", "accepted_below_moq") and has_product:
        reasons.append(Reason("no_timing", "A real requirement, but no sign yet of when they will buy",
                              _lines(product, profile.get("quantity"))))
        return Decision("open", "follow_up", f"Follow up on {what}: ask when they need it.", check, tuple(reasons))
    if sample is not None:
        reasons.append(Reason("sample", "They talked about the sample kit", _lines(sample)))
        ask = _still_to_learn(profile)
        return Decision("open", "follow_up", "Send the sample kit details" + (f", then ask {ask}." if ask else "."),
                        check, tuple(reasons))
    if profile.open_questions:
        return Decision("open", "follow_up", "Call back to answer their open questions.", check, tuple(reasons))
    if "call_later" in objections:
        reasons.append(Reason("callback", "They asked to be called later", _lines(objections["call_later"])))
        return Decision("open", "follow_up", "Call back later.", check, tuple(reasons))
    if has_product or profile.known("quantity"):
        ask = _still_to_learn(profile)
        return Decision("open", "follow_up", f"Call again about {what}" + (f": ask {ask}." if ask else "."),
                        check, tuple(reasons))
    reasons.append(Reason("nothing_learnt", "The call learnt nothing about a requirement", ()))
    return Decision("unknown", "close", "Nothing to act on: try once more at another time, or close.", check,
                    tuple(reasons))


def _still_to_learn(profile: SalesProfile) -> str:
    """What a person should still ask: 'what product it is for, how many pieces and when they need it'."""
    parts = [text for name, text in (("product", "what product it is for"), ("quantity", "how many pieces"),
                                     ("need_by", "when they need it")) if not profile.known(name)]
    return ", ".join(parts[:-1]) + (" and " if len(parts) > 1 else "") + parts[-1] if parts else ""


def _what_they_need(profile: SalesProfile) -> str:
    """'2,000 zipper pouches for chips', from what is known (never a name)."""
    qty, kind, product = profile.get("quantity"), profile.get("pouch_type"), profile.get("product")
    parts = []
    if qty is not None and qty.status != "corrected":
        parts.append(f"{qty.value} pieces")
    if kind is not None and kind.value and kind.status != "corrected":
        parts.append(kind.value.split(" (")[0] + " pouches")
    # a product named in a few words (the call notes keep at most 8, checked against the line); a whole answer copied
    # from the plan ("हाँ मेरा product spices है।") is evidence, not a name for the action
    if (product is not None and product.value and product.status != "corrected" and len(product.value) <= 40
            and len(product.value.split()) <= 4 and not product.value.endswith(("।", ".", "?"))):
        parts.append(f"for {product.value}" if parts else f"packaging for {product.value}")
    return " ".join(parts) or "their requirement"
