"""The paid-test audit (5 Dec, before any paid run): fake mode can't reach a paid service, the budget is a ceiling,
failed and retried requests can't spend past it unseen, every request is logged with what the user asked for, and the
team's labels are compared line by line with every disagreement and gap shown. No test here sends anything."""
from __future__ import annotations

import asyncio
import csv
import json
import socket
import sys

import pytest

from app.services import paid_runs
from tools import eval_labels as ev
from tools import paid_run

from .test_paid_run import _db


def test_the_network_block_also_stops_asyncio_and_lookups_by_name():
    """Windows' asyncio connects through the proactor, not socket.connect: it went through before the audit."""
    async def probe(host: str, port: int = 443) -> str:
        try:
            _, w = await asyncio.wait_for(asyncio.open_connection(host, port), 1.0)
            w.close()
            return "connected"
        except Exception as e:  # noqa: BLE001
            return type(e).__name__

    with paid_run.no_network():
        assert asyncio.run(probe("192.0.2.1")) == "NetworkRefused"       # an address: no name lookup
        assert asyncio.run(probe("api.openai.com")) == "NetworkRefused"  # a name
        assert asyncio.run(probe("127.0.0.1", 8100)) == "NetworkRefused"  # Tara live
        with pytest.raises(paid_run.NetworkRefused):
            socket.getaddrinfo("api.openai.com", 443)
    assert socket.getaddrinfo.__name__ == "getaddrinfo"


def test_in_a_dry_run_even_a_real_looking_key_reaches_only_the_fake(tmp_path):
    spec = {"module": "tests.paid_run_probe", "argv": ["openai"], "dry": True, "model": None, "dir": str(tmp_path),
            "step": "probe", "db": None}
    assert paid_run._child(spec, sys.executable)["exit"] == 0
    log = (tmp_path / "probe.log").read_text(encoding="utf-8")
    assert "PROBE sync FakeOpenAI True" in log and "PROBE async FakeAsyncOpenAI" in log
    assert "PROBE httpx ConnectError" in log  # a direct connection to OpenAI is refused too


def _run(tmp_path, name="reading-calls", **kw) -> tuple[dict, list[dict], dict]:
    args = dict(dry=True, budget_usd=None, approved_by=None, db=_db(tmp_path / "live.db"), model=None, proposal=None,
                labels_file=None, resume=False, spending_file=None, root=tmp_path / "runs")
    args.update(kw)
    report = paid_run.execute(paid_run.RUNS[name], **args)
    folder = next((tmp_path / "runs").iterdir())
    log = folder / "requests.csv"
    rows = list(csv.DictReader(open(log, encoding="utf-8"))) if log.exists() else []
    return report, rows, json.loads((folder / "state.json").read_text(encoding="utf-8"))


def test_every_request_is_logged_with_its_run_model_tokens_and_costs(tmp_path):
    report, rows, state = _run(tmp_path)
    assert list(rows[0]) == paid_run.REQUEST_FIELDS
    assert len(rows) == 3 and [r["n"] for r in rows] == ["1", "2", "3"]
    for r in rows:
        assert r["run_id"] == state["run_id"] and r["step"] == "reading" and r["result"] == "ok"
        assert r["model"] == paid_run.LIVE_MODEL  # a dry run prices the live calls' model
        assert int(r["input_tokens"]) > 0 and float(r["usd"]) <= float(r["est_max_usd"])
        assert r["time_ist"] and r["dry_run"] == "True"
    assert float(rows[-1]["run_usd"]) == pytest.approx(report["used"]["usd"], abs=1e-4)


def test_the_budget_is_a_ceiling_with_headroom_and_the_run_stops_before_it(tmp_path):
    # each request: ~$0.0016 at most before it is sent, ~$0.00054 after (its real tokens): two fit under 90% of $0.0027
    report, rows, state = _run(tmp_path, budget_usd=0.0027)
    cap = float(rows[0]["cap_usd"])
    assert cap == pytest.approx(0.0027 * 0.9, abs=1e-4)  # 90% of the budget: the rest absorbs a low estimate
    assert state["stopped"] and "could go over" in state["stopped"]
    assert len(rows) == 2 and float(rows[-1]["run_usd"]) <= cap  # the 3rd could have passed the cap: never sent
    # spent + the next request's highest likely cost would have gone over: that is why it stopped
    assert float(rows[-1]["run_usd"]) + max(float(r["est_max_usd"]) for r in rows) > cap


def test_a_budget_too_small_for_one_request_sends_nothing(tmp_path):
    report, rows, state = _run(tmp_path, budget_usd=0.0005)
    assert rows == [] and state["stopped"] and report["used"]["requests"] == 0


@pytest.mark.parametrize("kind, stop_words, charged", [
    ("500", "the tool stopped on an error: FakeAPIError", 0.0),         # the account answered: not charged, no retry
    ("429", "OpenAI refused a request (error 429", 0.0),                 # no credit / rate limit: the run is over
    ("timeout", "the tool stopped on an error: TimeoutError", None),    # may have been charged: its highest likely cost
])
def test_a_failed_request_stops_the_run_and_what_was_spent_still_counts(tmp_path, kind, stop_words, charged):
    report, rows, state = _run(tmp_path, fake_fail={"kind": kind, "every": 2})
    failed = [r for r in rows if r["result"] != "ok"]
    assert len(rows) == 2 and len(failed) == 1  # no retry after the failure
    assert stop_words in state["stopped"]
    assert float(failed[0]["usd"]) == (charged if charged is not None else float(failed[0]["est_max_usd"]))
    step = state["steps"]["reading"]
    assert step["requests"] == 2 and step["usd"] == pytest.approx(sum(float(r["usd"]) for r in rows), abs=1e-4)


def test_a_step_whose_process_died_still_reports_what_its_requests_spent(tmp_path):
    spec = {"step": "reading", "attempt": "A1"}
    with open(tmp_path / "requests.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, paid_run.REQUEST_FIELDS)
        w.writeheader()
        for attempt, usd in (("A1", "0.01"), ("A1", "0.02"), ("A0", "5")):  # (another attempt is not this one)
            w.writerow({**dict.fromkeys(paid_run.REQUEST_FIELDS, ""), "attempt": attempt, "step": "reading",
                        "input_tokens": "100", "output_tokens": "10", "usd": usd})
    assert paid_run._logged(tmp_path / "requests.csv", spec) == {"requests": 2, "tokens": 220, "usd": 0.03}


def test_a_real_run_needs_a_key_in_the_env_file_it_reads_in_place(tmp_path, capsys):
    env = tmp_path / ".env"
    env.write_text("SARVAM_API_KEY=x\n", encoding="utf-8")
    assert paid_run.main(["reading-calls", "--approved-by", "Asha", "--budget-usd", "1", "--env-file", str(env),
                          "--out-root", str(tmp_path / "runs")]) == 2
    assert "no OpenAI key" in capsys.readouterr().out and not (tmp_path / "runs").exists()
    with pytest.raises(SystemExit):  # fault injection is for dry runs only
        paid_run.main(["reading-calls", "--approved-by", "Asha", "--budget-usd", "1", "--fake-fail", "500:2"])


def test_the_comparison_lists_every_disagreement_and_every_gap():
    labels = [{"text": "rate क्या है?", "labels": {"asks": True, "told": False, "objections": ["price"]}},
              {"text": "मैंने बताया ना", "labels": {"asks": False, "told": True, "objections": []}},
              {"text": "ठीक है", "labels": {"asks": False}},                     # "told" left open: labellers disagreed
              {"text": "hello?", "labels": {"cant_hear": True}},
              {"text": "no prediction for this one", "labels": {"asks": True}}]
    preds = [{"text": "rate क्या है?", "usable": True, "ai": {"asks": True, "told": False}, "rules": {"asks": False},
              "objections": ["price", "moq"]},
             {"text": "मैंने बताया ना", "usable": True, "ai": {"asks": True, "told": True}, "rules": {"told": True},
              "objections": []},
             {"text": "ठीक है", "usable": False, "ai": None, "rules": None, "objections": None},
             {"text": "something else", "usable": True, "ai": {"cant_hear": True}, "rules": {}, "objections": []}]
    c = ev.compare_lines(preds, labels)
    # (lines 4 and 5 are never compared: one is out of order, one has no prediction)
    assert c["missing"] == {"no_prediction": 1, "unusable_reading": 1, "text_mismatch": 1,
                            "label_left_open": {"asks": 0, "told": 1, "no_calls": 3, "line_check": 3, "cant_hear": 3}}
    found = {(d["line"], d["decision"], d["ai"]) for d in c["disagreements"]}
    assert found == {(2, "asks", True), (3, "asks", "unusable")}
    asks = c["decisions"]["asks"]
    assert asks["ai"]["precision"] == 0.5 and asks["ai"]["recall"] == 1.0 and asks["rules"]["recall"] == 0.0
    assert c["objections"]["kinds"]["price"]["precision"] == 1.0 and c["objections"]["kinds"]["moq"]["precision"] == 0.0


def test_objections_are_judged_from_the_comparison_on_enough_lines(monkeypatch):
    cmp_ = {"objections": {"lines_with_pushback": 160, "kinds": {"price": {"precision": 0.9}, "moq": {"precision": 0.8}}}}
    assert ev.objections_verdict([cmp_])["OBJECTION_POLICY"]["verdict"] == "stays off"  # moq 80% < 85%
    monkeypatch.setitem(paid_runs.RULES["objections"], "lines", 200)
    assert ev.objections_verdict([cmp_])["OBJECTION_POLICY"]["verdict"] == ev.NOT_MEASURED


def test_the_lead_report_lists_disagreements_and_calls_without_the_engine():
    rows = [{"call": 1, "engine": "bde_now", "team": "follow_up", "outcome": "won", "split": "held_out"},
            {"call": 2, "engine": "bde_now", "team": "bde_now", "outcome": None, "split": "held_out"},
            {"call": 3, "engine": None, "team": "close", "outcome": None, "split": "held_out"}]
    r = ev.lead_report(rows)
    assert r["disagreements"] == [{"call": 1, "engine": "bde_now", "team": "follow_up", "outcome": "won"}]
    assert r["missing"] == {"no_engine_priority": [3], "no_outcome": 1}


def test_every_run_says_what_it_checks_and_what_it_does_not():
    for r in paid_runs.CATALOGUE:
        assert r["validates"] and r["not_validated"], r["name"]
    a4 = paid_runs.BY_NAME["a4-model"]
    assert any("real phone calls" in x for x in a4["not_validated"])
    assert any("OPENAI_MODEL" in x and "stays" in x for x in a4["not_validated"])  # nothing is switched by the run


def test_ctrl_c_mid_step_keeps_what_the_step_spent_for_the_resume(tmp_path, monkeypatch):
    def interrupted(spec: dict, python: str) -> dict:
        with open(paid_run.Path(spec["dir"]) / "requests.csv", "a", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, paid_run.REQUEST_FIELDS)
            if f.tell() == 0:
                w.writeheader()
            w.writerow({**dict.fromkeys(paid_run.REQUEST_FIELDS, ""), "attempt": spec["attempt"], "step": spec["step"],
                        "input_tokens": "1000", "output_tokens": "100", "usd": "0.30"})
        raise KeyboardInterrupt

    monkeypatch.setattr(paid_run, "_child", interrupted)
    kw = dict(dry=False, approved_by="Asha", db=_db(tmp_path / "live.db"), model=None, proposal=None, labels_file=None,
              spending_file=None, root=tmp_path / "runs")
    with pytest.raises(KeyboardInterrupt):
        paid_run.execute(paid_run.RUNS["a4-model"], budget_usd=1.0, resume=False, **kw)
    state = json.loads(next((tmp_path / "runs").iterdir()).joinpath("state.json").read_text(encoding="utf-8"))
    assert state["steps"]["fact-check"]["usd"] == 0.3 and "Ctrl+C" in state["stopped"]
    seen: list[dict] = []
    monkeypatch.setattr(paid_run, "_child", lambda spec, python: seen.append(spec) or
                        {"requests": 1, "tokens": 10, "usd": 0.01, "exit": 0, "stopped": ""})
    paid_run.execute(paid_run.RUNS["a4-model"], budget_usd=None, resume=True, **kw)
    first = seen[0]["argv"]
    assert first[first.index("--max-usd") + 1] == "0.63"  # 90% of ($1.00 - $0.30 spent before Ctrl+C)


def test_the_live_env_is_read_in_memory_and_never_copied_or_logged(tmp_path):
    """A real-mode step reads the .env given (as the tools do, through their own open()): the key reaches the tool in
    memory; no file of the run holds it, no .env is copied, and only the non-secret LLM settings reach the step's
    process environment."""
    secret = "sk-proj-SENTINEL-never-on-disk-42"
    env = tmp_path / "live" / ".env"
    env.parent.mkdir()
    env.write_text(f"OPENAI_API_KEY={secret}\nOPENAI_MODEL=gpt-4.1-mini\nLLM_REASONING_EFFORT=none\n", encoding="utf-8")
    run = tmp_path / "run"
    run.mkdir()
    spec = {"module": "tests.paid_run_probe", "argv": ["env"], "dry": False, "model": "gpt-6-luna", "dir": str(run),
            "step": "probe", "db": None, "env_file": str(env), "run_id": "t", "attempt": "a"}
    assert paid_run._child(spec, sys.executable)["exit"] == 0
    log = (run / "probe.log").read_text(encoding="utf-8")
    assert "PROBE key read: True" in log and "PROBE model: gpt-6-luna" in log
    assert "PROBE key in process env: False" in log and "PROBE effort env: none" in log
    for f in run.rglob("*"):
        if f.is_file():
            assert secret not in f.read_text(encoding="utf-8", errors="ignore"), f
            assert f.name != ".env", f


def test_the_speed_test_reads_the_settings_from_the_database_copy_not_from_heer(tmp_path):
    """A real run must not need (or touch) the live backend: llm_compare's settings come from the copy."""
    db = _db(tmp_path / "live.db")
    con = __import__("sqlite3").connect(db)
    con.execute("update agent_settings set data = json_set(data, '$.company_name', 'Copy Pouch Co') where id = 1")
    con.commit()
    con.close()
    spec = {"module": "tests.paid_run_probe", "argv": ["settings"], "dry": False, "model": None, "dir": str(tmp_path),
            "step": "probe", "db": str(db), "env_file": None, "run_id": "t", "attempt": "a"}
    assert paid_run._child(spec, sys.executable)["exit"] == 0
    log = (tmp_path / "probe.log").read_text(encoding="utf-8")
    assert "PROBE settings company: Copy Pouch Co" in log and "PROBE other url: NetworkRefused" in log
