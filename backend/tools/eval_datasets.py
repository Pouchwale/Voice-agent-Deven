r"""The evaluation-set registry (SUPER S3-2): backend/datasets/manifest.json names every labelled set, where it lives,
its content hash, who labelled it, when it was frozen and its true status. Free: nothing is sent anywhere.

Statuses:
- seen      : used while building or tuning (its numbers are optimistic: the rules have met these lines before).
- held_out  : frozen and never read by tuning. Only evaluation tools (backend/tools/eval_*.py) may read it; a test
              (tests/test_datasets.py) fails if any other file names it: a rule file, a tuning tool, a test.
- pending   : registered, not labelled yet (it becomes seen or held_out when the labels come).

A set's hash covers its content with line endings normalised (a Windows checkout and a Linux one hash the same). A
frozen set whose content changed fails `verify`: freeze a new version instead of editing one.

  .venv/Scripts/python.exe tools/eval_datasets.py list
  .venv/Scripts/python.exe tools/eval_datasets.py verify          (exit 1 on a changed or missing in-repo set)
  .venv/Scripts/python.exe tools/eval_datasets.py scan            (who reads each set; exit 1 on a forbidden reader)
  .venv/Scripts/python.exe tools/eval_datasets.py freeze --name x --file <path> --by "<who labelled>" [--private]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import date
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
MANIFEST = BACKEND / "datasets" / "manifest.json"
STATUSES = ("seen", "held_out", "pending")
SCANNED = ("backend/app", "backend/tools", "backend/tests", "ops")  # where a reader of a set could be
SCAN_SUFFIXES = {".py", ".json", ".ps1", ".md", ".txt", ".yaml", ".yml", ".toml"}
# The only files that may name a held-out set: the evaluation tools, this registry's own test and the manifest.
EVAL_READER_PREFIX = "backend/tools/eval_"
ALWAYS_ALLOWED = ("backend/tests/test_datasets.py", "backend/datasets/manifest.json")


class FrozenSetRefused(PermissionError):
    """A non-evaluation reader asked for a held-out set."""


def content_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def load(manifest: Path = MANIFEST) -> dict:
    data = json.loads(manifest.read_text(encoding="utf-8"))
    for s in data["sets"]:
        if s["status"] not in STATUSES:
            raise ValueError(f"{s['name']}: status {s['status']!r} is not one of {STATUSES}")
    return data


def _file(s: dict, repo: Path) -> Path | None:
    if not s.get("path"):
        return None  # a set kept in the database (F4) or not created yet
    p = Path(s["path"])
    return p if p.is_absolute() else repo / p


def verify(manifest: Path = MANIFEST, repo: Path = REPO) -> list[str]:
    """Problems: an in-repo set missing or changed since it was registered. A private set outside the repo is checked
    when this machine has it (it is never committed)."""
    problems = []
    for s in load(manifest)["sets"]:
        f = _file(s, repo)
        if f is None:
            continue
        if not f.exists():
            if not s.get("private"):
                problems.append(f"{s['name']}: {s['path']} is missing")
            continue
        if s.get("sha256") and content_hash(f) != s["sha256"]:
            problems.append(f"{s['name']}: {s['path']} changed since it was frozen (hash differs)")
    return problems


def _needles(s: dict) -> list[str]:
    """How a file would name a set: its own "match" texts, else its file name (a set's name alone is too common a
    word to search for; a generic file name such as labels.json gets a "match" of its folder)."""
    if s.get("match"):
        return list(s["match"])
    return [Path(s["path"]).name] if s.get("path") else []


def readers(manifest: Path = MANIFEST, repo: Path = REPO) -> dict[str, list[str]]:
    """Every file (repo-relative) that names each set."""
    data = load(manifest)
    found: dict[str, list[str]] = {s["name"]: [] for s in data["sets"]}
    files = [p for root in SCANNED if (repo / root).is_dir() for p in (repo / root).rglob("*")
             if p.is_file() and p.suffix in SCAN_SUFFIXES and "__pycache__" not in p.parts]
    for p in files:
        rel = p.relative_to(repo).as_posix()
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for s in data["sets"]:
            if any(n and n in text for n in _needles(s)):
                found[s["name"]].append(rel)
    return {k: sorted(v) for k, v in found.items()}


def _may_read(rel: str) -> bool:
    return rel.startswith(EVAL_READER_PREFIX) or rel in ALWAYS_ALLOWED


def forbidden_readers(manifest: Path = MANIFEST, repo: Path = REPO) -> list[str]:
    """A held-out set named anywhere but an evaluation tool; a seen set read by a file its entry doesn't list (a new
    reader must be registered, so the record of who has seen it stays true)."""
    data = {s["name"]: s for s in load(manifest)["sets"]}
    out = []
    for name, files in readers(manifest, repo).items():
        s = data[name]
        for rel in files:
            if s["status"] == "held_out" and not _may_read(rel):
                out.append(f"{rel} names the held-out set {name}: only backend/tools/eval_*.py may read it")
            elif s["status"] != "held_out" and rel not in s.get("readers", []) and not _may_read(rel):
                out.append(f"{rel} reads {name} but is not in its readers: register it (the set stays seen)")
    return out


def open_set(name: str, reader: str, manifest: Path = MANIFEST, repo: Path = REPO) -> Path:
    """The file of a set, for `reader` (its __file__). A held-out set only for an evaluation tool."""
    s = next((x for x in load(manifest)["sets"] if x["name"] == name), None)
    if s is None:
        raise KeyError(name)
    if s["status"] == "held_out":
        try:
            rel = Path(reader).resolve().relative_to(repo.resolve()).as_posix()
        except ValueError:
            rel = Path(reader).as_posix()
        if not _may_read(rel):
            raise FrozenSetRefused(f"{name} is held out: {rel} is not an evaluation tool (backend/tools/eval_*.py)")
    f = _file(s, repo)
    if f is None or not f.exists():
        raise FileNotFoundError(f"{name}: {s.get('path') or s.get('where')}")
    if s.get("sha256") and content_hash(f) != s["sha256"]:
        raise ValueError(f"{name} changed since it was frozen")
    return f


def freeze(name: str, file: Path, by: str, *, private: bool, items: int | None, note: str,
           manifest: Path = MANIFEST, repo: Path = REPO, status: str = "held_out") -> dict:
    """Register a new set, frozen as it is now. A name is never reused: a new version is a new name."""
    data = load(manifest)
    if any(s["name"] == name for s in data["sets"]):
        raise ValueError(f"{name} is already registered: freeze a new version under a new name")
    if not file.exists():
        raise FileNotFoundError(file)
    try:
        path = file.resolve().relative_to(repo.resolve()).as_posix()
    except ValueError:
        path = file.resolve().as_posix()
        private = True  # (outside the repo: never committed)
    entry = {"name": name, "status": status, "path": path, "private": private, "sha256": content_hash(file),
             "items": items, "labelled_by": by, "frozen_on": date.today().isoformat(), "readers": [], "note": note}
    data["sets"].append(entry)
    manifest.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return entry


def main() -> int:
    ap = argparse.ArgumentParser(description="The evaluation-set registry (SUPER S3-2)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    sub.add_parser("verify")
    sub.add_parser("scan")
    fr = sub.add_parser("freeze")
    fr.add_argument("--name", required=True)
    fr.add_argument("--file", type=Path, required=True)
    fr.add_argument("--by", required=True, help="who labelled it")
    fr.add_argument("--items", type=int)
    fr.add_argument("--note", default="")
    fr.add_argument("--private", action="store_true", help="customer data: never committed")
    args = ap.parse_args()
    if args.cmd == "list":
        for s in load()["sets"]:
            print(f"{s['name']:<34} {s['status']:<9} {str(s.get('items') or '?'):>5} items  "
                  f"{s.get('labelled_by') or '?'}  {s.get('frozen_on') or '-'}  {s.get('path') or s.get('where')}")
        return 0
    if args.cmd == "verify":
        problems = verify()
        print("\n".join(problems) or "every in-repo set matches its hash")
        return 1 if problems else 0
    if args.cmd == "scan":
        for name, files in readers().items():
            print(f"{name}: {', '.join(files) or '(no reader)'}")
        bad = forbidden_readers()
        print("\n".join(bad) or "no forbidden reader")
        return 1 if bad else 0
    entry = freeze(args.name, args.file, args.by, private=args.private, items=args.items, note=args.note)
    print(json.dumps(entry, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
