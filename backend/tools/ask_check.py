"""How well the AI reads what a customer asks for (services/ask_reader.py), on the lines where a live call would ask it.

tests/asks_lines.json has 330 lines written by somebody who hadn't seen the rules, with what each asks for. The word
patterns know most of them (tests/test_pressing.py). This sends only the lines they aren't sure about, one request each.

usage: python tools/ask_check.py                                       (free: how many requests it would send)
       python tools/ask_check.py --max-requests 60 --max-usd 0.05      (only with the user's OK, see ai_budget.py)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))
sys.stdout.reconfigure(encoding="utf-8")
os.environ.setdefault("DATABASE_URL", "sqlite:///" + (Path(tempfile.gettempdir()) / "ask-check-unused.db").as_posix())

from openai import OpenAI  # noqa: E402

from app.services import ask_reader  # noqa: E402
from app.services.pressing import asked_for, may_ask  # noqa: E402
from tools.ai_budget import BudgetStop, add_arguments, approved, guarded, openai_key  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    add_arguments(ap)
    args = ap.parse_args()
    rows = json.loads((BACKEND / "tests" / "asks_lines.json").read_text(encoding="utf-8"))
    unsure = [r for r in rows if may_ask(r["text"])]
    budget = approved(args, "ask_check", f"{len(unsure)} lines the patterns aren't sure about: {len(unsure)} requests and about "
                                         f"{len(unsure) * 750:,} tokens")
    env = {}
    for line in open(BACKEND / ".env", encoding="utf-8"):
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"')
    client = guarded(OpenAI(api_key=openai_key(env), max_retries=0), budget)
    extra = missed = 0
    for r in unsure:
        text, want = r["text"], (set(r["asks"]) - asked_for(r["text"])) & may_ask(r["text"])
        reply = client.chat.completions.create(**ask_reader.build_request([], text, [text]))
        got = (ask_reader.parse(reply.choices[0].message.content or "", [text]) or {}).get(text, frozenset())
        extra += bool(got - want)
        missed += bool(want - got)
        if got != want:
            print(f"want {sorted(want) or '-'} got {sorted(got) or '-'} | {text[:160]}")
    print(f"{len(unsure)} lines: {extra} with something they don't ask for, {missed} with something missed")
    print(budget.summary())


if __name__ == "__main__":
    try:
        main()
    except BudgetStop as e:
        sys.exit(f"STOPPED, nothing more was sent: {e}")
