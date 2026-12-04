"""The paid test gate of a change proposal (roadmap G2, app/services/review/gate.py), on the live AI model.

For proposal N: its regression case is answered on the settings before and after the change, each RUNS times, and so is
every case of an earlier applied proposal (the regression bank). Each reply is built exactly as a live call builds it and
goes through the session's own last steps (tools/heer_fact_check.py: live_notes, own_answer, heard). The result is
written to the proposal (the only thing this tool writes).

  .venv/Scripts/python.exe tools/proposal_gate.py --proposal 7 [--runs 3 --k 2] [--db path]
Without --max-requests and --max-usd it only shows its plan (free): agree those with the user first. Every request is
recorded (tools/ai_budget.py). Reads backend/.env for the OpenAI key (never printed).
"""
from __future__ import annotations

import argparse
import copy
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--proposal", type=int, required=True)
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--k", type=int, default=2)
    ap.add_argument("--db", default=str(BACKEND / "data" / "voice_agent.db"))
    from tools.ai_budget import add_arguments
    add_arguments(ap)
    args = ap.parse_args()
    os.environ["DATABASE_URL"] = "sqlite:///" + Path(args.db).as_posix()
    sys.path.insert(0, str(BACKEND))

    from openai import OpenAI

    from app.services import agent_config
    from app.services.ai_params import request_settings
    from app.services.prompts import lead_context, static_system_prompt
    from app.services.review import gate, proposals
    from tools import heer_fact_check as fc
    from tools.ai_budget import BudgetStop, approved, guarded, openai_key

    p = proposals.get(args.proposal)
    if p["target_kind"] in proposals.TICKETS or not p["case"]:
        sys.exit("This proposal has no test case to run (a ticket, or no case yet).")
    bank = [{**x["case"], "name": f"proposal #{x['id']}"} for x in proposals.list_proposals("applied")
            if x["case"] and x["id"] != p["id"]]
    plan = gate.estimate(len(bank), args.runs)
    budget = approved(args, "proposal_gate", f"proposal #{p['id']}: the case and {len(bank)} bank case(s) x "
                      f"{args.runs} on both versions: up to about {plan['requests']} requests and {plan['tokens']:,} tokens")

    env = {}
    for line in open(BACKEND / ".env", encoding="utf-8"):
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"')
    client = guarded(OpenAI(api_key=openai_key(env), max_retries=0), budget)
    model = env.get("OPENAI_MODEL", "gpt-4.1-mini")
    temperature, max_tokens = float(env.get("LLM_TEMPERATURE", 0.6)), int(env.get("LLM_MAX_TOKENS", 120))
    old_cfg = agent_config.load_agent_settings()
    new_cfg = {**copy.deepcopy(old_cfg), p["target_key"]: p["proposed_value"]}
    if old_cfg.get(p["target_key"]) == p["proposed_value"]:  # already applied: compare with what it replaced
        old_cfg = {**old_cfg, p["target_key"]: p["base_value"]}

    def reply(cfg: dict, history: list[dict], line: str) -> str:
        msgs = [{"role": "assistant", "content": fc.OPENING}, {"role": "user", "content": "हाँ बोलिए"},
                {"role": "assistant", "content": fc.ASKED},
                *({"role": "assistant" if h["role"] == "agent" else "user", "content": h["text"]} for h in history),
                {"role": "user", "content": line}]
        notes, stub = fc.live_notes(cfg, msgs, client)
        ours = fc.own_answer(stub, notes)
        if ours is None:
            details = lead_context({"name": "Rahul"}, "", direction="outbound", now=fc.MON_11, cfg=cfg)
            r = client.chat.completions.create(**request_settings(max_tokens, temperature, model=model), messages=[
                {"role": "system", "content": static_system_prompt(cfg, "outbound", None)},
                {"role": "system", "content": details}, *msgs, *({"role": "system", "content": n} for n in notes)])
            ours = (r.choices[0].message.content or "").strip()
        spoken, _, _ = fc.heard(ours, stub, notes, client)
        return spoken

    try:
        result = gate.run(p["case"], old_cfg, new_cfg, reply, bank, n=args.runs, k=args.k)
    except BudgetStop as e:
        sys.exit(f"STOPPED, nothing more was sent: {e}")
    result["model"] = model
    proposals.record_gate(p["id"], result)
    print(f"proposal #{p['id']}: {result['result']}  old kept {result['old']['passed']}/{args.runs}, new kept "
          f"{result['new']['passed']}/{args.runs}, regressions {len(result['regressions'])}")
    for r in result["reasons"]:
        print("  -", r)
    print(budget.summary())


if __name__ == "__main__":
    sys.path.insert(0, str(BACKEND))
    main()
