"""The guard on paid test requests (tools/ai_budget.py). Everything here uses a fake AI."""
from __future__ import annotations

import argparse
import csv
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from tools import ai_budget
from tools.ai_budget import (Budget, BudgetStop, add_arguments, approved, cost, guarded, likely_most, report,
                             write_row)

ASK = {"model": "gpt-4.1-mini", "messages": [{"role": "user", "content": "SECRET गांजा text"}], "max_tokens": 100}


class FakeAI:
    def __init__(self, error: Exception | None = None, tokens=(1000, 400, 50)):
        self.sent, self.error, self.tokens = 0, error, tokens
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **request):
        self.sent += 1
        if self.error:
            raise self.error
        used, cached, out = self.tokens
        return SimpleNamespace(usage=SimpleNamespace(
            prompt_tokens=used, completion_tokens=out, total_tokens=used + out,
            prompt_tokens_details=SimpleNamespace(cached_tokens=cached)))


class Refused(Exception):
    def __init__(self, status: int):
        super().__init__("sk-should-never-be-logged")
        self.status_code = status


def _budget(tmp_path, requests=5, usd=1.0, **kw) -> Budget:
    return Budget("test", requests, usd, log=tmp_path / "usage.csv", **kw)


def _rows(tmp_path) -> list[dict]:
    with open(tmp_path / "usage.csv", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def test_every_request_is_recorded_without_any_text(tmp_path):
    ai, b = FakeAI(), _budget(tmp_path)
    client = guarded(ai, b)
    client.chat.completions.create(**ASK)
    client.chat.completions.create(**ASK)
    rows = _rows(tmp_path)
    assert len(rows) == ai.sent == b.requests == 2 and {r["result"] for r in rows} == {"ok"}
    assert rows[0]["input_tokens"] == "1000" and rows[0]["cached_tokens"] == "400" and rows[0]["output_tokens"] == "50"
    assert float(rows[0]["usd"]) == pytest.approx((600 * 0.40 + 400 * 0.10 + 50 * 1.60) / 1e6)
    assert "SECRET" not in (tmp_path / "usage.csv").read_text(encoding="utf-8")


def test_it_stops_at_the_approved_requests_also_with_threads(tmp_path):
    ai, b = FakeAI(), _budget(tmp_path, requests=7)
    client = guarded(ai, b)

    def go(_):
        try:
            client.chat.completions.create(**ASK)
            return True
        except BudgetStop:
            return False

    with ThreadPoolExecutor(4) as pool:
        done = list(pool.map(go, range(20)))
    assert sum(done) == ai.sent == 7 and len(_rows(tmp_path)) == 7 and "7 requests" in b.summary()


def test_it_stops_before_a_request_that_could_cost_too_much(tmp_path):
    ai = FakeAI()
    b = _budget(tmp_path, usd=0.0001)
    with pytest.raises(BudgetStop, match="could go over"):
        guarded(ai, b).chat.completions.create(**ASK)
    assert ai.sent == 0 and b.usd == 0


def test_it_stops_before_a_request_that_could_use_too_many_tokens(tmp_path):
    """The user approved requests, tokens and dollars (2026-12-01): all three stop the run."""
    size = sum(likely_most(ASK))
    ai, b = FakeAI(tokens=(1000, 0, 50)), _budget(tmp_path, requests=99, max_tokens=2 * 1050 + size)
    client = guarded(ai, b)
    for _ in range(3):  # (the third one still fits at its highest likely size)
        client.chat.completions.create(**ASK)
    with pytest.raises(BudgetStop, match="approved .* tokens"):
        client.chat.completions.create(**ASK)
    assert ai.sent == 3 and b.tokens == 3150 and b.reserved_tokens == 0 and "3,150 of" in b.summary()
    with pytest.raises(ValueError):
        _budget(tmp_path, max_tokens=0)


def test_tokens_of_failed_and_running_requests_count(tmp_path):
    size = sum(likely_most(ASK))
    lost = _budget(tmp_path, max_tokens=10 * size)
    with pytest.raises(OSError):  # nobody knows whether the account used it: counted at its highest likely size
        guarded(FakeAI(error=OSError("line down")), lost).chat.completions.create(**ASK)
    assert lost.tokens == size and lost.reserved_tokens == 0
    refused = _budget(tmp_path, max_tokens=10 * size)
    with pytest.raises(Refused):
        guarded(FakeAI(error=Refused(500)), refused).chat.completions.create(**ASK)
    assert refused.tokens == 0
    running = _budget(tmp_path, requests=99, max_tokens=size)

    class Slow(FakeAI):
        def create(self, **request):
            with pytest.raises(BudgetStop):  # the one in progress may use all of it
                running._take("gpt-4.1-mini", ASK)
            return super().create(**request)

    with pytest.raises(BudgetStop):
        guarded(Slow(), running).chat.completions.create(**ASK)
        guarded(Slow(), running).chat.completions.create(**ASK)
    assert running.requests == 1


def test_a_review_request_counts_its_longest_answer():
    assert likely_most({"messages": [], "max_completion_tokens": 9000})[1] == 9000 and ai_budget.PRICES["gpt-5.5"] == (5.0, 0.5, 30.0)


def test_a_request_in_progress_counts_at_its_highest_cost(tmp_path):
    b = _budget(tmp_path, usd=0.0004)
    b._take("gpt-4.1-mini", ASK)  # up to $0.0002 each
    with pytest.raises(BudgetStop, match="could go over"):
        b._take("gpt-4.1-mini", {**ASK, "max_tokens": 200})


@pytest.mark.parametrize("status", [401, 403, 429])
def test_an_account_error_stops_the_whole_run(tmp_path, status):
    ai, b = FakeAI(Refused(status)), _budget(tmp_path)
    client = guarded(ai, b)
    for _ in range(3):
        with pytest.raises(BudgetStop):
            client.chat.completions.create(**ASK)
    assert ai.sent == 1 and [r["result"] for r in _rows(tmp_path)] == [f"error {status}"] and b.usd == 0
    assert "sk-" not in (tmp_path / "usage.csv").read_text(encoding="utf-8") and "STOPPED" in b.summary()


def test_another_error_is_recorded_and_passed_on(tmp_path):
    ai, b = FakeAI(TimeoutError("no answer")), _budget(tmp_path)
    with pytest.raises(TimeoutError):
        guarded(ai, b).chat.completions.create(**ASK)
    assert b.requests == 1 and b.usd > 0 and b.reserved == pytest.approx(0)  # (it may have been charged)
    assert _rows(tmp_path)[0]["result"].startswith("failed")


def test_unknown_models_and_streams_are_refused(tmp_path):
    ai = FakeAI()
    for change in ({"model": "gpt-unknown"}, {"stream": True}):
        with pytest.raises(BudgetStop):
            guarded(ai, _budget(tmp_path)).chat.completions.create(**{**ASK, **change})
    assert ai.sent == 0


@pytest.mark.parametrize("limits", [{"rpm": 2}, {"tpm": 2200}])  # each request really used 1,050 tokens
def test_it_waits_for_the_rate_limits(tmp_path, limits):
    now = [0.0]
    waits: list[float] = []

    def sleep(sec):
        waits.append(sec)
        now[0] += sec

    ai, b = FakeAI(), _budget(tmp_path, clock=lambda: now[0], sleep=sleep, **limits)
    client = guarded(ai, b)
    client.chat.completions.create(**ASK)
    client.chat.completions.create(**ASK)
    assert not waits
    client.chat.completions.create(**ASK)
    assert 59 <= sum(waits) <= 61 and ai.sent == 3


def test_a_request_bigger_than_a_minute_allows_is_refused(tmp_path):
    with pytest.raises(BudgetStop, match="more than --tpm"):
        _budget(tmp_path, tpm=50)._take("gpt-4.1-mini", ASK)


def test_nothing_starts_without_both_limits(capsys):
    ap = argparse.ArgumentParser()
    add_arguments(ap)
    for argv in ([], ["--max-requests", "10"], ["--max-usd", "1"]):
        with pytest.raises(SystemExit, match="Nothing was sent"):
            approved(ap.parse_args(argv), "check", "10 requests")
    assert "PLAN for check: 10 requests" in capsys.readouterr().out
    b = approved(ap.parse_args(["--max-requests", "10", "--max-usd", "1"]), "check", "10 requests")
    assert (b.max_requests, b.max_usd, b.rpm, b.tpm) == (10, 1.0, 30, 100_000)
    with pytest.raises(ValueError):
        Budget("x", 0, 1.0)


def test_the_report_adds_up_each_day(tmp_path):
    log = tmp_path / "usage.csv"
    assert report(log) == "The record is empty."
    row = dict.fromkeys(ai_budget.FIELDS, "") | {"openai_day": "2026-11-30", "requests": 8350, "input_tokens": 38_000_000,
                                                 "output_tokens": 0, "usd": "", "result": "estimate"}
    write_row(row, log)
    guarded(FakeAI(), Budget("t", 5, 1.0, log=log)).chat.completions.create(**ASK)
    text = report(log)
    assert "2026-11-30: about 8,350 requests, about 38,000,000 tokens, cost: see OpenAI's Costs page" in text
    assert f"1 requests, 1,050 tokens, ${cost('gpt-4.1-mini', 1000, 400, 50):.3f}" in text


@pytest.mark.parametrize("tool", ["heer_fact_check.py", "ask_check.py"])
def test_the_tools_only_send_through_the_guard(tool):
    from pathlib import Path

    src = (Path(ai_budget.__file__).with_name(tool)).read_text(encoding="utf-8")
    assert src.count("OpenAI(api_key") == 1 and "guarded(OpenAI(api_key" in src and "max_retries=0" in src
    assert src.index("approved(args") < src.index('open(BACKEND / ".env"')  # the limit first, then the key
