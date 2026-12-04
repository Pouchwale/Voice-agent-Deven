"""The test gate of a proposal (roadmap G2): its regression case must FAIL on the old settings and PASS on the new ones,
and every case of an earlier applied proposal (the regression bank) that passes on the old settings must still pass on
the new ones. An AI answer varies, so each side is asked n times and k of n decide (k-of-n). A flaky result can be
overridden by a named person with a reason (proposals.override_gate).

The replies come from a reply function: (settings, history, customer line) -> what the customer would hear. The real
one (tools/proposal_gate.py) builds exactly what a live call sends and runs the session's own last steps (the reply
guard and the rest), on the live model: it is paid, run by a person with --max-requests / --max-usd after its plan.
Tests use a scripted one.
"""
from __future__ import annotations

import re
from typing import Any, Callable

ReplyFn = Callable[[dict[str, Any], list[dict[str, str]], str], str]
DEFAULT_N, DEFAULT_K = 3, 2
TOKENS_PER_REPLY = 9_000  # what one live-call request costs in tokens (tools/heer_fact_check.py: about 8,700)


def case_passes(case: dict[str, Any], spoken: str) -> bool:
    """Her answer keeps the case: every "must" pattern is in it and no "must not" pattern is."""
    text = spoken or ""
    return (all(re.search(p, text, re.I) for p in case.get("must") or [])
            and not any(re.search(p, text, re.I) for p in case.get("must_not") or []))


def _passes(reply: ReplyFn, cfg: dict[str, Any], case: dict[str, Any], n: int) -> tuple[int, list[str]]:
    said = [reply(cfg, case.get("history") or [], case["line"]) for _ in range(n)]
    return sum(case_passes(case, s) for s in said), said


def run(case: dict[str, Any], old_cfg: dict[str, Any], new_cfg: dict[str, Any], reply: ReplyFn,
        bank: list[dict[str, Any]] = (), n: int = DEFAULT_N, k: int = DEFAULT_K) -> dict[str, Any]:
    """{result: passed | failed, reasons, old: {passed, n}, new: {passed, n}, regressions: [...], samples}."""
    if not 1 <= k <= n:
        raise ValueError("k must be between 1 and n")
    old_ok, old_said = _passes(reply, old_cfg, case, n)
    new_ok, new_said = _passes(reply, new_cfg, case, n)
    reasons = []
    if n - old_ok < k:
        reasons.append(f"the case doesn't fail on the old settings ({n - old_ok} of {n} broke it, {k} needed): it "
                       "doesn't show the problem")
    if new_ok < k:
        reasons.append(f"the new settings don't fix it ({new_ok} of {n} kept it, {k} needed)")
    regressions = []
    for other in bank:
        before, _ = _passes(reply, old_cfg, other, n)
        if before < k:
            continue  # it didn't hold before either: not a regression of this change
        after, said = _passes(reply, new_cfg, other, n)
        if after < k:
            regressions.append({"case": other.get("name") or other["line"][:60], "old": before, "new": after,
                                "sample": said[0][:200] if said else ""})
    if regressions:
        reasons.append(f"{len(regressions)} earlier case(s) now fail")
    return {"result": "failed" if reasons else "passed", "reasons": reasons, "k": k, "n": n,
            "old": {"passed": old_ok, "n": n}, "new": {"passed": new_ok, "n": n}, "regressions": regressions,
            "samples": {"old": old_said[0][:300] if old_said else "", "new": new_said[0][:300] if new_said else ""},
            "bank": len(bank)}


def estimate(bank_size: int, n: int = DEFAULT_N) -> dict[str, Any]:
    """The most a gate run can send: the case on both versions, and every bank case on both (before the notes and
    readings a live call adds, about one more request per reply)."""
    replies = 2 * n * (1 + bank_size)
    return {"requests": replies * 2, "tokens": replies * TOKENS_PER_REPLY}
