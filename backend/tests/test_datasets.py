"""SUPER S3-2 (5 Dec 2026): the evaluation-set registry (backend/datasets/manifest.json, tools/eval_datasets.py).

Every labelled set is registered with its content hash, who labelled it, when it was frozen and its true status. A
held-out set may be read only by the evaluation tools (backend/tools/eval_*.py): if a rule file, a tuning tool or a test
names it, the guard below fails. Most sets that exist were used for tuning, so they are registered as "seen".
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import eval_datasets as ed  # noqa: E402


def test_the_registry_holds_every_known_set_with_its_true_status():
    sets = {s["name"]: s for s in ed.load()["sets"]}
    for name in ("asks-lines-2026-11", "hearing-lines-2026-12-01", "told-lines-2026-12", "f4-written-transcripts",
                 "fact-check-cases", "calls-95-105-replays", "ws5-near-silent-labels"):
        assert sets[name]["status"] == "seen", name  # used while building or tuning: never sold as held out
    assert sets["b6-listening-sheet"]["status"] == "pending"
    assert all(s.get("labelled_by") and s.get("note") for s in sets.values())


def test_every_in_repo_set_matches_its_hash():
    assert ed.verify() == []


def test_no_file_reads_a_set_it_is_not_registered_for():
    """A held-out set named outside the evaluation tools, or a new reader of a seen set not registered, fails here."""
    assert ed.forbidden_readers() == []


@pytest.fixture()
def tree(tmp_path):
    """A small repo: one held-out set, one seen set, an evaluation tool and a manifest."""
    (tmp_path / "backend" / "datasets").mkdir(parents=True)
    (tmp_path / "backend" / "tools").mkdir()
    (tmp_path / "backend" / "app" / "services").mkdir(parents=True)
    (tmp_path / "backend" / "tests").mkdir()
    held = tmp_path / "backend" / "datasets" / "holdout_lines.json"
    held.write_bytes(b'[{"text": "x"}]\r\n')  # (as a Windows checkout has it)
    seen = tmp_path / "backend" / "tests" / "seen_lines.json"
    seen.write_text("[]\n", encoding="utf-8")
    (tmp_path / "backend" / "tools" / "eval_lines.py").write_text('SET = "holdout_lines.json"\n', encoding="utf-8")
    (tmp_path / "backend" / "tests" / "test_rules.py").write_text('X = "seen_lines.json"\n', encoding="utf-8")
    manifest = tmp_path / "backend" / "datasets" / "manifest.json"
    manifest.write_text(json.dumps({"sets": [
        {"name": "holdout", "status": "held_out", "path": "backend/datasets/holdout_lines.json",
         "sha256": ed.content_hash(held), "labelled_by": "two people", "readers": []},
        {"name": "seen", "status": "seen", "path": "backend/tests/seen_lines.json", "sha256": ed.content_hash(seen),
         "labelled_by": "a helper", "readers": ["backend/tests/test_rules.py"]}]}), encoding="utf-8")
    return tmp_path, manifest


def test_an_evaluation_tool_may_read_a_held_out_set(tree):
    repo, manifest = tree
    assert ed.forbidden_readers(manifest, repo) == []
    f = ed.open_set("holdout", str(repo / "backend" / "tools" / "eval_lines.py"), manifest, repo)
    assert f.name == "holdout_lines.json"


@pytest.mark.parametrize("reader", ["backend/app/services/rules.py", "backend/tools/tune_lines.py",
                                    "backend/tests/test_more_rules.py", "backend/app/defaults.json"])
def test_a_rule_file_a_tuning_tool_or_a_test_naming_a_held_out_set_fails(tree, reader):
    repo, manifest = tree
    (repo / reader).write_text('LINES = "holdout_lines.json"\n', encoding="utf-8")
    bad = ed.forbidden_readers(manifest, repo)
    assert len(bad) == 1 and bad[0].startswith(reader) and "held-out" in bad[0]
    with pytest.raises(ed.FrozenSetRefused):
        ed.open_set("holdout", str(repo / reader), manifest, repo)


def test_a_new_reader_of_a_seen_set_must_be_registered(tree):
    repo, manifest = tree
    (repo / "backend" / "tools" / "tune.py").write_text('X = "seen_lines.json"\n', encoding="utf-8")
    assert ed.forbidden_readers(manifest, repo) == [
        "backend/tools/tune.py reads seen but is not in its readers: register it (the set stays seen)"]


def test_a_frozen_set_that_changed_fails_and_cannot_be_opened(tree):
    repo, manifest = tree
    held = repo / "backend" / "datasets" / "holdout_lines.json"
    assert ed.verify(manifest, repo) == []
    held.write_bytes(b'[{"text": "x"}]\n')  # only the line ending: the same content
    assert ed.verify(manifest, repo) == []
    held.write_bytes(b'[{"text": "y"}]\n')
    assert ed.verify(manifest, repo) == ["holdout: backend/datasets/holdout_lines.json changed since it was frozen (hash differs)"]
    with pytest.raises(ValueError):
        ed.open_set("holdout", str(repo / "backend" / "tools" / "eval_lines.py"), manifest, repo)


def test_freezing_registers_a_new_held_out_set_once(tree):
    repo, manifest = tree
    f = repo / "backend" / "datasets" / "new_lines.json"
    f.write_text("[1, 2]\n", encoding="utf-8")
    entry = ed.freeze("new", f, "Asha and Ravi", private=False, items=2, note="labelled blind", manifest=manifest, repo=repo)
    assert entry["status"] == "held_out" and entry["sha256"] == ed.content_hash(f)
    assert entry["path"] == "backend/datasets/new_lines.json" and entry["labelled_by"] == "Asha and Ravi"
    with pytest.raises(ValueError):
        ed.freeze("new", f, "x", private=False, items=2, note="", manifest=manifest, repo=repo)
