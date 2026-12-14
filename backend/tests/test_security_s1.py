"""Security S1 (14 Dec 2026): no secret, token URL or phone number in a log line or a stored error text, and no key
reaches GitHub. The key-like strings here are built at run time so this file itself never looks like a key."""
from __future__ import annotations

import io
import logging
import sys
from pathlib import Path

import httpx
import pytest

from app.config import get_settings
from app.services import redact

TOOLS = Path(__file__).resolve().parent.parent / "tools"
sys.path.insert(0, str(TOOLS))
import secret_scan  # noqa: E402

BOT = "bot" + "7798765437" + ":AA" + "Hk3jd8Fh2kLq9Zx7Vb5Nm1Qw4Er6Ty8Ui0P"
SARVAM_LIKE = "sk" + "_ab12cd34" + "_Q9wErT5yUiOp3AsDfGhJkL7z"


@pytest.fixture()
def secret_setting(monkeypatch):
    s = get_settings()
    value = "Zq8" + "Lm2Vx7Rt4Wp9Kd3Ns6"
    monkeypatch.setattr(s, "alert_telegram_token", value)
    redact.reset_cache()
    yield value
    redact.reset_cache()


def test_a_configured_secret_is_hidden_by_name(secret_setting):
    out = redact.redact(f"POST failed with {secret_setting} in it")
    assert secret_setting not in out and "<hidden:ALERT_TELEGRAM_TOKEN>" in out


@pytest.mark.parametrize("text, leaked", [
    (f"https://api.telegram.org/{BOT}/sendMessage", BOT),
    ("https://hooks.slack.com/services/T0001/B0002/" + "abcDEF123456", "abcDEF123456"),
    ("https://chat.googleapis.com/v1/spaces/x/messages?key=" + "AIzaSyD-k3y&token=" + "t0k3nValue9", "t0k3nValue9"),
    ("Authorization: Bearer " + "s3cr3tPassw0rdValue", "s3cr3tPassw0rdValue"),
    ("/plivo/answer/2b5e8c1e-0000-4000-8000-1234567890ab/" + "0123456789abcdef0123456789abcdef", "0123456789abcdef0123456789abcdef"),
    ("key " + "sk-proj-" + "Ab3dE5gH7jK9mN1pQ3sT5vX7zB9dF1hJ", "Ab3dE5gH7jK9mN1pQ3sT5vX7zB9dF1hJ"),
])
def test_secret_shapes_are_hidden_whatever_their_value(text, leaked):
    assert leaked not in redact.redact(text)


def test_phone_numbers_keep_only_their_last_two_digits():
    out = redact.redact("calling +91 9876543210 and 9123456781, call 2b5e8c1e-0000-4000-8000-1234567890ab")
    assert "9876543210" not in out and "9123456781" not in out
    assert "xxxxxxxx10" in out and "xxxxxxxx81" in out
    assert "2b5e8c1e-0000-4000-8000-1234567890ab" in out  # a call's id is not a phone number


def test_an_http_error_is_stored_as_its_kind_and_status_without_the_url():
    req = httpx.Request("POST", f"https://api.telegram.org/{BOT}/sendMessage")
    e = httpx.HTTPStatusError("Client error '401 Unauthorized' for url "
                              f"'https://api.telegram.org/{BOT}/sendMessage'", request=req,
                              response=httpx.Response(401, request=req))
    text = redact.error_text(e, 160)
    assert text.startswith("HTTPStatusError 401") and BOT not in text


def test_the_log_filter_cleans_every_line_before_it_is_written(secret_setting):
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.addFilter(redact.LogRedactor())
    lg = logging.getLogger("test.redact")
    lg.addHandler(handler)
    lg.propagate = False
    try:
        lg.warning("alert to %s for 9876543210 with %s", f"https://api.telegram.org/{BOT}/x", secret_setting)
        try:
            raise RuntimeError(f"boom {secret_setting}")
        except RuntimeError:
            lg.exception("failed")
    finally:
        lg.removeHandler(handler)
    out = stream.getvalue()
    assert BOT not in out and secret_setting not in out and "9876543210" not in out
    assert "Traceback" in out  # the trace is kept, only cleaned


def test_the_http_client_no_longer_logs_full_request_urls():
    redact.install()
    assert logging.getLogger("httpx").getEffectiveLevel() >= logging.WARNING


def test_tests_never_read_the_live_keys_file():
    import os

    assert os.environ["HEER_ENV_FILE"] == os.devnull
    assert not get_settings().alert_telegram_token and not get_settings().openai_review_api_key


# ---------------------------------------------------------------- the secret scan (tools/secret_scan.py)
def _scan(text: str, allow: set[str] | None = None) -> list[str]:
    sc = secret_scan.Scanner()
    sc.allow, sc.live = allow or set(), {}
    sc.text("f", text)
    return sc.findings


def test_scan_finds_real_looking_keys():
    assert _scan("SARVAM_API_KEY=" + SARVAM_LIKE)
    assert _scan("OPENAI_API_KEY=" + "sk-proj-" + "Ab3dE5gH7jK9mN1pQ3sT5vX7zB9dF1hJ")
    assert _scan("PLIVO_AUTH_TOKEN=" + "ZmY3NjQ1N2Q4" + "YzA2ZTBhNjE2OTQ1")
    assert _scan(f"url = 'https://api.telegram.org/{BOT[3:]}'")


def test_scan_skips_code_fakes_and_allowed_fingerprints():
    assert not _scan("client = OpenAI(api_key=settings.openai_api_key)")
    assert not _scan("OPENAI_API_KEY=" + "sk-proj-" + "looks-real-but-is-a-test")
    assert not _scan("SARVAM_API_KEY=\nSARVAM_STT_MODEL=saaras:v3-realtime")  # an empty value, not the next line
    assert not _scan("SARVAM_API_KEY=" + SARVAM_LIKE, allow={secret_scan.fp(SARVAM_LIKE)})


def test_scan_compares_the_live_values_without_printing_them():
    sc = secret_scan.Scanner()
    live = "ab" + "c-any-shape-at-all-123"
    sc.allow, sc.live = set(), {live: "SOME_API_KEY"}
    sc.text("notes.md", f"pasted by mistake: {live}")
    assert sc.findings and live not in " ".join(sc.findings) and "LIVE SOME_API_KEY" in sc.findings[0]


@pytest.mark.parametrize("path, bad", [
    ("backend/.env", True), ("backend/.env.before-6-luna-20261207", True), ("x/voice_agent.db", True),
    ("backend/data/recordings/a.wav", True), ("backend/.env.example", False), ("frontend/.env.local.example", False),
])
def test_scan_refuses_key_files_databases_and_recordings(path, bad):
    sc = secret_scan.Scanner()
    sc.path(path, path)
    assert bool(sc.findings) is bad


def test_pre_push_ranges_cover_new_and_updated_branches():
    z = secret_scan.ZERO
    got = secret_scan.pre_push_ranges(f"refs/heads/a {'1' * 40} refs/heads/a {'2' * 40}\n"
                                      f"refs/heads/b {'3' * 40} refs/heads/b {z}\nrefs/heads/c {z} refs/heads/c {'4' * 40}\n")
    assert got == [f"{'2' * 40}..{'1' * 40}", f"{'3' * 40} --not --remotes"]


def test_this_checkout_is_clean():
    import subprocess

    root = Path(__file__).resolve().parents[2]
    r = subprocess.run([sys.executable, str(TOOLS / "secret_scan.py")], cwd=root, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    assert r.returncode == 0, r.stdout
