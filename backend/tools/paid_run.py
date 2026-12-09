r"""The paid-run kit (SUPER wave 3, W3-2.2): every row of "Paid runs for later" (audit-2026-12-02/lanes/SUPER.md) as ONE
command, built and dry-run only. Nothing here runs for real until the user says "go" with a name and a budget.

  python tools/paid_run.py list                                   what each run costs, unlocks and needs
  python tools/paid_run.py <run> --dry-run [--db <database>] [--model gpt-6-luna] [--proposal N]
        prints the requests, tokens, dollars and the caps tools/ai_budget.py will enforce, then runs the whole run end
        to end on FAKE providers (no key read, every network connection refused) and writes the report it would write.
  python tools/paid_run.py <run> --approved-by "<name>" --budget-usd N [--db ...] [--resume]
        the real run: refused without both. Every request goes through tools/ai_budget.py (the record
        llm-samples/openai-usage.csv, the rate limits), the run stops at the budget, a stopped run continues with
        --resume (finished steps are not repeated, the budget left carries over), and every finished step appends a
        line to the "Spending" section of SUPER.md (--spending-file).

The evaluations are the existing tools (heer_fact_check.py, message_reading_eval.py, llm_compare.py,
proposal_gate.py, the review agent's validation runs); this file only runs them, step by step, each in its own
process, and reads their results. A database is always used through a copy made here.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
sys.path.insert(0, str(BACKEND))

from tools import ai_budget  # noqa: E402

RUNS_DIR = REPO.parent / "Heer-paid-runs"  # PRIVATE, outside the repo: the logs can hold customer lines
LIVE_DB = Path(r"D:\GP3 Voice Agent\backend\data\voice_agent.db")
SUPER_MD = Path(r"C:\Users\deven\.claude\projects\d--GP3-Voice-Agent\audit-2026-12-02\lanes\SUPER.md")
LIVE_MODEL = "gpt-4.1-mini"     # the live calls' model (backend/.env OPENAI_MODEL on 5 Dec)
CANDIDATE = "gpt-6-luna"        # A4's suggested replacement
DRY_KEY = "dry-run-not-a-key"


@dataclass(frozen=True)
class Step:
    name: str
    module: str                       # tools.<x> (a tool step) or "app:validation" (the review agent's own run)
    argv: Callable[[dict], list[str]]  # from the run's context (db copy, model, labels file, ...)
    requests: int                     # this step's share of the row's estimate
    tokens: int


@dataclass(frozen=True)
class Run:
    name: str
    row: str
    title: str
    requests: str
    tokens: str
    usd: tuple[float, float]          # the row's estimate, low / high
    unlocks: tuple[str, ...]
    labels: str | None = None         # the team labels it is judged on (W3-2.1 kinds), or None
    mode: str = "tool"                # tool | app | calls | rides | free | done
    steps: tuple[Step, ...] = ()
    note: str = ""
    needs: tuple[str, ...] = field(default_factory=tuple)  # extra arguments: "proposal", "model"


def _fact(ctx: dict) -> list[str]:
    return ["--db", ctx["db"], "--runs", "3"]


def _reading_calls(ctx: dict) -> list[str]:
    return ["--calls", "95-105", "--db", ctx["db"]]


def _reading_lines(ctx: dict) -> list[str]:
    # (the database copy only adds her next reply per line and the team's answer lines to the objection report)
    return ["--lines", ctx["labels_file"], *(["--db", ctx["db"]] if ctx.get("db") else [])]


def _compare(ctx: dict) -> list[str]:
    return ["--models", LIVE_MODEL, ctx["model"], "--repeats", "2", "--out", str(Path(ctx["dir"]) / "replies")]


def _gate(ctx: dict) -> list[str]:
    return ["--proposal", str(ctx["proposal"]), "--db", ctx["db"]]


# The steps of each run that sends something (what each costs, unlocks and needs: app/services/paid_runs.CATALOGUE,
# the same table the dashboard page shows)
STEPS: dict[str, tuple[Step, ...]] = {
    "a4-model": (Step("fact-check", "tools.heer_fact_check", _fact, 490, 2_735_400),
                 Step("reading", "tools.message_reading_eval", _reading_calls, 314, 628_000),
                 Step("replies", "tools.llm_compare", _compare, 38, 190_000)),
    "reading-calls": (Step("reading", "tools.message_reading_eval", _reading_calls, 314, 628_000),),
    "reading-held-out": tuple(Step(f"reading-{i}", "tools.message_reading_eval", _reading_lines, 830, 1_660_000)
                              for i in (1, 2, 3)),
    "f3-rejudge": (Step("validation", "app:validation:calls", lambda ctx: [], 30, 690_000),),
    "f4-validation": tuple(Step(f"validation-{r}", "app:validation:written", lambda ctx: [], 30, 690_000)
                           for r in ("primary", "retest", "second")),
    "g2-gate": (Step("gate", "tools.proposal_gate", _gate, 200, 1_200_000),),
}


def _runs() -> dict[str, Run]:
    from app.services.paid_runs import CATALOGUE

    return {r["name"]: Run(r["name"], r["row"], r["title"], r["requests"], r["tokens"], tuple(r["usd"]),
                           tuple(r["unlocks"]), r["labels"], r["mode"], STEPS.get(r["name"], ()), r["note"],
                           tuple(x for x in r["needs"] if x != "labels")) for r in CATALOGUE}


_RUNS: dict[str, Run] = {}


def runs() -> dict[str, Run]:
    """Built on first use: a step's process must point the app at its database copy before the app is imported."""
    if not _RUNS:
        _RUNS.update(_runs())
    return _RUNS


def __getattr__(name: str) -> Any:  # paid_run.RUNS, read lazily (PEP 562)
    if name == "RUNS":
        return runs()
    raise AttributeError(name)


# ------------------------------------------------------------------------------------------------ fake providers
def _from_schema(schema: dict) -> Any:
    """The smallest value a JSON schema allows (the fake model's answer to a structured request)."""
    t = schema.get("type")
    if isinstance(t, list):
        t = next((x for x in t if x != "null"), "null")
    if "enum" in schema:
        return schema["enum"][0]
    if t == "object":
        props = schema.get("properties") or {}
        return {k: _from_schema(v) for k, v in props.items() if k in (schema.get("required") or props)}
    if t == "array" and "enum" in (schema.get("items") or {}):
        return [schema["items"]["enum"][0]]  # (a list of choices: its first, so the answer is usable)
    return {"array": [], "string": "", "boolean": False, "integer": 0, "number": 0, "null": None}.get(t, None)


def fake_answer(request: dict) -> str:
    fmt = request.get("response_format") or {}
    if fmt.get("type") == "json_schema":
        return json.dumps(_from_schema((fmt.get("json_schema") or {}).get("schema") or {}), ensure_ascii=False)
    if fmt.get("type") == "json_object":
        return "{}"
    return "जी, ठीक है। कितने pieces चाहिए आपको?"


def _usage(request: dict) -> SimpleNamespace:
    most_in, _ = ai_budget.likely_most(request)
    return SimpleNamespace(prompt_tokens=most_in // 2, completion_tokens=40, total_tokens=most_in // 2 + 40,
                           prompt_tokens_details=SimpleNamespace(cached_tokens=0))


FAULT: dict[str, Any] = {}  # dry-run fault injection (--fake-fail): {"kind": "500" | "429" | "timeout", "every": N}


class FakeAPIError(Exception):
    """What the OpenAI client raises for an error the account answers (status_code), as ai_budget reads it."""

    def __init__(self, status: int):
        super().__init__(f"fake error {status}")
        self.status_code = status


def _maybe_fail() -> None:
    every = int(FAULT.get("every") or 0)
    if every and len(SENT) % every == 0:
        if FAULT["kind"] == "timeout":
            raise TimeoutError("fake timeout (the request may have been charged: counted at its highest likely cost)")
        raise FakeAPIError(int(FAULT["kind"]))


class _FakeCompletions:
    def __init__(self, sent: list[dict]):
        self.sent = sent

    def create(self, **request: Any) -> Any:
        self.sent.append(request)
        _maybe_fail()
        text = fake_answer(request)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text, refusal=None),
                                                        finish_reason="stop")], usage=_usage(request))


class _FakeAsyncCompletions(_FakeCompletions):
    async def create(self, **request: Any) -> Any:  # type: ignore[override]
        self.sent.append(request)
        _maybe_fail()
        text, usage = fake_answer(request), _usage(request)

        async def chunks():
            for part in (text[: len(text) // 2], text[len(text) // 2:]):
                yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=part))], usage=None)
            yield SimpleNamespace(choices=[], usage=usage)
        return chunks()


SENT: list[dict] = []  # every request the fakes answered (in the step's process)


class FakeOpenAI:
    def __init__(self, *args: Any, **kwargs: Any):
        self.chat = SimpleNamespace(completions=_FakeCompletions(SENT))

    def with_options(self, **kwargs: Any) -> "FakeOpenAI":
        return self


class FakeAsyncOpenAI(FakeOpenAI):
    def __init__(self, *args: Any, **kwargs: Any):
        self.chat = SimpleNamespace(completions=_FakeAsyncCompletions(SENT))


class NetworkRefused(OSError):
    pass


SERVICE_PORTS = frozenset({8100, 3100, 8000, 3000, 4040})  # Tara live, the other project, ngrok


def _port(port: Any) -> int | None:
    try:
        return int(port)
    except (TypeError, ValueError):
        return None


def _allowed(address: Any) -> bool:
    """Only this process's own loopback plumbing (asyncio's socket pair on Windows), never a service on this PC."""
    if not (isinstance(address, tuple) and len(address) >= 2):
        return False
    host, port = str(address[0]), _port(address[1])
    return host in ("127.0.0.1", "::1", "localhost") and port not in SERVICE_PORTS


@contextlib.contextmanager
def no_network():
    """Every outgoing connection fails (a dry run must never reach OpenAI, Sarvam or the live backend)."""
    saved = socket.socket.connect, socket.socket.connect_ex, socket.create_connection
    real_connect, real_connect_ex, real_create = saved

    def connect(self: socket.socket, address: Any) -> None:
        if not _allowed(address):
            raise NetworkRefused(f"dry run: no network connection is allowed ({address!r})")
        return real_connect(self, address)

    def connect_ex(self: socket.socket, address: Any) -> int:
        if not _allowed(address):
            raise NetworkRefused(f"dry run: no network connection is allowed ({address!r})")
        return real_connect_ex(self, address)

    def create_connection(address: Any, *args: Any, **kwargs: Any) -> socket.socket:
        if not _allowed(address):
            raise NetworkRefused(f"dry run: no network connection is allowed ({address!r})")
        return real_create(address, *args, **kwargs)

    real_getaddrinfo = socket.getaddrinfo

    def getaddrinfo(host: Any, port: Any, *args: Any, **kwargs: Any) -> Any:
        if host not in (None, "127.0.0.1", "::1", "localhost") or (port is not None and _port(port) in SERVICE_PORTS):
            raise NetworkRefused(f"dry run: no network connection is allowed ({host!r}, {port!r})")
        return real_getaddrinfo(host, port, *args, **kwargs)

    # asyncio on Windows connects through the proactor (ConnectEx), not socket.connect: guard it there too (elsewhere
    # the selector loop uses socket.connect, guarded above; an address by name needs getaddrinfo, guarded above)
    patched: list[tuple[Any, str, Any]] = []

    def guard(owner: Any, name: str, position: int) -> None:
        real = getattr(owner, name, None)
        if real is None:
            return

        def checked(self: Any, *args: Any, **kwargs: Any) -> Any:
            address = args[position] if len(args) > position else None
            if isinstance(address, tuple) and not _allowed(address):
                raise NetworkRefused(f"dry run: no network connection is allowed ({address!r})")
            return real(self, *args, **kwargs)
        patched.append((owner, name, real))
        setattr(owner, name, checked)

    if sys.platform == "win32":
        import asyncio.windows_events as we
        guard(we.IocpProactor, "connect", 1)
    socket.socket.connect = connect  # type: ignore[method-assign]
    socket.socket.connect_ex = connect_ex  # type: ignore[method-assign]
    socket.create_connection = create_connection  # type: ignore[assignment]
    socket.getaddrinfo = getaddrinfo  # type: ignore[assignment]
    try:
        yield
    finally:
        socket.socket.connect, socket.socket.connect_ex, socket.create_connection = saved  # type: ignore[method-assign]
        socket.getaddrinfo = real_getaddrinfo  # type: ignore[assignment]
        for owner, name, real in patched:
            setattr(owner, name, real)


# ------------------------------------------------------------------------------------------------ one step (child)
SETTING_LINE = re.compile(r"^\s*(OPENAI_MODEL|LLM_[A-Z_]+)\s*=\s*(.*?)\s*$")  # non-secret: how replies are asked


def _env_text(dry: bool, model: str | None, env_file: str | None = None) -> str:
    """backend/.env as a tool reads it, in memory only: in a dry run no key at all; for a candidate model the
    OPENAI_MODEL line replaced (nothing is ever written to disk). `env_file`: the .env to read (a worktree has none:
    the live one is read where it is, never copied)."""
    if dry:
        lines = [f"OPENAI_API_KEY={DRY_KEY}"]
    else:
        real = Path(env_file) if env_file else BACKEND / ".env"
        lines = real.read_text(encoding="utf-8").splitlines() if real.exists() else []
    if model:
        lines = [x for x in lines if not x.strip().startswith("OPENAI_MODEL=")] + [f"OPENAI_MODEL={model}"]
    return "\n".join(lines) + "\n"


def _settings_of(db: str | None) -> dict:
    """The saved settings of the database COPY, upgraded and filled as the app (and heer_fact_check) reads them."""
    import copy

    from app.defaults import DEFAULT_AGENT_SETTINGS
    from app.services.agent_config import upgrade_saved
    cfg = copy.deepcopy(DEFAULT_AGENT_SETTINGS)
    if db:
        try:
            con = sqlite3.connect(f"file:{Path(db).as_posix()}?mode=ro", uri=True)
            row = con.execute("select data from agent_settings order by id limit 1").fetchone()
            saved = json.loads(row[0]) if row else {}
            upgrade_saved(saved)
            cfg.update({k: v for k, v in saved.items() if k in DEFAULT_AGENT_SETTINGS})
        except sqlite3.Error:
            pass
    return cfg


class _Log(io.StringIO):
    """A step's printed output (the tools call sys.stdout.reconfigure: nothing to do here)."""

    def reconfigure(self, **kwargs: Any) -> None:
        pass


REQUEST_FIELDS = ["run_id", "attempt", "step", "n", "time_ist", "model", "result", "input_tokens", "cached_tokens",
                  "output_tokens", "est_max_usd", "usd", "run_requests", "run_usd", "cap_requests", "cap_usd", "dry_run"]


def _log_every_request(spec: dict, file: Path) -> None:
    """One row per request of this run (beside ai_budget's own record): the run's id, the step, its number in the
    step, the model, the time, the result, the tokens, the highest likely cost counted BEFORE it was sent
    (est_max_usd) and the cost from its real token counts at list prices (usd; a failed request is counted at its
    highest likely cost, an error the account answered at 0), and the running totals against the caps. OpenAI's own
    bill is the actual cost: it is not readable per request."""
    real_done = ai_budget.Budget._done

    def done(self: Any, model: str, most: float, size: int, entry: list, usage: Any, error: Any) -> None:
        before = self.usd
        real_done(self, model, most, size, entry, usage, error)
        inp = int(getattr(usage, "prompt_tokens", 0) or 0) if error is None and usage is not None else 0
        out = int(getattr(usage, "completion_tokens", 0) or 0) if error is None and usage is not None else 0
        cached = int(getattr(getattr(usage, "prompt_tokens_details", None), "cached_tokens", 0) or 0) \
            if error is None and usage is not None else 0
        status = getattr(error, "status_code", None)
        result = "ok" if error is None and usage is not None else (
            f"error {status}" if status else ("failed: " + type(error).__name__ if error else "stopped early"))
        ai_budget.write_row({
            "run_id": spec.get("run_id", ""), "attempt": spec.get("attempt", ""), "step": spec["step"],
            "n": self.requests, "time_ist": datetime.now(ai_budget.IST).strftime("%Y-%m-%d %H:%M:%S"), "model": model,
            "result": result, "input_tokens": inp, "cached_tokens": cached, "output_tokens": out,
            "est_max_usd": f"{most:.6f}", "usd": f"{self.usd - before:.6f}", "run_requests": self.requests,
            "run_usd": f"{self.usd:.6f}", "cap_requests": self.max_requests, "cap_usd": self.max_usd,
            "dry_run": bool(spec["dry"])}, file, REQUEST_FIELDS)

    ai_budget.Budget._done = done  # type: ignore[method-assign]


def _record_predictions(file: Path) -> None:
    """What the AI reading decided on each line (and what the word rules decided), so the report can show every
    disagreement with the team's labels line by line (message_reading_eval itself prints only the totals)."""
    try:
        from app.services import message_reading as mr
    except Exception:  # noqa: BLE001  (a step that doesn't read messages)
        return
    real_check, real_rules = mr.check, mr.rules_view
    last: dict[str, Any] = {}

    def check(data: Any, history: Any, text: str, cfg: Any, **kwargs: Any) -> Any:
        reading = real_check(data, history, text, cfg, **kwargs)
        last.update(text=text, reading=reading.to_dict() if reading is not None else None)
        if reading is None:  # (an unusable reading: rules_view is not asked for it)
            _write_prediction(file, text, None, None)
        return reading

    def rules_view(history: Any, text: str) -> Any:
        rules = real_rules(history, text)
        if last.get("text") == text:
            _write_prediction(file, text, last.get("reading"), rules)
        return rules

    mr.check, mr.rules_view = check, rules_view  # type: ignore[assignment]


def _write_prediction(file: Path, text: str, reading: Any, rules: Any) -> None:
    from app.services import message_reading as mr
    row = {"text": text, "usable": reading is not None,
           "ai": {k: mr.decision(reading, k) for k in ("asks", "told", "no_calls", "line_check", "cant_hear")}
           if reading is not None else None,
           "rules": {k: (rules or {}).get(k) for k in ("asks", "told", "no_calls", "line_check", "cant_hear")}
           if rules is not None else None,
           "objections": [o.get("kind") for o in (reading or {}).get("objections") or []] if reading else None}
    with open(file, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def run_step(spec: dict) -> dict:
    """Runs one step in THIS process (paid_run starts a process per step): returns what it used."""
    dry, model, out = spec["dry"], spec.get("model"), Path(spec["dir"])
    for line in _env_text(dry, None, spec.get("env_file")).splitlines():  # (the app's own settings: the reading's
        m = SETTING_LINE.match(line)                                       # model, its limits and reasoning effort)
        if m:
            os.environ[m.group(1)] = m.group(2).strip('"')
    if model:
        os.environ["OPENAI_MODEL"] = model
    elif dry:
        os.environ["OPENAI_MODEL"] = LIVE_MODEL  # (a dry run prices the live calls' model, as the real run will)
    if dry:
        os.environ["OPENAI_API_KEY"] = DRY_KEY
        os.environ.pop("OPENAI_TEST_API_KEY", None)
        ai_budget.LOG = out / "dry-openai-usage.csv"
        ai_budget.SARVAM_LOG = out / "dry-sarvam-usage.csv"
        import openai
        openai.OpenAI, openai.AsyncOpenAI = FakeOpenAI, FakeAsyncOpenAI  # type: ignore[misc]
        FAULT.update(spec.get("fake_fail") or {})
    budgets: list[Any] = []
    real_approved = ai_budget.approved

    def approved(args: argparse.Namespace, tool: str, plan: str) -> Any:
        b = real_approved(args, tool, plan)
        budgets.append(b)
        return b

    ai_budget.approved = approved  # type: ignore[assignment]
    _log_every_request(spec, out / "requests.csv")
    _record_predictions(out / f"{spec['step']}.predictions.jsonl")
    log = _Log()
    code: int | str | None = 0
    stack = contextlib.ExitStack()
    if dry:
        stack.enter_context(no_network())
    with stack, contextlib.redirect_stdout(log):
        try:
            if spec["module"].startswith("app:validation"):
                result = _validation_step(spec)
            else:
                result = _tool_step(spec, approved)
        except SystemExit as e:
            code, result = e.code, {}
        except ai_budget.BudgetStop as e:
            code, result = 2, {"stopped": str(e)}
        except Exception as e:  # noqa: BLE001  (a request failed and the tool gave up: what it spent still counts)
            import traceback
            traceback.print_exc(file=log)
            code, result = 1, {"stopped": f"the tool stopped on an error: {type(e).__name__}: {str(e)[:200]}"}
    b = budgets[0] if budgets else None
    used = {"requests": b.requests if b else 0, "tokens": b.tokens if b else 0, "usd": round(b.usd, 4) if b else 0.0,
            "stopped": (b.stopped if b else "") or result.get("stopped", ""), "exit": code, **result}
    if dry:
        used["fake_requests"] = len(SENT)
    (out / f"{spec['step']}.log").write_text(log.getvalue(), encoding="utf-8")
    return used


def _tool_step(spec: dict, approved: Callable) -> dict:
    import builtins
    import importlib
    import urllib.request

    mod = importlib.import_module(spec["module"])
    view = Path(spec["dir"]) / "backend"          # the tool's outputs go under the run's folder
    env_file_names = {(mod.BACKEND / ".env").resolve() if hasattr(mod, "BACKEND") else None}
    text = _env_text(spec["dry"], spec.get("model"), spec.get("env_file"))
    real_open = builtins.open

    def open_(file: Any, *args: Any, **kwargs: Any) -> Any:
        p = Path(str(file))
        if p.name == ".env" and (p.parent == view or p.resolve() in env_file_names):
            return io.StringIO(text)
        return real_open(file, *args, **kwargs)

    mod.open = open_  # (a module-level name: only this tool's own open() calls see it)
    if hasattr(mod, "BACKEND"):
        mod.BACKEND = view
        view.mkdir(parents=True, exist_ok=True)
    if hasattr(mod, "approved"):
        mod.approved = approved
    # llm_compare reads the saved settings from Tara (port 8100): every step reads the same database copy instead, so
    # a run never touches the live backend and doesn't need Tara to be up (dry and real alike)
    cfg = _settings_of(spec.get("db"))

    def urlopen(url: Any, *args: Any, **kwargs: Any) -> Any:
        if "127.0.0.1:8100/api/settings" not in str(getattr(url, "full_url", url)):
            raise NetworkRefused(f"paid_run: only the settings are served from the database copy ({url!r})")
        return io.BytesIO(json.dumps(cfg, ensure_ascii=False).encode("utf-8"))
    urllib.request.urlopen = urlopen  # type: ignore[assignment]
    sys.argv = [spec["module"], *spec["argv"]]
    mod.main()
    return {}


def _validation_step(spec: dict) -> dict:
    """The review agent's validation run on a database COPY: create the set, judge it (fake model in a dry run; a real
    run is started on the dashboard, never here), and its numbers."""
    if not spec["dry"]:
        raise SystemExit("the review agent's runs start on the dashboard (Call review -> Is the review agent right?)")
    os.environ["DATABASE_URL"] = "sqlite:///" + Path(spec["db"]).as_posix()
    import asyncio

    from app import models  # noqa: F401
    from app.db import SessionLocal
    from app.models import ValidationRun
    from app.services import agent_config
    from app.services.review import agent as review
    from app.services.review import validation


    async def judge(model: str, messages: list[dict], max_out: int, *, effort: str | None = None) -> tuple[dict, int]:
        SENT.append({"model": model, "messages": messages})
        return {"issues": [], "score_check": None, "knowledge_gaps": []}, 0

    review._ask_json = judge  # type: ignore[assignment]
    calls = spec["module"].endswith(":calls")
    try:
        made = validation.create_set("paid_run dry run", "paid_run", call_ids=None if calls else [], written=not calls)
    except validation.ValidationError:  # (no rehearsal call in this database: the written transcripts instead)
        made = validation.create_set("paid_run dry run", "paid_run", call_ids=[], written=True)
    with SessionLocal() as db:
        run = ValidationRun(set_id=made["id"], model="gpt-5.5", role="primary", started_by="paid_run", results={})
        db.add(run)
        db.commit()
        run_id = run.id
    asyncio.run(validation._execute(run_id, made["id"], "gpt-5.5", agent_config.load_agent_settings()))
    report = validation.set_report(made["id"])
    est = validation.estimate(made["id"], "gpt-5.5")  # (what the page would show before a real run)
    print(f"validation set #{made['id']}: {made['items']} transcripts judged (fake model); a real run: "
          f"{est['requests']} requests, {est['tokens']:,} tokens, ${est['usd']} at gpt-5.5")
    return {"validation": {"items": made["items"], "checks": report.get("checks"), "estimate": est}}


# ------------------------------------------------------------------------------------------------ the run (parent)
HEADROOM = 0.10  # of the budget left, never handed to a tool: a request's cost is known only after it, and the guard
                 # counts it before at its highest LIKELY size (bytes / 3 + its answer limit), which may be a little low


def _caps(run: Run, budget_usd: float, spent: dict) -> dict:
    """What ai_budget will enforce for the rest of the run: requests (the tools' plans + 20%), tokens likewise, and
    90% of the dollars left (HEADROOM): the approved budget is a ceiling the run cannot reach, not a target."""
    most_req = int(sum(s.requests for s in run.steps) * 1.2)
    most_tok = int(sum(s.tokens for s in run.steps) * 1.2)
    return {"max_requests": max(0, most_req - spent["requests"]),
            "max_usd": round((budget_usd - spent["usd"]) * (1 - HEADROOM), 4),
            "max_tokens": max(0, most_tok - spent["tokens"])}


def plan_text(run: Run, budget_usd: float, model: str | None) -> str:
    caps = _caps(run, budget_usd, {"requests": 0, "tokens": 0, "usd": 0.0})
    price = ai_budget.PRICES.get(model or LIVE_MODEL)
    lines = [f"RUN {run.name} (row {run.row}): {run.title}",
             f"  estimate: {run.requests} requests, {run.tokens} tokens, ${run.usd[0]:g}-{run.usd[1]:g}",
             f"  unlocks: {', '.join(run.unlocks)}",
             f"  labels it is judged on: {run.labels or 'none'}"]
    if run.steps:
        lines.append(f"  caps (tools/ai_budget.py): at most {caps['max_requests']:,} requests, {caps['max_tokens']:,} "
                     f"tokens and ${caps['max_usd']:.2f}; 30 requests and 100,000 tokens a minute; record "
                     f"{ai_budget.LOG}")
        if price:
            lines.append(f"  price of {model or LIVE_MODEL}: ${price[0]} in / ${price[2]} out per million tokens")
        for s in run.steps:
            lines.append(f"  step {s.name}: {s.module} (~{s.requests:,} requests, ~{s.tokens:,} tokens)")
    if run.note:
        lines.append(f"  note: {run.note}")
    return "\n".join(lines)


def _copy_db(db: Path | None, folder: Path) -> str:
    target = folder / "db-copy.db"
    if db is not None and db.exists():  # (SQLite's backup API, read-only: a plain file copy can miss the -wal file)
        src, dst = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True), sqlite3.connect(target)
        try:
            src.backup(dst)
        finally:
            src.close()
            dst.close()
    else:  # (no database: an empty one, with the default settings)
        os.environ["DATABASE_URL"] = "sqlite:///" + target.as_posix()
        con = sqlite3.connect(target)
        from app.defaults import DEFAULT_AGENT_SETTINGS
        con.execute("create table if not exists agent_settings (id integer primary key, data text)")
        con.execute("insert or replace into agent_settings values (1, ?)", (json.dumps(DEFAULT_AGENT_SETTINGS),))
        con.execute("create table if not exists transcript_turns (id integer primary key, call_id integer, role text, "
                    "text text)")
        con.commit()
        con.close()
    return target.as_posix()


def run_dir(run: Run, dry: bool, model: str | None, root: Path | None = None) -> Path:
    tag = f"-{model or CANDIDATE}" if "model" in run.needs else ""
    return (root or RUNS_DIR) / f"{run.name}{tag}{'-dry' if dry else ''}"


def append_spending(file: Path, line: str) -> None:
    """Under SUPER.md's "## Spending" heading, after its last line (before the next heading, or at the end)."""
    text = file.read_text(encoding="utf-8") if file.exists() else "## Spending\n"
    lines = text.split("\n")
    try:
        start = next(i for i, x in enumerate(lines) if x.strip() == "## Spending")
    except StopIteration:
        lines += ["", "## Spending"]
        start = len(lines) - 1
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    while end > start + 1 and not lines[end - 1].strip():
        end -= 1
    lines.insert(end, line)
    file.write_text("\n".join(lines), encoding="utf-8")


def execute(run: Run, *, dry: bool, budget_usd: float | None, approved_by: str | None, db: Path | None,
            model: str | None, proposal: int | None, labels_file: str | None, resume: bool,
            spending_file: Path | None, root: Path | None = None, python: str = sys.executable,
            env_file: Path | None = None, fake_fail: dict | None = None) -> dict:
    if run.mode in ("calls", "rides", "done", "free") or not run.steps:
        print(plan_text(run, budget_usd or run.usd[1], model))
        print(f"\n{run.name}: nothing to send ({run.mode}). {run.note}")
        found = verdicts(run, {}, {}, None)
        for name, v in found.items():
            print(f"{name}: {v['verdict']} ({v['why']})")
        if run.name == "lead-engine":
            print("the free report: python tools/eval_labels.py report --db <database>")
        return {"run": run.name, "mode": run.mode, "steps": {}, "verdicts": found}
    if run.mode == "app" and not dry:
        raise SystemExit(f"{run.name}: {run.note}")
    if "proposal" in run.needs and proposal is None:
        if not dry:
            raise SystemExit("give --proposal N (the change proposal to gate)")
        proposal = 1
    if run.labels == "reading" and not labels_file:
        if dry:
            labels_file = _sample_labels()
        else:
            raise SystemExit("give --labels <the frozen held-out reading labels> (tools/eval_labels.py freeze)")
    budget = budget_usd if budget_usd is not None else run.usd[1]
    folder = run_dir(run, dry, model, root)
    state_file = folder / "state.json"
    if dry and folder.exists():
        shutil.rmtree(folder)
    if not dry and state_file.exists() and not resume:
        state = json.loads(state_file.read_text(encoding="utf-8"))
        if any(not s.get("done") for s in state["steps"].values()) or len(state["steps"]) < len(run.steps):
            raise SystemExit(f"{run.name} stopped half way ({state_file}): continue with --resume")
    folder.mkdir(parents=True, exist_ok=True)
    state = json.loads(state_file.read_text(encoding="utf-8")) if resume and state_file.exists() else \
        {"run": run.name, "run_id": f"{run.name}-{datetime.now():%Y%m%d-%H%M%S}{'-dry' if dry else ''}",
         "budget_usd": budget, "approved_by": approved_by, "model": model, "steps": {}}
    if resume and state.get("budget_usd") is not None and budget_usd is not None and budget_usd != state["budget_usd"]:
        print(f"(the budget is now ${budget_usd:g}; it was ${state['budget_usd']:g})")
        state["budget_usd"] = budget_usd
    state.pop("stopped", None)  # (a resumed run is judged on how it ends now)
    budget = state["budget_usd"]
    if "model" in run.needs:
        model = model or state.get("model") or CANDIDATE
        state["model"] = model
    print(("DRY RUN on fake providers: nothing is sent, no key is read.\n" if dry else "") + plan_text(run, budget, model))
    tmp = Path(tempfile.mkdtemp(prefix="paid-run-db-"))  # (the copy never lands in the repo; removed at the end)
    ctx = {"db": _copy_db(db, tmp), "model": model or CANDIDATE, "proposal": proposal, "labels_file": labels_file,
           "dir": str(folder), "env_file": str(env_file) if env_file and not dry else None,
           "attempt": f"{datetime.now():%Y%m%d-%H%M%S}", "fake_fail": fake_fail if dry else None}
    prepared = _prepare(ctx["db"], proposal if dry and "proposal" in run.needs else None, python)
    if prepared.get("proposal"):
        print(f"(dry run: proposal #{proposal} is not in the copy; a sample proposal #{prepared['proposal']} is gated)")
        ctx["proposal"] = prepared["proposal"]
    try:
        _steps(run, state, state_file, ctx, folder, dry, budget, approved_by, spending_file, python)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    report = write_report(run, state, folder, dry, ctx["labels_file"])
    for name, v in report["verdicts"].items():
        print(f"{name}: {v['verdict']} ({v['why']})" + ("  [dry run: fake answers]" if dry else ""))
    if state.get("stopped"):
        print(f"STOPPED: {state['stopped']}. Continue with --resume (the budget left carries over).")
    print(f"report: {folder / 'report.md'}")
    return report


def _steps(run: Run, state: dict, state_file: Path, ctx: dict, folder: Path, dry: bool, budget: float,
           approved_by: str | None, spending_file: Path | None, python: str) -> None:
    for step in run.steps:
        done = state["steps"].get(step.name, {})
        if done.get("done"):
            print(f"step {step.name}: done before (${done.get('usd', 0):.3f}), skipped")
            continue
        spent = _spent(state)
        caps = _caps(run, budget, spent)
        if caps["max_usd"] <= 0 or caps["max_requests"] <= 0 or caps["max_tokens"] <= 0:
            state["stopped"] = "the approved budget is used"
            break
        argv = [*step.argv(ctx), "--max-requests", str(caps["max_requests"]), "--max-usd", str(caps["max_usd"]),
                "--max-tokens", str(caps["max_tokens"])]
        if dry:
            argv += ["--rpm", "100000", "--tpm", "1000000000"]
        spec = {"module": step.module, "argv": argv, "dry": dry, "model": ctx["model"] if "model" in run.needs else None,
                "dir": str(folder), "step": step.name, "db": ctx["db"], "env_file": ctx.get("env_file"),
                "run_id": state.get("run_id", run.name), "attempt": ctx["attempt"], "fake_fail": ctx["fake_fail"]}
        try:
            used = _child(spec, python)
        except KeyboardInterrupt:  # Ctrl+C: what the step's requests spent (its own log) is saved before stopping
            used = {**_logged(folder / "requests.csv", spec), "exit": "interrupted",
                    "stopped": "interrupted (Ctrl+C): continue with --resume"}
            state["steps"][step.name] = {**used, "done": False}
            if done:
                earlier = state.setdefault("earlier", {"requests": 0, "tokens": 0, "usd": 0.0})
                for k in earlier:
                    earlier[k] = round(earlier[k] + done.get(k, 0), 4)
            state["stopped"] = used["stopped"]
            state_file.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
            raise
        used["done"] = used.get("exit") in (0, None) and not used.get("stopped")
        if done:  # (an earlier, stopped attempt of this step: what it used still counts)
            earlier = state.setdefault("earlier", {"requests": 0, "tokens": 0, "usd": 0.0})
            for k in earlier:
                earlier[k] = round(earlier[k] + done.get(k, 0), 4)
        state["steps"][step.name] = used
        state_file.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"step {step.name}: {used['requests']} requests, {used['tokens']:,} tokens, ${used['usd']:.3f}"
              + (f" ({used.get('fake_requests', 0)} answered by the fake)" if dry else "")
              + (f". STOPPED: {used['stopped']}" if used.get("stopped") else ""))
        if not dry and spending_file is not None and used["requests"]:
            append_spending(spending_file, f"- {datetime.now():%Y-%m-%d %H:%M}, paid_run {run.name} step {step.name}"
                            f"{' (' + ctx['model'] + ')' if 'model' in run.needs else ''}: {used['requests']} requests, "
                            f"{used['tokens']:,} tokens, ~${used['usd']:.2f} (approved by {approved_by}, budget "
                            f"${budget:g}). Record: llm-samples/openai-usage.csv.")
        if not used["done"]:
            state["stopped"] = used.get("stopped") or f"exit {used.get('exit')}"
            break
    state_file.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


def _prepare(db: str, proposal: int | None, python: str) -> dict:
    p = subprocess.run([python, str(Path(__file__).resolve()), "_prepare", db, *([str(proposal)] if proposal else [])],
                       cwd=str(BACKEND), env={**os.environ, "PYTHONIOENCODING": "utf-8", "OPENAI_API_KEY": DRY_KEY},
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if p.returncode != 0:
        raise SystemExit(f"couldn't prepare the database copy: {(p.stderr or p.stdout)[-600:]}")
    return json.loads(p.stdout.strip().splitlines()[-1])


def _logged(file: Path, spec: dict) -> dict:
    """What a step's requests used, from the per-request log (for a step whose process died before reporting)."""
    import csv
    rows = [r for r in (csv.DictReader(open(file, encoding="utf-8")) if file.exists() else [])
            if r["attempt"] == str(spec.get("attempt")) and r["step"] == spec["step"]]
    return {"requests": len(rows), "tokens": sum(int(r["input_tokens"]) + int(r["output_tokens"]) for r in rows),
            "usd": round(sum(float(r["usd"]) for r in rows), 6)}


def _spent(state: dict) -> dict:
    """Everything the run used so far: its steps and the stopped attempts they replaced."""
    earlier = state.get("earlier") or {}
    return {k: round(sum(s.get(k, 0) for s in state["steps"].values()) + earlier.get(k, 0), 4)
            for k in ("requests", "tokens", "usd")}


def _child(spec: dict, python: str) -> dict:
    f = Path(spec["dir"]) / f"{spec['step']}.spec.json"
    f.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    if spec["dry"]:
        env["OPENAI_API_KEY"] = DRY_KEY
        env.pop("OPENAI_TEST_API_KEY", None)
    p = subprocess.run([python, str(Path(__file__).resolve()), "_step", str(f)], cwd=str(BACKEND), env=env,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = Path(spec["dir"]) / f"{spec['step']}.result.json"
    if out.exists():
        return json.loads(out.read_text(encoding="utf-8"))
    spent = _logged(Path(spec["dir"]) / "requests.csv", spec)  # (the process died: its own record of what it spent)
    lines = [x for x in (p.stderr or p.stdout or "").splitlines() if x.strip()]
    (Path(spec["dir"]) / f"{spec['step']}.error.txt").write_text(p.stderr or p.stdout or "", encoding="utf-8")
    return {**spent, "exit": p.returncode,
            "stopped": f"the step's process failed: {lines[-1] if lines else 'no output'} "
                       f"(full error: {spec['step']}.error.txt)"}


def _sample_labels() -> str:
    """A dry run's stand-in for the held-out reading labels (three written lines, not customer data)."""
    f = Path(tempfile.mkdtemp(prefix="paid-run-labels-")) / "sample-reading-labels.json"
    f.write_text(json.dumps([
        {"text": "rate क्या है आपका?", "before": [], "labels": {"asks": True, "told": False}},
        {"text": "मैंने बताया ना, 2000 pieces", "before": [], "labels": {"asks": False, "told": True}},
        {"text": "hello? आवाज़ नहीं आ रही", "before": [], "labels": {"cant_hear": True, "asks": False}}],
        ensure_ascii=False), encoding="utf-8")
    return str(f)


# ------------------------------------------------------------------------------------------------ results
READING_LINE = re.compile(r"^(reading|rules)\s+(\w+)\s+recall (\d+)% precision (\d+)%", re.M)
FACT_LINE = re.compile(r"^(\d+)/(\d+) replies kept the rules", re.M)


def parse_results(folder: Path, state: dict, labels: list[dict] | None = None) -> dict:
    """What each step's own output says (its log, its files), and with `labels` each reading step line by line
    against them."""
    out: dict[str, Any] = {}
    for name in state["steps"]:
        log = folder / f"{name}.log"
        text = log.read_text(encoding="utf-8") if log.exists() else ""
        got: dict[str, Any] = {}
        for who, key, recall, precision in READING_LINE.findall(text):
            got.setdefault(who, {})[key] = {"recall": int(recall) / 100, "precision": int(precision) / 100}
        m = re.search(r"^OBJECTION_SCORES (\{.*\})$", text, re.M)
        if m:
            got["objections"] = json.loads(m.group(1))
        m = re.search(r"^(\d+) messages, (\d+) unusable readings", text, re.M)
        if m:
            got["messages"], got["unusable"] = int(m.group(1)), int(m.group(2))
        m = FACT_LINE.search(text)
        if m:
            got["fact_check"] = {"passed": int(m.group(1)), "total": int(m.group(2))}
        replies = folder / "replies" / "results.json"
        if name == "replies" and replies.exists():
            data = json.loads(replies.read_text(encoding="utf-8"))
            got["replies"] = {m: _median([r["sentence_ms"] for r in v["runs"]]) for m, v in data["results"].items()}
        preds = folder / f"{name}.predictions.jsonl"
        if preds.exists():
            rows = [json.loads(x) for x in preds.read_text(encoding="utf-8").splitlines() if x.strip()]
            got["readings"] = {"lines": len(rows), "unusable": sum(1 for r in rows if not r["usable"]),
                               "ai_vs_rules": sum(1 for r in rows if r["usable"] and r["rules"] is not None and
                                                  any(bool(r["ai"][k]) != bool(r["rules"].get(k)) for k in r["ai"]))}
            if labels is not None:
                from tools import eval_labels as ev
                got["vs_labels"] = ev.compare_lines(rows, labels)
        if state["steps"][name].get("validation"):
            got["validation"] = state["steps"][name]["validation"]
        out[name] = got
    return out


def _median(xs: list[float]) -> float | None:
    xs = sorted(xs)
    return None if not xs else (xs[len(xs) // 2] if len(xs) % 2 else (xs[len(xs) // 2 - 1] + xs[len(xs) // 2]) / 2)


def verdicts(run: Run, results: dict, state: dict, labels_file: str | None) -> dict:
    """The decision rule of each switch this run can unlock, applied to its results (tools/eval_labels.py)."""
    from tools import eval_labels as ev

    if run.name == "a4-model":
        return ev.a4_verdict(results, LIVE_MODEL, state.get("model") or CANDIDATE)
    if run.name == "reading-held-out":
        labels = json.loads(Path(labels_file).read_text(encoding="utf-8")) if labels_file else []
        comparisons = [results[s.name]["vs_labels"] for s in run.steps if (results.get(s.name) or {}).get("vs_labels")]
        scored = [results[s.name] for s in run.steps if s.name in results]
        repeats = [ev.as_repeat(c) for c in comparisons] if len(comparisons) == len(run.steps) else scored
        by_lines = ev.objections_verdict(comparisons)  # CHAT_2: the kit's line-by-line comparison with the labels
        by_scores = ev.objections_verdict([r["objections"] for r in scored if r.get("objections")])  # CHAT_1
        return {**ev.reading_verdicts(repeats, labels), **ev.combine_objection_verdicts(by_lines, by_scores)}
    if run.name == "reading-calls":
        return {"(no switch)": {"verdict": "shadow numbers only", "why": "calls 95-105 have no team labels and are "
                                "seen: they show where reading and rules disagree, not who is right"}}
    if run.name == "objections":
        return ev.objections_verdict()
    if run.mode == "app":
        return {"review agent": {"verdict": "on the dashboard", "why": "the validation page applies its own checks "
                                 "(two labellers' kappa, the decision-11 precision bar, planted mistakes found)"}}
    if run.name == "g2-gate":
        return {"the proposal": {"verdict": "the gate's own result", "why": "proposal_gate.py writes passed / failed "
                                 "to the proposal (see the step's log)"}}
    return {}


def write_report(run: Run, state: dict, folder: Path, dry: bool, labels_file: str | None = None) -> dict:
    labels = json.loads(Path(labels_file).read_text(encoding="utf-8")) if labels_file and run.labels == "reading" else None
    results = parse_results(folder, state, labels)
    rules = verdicts(run, results, state, labels_file)
    total = _spent(state)
    report = {"run": run.name, "row": run.row, "title": run.title, "dry_run": dry, "when": f"{datetime.now():%Y-%m-%d %H:%M}",
              "model": state.get("model"), "approved_by": state.get("approved_by"), "budget_usd": state.get("budget_usd"),
              "used": total, "stopped": state.get("stopped"), "steps": state["steps"], "results": results,
              "unlocks": list(run.unlocks), "labels": run.labels, "verdicts": rules}
    (folder / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    md = [f"# {run.title} ({'DRY RUN, fake providers' if dry else 'paid run'})", "",
          f"Run `{run.name}` (row {run.row}), {report['when']}. Used: {total['requests']} requests, "
          f"{int(total['tokens']):,} tokens, ~${total['usd']:.3f}" + (" (fake: nothing was sent)" if dry else "") + ".",
          "" if not state.get("stopped") else f"**STOPPED:** {state['stopped']} (continue with --resume).", "",
          "| Step | Requests | Tokens | US$ | Finished |", "|---|---|---|---|---|"]
    for name, s in state["steps"].items():
        md.append(f"| {name} | {s.get('requests', 0)} | {s.get('tokens', 0):,} | {s.get('usd', 0):.3f} | "
                  f"{'yes' if s.get('done') else 'no'} |")
    md += ["", "## What the decision rules say" + (" (DRY RUN: fake answers, NOT a result)" if dry else ""), ""]
    md += [f"- **{name}**: {v['verdict']} ({v['why']})" for name, v in rules.items()] or ["- (this run unlocks no switch)"]
    for name, got in results.items():
        cmp_ = got.get("vs_labels")
        if not cmp_:
            continue
        m = cmp_["missing"]
        md += ["", f"## {name}: the AI vs the team's labels (PRIVATE: customer lines)", "",
               "| Decision | Labelled yes | AI precision | AI recall | Word rules precision | Word rules recall |",
               "|---|---|---|---|---|---|"]
        for k, d in cmp_["decisions"].items():
            f = (lambda v: "-" if v is None else f"{v:.0%}")
            md.append(f"| {k} | {d['ai']['yes_labels']} | {f(d['ai']['precision'])} | {f(d['ai']['recall'])} | "
                      f"{f(d['rules']['precision'])} | {f(d['rules']['recall'])} |")
        md += ["", f"Missing: {m['no_prediction']} lines without a prediction, {m['unusable_reading']} unusable "
                   f"readings, {m['text_mismatch']} out of order, labels left open (labellers disagreed): "
                   f"{m['label_left_open']}.", "", f"Disagreements ({len(cmp_['disagreements'])}):", ""]
        md += [f"- line {x['line']} [{x['decision']}] team {x['team']}, AI {x['ai']}, rules {x['rules']}: {x['text']}"
               for x in cmp_["disagreements"][:200]]
    md += ["", "## Results", "", "```", json.dumps(results, ensure_ascii=False, indent=1), "```"]
    (folder / "report.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    return report


# ------------------------------------------------------------------------------------------------ command line
def prepare_copy(db: str, sample_proposal: int | None) -> dict:
    """In its own process, on the COPY only: the columns and tables the app adds when it starts (a copy of an older
    database lacks them), and for a dry run of the G2 gate a sample proposal when the copy has none with that id."""
    os.environ["DATABASE_URL"] = "sqlite:///" + Path(db).as_posix()
    from app import models  # noqa: F401
    from app.db import SessionLocal, engine
    from app.models import ChangeProposal
    from tools.eval_labels import _up_to_date

    _up_to_date(engine)  # (the app's start-up rule for tables and columns, without starting the app)
    out: dict[str, Any] = {}
    if sample_proposal is not None:
        with SessionLocal() as s:
            if s.get(ChangeProposal, sample_proposal) is None:
                from app.services.review import proposals
                made = proposals.create(
                    source="finding", target_kind="setting", target_key="learned_rules", by="paid_run dry run",
                    title="Sample (dry run): don't ask the quantity again",
                    proposed_value="- जब customer पहले ही quantity बता चुका हो, तो quantity दोबारा मत पूछिए।",
                    case={"history": [{"role": "agent", "text": "कितने pieces चाहिए?"},
                                      {"role": "customer", "text": "पाँच हज़ार"}],
                          "line": "और क्या जानना है?", "must": [], "must_not": ["कितने pieces"]})
                out["proposal"] = made["id"]
    return out


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["_prepare"]:
        print(json.dumps(prepare_copy(argv[1], int(argv[2]) if len(argv) > 2 else None)))
        return 0
    if argv[:1] == ["_step"]:
        spec = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
        used = run_step(spec)
        Path(spec["dir"], f"{spec['step']}.result.json").write_text(json.dumps(used, ensure_ascii=False), encoding="utf-8")
        return 0
    ap = argparse.ArgumentParser(description="The paid-run kit (SUPER W3-2.2)")
    ap.add_argument("run", help="a run's name, or 'list'")
    ap.add_argument("--dry-run", action="store_true", help="fake providers: nothing is sent, no key is read")
    ap.add_argument("--approved-by", help="who approved the real run (the user)")
    ap.add_argument("--budget-usd", type=float, help="the US$ the user approved for the whole run")
    ap.add_argument("--db", type=Path, help="the database (only read, through a copy); default the live one's path")
    ap.add_argument("--model", help=f"the candidate model (a4-model; default {CANDIDATE})")
    ap.add_argument("--proposal", type=int, help="the change proposal (g2-gate)")
    ap.add_argument("--labels", help="the frozen held-out labels file (reading-held-out)")
    ap.add_argument("--resume", action="store_true", help="continue a stopped run")
    ap.add_argument("--fake-fail", help="dry run only: KIND:EVERY, e.g. 500:5 (every 5th request a server error), "
                                         "429:20 (rate limit / no credit), timeout:7")
    ap.add_argument("--env-file", type=Path, default=BACKEND / ".env",
                    help="the .env with the OpenAI key (read in memory where it is, never copied; a real run only)")
    ap.add_argument("--out-root", type=Path, default=RUNS_DIR, help=f"where run folders go (default {RUNS_DIR})")
    ap.add_argument("--spending-file", type=Path, default=SUPER_MD if SUPER_MD.exists() else None,
                    help="where each finished step's spending line goes (default SUPER.md)")
    args = ap.parse_args(argv)
    if args.run == "list":
        for r in runs().values():
            print(f"{r.name:<20} row {r.row:<5} {r.requests:>14} requests  ${r.usd[0]:g}-{r.usd[1]:g}  {r.mode:<6} "
                  f"labels: {r.labels or '-':<10} unlocks: {', '.join(r.unlocks)}")
        return 0
    run = runs().get(args.run)
    if run is None:
        ap.error(f"unknown run {args.run!r}: {', '.join(runs())}")
    fake_fail = None
    if args.fake_fail:
        if not args.dry_run:
            ap.error("--fake-fail is for dry runs only")
        kind, _, every = args.fake_fail.partition(":")
        fake_fail = {"kind": kind, "every": int(every or 1)}
    if not args.dry_run and run.mode in ("tool", "app"):
        if not args.approved_by or not (args.approved_by or "").strip() or args.budget_usd is None or args.budget_usd <= 0:
            print(plan_text(run, run.usd[1], args.model))
            print("\nREFUSED: a real run needs --approved-by \"<name>\" and --budget-usd N (the user's OK on the figures "
                  "above). Try --dry-run first.")
            return 2
    if not args.dry_run and run.mode == "tool":
        names = {x.split("=", 1)[0].strip() for x in (args.env_file.read_text(encoding="utf-8").splitlines()
                                                       if args.env_file.exists() else []) if "=" in x}
        if not names & {"OPENAI_API_KEY", "OPENAI_TEST_API_KEY"}:
            print(f"REFUSED: no OpenAI key in {args.env_file} (give --env-file; the key is read there, never copied)")
            return 2
    execute(run, env_file=args.env_file, fake_fail=fake_fail, dry=args.dry_run, budget_usd=args.budget_usd, approved_by=args.approved_by,
            db=args.db if args.db else (LIVE_DB if LIVE_DB.exists() else None), model=args.model, proposal=args.proposal,
            labels_file=args.labels, resume=args.resume, spending_file=None if args.dry_run else args.spending_file,
            root=args.out_root)
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
