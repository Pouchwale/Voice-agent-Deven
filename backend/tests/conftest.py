"""Test setup: isolated SQLite DB + fake provider keys, set BEFORE the app is imported."""
import os
import sys
import tempfile
from pathlib import Path

_tmp = Path(tempfile.mkdtemp(prefix="va_test_"))
# Never the live keys file, whichever folder the tests run in (security S1, 14 Dec 2026): a test run on the laptop must
# not send a real alert or spend real credit. Every key and alert channel below is a fake or empty.
os.environ["HEER_ENV_FILE"] = os.devnull
for _name in ("OPENAI_REVIEW_API_KEY", "ELEVENLABS_API_KEY", "DASHBOARD_PASSWORD", "ALERT_TELEGRAM_TOKEN",
              "ALERT_TELEGRAM_CHAT_ID", "ALERT_NTFY_URL", "ALERT_WHATSAPP_TOKEN", "ALERT_WHATSAPP_PHONE_ID",
              "ALERT_WHATSAPP_TO", "ALERT_HEARTBEAT_URL", "SMTP_PASSWORD", "SMTP_USER"):
    os.environ[_name] = ""
os.environ["ALLOWED_HOSTS"] = "testserver"  # the test client's host name (security S2 host check)
os.environ["DATABASE_URL"] = f"sqlite:///{(_tmp / 'test.db').as_posix()}"
os.environ["RECORDINGS_DIR"] = str(_tmp / "recordings")
os.environ["OPENAI_API_KEY"] = "test-openai"
os.environ["SARVAM_API_KEY"] = "test-sarvam"
os.environ["VOBIZ_AUTH_ID"] = "MA_TEST"
os.environ["VOBIZ_AUTH_TOKEN"] = "test-token"
os.environ["VOBIZ_FROM_NUMBER"] = "+918000000000"
os.environ["PUBLIC_BASE_URL"] = "https://agent.example.com"
os.environ["ALERT_OUTSIDE_CHECK"] = "false"  # roadmap A3: no check of agent.example.com during the tests
os.environ["INBOUND_CDR_SYNC"] = "false"  # never poll provider call records from tests
# The shared phone tests drive Vobiz (the fake account API speaks Vobiz); tests/test_plivo.py switches
# the provider to Plivo per test.
os.environ["TELEPHONY_PROVIDER"] = "vobiz"
# Simulated calls deliver transcripts without real audio, so the loudness-based background-voice filter
# would ignore every line: off by default here, tests/test_background_voice.py switches it on with real audio.
os.environ["BACKGROUND_VOICE_FILTER"] = "false"
os.environ["PLIVO_AUTH_ID"] = "MAPLIVOTEST"
os.environ["PLIVO_AUTH_TOKEN"] = "plivo-test-token"
os.environ["PLIVO_FROM_NUMBER"] = "+918000000001"
# Settings also read backend/.env: pin the model so the tests don't change when the live calls' model does.
os.environ["OPENAI_MODEL"] = "gpt-4o-mini"
os.environ["SARVAM_STT_MODEL"] = "saaras:v3-realtime"
os.environ["SARVAM_STT_KEYTERMS"] = ""
# Alerts reach real people: a test never sends through the channels set in backend/.env (tests/test_alerts.py uses fakes).
os.environ["ALERT_EMAIL_TO"] = ""
os.environ["SMTP_HOST"] = ""
os.environ["ALERT_WEBHOOK_URL"] = ""

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from app.db import Base, engine  # noqa: E402
from app import models  # noqa: E402,F401
from app.services.ask_reader import ask as _REAL_ASKS_ASK  # noqa: E402
from app.services.call_memory import read as _REAL_NOTES_READ  # noqa: E402
from app.services.end_reader import ask as _REAL_END_ASK  # noqa: E402
from app.services.line_reader import read as _REAL_MESSAGE_READ  # noqa: E402
from app.services.order_reader import ask as _REAL_ORDER_ASK  # noqa: E402
from app.services.steady_voice import schedule as _REAL_VOICE_SCHEDULE  # noqa: E402


@pytest.fixture(autouse=True, scope="session")
def _schema():
    Base.metadata.create_all(engine)
    yield


@pytest.fixture(autouse=True)
def _short_hangup_wait(monkeypatch):
    """After a customer hangs up, the provider's hang-up message is waited for (5 s): most tests never send one."""
    from app.services import call_manager

    monkeypatch.setattr(call_manager, "HANGUP_MESSAGE_WAIT_SEC", 0.3)


@pytest.fixture(autouse=True)
def _calling_hours(monkeypatch):
    """Outbound calls go out only inside the calling days and window (services/compliance.py): every test runs on
    Wednesday 2 Dec 2026, 11:00 IST, whatever the real clock says. A test that needs another time sets its own."""
    from datetime import datetime

    from app.services import compliance

    monkeypatch.setattr(compliance, "ist_now", lambda: datetime(2026, 12, 2, 11, 0, tzinfo=compliance.IST))


@pytest.fixture()
def real_order_ask():
    """The real order_reader.ask (the fixture below replaces it in every test)."""
    return _REAL_ORDER_ASK


@pytest.fixture(autouse=True)
def _no_order_check(monkeypatch):
    """The second reading of an order is a request to the AI: never sent from a test (None = the patterns decide)."""
    from app.services import order_reader

    async def no_answer(history, text, numbers):
        return None

    monkeypatch.setattr(order_reader, "ask", no_answer)


@pytest.fixture()
def real_notes_read():
    """The real call_memory.read (the fixture below replaces it in every test)."""
    return _REAL_NOTES_READ


@pytest.fixture(autouse=True)
def _no_call_notes(monkeypatch):
    """The notes of a call are a request to the AI: never sent from a test (None = the code's own reading)."""
    from app.services import call_memory

    async def no_notes(history, cfg, *, kind):
        return None

    monkeypatch.setattr(call_memory, "read", no_notes)


@pytest.fixture()
def real_asks_ask():
    """The real ask_reader.ask (the fixture below replaces it in every test)."""
    return _REAL_ASKS_ASK


@pytest.fixture(autouse=True)
def _no_reading_of_asks(monkeypatch):
    """Reading what their lines ask for is a request to the AI: never sent from a test (None = the patterns decide)."""
    from app.services import ask_reader

    async def nothing(history, text, lines):
        return None

    monkeypatch.setattr(ask_reader, "ask", nothing)


@pytest.fixture()
def real_message_read():
    """The real line_reader.read (the fixture below replaces it in every test)."""
    return _REAL_MESSAGE_READ


@pytest.fixture(autouse=True)
def _no_message_reading(monkeypatch):
    """Reading a long message before the reply is a request to the AI: never sent from a test (None = the patterns decide)."""
    from app.services import line_reader

    async def nothing(history, text, cfg, *, kind):
        return None

    monkeypatch.setattr(line_reader, "read", nothing)


@pytest.fixture()
def real_voice_schedule():
    """The real steady_voice.schedule (the fixture below replaces it in every test)."""
    return _REAL_VOICE_SCHEDULE


@pytest.fixture(autouse=True)
def _no_voice_clips(monkeypatch):
    """Her calm takes are made with paid requests to the voice: never from a test. No clip exists, so every line is streamed
    unless a test puts one in session.steady."""
    from app.services import steady_voice

    monkeypatch.setattr(steady_voice, "schedule", lambda cfg, delay=0: None)


@pytest.fixture()
def real_end_ask():
    """The real end_reader.ask (the fixture below replaces it in every test)."""
    return _REAL_END_ASK


@pytest.fixture(autouse=True)
def _no_second_opinion(monkeypatch):
    """The second opinion on a goodbye is a request to the AI: never sent from a test (False = the call goes on)."""
    from app.services import end_reader

    async def no(history, text):
        return False

    monkeypatch.setattr(end_reader, "ask", no)


@pytest.fixture(autouse=True)
def _restore_agent_settings():
    """Every test starts and ends with the same saved agent settings: a test that switches inbound or
    outbound calling off (or edits a greeting) can never leak that into the next test, even if it fails."""
    import copy

    from app.db import SessionLocal
    from app.models import AgentSettings
    from app.services import agent_config

    with SessionLocal() as db:
        row = db.get(AgentSettings, 1)
        saved = copy.deepcopy(row.data) if row is not None else None
    yield
    with SessionLocal() as db:
        row = db.get(AgentSettings, 1)
        if saved is None:
            if row is not None:
                db.delete(row)
        elif row is None:
            db.add(AgentSettings(id=1, data=saved))
        else:
            row.data = saved
        db.commit()
    agent_config._cache = None


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    """Tests must never reach real providers (the OpenAI warm-up call would otherwise go out)."""
    import httpx

    from app.services import analysis, inbound_audio, plivo, vobiz
    from app.services import session as session_mod

    async def no_warmup() -> None:
        return None

    async def offline_scoring(messages, max_tokens=None):  # a call that ends in a test is scored afterwards
        raise RuntimeError("no real OpenAI from tests")

    monkeypatch.setattr(analysis, "complete_json", offline_scoring)

    async def fake_clip_tts(text, cfg, sample_rate):  # the inbound clip pre-warm runs at every app startup
        return b"\x00\x00" * (sample_rate // 5)

    monkeypatch.setattr(session_mod, "warmup", no_warmup)
    # Scripted conversations sync on "the LLM was called N times"; an early-started reply (fast_replies)
    # would satisfy that a moment before the real reply. Off here; tests/test_humanize_live.py covers it.
    monkeypatch.setattr(session_mod.CallSession, "_maybe_prefetch", lambda self: None)
    # the same for a reply written while the AI checks their line; tests/test_reply_while_reading.py covers it
    monkeypatch.setattr(session_mod.CallSession, "_write_ahead", lambda self, *a: None)
    # The call-review agent must never reach OpenAI from tests: no automatic reviews, and any review a test
    # starts fails fast unless the test installs a fake model (tests/test_review_agent.py).
    from app.services.review import agent as review_agent

    async def no_auto_review() -> None:
        return None

    async def offline_model(model, messages, max_out, **_):
        raise review_agent.ReviewError("no real OpenAI from tests")

    monkeypatch.setattr(review_agent, "maybe_auto_run", no_auto_review)
    monkeypatch.setattr(review_agent, "_ask_json", offline_model)
    monkeypatch.setattr(inbound_audio, "tts_rest", fake_clip_tts)
    # The checks made before a call is dialed (services/preflight.py) never reach the voice provider or the
    # public link from tests: both answer "fine" here, and nothing learnt in one test carries into the next.
    # tests/test_call_preflight.py installs its own answers.
    from app.services import preflight

    async def voice_fine() -> int:
        return 200

    async def link_fine(url: str) -> tuple[int, str]:
        return 200, ""

    preflight.reset()
    monkeypatch.setattr(preflight, "_voice_status", voice_fine)
    monkeypatch.setattr(preflight, "_link_answer", link_fine)
    # Vobiz account API (setup checks, call-record back-fill): answered locally, never the network.
    # Tests that need real-looking answers install tests.fakes.FakeVobizAPI on top of this.
    monkeypatch.setattr(vobiz, "_client", lambda timeout: httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(599)), timeout=timeout))
    monkeypatch.setattr(plivo, "_client", lambda timeout: httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(599)), timeout=timeout))
    yield
