"""SUPER wave 3, W3-2.2: the paid-run kit (tools/paid_run.py). Built and dry-run only: no test here sends anything.

A real run is refused without a name and a budget; a dry run goes end to end on fake providers with every outside
connection refused and writes the report it would write; a stopped run resumes with the budget left and every finished
step appends a line to Spending. The dry run already found two bugs that would have spent money and then crashed (the
fact check's stand-in session lacked the number check of 2 Dec; the reading evaluation crashed on its first
disagreement): the A4 dry run below pins both."""
from __future__ import annotations

import json
import socket
import sqlite3
from pathlib import Path

import pytest

from app.defaults import DEFAULT_AGENT_SETTINGS
from app.services import message_reading as mr
from tools import ai_budget, paid_run


def _db(path: Path) -> Path:
    """A small database like the live one's: the settings and two rehearsal calls (written lines, not customers)."""
    con = sqlite3.connect(path)
    con.execute("create table agent_settings (id integer primary key, data text)")
    con.execute("insert into agent_settings values (1, ?)", (json.dumps(DEFAULT_AGENT_SETTINGS),))
    con.execute("create table transcript_turns (id integer primary key, call_id integer, role text, text text)")
    lines = [(95, "agent", "नमस्ते जी, PouchWale से बोल रही हूँ।"), (95, "user", "हाँ बोलिए"),
             (95, "agent", "कितने pieces चाहिए?"), (95, "user", "ठीक है, दो हज़ार"),
             (96, "agent", "नमस्ते जी।"), (96, "user", "rate क्या है आपका?")]
    con.executemany("insert into transcript_turns (call_id, role, text) values (?, ?, ?)", lines)
    con.commit()
    con.close()
    return path


def test_every_row_of_the_paid_runs_table_has_a_run():
    rows = {r.row for r in paid_run.RUNS.values()}
    assert rows == {"1", "2", "3", "4", "5", "6", "7", "8", "9", "S2-3", "S2-5"}
    assert next(iter(paid_run.RUNS.values())).row == "1"  # A4 first (the others should run on the new model)
    for r in paid_run.RUNS.values():
        assert r.unlocks and r.mode in ("tool", "app", "calls", "rides", "free", "done")
        assert all(s.module.startswith(("tools.", "app:validation")) for s in r.steps)


@pytest.mark.parametrize("extra", [[], ["--approved-by", "Asha"], ["--approved-by", "  ", "--budget-usd", "5"],
                                   ["--approved-by", "Asha", "--budget-usd", "0"]])
def test_a_real_run_is_refused_without_a_name_and_a_budget(tmp_path, capsys, extra):
    assert paid_run.main(["a4-model", "--out-root", str(tmp_path), *extra]) == 2
    assert "REFUSED" in capsys.readouterr().out
    assert not any(tmp_path.iterdir())  # nothing started, no folder


def test_a4_dry_run_goes_end_to_end_on_fakes_and_writes_its_report(tmp_path):
    """The whole A4 kit (fact check, reading, replies) on fakes. Before the fixes: the fact check stopped on its first
    reply (no _allowed_numbers) and the reading stopped on its first disagreement (Counter.update of dicts)."""
    record = ai_budget.LOG
    before = record.stat().st_mtime if record.exists() else None
    spending = tmp_path / "SUPER.md"
    spending.write_text("## Spending\n- earlier\n", encoding="utf-8")
    report = paid_run.execute(paid_run.RUNS["a4-model"], dry=True, budget_usd=None, approved_by=None,
                              db=_db(tmp_path / "live.db"), model=None, proposal=None, labels_file=None, resume=False,
                              spending_file=spending, root=tmp_path / "runs")
    steps = report["steps"]
    assert list(steps) == ["fact-check", "reading", "replies"]
    assert all(s["done"] and s["fake_requests"] > 0 and not s["stopped"] for s in steps.values()), steps
    assert report["results"]["fact-check"]["fact_check"]["total"] > 0
    got = report["results"]["reading"]
    assert got["messages"] == 3 and got["unusable"] == 0 and got["readings"]["lines"] == 3  # (every line recorded)
    assert set(report["results"]["replies"]["replies"]) == {paid_run.LIVE_MODEL, paid_run.CANDIDATE}
    folder = tmp_path / "runs" / f"a4-model-{paid_run.CANDIDATE}-dry"
    assert (folder / "report.md").exists() and (folder / "dry-openai-usage.csv").exists()
    assert not (folder / "db-copy.db").exists()  # the database copy never stays (it lives in a temp folder)
    assert (record.stat().st_mtime if record.exists() else None) == before  # the real record untouched
    assert spending.read_text(encoding="utf-8") == "## Spending\n- earlier\n"  # a dry run spends nothing


def test_a_dry_run_reaches_no_service_but_its_own_plumbing_works():
    with paid_run.no_network():
        for address in (("api.openai.com", 443), ("127.0.0.1", 8100), ("127.0.0.1", 8000)):
            with pytest.raises(paid_run.NetworkRefused):
                socket.create_connection(address, timeout=1)
        a, b = socket.socketpair()  # (asyncio's own pipe on Windows)
        a.close()
        b.close()


def test_the_fake_model_gives_a_reading_the_code_check_accepts():
    request = mr.build_request([], "rate क्या है?", DEFAULT_AGENT_SETTINGS)
    data = json.loads(paid_run.fake_answer(request))
    assert mr.check(data, [], "rate क्या है?", DEFAULT_AGENT_SETTINGS) is not None


def _fake_child(results: list[dict], seen: list[dict]):
    def child(spec: dict, python: str) -> dict:
        seen.append(spec)
        return dict(results.pop(0))
    return child


def test_a_stopped_run_resumes_with_the_budget_left_and_each_step_writes_spending(tmp_path, monkeypatch):
    spending = tmp_path / "SUPER.md"
    spending.write_text("## Paid runs\n\n## Spending\n- earlier line\n\n## Next\n", encoding="utf-8")
    seen: list[dict] = []
    monkeypatch.setattr(paid_run, "_child", _fake_child([
        {"requests": 400, "tokens": 2_000_000, "usd": 2.0, "exit": 0, "stopped": ""},
        {"requests": 10, "tokens": 20_000, "usd": 0.5, "exit": 2, "stopped": "the approved $ are used"}], seen))
    kw = dict(dry=False, approved_by="Asha", db=_db(tmp_path / "live.db"), model=None, proposal=None,
              labels_file=None, spending_file=spending, root=tmp_path / "runs")
    first = paid_run.execute(paid_run.RUNS["a4-model"], budget_usd=5.0, resume=False, **kw)
    assert first["stopped"] and [s["step"] for s in seen] == ["fact-check", "reading"]
    assert "--max-usd" in seen[1]["argv"] and seen[1]["argv"][seen[1]["argv"].index("--max-usd") + 1] == "2.7"  # 90% of 5 - 2
    with pytest.raises(SystemExit, match="--resume"):  # a half-done run is never silently started again
        paid_run.execute(paid_run.RUNS["a4-model"], budget_usd=5.0, resume=False, **kw)
    seen.clear()
    monkeypatch.setattr(paid_run, "_child", _fake_child([
        {"requests": 300, "tokens": 500_000, "usd": 0.4, "exit": 0, "stopped": ""},
        {"requests": 34, "tokens": 200_000, "usd": 0.1, "exit": 0, "stopped": ""}], seen))
    done = paid_run.execute(paid_run.RUNS["a4-model"], budget_usd=None, resume=True, **kw)
    assert [s["step"] for s in seen] == ["reading", "replies"]  # the finished fact check is not repeated
    assert seen[0]["argv"][seen[0]["argv"].index("--max-usd") + 1] == "2.25"  # 90% of (5 - 2.0 - 0.5 spent before)
    assert not done["stopped"] and done["used"]["usd"] == 3.0
    text = spending.read_text(encoding="utf-8")
    section = text.split("## Spending")[1].split("## Next")[0]
    assert section.count("paid_run a4-model") == 4 and "approved by Asha" in section and "- earlier line" in section


def test_runs_the_dashboard_starts_or_people_make_are_never_started_here(tmp_path):
    with pytest.raises(SystemExit, match="dashboard"):
        paid_run.execute(paid_run.RUNS["f3-rejudge"], dry=False, budget_usd=7, approved_by="Asha", db=None, model=None,
                         proposal=None, labels_file=None, resume=False, spending_file=None, root=tmp_path)
    out = paid_run.execute(paid_run.RUNS["rehearsal-calls"], dry=False, budget_usd=1, approved_by="Asha", db=None,
                           model=None, proposal=None, labels_file=None, resume=False, spending_file=None, root=tmp_path)
    assert out["steps"] == {} and not any(tmp_path.iterdir())


def test_a_dry_run_step_runs_with_every_outside_connection_refused(tmp_path):
    spec = {"module": "tests.paid_run_probe", "argv": [], "dry": True, "model": None, "dir": str(tmp_path),
            "step": "probe", "db": None}
    used = paid_run._child(spec, paid_run.sys.executable)
    assert used["exit"] == 0, used
    assert (tmp_path / "probe.log").read_text(encoding="utf-8").strip() == "PROBE NetworkRefused"
