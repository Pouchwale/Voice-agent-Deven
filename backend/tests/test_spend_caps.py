"""Roadmap F2 (4 Dec 2026): hard spending limits on AI.

A limit per calendar month on all AI use, a smaller one on reviews, one per review run; only priced models; an explicit
reasoning effort for reviews; reviews' and tests' own OpenAI keys (audit J-11); every paid test tool through
tools/ai_budget.py. On 29-30 Nov the tests used 49M tokens and the credit the live calls need ran out; review run 10
was counted at 0 tokens. The AI, the voice and the phone are fakes here: nothing is paid.
"""
from __future__ import annotations

import asyncio
import csv
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.config import get_settings
from app.db import SessionLocal, utcnow
from app.main import app
from app.models import AiUsage
from app.services import agent_config, ai_prices, alerts, metering, spend_caps
from app.services import llm as llm_mod
from app.services.call_manager import CallError, manager
from app.services.review import agent as review
from app.services.settings_rules import SettingsError, validate_patch
from tools import ai_budget

from .test_call_preflight import LOCAL, _call, _calls_of, _lead, client  # noqa: F401  (client: a fixture)
from .test_metering import _Stream, _answer, _client, _usage
from .test_review_agent import REAL_ASK, REAL_AUTO, _auto, _manual, _pitch_call, _set_since, fresh  # noqa: F401

settings = get_settings()
TOOLS = Path(__file__).resolve().parents[1] / "tools"


def _this_month() -> datetime:
    """The month's start (UTC), worked out here and not by the code under test: a break there must not move both."""
    return datetime.now(timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0)


MONTH = _this_month().strftime("%Y-%m")


@pytest.fixture()
def money(monkeypatch):
    """No AI spending recorded this month (other tests' records and open call meters set aside); the alerts caught."""
    def clear() -> None:
        with SessionLocal() as db:
            db.query(AiUsage).delete()
            db.commit()

    clear()
    monkeypatch.setattr(metering, "_open", {})
    spend_caps.reset()
    sent: list[tuple[str, str]] = []
    monkeypatch.setattr(alerts, "alert", lambda kind, text, **kw: sent.append((kw.get("key") or kind, text)) or True)
    yield sent
    clear()
    spend_caps.reset()
    agent_config.reset_agent_settings()


def _spent(usd: float, *, kind: str = "reply", when: datetime | None = None) -> None:
    """A record of `usd` of AI (gpt-5.5 answer tokens)."""
    with SessionLocal() as db:
        db.add(AiUsage(at=when or datetime.now(timezone.utc), kind=kind, model="gpt-5.5", status="ok", input_tokens=0,
                       cached_tokens=0, output_tokens=round(usd / 30 * 1e6), cost_usd=usd))
        db.commit()


class _Reviewer:
    """The review model, faked: every answer uses 2,000 tokens in and 3,000 out ($0.10 on gpt-5.5)."""

    def __init__(self, content: str = "not json"):
        self.sent: list[dict] = []
        self.content = content

    def __call__(self):
        outer = self

        class Completions:
            async def create(self, **kw):
                outer.sent.append(kw)
                return _answer(outer.content, usage=_usage(2000, 0, 3000))

        class Client:
            chat = SimpleNamespace(completions=Completions())

            def with_options(self, **kw):
                return self

        return Client()


# ------------------------------------------------------------------------------------------------ calls
def test_the_monthly_limit_stops_new_calls_after_warning_once(client, money, monkeypatch):
    monkeypatch.setattr(settings, "openai_model", "gpt-4.1-mini")
    agent_config.save_agent_settings({"ai_month_cap_usd": 10.0})
    _spent(50.0, when=_this_month() - timedelta(days=2))  # last month: not counted
    _spent(7.9)
    assert _call(client, _lead(901)).status_code == 201  # 79 %: dialled, nobody told
    assert money == []
    _spent(0.2)  # 81 %: still dialled, and the team is warned, once
    for n in (902, 903):
        assert _call(client, _lead(n)).status_code == 201
    assert [k for k, _ in money] == [f"ai_month_80_{MONTH}"]
    _spent(1.9)  # $10.00: the limit
    lead = _lead(904)
    for _ in range(2):
        r = _call(client, lead)
        assert r.status_code == 400, r.text
        assert "This month's AI spending limit is reached ($10.00 of $10.00)" in r.json()["detail"]
    assert _calls_of(lead["id"]) == [] and lead["phone"] not in client.dialed  # nothing stored, nobody rang
    assert [k for k, _ in money] == [f"ai_month_80_{MONTH}", f"ai_month_full_{MONTH}"]  # each alert once
    with pytest.raises(CallError, match="Cannot start test call: This month's AI spending limit is reached"):
        asyncio.run(manager.create_browser_call(None, "Test", "", "outbound"))
    assert manager.inbound_blockers() == []  # a customer calling us is still answered (the open decision: kept)
    agent_config.save_agent_settings({"ai_month_cap_usd": 20.0})  # the team raised the limit
    assert _call(client, lead).status_code == 201


def test_calls_in_progress_count_before_they_are_written(money):
    meter = metering.call_meter("f2-open-call")
    meter.uses.append(metering.Use(kind="reply", model="gpt-5.5", input_tokens=0, cached_tokens=0,
                                   output_tokens=100_000))  # $3.00, in memory until the call ends
    meter.uses.append(metering.Use(kind="reply", model="gpt-5.5", status="stopped"))  # tokens never told
    _spent(1.0, kind="review")
    spent = spend_caps.month_spend()
    assert spent["all"] == pytest.approx(4.0) and spent["calls"] == pytest.approx(3.0)
    assert spent["reviews"] == pytest.approx(1.0) and spent["uncounted"] == 1


def test_a_call_model_without_a_price_is_not_dialled(client, money, monkeypatch):
    monkeypatch.setattr(settings, "openai_model", "gpt-9-unknown")
    r = _call(client, _lead(910))
    assert r.status_code == 400 and "OPENAI_MODEL gpt-9-unknown has no price" in r.json()["detail"]
    monkeypatch.setattr(settings, "openai_model", "gpt-4.1-mini-2025-04-14")  # a dated snapshot: its model's price
    assert _call(client, _lead(911)).status_code == 201


# ------------------------------------------------------------------------------------------------ reviews
def test_a_review_starts_only_with_a_priced_model_and_room_for_a_whole_run(fresh, money, monkeypatch):
    monkeypatch.setattr(review, "maybe_auto_run", REAL_AUTO)
    agent_config.save_agent_settings({"review_month_cap_usd": 10.0, "review_run_cap_usd": 4.0, "review_every_calls": 3})
    _set_since(utcnow() - timedelta(hours=1))
    for _ in range(3):
        _pitch_call()
    _spent(6.5, kind="review")  # $3.50 left for reviews: less than one run may spend
    with pytest.raises(review.ReviewError) as e:
        asyncio.run(review.start_run("manual", 2))
    assert e.value.status == 409 and "$3.50 left" in str(e.value)
    assert review.status()["blocked"] == str(e.value) and asyncio.run(_auto()) is None  # and no automatic one
    _spent(3.6, kind="review")  # $10.10: the review limit itself; the calls go on
    with pytest.raises(review.ReviewError, match=r"review spending limit is reached \(\$10.10 of \$10.00\)"):
        asyncio.run(review.start_run("manual", 2))
    assert [k for k, _ in money] == [f"review_month_full_{MONTH}"]  # (from 65 % straight past the limit: no 80 % one)
    assert spend_caps.call_blocker(agent_config.load_agent_settings(), "gpt-4.1-mini") is None
    # a review model saved before F2 that has no price: nothing starts, and the page says why
    agent_config.save_agent_settings({"review_month_cap_usd": 100.0, "review_model": "gpt-5.6-terra"})
    with pytest.raises(review.ReviewError, match="gpt-5.6-terra has no price"):
        asyncio.run(review.start_run("manual", 2))
    assert "has no price" in review.status()["blocked"]
    assert review.list_runs(5) == []  # not one run was made


def test_a_run_stops_before_a_request_that_could_pass_its_limit(fresh, money, monkeypatch):
    """Every request of a run is checked before it is sent; the run fails cleanly, the team is told, and automatic
    reviews wait until a person runs one (the same calls would only hit the limit again)."""
    model = _Reviewer()  # every answer unusable (not JSON): each call is asked twice, $0.10 a time
    monkeypatch.setattr(review, "review_client", model)
    monkeypatch.setattr(review, "_ask_json", REAL_ASK)
    monkeypatch.setattr(review, "maybe_auto_run", REAL_AUTO)
    monkeypatch.setattr(review, "CALL_CONCURRENCY", 1)  # one at a time: the same order every run
    agent_config.save_agent_settings({"review_model": "gpt-5.5", "review_reasoning_effort": "low",
                                      "review_run_cap_usd": 1.0, "review_every_calls": 3})
    _set_since(utcnow() - timedelta(hours=1))
    for _ in range(3):
        _pitch_call()
    out = asyncio.run(_manual(3))
    # a request could cost up to $0.57 (16,000 answer tokens at $30 a million, and the judge's input: all of the
    # built-in rules since roadmap F3, about 4,000 tokens more than the 41% it had): after five ($0.50 spent) the sixth
    # could pass $1.00 and is never sent. The run's error is the limit's, though two calls failed first for another
    # reason: automatic reviews read it.
    assert out["status"] == "failed" and out["error"].startswith(spend_caps.RUN_STOP), out["error"]
    # (read from the message, not pinned: every rule the judge gets moves it by a cent)
    most = re.search(r"\$0\.50 was spent, and the next request could cost up to \$(\d+\.\d\d)", out["error"])
    assert most and 0.50 < float(most.group(1)) < 0.65, out["error"]
    assert len(model.sent) == 5
    assert model.sent[0]["reasoning_effort"] == "low" and model.sent[0]["max_completion_tokens"] == 16_000
    with SessionLocal() as db:
        used = db.scalar(select(func.sum(AiUsage.cost_usd)).where(AiUsage.review_run_id == out["id"]))
    assert used == pytest.approx(0.50) and used <= 1.0
    assert (f"run_{out['id']}", f"Review run #{out['id']}: {out['error']}") in money
    st = review.status()
    assert st["auto_stopped"] == out["error"] and st["auto_paused_until"] is None and st["blocked"] is None
    assert asyncio.run(_auto()) is None  # 3 calls wait, but the automatic review waits for a person
    # a person runs one (with a higher limit); it fails for another reason, and automatic reviews are back
    agent_config.save_agent_settings({"review_run_cap_usd": 5.0})
    again = asyncio.run(_manual(3))
    assert again["status"] == "failed" and "didn't return a usable answer" in again["error"]
    assert review.auto_stopped() is None


def test_the_guard_counts_requests_on_their_way_and_the_month(money):
    guard = spend_caps.RunGuard(77, spend_caps.Caps(month=50.0, review_month=1.2, run=10.0))
    request = {"messages": [{"role": "user", "content": "x" * 3000}], "max_completion_tokens": 10_000}
    most = spend_caps.highest_cost("gpt-5.5", request)
    assert 0.30 < most < 0.31  # 10,000 answer tokens at $30 a million, and about 1,070 input tokens at $5
    _spent(0.5, kind="review")

    async def go() -> str:
        await guard.reserve("gpt-5.5", request)  # $0.50 + $0.305
        await guard.reserve("gpt-5.5", request)  # $0.50 + 2 x $0.305 = $1.11
        with pytest.raises(spend_caps.CapReached) as e:  # a third could pass the month's $1.20 for reviews
            await guard.reserve("gpt-5.5", request)
        with pytest.raises(spend_caps.CapReached):  # stopped: nothing more, even something that would fit
            await guard.reserve("gpt-4o-mini", {"messages": [], "max_tokens": 10})
        return str(e.value)

    why = asyncio.run(go())
    assert "this month's review limit ($1.20): $0.50 is spent, $0.61 more could be on its way" in why
    guard = spend_caps.RunGuard(78, spend_caps.Caps(50.0, 20.0, 5.0))
    with pytest.raises(spend_caps.CapReached, match="has no price"):
        asyncio.run(guard.reserve("gpt-9-unknown", request))


def test_the_reasoning_effort_is_sent_and_sets_the_room_to_think(money, monkeypatch):
    model = _Reviewer('{"ok": true}')
    monkeypatch.setattr(review, "review_client", model)
    msgs = [{"role": "user", "content": "x"}]
    for name, effort in (("gpt-5.5", "high"), ("gpt-5.5", "none"), ("gpt-4o-mini", "high")):
        assert asyncio.run(REAL_ASK(name, msgs, 100, effort=effort))[0] == {"ok": True}
    high, none, classic = model.sent
    assert high["reasoning_effort"] == "high" and high["max_completion_tokens"] == 400
    assert none["reasoning_effort"] == "none" and none["max_completion_tokens"] == 100  # no thinking: no room for it
    assert "reasoning_effort" not in classic and classic["temperature"] == 0  # a gpt-4 model doesn't think first


def test_only_a_priced_review_model_and_a_known_effort_can_be_saved():
    with pytest.raises(SettingsError, match="gpt-5.6-terra has no price"):
        validate_patch({"review_model": "gpt-5.6-terra"})
    assert validate_patch({"review_model": "gpt-6-luna"}) == {"review_model": "gpt-6-luna"}
    assert validate_patch({"review_model": "gpt-4.1-mini-2025-04-14"})  # a dated snapshot of a priced model
    with pytest.raises(SettingsError, match="review_reasoning_effort must be one of"):
        validate_patch({"review_reasoning_effort": "max"})
    assert validate_patch({"review_reasoning_effort": "high"}) == {"review_reasoning_effort": "high"}
    for key, bad in (("ai_month_cap_usd", 0), ("review_month_cap_usd", -5), ("review_run_cap_usd", 0.1),
                     ("ai_month_cap_usd", "lots"), ("review_run_cap_usd", 5000)):
        with pytest.raises(SettingsError):
            validate_patch({key: bad})
    assert validate_patch({"review_run_cap_usd": "2.5"}) == {"review_run_cap_usd": 2.5}
    # a broken saved value never means "no limit"
    assert spend_caps.Caps.of({"ai_month_cap_usd": None, "review_month_cap_usd": "x", "review_run_cap_usd": -1}) == \
        spend_caps.Caps(50.0, 20.0, 5.0)


def test_reviews_can_have_an_openai_key_of_their_own(monkeypatch):
    monkeypatch.setattr(llm_mod, "_review_client", None)
    monkeypatch.setattr(settings, "openai_review_api_key", "")
    assert llm_mod.review_client() is llm_mod.client()  # none: the calls' client, as before
    monkeypatch.setattr(settings, "openai_review_api_key", "sk-review-test")
    monkeypatch.setattr(settings, "openai_api_key", "")
    assert settings.review_ai_ready and not settings.openai_ready
    own = llm_mod.review_client()
    assert own is not llm_mod.client() and own.api_key == "sk-review-test" and llm_mod.review_client() is own


def test_the_settings_page_shows_this_months_spending(money):
    _spent(2.5)
    _spent(1.25, kind="review")
    _spent(9.0, when=_this_month() - timedelta(seconds=1))  # last month
    with TestClient(app, client=LOCAL) as c:
        s = c.get("/api/settings/spend").json()
    assert (s["month"], s["all_usd"], s["reviews_usd"], s["calls_usd"]) == (MONTH, 3.75, 1.25, 2.5)
    assert (s["ai_month_cap_usd"], s["review_month_cap_usd"], s["review_run_cap_usd"]) == (50.0, 20.0, 5.0)
    assert s["review_own_key"] is False and "call_model_priced" in s


# ------------------------------------------------------------------------------------------------ the test tools
PAID = {"openai": re.compile(r"\.chat\.completions\.create\(|\.responses\.create\(|\bOpenAI\("),
        "sarvam": re.compile(r"speech-to-text|text-to-speech|\btts_rest\(")}


def test_every_paid_tool_goes_through_the_budget():
    """No tool in backend/tools sends a paid request without the user's approved limits (tools/ai_budget.py)."""
    found: dict[str, set[str]] = {}
    for path in sorted(TOOLS.glob("*.py")):
        if path.name == "ai_budget.py":
            continue
        text = path.read_text(encoding="utf-8")
        uses = {name for name, rx in PAID.items() if rx.search(text)}
        if not uses:
            continue
        found[path.name] = uses
        if "openai" in uses:
            assert "approved(" in text and re.search(r"\ba?guarded\(", text), path.name
            assert "openai_key(" in text and 'env["OPENAI_API_KEY"]' not in text, path.name  # the tests' own key first
        if "sarvam" in uses:
            assert "approved_sarvam(" in text and "sarvam_take(" in text, path.name
    # the check saw every paid tool there is (finding none would prove nothing)
    assert found == {"ask_check.py": {"openai"}, "heer_fact_check.py": {"openai"}, "llm_compare.py": {"openai"},
                     "message_reading_eval.py": {"openai"},
                     "proposal_gate.py": {"openai"},  # G2: the paid gate (4 Dec)
                     "stt_bench.py": {"sarvam"},  # S2-3 (SUPER CHAT_2, 5 Dec)
                     "stt_benchmark.py": {"sarvam"}, "stt_compare.py": {"sarvam"},
                     "stt_latency_noise.py": {"sarvam"}, "voice_compare.py": {"sarvam"},
                     "voice_samples.py": {"sarvam"}}  # S2-5 (SUPER CHAT_2, 5 Dec)


def test_the_tools_can_price_every_model_the_app_prices():
    assert set(ai_budget.PRICES) == set(ai_prices.PRICES)


def test_a_streamed_test_request_is_counted_from_its_last_chunk(tmp_path):
    budget = ai_budget.Budget("t", 5, 1.0, log=tmp_path / "u.csv")

    class Completions:
        async def create(self, **kw):
            assert kw["stream"] and kw["stream_options"] == {"include_usage": True}  # switched on by the budget
            return _Stream(["नमस्ते", " जी"], usage=_usage(1000, 0, 20))

    client = ai_budget.aguarded(_client(Completions()), budget)
    request = {"model": "gpt-4.1-mini", "messages": [{"role": "user", "content": "हाँ जी"}], "max_tokens": 50,
               "stream": True}

    async def whole() -> list:
        stream = await client.chat.completions.create(**request)
        assert stream.sent_at > 0  # (a timing starts there: after any wait for the rate limits)
        return [c async for c in stream]

    async def half() -> None:
        it = (await client.chat.completions.create(**request)).__aiter__()
        await it.__anext__()
        await it.aclose()

    assert len(asyncio.run(whole())) == 3
    assert budget.requests == 1 and budget.tokens == 1020
    assert budget.usd == pytest.approx(ai_budget.cost("gpt-4.1-mini", 1000, 0, 20))
    asyncio.run(half())  # read halfway: OpenAI never said the tokens
    rows = list(csv.DictReader(open(tmp_path / "u.csv", encoding="utf-8", newline="")))
    assert [r["result"] for r in rows] == ["ok", "stopped early: counted at its highest likely cost"]
    assert budget.requests == 2 and budget.reserved == pytest.approx(0) and budget.reserved_tokens == 0


def test_sarvam_requests_of_a_test_need_their_own_approval(tmp_path, monkeypatch):
    monkeypatch.setattr(ai_budget, "_sarvam", None)
    with pytest.raises(ai_budget.BudgetStop, match="no approved Sarvam budget"):
        ai_budget.sarvam_take("stt", "saaras:v4", audio_sec=5)
    args = SimpleNamespace(max_requests=None, max_audio_min=None, max_chars=None)
    with pytest.raises(SystemExit, match="Nothing was sent"):
        ai_budget.approved_sarvam(args, "t", "a plan")
    budget = ai_budget.SarvamBudget("t", max_requests=3, max_audio_min=0.2, log=tmp_path / "s.csv")  # 12 s, no voice
    monkeypatch.setattr(ai_budget, "_sarvam", budget)
    ai_budget.sarvam_take("stt", "saaras:v4", audio_sec=7)
    with pytest.raises(ai_budget.BudgetStop, match="minutes of audio"):
        ai_budget.sarvam_take("stt", "saaras:v4", audio_sec=6)  # 13 s would pass 12 s
    with pytest.raises(ai_budget.BudgetStop):  # stopped: nothing more, whatever it is
        ai_budget.sarvam_take("stt", "saaras:v4", audio_sec=1)
    voice = ai_budget.SarvamBudget("t", 5, max_audio_min=1, log=tmp_path / "s.csv")
    with pytest.raises(ai_budget.BudgetStop, match="the voice wasn't approved"):
        voice.take("tts", "bulbul:v3", chars=10)
    rows = list(csv.DictReader(open(tmp_path / "s.csv", encoding="utf-8", newline="")))
    assert [(r["service"], r["audio_sec"], r["result"]) for r in rows] == [("stt", "7.0", "sent")]
