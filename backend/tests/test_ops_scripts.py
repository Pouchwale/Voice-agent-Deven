"""Release check (5 Dec 2026): the ops scripts start the way the runbooks tell a person to start them.

`powershell -File ops\\install-tasks.ps1 -WhatIf` failed before doing anything: Windows PowerShell 5.1 leaves
$PSScriptRoot empty while a script's param() defaults are evaluated, so `[string]$Root = (Split-Path -Parent
$PSScriptRoot)` threw "Cannot bind argument to parameter 'Path' because it is an empty string". Every run here is a
dry run (-WhatIf / -List): nothing is installed, changed or started.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
OPS = REPO / "ops"

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell scripts")


def _ps(script: str, *args: str, cwd: Path = REPO) -> str:
    r = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script, *args],
                       cwd=str(cwd), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    return r.stdout + r.stderr


def test_install_tasks_dry_run_starts_as_the_runbook_says():
    out = _ps(r"ops\install-tasks.ps1", "-WhatIf", "-NoPower")
    assert "Cannot bind argument" not in out, out[-800:]
    assert f"Heer supervision for {REPO}" in out and "(dry run: nothing is changed)" in out, out[-800:]


def test_uninstall_tasks_dry_run_starts_as_the_runbook_says():
    out = _ps(str(OPS / "uninstall-tasks.ps1"), "-WhatIf", "-NoPower")
    assert "Cannot bind argument" not in out, out[-800:]


def test_deploy_without_source_uses_its_own_checkout(tmp_path):
    out = _ps(str(OPS / "deploy.ps1"), "-List", "-ReleasesRoot", str(tmp_path / "releases"), "-Live",
              str(tmp_path / "live"))
    assert "Cannot bind argument" not in out, out[-800:]
    assert "Releases in" in out, out[-800:]
