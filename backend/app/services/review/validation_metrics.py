"""How good the review agent is, measured on a frozen validation set (roadmap F4). Pure functions, no database.

The unit is a "moment": one agent reply. Each cell is (transcript, agent turn, mistake category), present or absent.
- The reference ("gold") answer: for a planted transcript, the mistakes planted in it; for a clean one, none; for a
  rehearsal call, the cells where both labellers agree (a cell they disagree on is left out of the reference).
- Precision and recall per category, with 95% Wilson ranges (small samples: the range says how sure we are).
- Cohen's kappa between the two labellers over every cell, and per category.
- Test-retest: kappa between two runs of the same model on the same set (the audit saw the verdict change on 2 of 4
  identical calls). A blind second model is compared the same way, and scored against the reference.
- Planted mistakes found, and serious findings (severity 2 or 3) on clean transcripts.
Acceptance (roadmap F4): kappa >= 0.6, precision >= 0.9 (0.8 is decision 11), recall >= 0.8, at least 18 of 20 planted
mistakes found, no serious finding on a clean transcript.
"""
from __future__ import annotations

import math
from typing import Any, Iterable

Cell = tuple[int, str, str]  # (item id, agent turn "T#", category)

BARS = {"kappa": 0.6, "precision": 0.9, "recall": 0.8, "planted_found": 18 / 20, "serious_on_clean": 0}
MIN_CELLS = 10  # fewer positive reference cells than this: "not enough data", never a pass


def wilson(hits: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    """95% Wilson score range for hits / n (None when n is 0)."""
    if n <= 0:
        return None
    p = hits / n
    den = 1 + z * z / n
    mid = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return round(max(0.0, mid - half), 3), round(min(1.0, mid + half), 3)


def cells_of(findings: dict[int, Iterable[dict[str, Any]]]) -> set[Cell]:
    """{item id: [{turn, category, ...}]} -> its cells (one per item, turn and category)."""
    return {(int(item), str(f["turn"]), str(f["category"])) for item, fs in findings.items() for f in fs or []
            if f.get("turn") and f.get("category")}


def label_cells(item_id: int, moments: dict[str, list[str]]) -> set[Cell]:
    return {(item_id, turn, c) for turn, cats in (moments or {}).items() for c in cats or []}


def kappa(a: set[Cell], b: set[Cell], universe: set[Cell]) -> float | None:
    """Cohen's kappa for two raters marking cells present / absent over `universe` (None: nothing to compare)."""
    n = len(universe)
    if n == 0:
        return None
    a, b = a & universe, b & universe
    both = len(a & b)
    neither = n - len(a | b)
    po = (both + neither) / n
    pa, pb = len(a) / n, len(b) / n
    pe = pa * pb + (1 - pa) * (1 - pb)
    if pe >= 1:
        return 1.0 if po >= 1 else None
    return round((po - pe) / (1 - pe), 3)


def universe_of(moments: dict[int, list[str]], categories: Iterable[str]) -> set[Cell]:
    """Every (item, agent turn, category) cell: {item id: [agent turn ids]}."""
    cats = list(categories)
    return {(item, turn, c) for item, turns in moments.items() for turn in turns for c in cats}


def reference(items: list[dict[str, Any]], labels: dict[int, dict[str, dict[str, list[str]]]],
              categories: Iterable[str]) -> tuple[set[Cell], set[Cell]]:
    """(positive cells, cells with a known answer) for the set.

    items: [{id, source, agent_turns: [T#], planted: [{turn, category}]}]; labels: {item id: {labeller: moments}}."""
    cats = list(categories)
    positive: set[Cell] = set()
    known: set[Cell] = set()
    for it in items:
        cells = {(it["id"], t, c) for t in it["agent_turns"] for c in cats}
        if it["source"] == "planted":
            positive |= {(it["id"], p["turn"], p["category"]) for p in it.get("planted") or []}
            known |= cells
        elif it["source"] == "clean":
            known |= cells
        else:
            by = list((labels.get(it["id"]) or {}).values())
            if len(by) < 2:
                continue  # a call needs two people's labels
            a, b = label_cells(it["id"], by[0]), label_cells(it["id"], by[1])
            positive |= a & b
            known |= cells - (a ^ b)  # agreed cells only
    return positive, known


def precision_recall(found: set[Cell], positive: set[Cell], known: set[Cell],
                     categories: Iterable[str]) -> dict[str, dict[str, Any]]:
    """Per category and overall: tp, fp, fn, precision and recall with their 95% ranges, on the known cells only."""
    out: dict[str, dict[str, Any]] = {}
    found = found & known
    for cat in [*categories, "all"]:
        f = found if cat == "all" else {c for c in found if c[2] == cat}
        p = positive if cat == "all" else {c for c in positive if c[2] == cat}
        tp, fp, fn = len(f & p), len(f - p), len(p - f)
        if cat != "all" and tp + fp + fn == 0:
            continue
        out[cat] = {"tp": tp, "fp": fp, "fn": fn,
                    "precision": round(tp / (tp + fp), 3) if tp + fp else None, "precision_range": wilson(tp, tp + fp),
                    "recall": round(tp / (tp + fn), 3) if tp + fn else None, "recall_range": wilson(tp, tp + fn)}
    return out


def planted_found(items: list[dict[str, Any]], found: set[Cell]) -> tuple[int, int]:
    """(planted mistakes found at their turn with their category, planted mistakes)."""
    planted = {(it["id"], p["turn"], p["category"]) for it in items if it["source"] == "planted"
               for p in it.get("planted") or []}
    return len(planted & found), len(planted)


def serious_on_clean(items: list[dict[str, Any]], results: dict[int, list[dict[str, Any]]]) -> int:
    clean = {it["id"] for it in items if it["source"] == "clean"}
    return sum(1 for item, fs in results.items() if int(item) in clean for f in fs or []
               if int(f.get("severity") or 1) >= 2)


def report(items: list[dict[str, Any]], labels: dict[int, dict[str, dict[str, list[str]]]],
           runs: list[dict[str, Any]], categories: Iterable[str], precision_bar: float = BARS["precision"]
           ) -> dict[str, Any]:
    """Everything the validation page shows. runs: [{id, role, model, results: {item id: [findings]}}], newest first."""
    cats = list(categories)
    moments = {it["id"]: it["agent_turns"] for it in items}
    universe = universe_of(moments, cats)
    positive, known = reference(items, labels, cats)

    # the two labellers, on the calls both labelled
    pairs = {i: list(by.values())[:2] for i, by in labels.items() if len(by) >= 2}
    la = set().union(*(label_cells(i, p[0]) for i, p in pairs.items())) if pairs else set()
    lb = set().union(*(label_cells(i, p[1]) for i, p in pairs.items())) if pairs else set()
    both = {c for c in universe if c[0] in pairs}
    agreement = {"items": len(pairs), "kappa": kappa(la, lb, both),
                 "per_category": {c: kappa({x for x in la if x[2] == c}, {x for x in lb if x[2] == c},
                                           {x for x in both if x[2] == c}) for c in cats
                                  if any(x[2] == c for x in la | lb)}}

    def scored(run: dict[str, Any]) -> dict[str, Any]:
        results = {int(k): v for k, v in (run.get("results") or {}).items()}
        found = cells_of(results)
        hit, planted = planted_found(items, found)
        return {"id": run["id"], "role": run["role"], "model": run["model"],
                "scores": precision_recall(found, positive, known, cats),
                "planted_found": hit, "planted": planted, "serious_on_clean": serious_on_clean(items, results),
                "_found": found, "_judged": set(results)}

    scored_runs = [scored(r) for r in runs]
    primary = next((r for r in scored_runs if r["role"] == "primary"), None)

    def versus(role: str) -> dict[str, Any] | None:
        other = next((r for r in scored_runs if r["role"] == role), None)
        if not primary or not other:
            return None
        judged = primary["_judged"] & other["_judged"]
        cells = {c for c in universe if c[0] in judged}
        return {"run": other["id"], "model": other["model"], "items": len(judged),
                "kappa": kappa(primary["_found"], other["_found"], cells)}

    retest, second = versus("retest"), versus("second")
    checks = None
    if primary:
        overall = primary["scores"].get("all", {})
        enough = len(positive & known) >= MIN_CELLS

        def check(value: Any, ok: bool | None) -> dict[str, Any]:
            return {"value": value, "ok": ok if enough or ok is False else None}

        checks = {
            "kappa": check(agreement["kappa"], None if agreement["kappa"] is None
                           else agreement["kappa"] >= BARS["kappa"]),
            "precision": check(overall.get("precision"), None if overall.get("precision") is None
                               else overall["precision"] >= precision_bar),
            "recall": check(overall.get("recall"), None if overall.get("recall") is None
                            else overall["recall"] >= BARS["recall"]),
            "planted_found": check(f"{primary['planted_found']} of {primary['planted']}", None if not primary["planted"]
                                   else primary["planted_found"] >= math.ceil(BARS["planted_found"] * primary["planted"])),
            "serious_on_clean": {"value": primary["serious_on_clean"], "ok": primary["serious_on_clean"] == 0},
            "test_retest": {"value": retest["kappa"] if retest else None, "ok": None},
            "enough_data": enough,
            "precision_bar": precision_bar,
        }
    for r in scored_runs:
        r.pop("_found")
        r.pop("_judged")
    return {"cells": len(universe), "reference_positive": len(positive), "reference_known": len(known),
            "labellers": agreement, "runs": scored_runs, "retest": retest, "second_model": second,
            "checks": checks}
