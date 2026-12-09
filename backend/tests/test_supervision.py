"""Keeping Tara up on this PC (audit 2026-12-02, T-1; WS4a of the P0 plan): the backend's side of the supervisor.

The supervisor itself (ops/heer-supervisor.ps1) is checked end to end, with real processes on a spare port, by
ops/check-supervisor.py. Here: the note it leaves for the backend, the alert tool it runs when the backend can't send
anything itself, and the ops scripts a Windows PowerShell 5.1 must be able to read and run."""
from __future__ import annotations

import contextlib
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from app.config import get_settings
from app.db import SessionLocal
from app.main import app
from app.models import Alert, Campaign
from app.services import alerts, inbound_audio
from tools import send_alert

settings = get_settings()
LOCAL = ("127.0.0.1", 50000)
OPS = Path(__file__).resolve().parents[2] / "ops"
WINDOWS_POWERSHELL = shutil.which("powershell.exe") if sys.platform == "win32" else None


@pytest.fixture(autouse=True)
def fresh():
    alerts.reset()
    alerts.supervisor_note_path().unlink(missing_ok=True)
    yield
    alerts.reset()
    alerts.supervisor_note_path().unlink(missing_ok=True)


@pytest.fixture()
def since() -> int:
    with SessionLocal() as db:
        return db.scalar(select(func.max(Alert.id))) or 0


def _rows(since: int, kind: str | None = None) -> list[Alert]:
    with SessionLocal() as db:
        q = select(Alert).where(Alert.id > since)
        if kind:
            q = q.where(Alert.kind == kind)
        return list(db.scalars(q.order_by(Alert.id)))


class Webhook:
    def __init__(self, monkeypatch, status: int = 200):
        self.posts: list[dict] = []

        def handler(request: httpx.Request) -> httpx.Response:
            self.posts.append(json.loads(request.content))
            return httpx.Response(status)

        transport = httpx.MockTransport(handler)
        monkeypatch.setattr(settings, "alert_webhook_url", "https://chat.example.com/v1/spaces/ops/messages")
        monkeypatch.setattr(alerts, "_http", lambda: httpx.AsyncClient(transport=transport))


@contextlib.contextmanager
def _only_my_campaigns():
    with SessionLocal() as db:
        parked = list(db.scalars(select(Campaign.id).where(Campaign.status == "running")).all())
        if parked:
            db.execute(update(Campaign).where(Campaign.id.in_(parked)).values(status="paused"))
            db.commit()
    try:
        yield
    finally:
        if parked:
            with SessionLocal() as db:
                db.execute(update(Campaign).where(Campaign.id.in_(parked), Campaign.status == "paused")
                           .values(status="running"))
                db.commit()


def _start_after_a_crash(monkeypatch, since: int) -> list[Alert]:
    """Start the app as after a run that never reached its shutdown; returns the unclean-restart alerts it sent."""
    monkeypatch.setattr(inbound_audio, "schedule_prewarm", lambda cfg: None)
    alerts.running_flag().write_text("2026-12-02T14:52:23+05:30", encoding="utf-8")
    with _only_my_campaigns(), TestClient(app, client=LOCAL):
        end = time.monotonic() + 8
        while time.monotonic() < end and not _rows(since, "unclean_restart"):
            time.sleep(0.02)
    return _rows(since, "unclean_restart")


# ---------------------------------------------------------------- the supervisor's note
def test_the_supervisors_note_is_read_once():
    path = alerts.supervisor_note_path()
    path.write_bytes("﻿At 18:41 the supervisor restarted it because it stopped answering\n its health check".encode())
    assert alerts.take_supervisor_note() == ("At 18:41 the supervisor restarted it because it stopped answering its "
                                             "health check.")
    assert not path.exists() and alerts.take_supervisor_note() is None
    path.write_text("x" * 500, encoding="utf-8")
    assert len(alerts.take_supervisor_note()) == 301  # capped (plus the full stop)


def test_a_restart_by_the_supervisor_says_why(monkeypatch, since):
    alerts.supervisor_note_path().write_text(
        "At 18:41 the supervisor restarted it because it stopped answering its health check (3 checks in a row).",
        encoding="utf-8")
    rows = _start_after_a_crash(monkeypatch, since)
    assert len(rows) == 1
    assert rows[0].text.endswith("Calls could not be made or answered in between. At 18:41 the supervisor restarted "
                                 "it because it stopped answering its health check (3 checks in a row).")
    assert not alerts.supervisor_note_path().exists()


def test_without_a_note_the_alert_asks_to_check_the_pc(monkeypatch, since):
    rows = _start_after_a_crash(monkeypatch, since)
    assert len(rows) == 1 and rows[0].text.endswith("check the PC (sleep, power, the terminal windows).")


def test_a_clean_start_drops_an_old_note(monkeypatch, since):
    monkeypatch.setattr(inbound_audio, "schedule_prewarm", lambda cfg: None)
    alerts.running_flag().unlink(missing_ok=True)
    alerts.supervisor_note_path().write_text("At 03:10 the process ended by itself (exit code 0).", encoding="utf-8")
    with _only_my_campaigns(), TestClient(app, client=LOCAL):
        time.sleep(0.3)
    assert _rows(since) == [] and not alerts.supervisor_note_path().exists()


# ---------------------------------------------------------------- tools/send_alert.py
def test_the_alert_tool_sends_through_the_channels(monkeypatch, since, capsys):
    hook = Webhook(monkeypatch)
    assert send_alert.main(["backend_down", "Tara's backend has failed to start 3 times in a row."]) == 0
    assert hook.posts[0]["text"].startswith("[Tara] Tara's backend has failed to start 3 times in a row")
    assert "webhook: sent" in capsys.readouterr().out
    assert [r.kind for r in _rows(since)] == ["backend_down"]


def test_the_alert_tool_says_when_nothing_arrived(monkeypatch, since, capsys):
    Webhook(monkeypatch, status=500)
    assert send_alert.main(["tunnel_down", "The ngrok tunnel has failed to start 3 times in a row."]) == 1
    assert "webhook: failed: HTTPStatusError" in capsys.readouterr().out


def test_the_alert_tool_respects_the_switch_and_a_missing_channel(monkeypatch, since, capsys):
    assert send_alert.main(["tunnel_down", "x"]) == 0  # no channel set: recorded only
    assert "no alert channel is set" in capsys.readouterr().out
    hook = Webhook(monkeypatch)
    monkeypatch.setattr(settings, "alerts_enabled", False)
    assert send_alert.main(["tunnel_down", "x"]) == 0 and hook.posts == []
    assert "switched off" in capsys.readouterr().out


# ---------------------------------------------------------------- the ops scripts
def _powershell(command: str, timeout: float = 60) -> subprocess.CompletedProcess:
    return subprocess.run([WINDOWS_POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)


@pytest.mark.skipif(not WINDOWS_POWERSHELL, reason="Windows PowerShell only")
def test_the_ops_scripts_are_ascii_and_parse_in_windows_powershell():
    """They run unattended at boot: a syntax error, or a character 5.1 misreads (it reads a file without a byte-order
    mark as ANSI), would only show when nobody is watching."""
    scripts = sorted(OPS.glob("*.ps1"))
    assert {p.name for p in scripts} >= {"heer-supervisor.ps1", "install-tasks.ps1", "uninstall-tasks.ps1",
                                         "heer-ops-common.ps1"}
    for p in scripts:
        assert max(p.read_bytes(), default=0) < 128, f"{p.name} has a non-ASCII character"
        # With $ErrorActionPreference = "Stop", 5.1 throws on a native program's redirected error output (taskkill's
        # "process not found" would have stopped a restart): redirect inside cmd.exe instead.
        code = "\n".join(line.split("#", 1)[0] for line in p.read_text(encoding="ascii").splitlines())
        assert "2>&1" not in code and "2>$null" not in code, f"{p.name} redirects a native program's errors"
        out = _powershell(f"$e = $null; $null = [System.Management.Automation.Language.Parser]::ParseFile("
                          f"'{p}', [ref]$null, [ref]$e); $e.Count; $e | ForEach-Object {{ $_.Message }}")
        assert out.stdout.strip().splitlines()[0] == "0", (p.name, out.stdout, out.stderr)


@pytest.mark.skipif(not WINDOWS_POWERSHELL, reason="Windows PowerShell only")
def test_a_dry_run_of_the_install_changes_nothing(tmp_path):
    root = tmp_path / "heer"
    (root / "backend" / ".venv" / "Scripts").mkdir(parents=True)
    (root / "backend" / ".venv" / "Scripts" / "python.exe").write_bytes(b"")
    (root / "backend" / ".env").write_text("PUBLIC_BASE_URL=https://heer-test.example.ngrok.app\n", encoding="utf-8")
    (root / "ngrok-policy.yml").write_text("on_http_request: []\n", encoding="utf-8")
    shutil.copytree(OPS, root / "ops")
    before = sorted(str(p) for p in root.rglob("*"))
    out = _powershell(f"& '{root / 'ops' / 'install-tasks.ps1'}' -WhatIf", timeout=120)
    assert out.returncode == 0, out.stdout + out.stderr
    assert "would: register \\Tara\\Tara backend" in out.stdout and "would: register \\Tara\\Tara tunnel" in out.stdout
    assert "-Part tunnel" in out.stdout and "would: start \\Tara\\Tara tunnel" in out.stdout
    assert sorted(str(p) for p in root.rglob("*")) == before  # nothing written, not even the sleep-settings backup
    undo = _powershell(f"& '{root / 'ops' / 'uninstall-tasks.ps1'}' -WhatIf", timeout=120)
    assert undo.returncode == 0 and "Done (dry run)" in undo.stdout, undo.stdout + undo.stderr
