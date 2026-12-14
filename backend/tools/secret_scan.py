"""Secret scan (security S1, 14 Dec 2026): no key, token or keys file may reach GitHub (the repository is public).

What it looks for:
  * key shapes: OpenAI/ElevenLabs/Sarvam-style "sk-..."/"sk_...", GitHub and AWS tokens, private keys, Telegram bot
    tokens, Slack webhooks, and NAME_KEY/TOKEN/SECRET/PASSWORD = <long random value> assignments;
  * files that must never be committed: a keys file or any copy of it (".env.before-..."), databases, call recordings;
  * on this PC also the EXACT values in the live keys file (any shape): found by comparison, never printed.

Values that are plainly fakes ("sk-proj-looks-real-...", "drill-not-a-real-key", "test-...") are skipped, and so are
the fingerprints in secret_scan_allow.txt (sha256 of a value already dealt with, never the value itself).

    python tools/secret_scan.py                 # every tracked file of this checkout
    python tools/secret_scan.py --history       # every version of every file in every pushed or local branch
    python tools/secret_scan.py --pre-push      # git's pre-push hook: the commits about to be pushed (stdin)
    python tools/secret_scan.py --range A..B    # the lines added by these commits

Exit 1 when something is found; the report names the file, the commit and the kind, with the value masked.
"""
from __future__ import annotations

import argparse
import hashlib
import math
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
ALLOW_FILE = HERE / "secret_scan_allow.txt"
# HEER_ENV_FILE, when set, is the only candidate (the tests set it to the null device: they never read the live keys)
LIVE_ENV_CANDIDATES = ((os.environ["HEER_ENV_FILE"],) if "HEER_ENV_FILE" in os.environ
                       else (r"D:\GP3 Voice Agent\backend\.env",))
ZERO = "0" * 40

SHAPES: dict[str, re.Pattern[str]] = {
    "openai/elevenlabs-style key": re.compile(r"\bsk[-_](?:proj-|svcacct-|admin-)?[A-Za-z0-9_\-]{20,}"),
    "github token": re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}"),
    "aws key id": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "telegram bot token": re.compile(r"\b\d{6,}:AA[A-Za-z0-9_\-]{30,}"),
    "slack webhook": re.compile(r"hooks\.slack\.com/services/T[A-Za-z0-9]+/B[A-Za-z0-9]+/[A-Za-z0-9]+"),
    "secret assignment": re.compile(
        r"(?i)\b[A-Z0-9_]*(?:API_?KEY|AUTH_TOKEN|SECRET|PASSWORD|ACCESS_TOKEN|BOT_TOKEN)[A-Z0-9_]*[ \t]*[=:][ \t]*[\"']?"
        r"([A-Za-z0-9_\-\.\/+=]{20,})"),
}
FAKE = re.compile(r"(?i)fake|test|dummy|example|placeholder|not[-_ ]?a[-_ ]?real|notreal|never|looks|drill|probe|"
                  r"your|xxxx|0000|1234|abcd|changeme|secret[-_]?here|redacted|hidden")
CODE_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)+$")  # settings.openai_api_key
FORBIDDEN_FILE = re.compile(r"(?i)(^|/)\.env(?!\.example$|\.local\.example$)[^/]*$|\.(db|sqlite|db-wal|db-shm|pem|p12|pfx)$"
                            r"|(^|/)recordings/")


def git(*args: str, cwd: Path | None = None, inp: bytes | None = None) -> bytes:
    return subprocess.run(["git", *args], cwd=cwd, input=inp, capture_output=True, check=False).stdout


def fp(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def entropy(s: str) -> float:
    c = Counter(s)
    return -sum(v / len(s) * math.log2(v / len(s)) for v in c.values())


def mask(v: str) -> str:
    return f"{v[:3]}...({len(v)} chars)"


def allowed() -> set[str]:
    try:
        lines = ALLOW_FILE.read_text(encoding="utf-8").splitlines()
    except OSError:
        return set()
    return {ln.split()[0].lower() for ln in lines if ln.strip() and not ln.startswith("#")}


def live_values() -> dict[str, str]:
    """value -> NAME of the long secret values in the live keys file (empty on GitHub, where there is none)."""
    for cand in LIVE_ENV_CANDIDATES:
        if cand and os.path.isfile(cand) and os.path.basename(cand) != os.devnull:
            out = {}
            for line in Path(cand).read_text(encoding="utf-8-sig", errors="ignore").splitlines():
                m = re.match(r"\s*([A-Z0-9_]+)\s*=\s*(.*?)\s*$", line)
                if m and re.search(r"KEY|TOKEN|SECRET|PASSWORD", m.group(1)) and "KEYTERMS" not in m.group(1):
                    v = m.group(2).strip("'\"")
                    if len(v) >= 12:
                        out[v] = m.group(1)
            return out
    return {}


class Scanner:
    def __init__(self) -> None:
        self.allow = allowed()
        self.live = live_values()
        self.findings: list[str] = []
        self._seen: set[tuple[str, str]] = set()

    def _add(self, where: str, kind: str, value: str = "") -> None:
        key = (where.split(" @")[0], kind + fp(value))
        if key in self._seen:
            return
        self._seen.add(key)
        self.findings.append(f"{kind:28} {where}" + (f"  value {mask(value)}" if value else ""))

    def text(self, where: str, text: str) -> None:
        for value, name in self.live.items():
            if value in text:
                self._add(where, f"LIVE {name}", value)
        for kind, rx in SHAPES.items():
            for m in rx.finditer(text):
                v = m.group(1) if m.groups() else m.group(0)
                if fp(v) in self.allow or FAKE.search(v):
                    continue
                if kind == "secret assignment" and (entropy(v) < 3.5 or v.isupper() or "/" in v and "." in v
                                                    or not re.search(r"\d", v) or not re.search(r"[A-Za-z]", v)
                                                    or CODE_NAME.match(v)):
                    continue
                self._add(where, kind, v)

    def path(self, where: str, path: str) -> None:
        if FORBIDDEN_FILE.search(path.replace("\\", "/")):
            self._add(where, "file that must not be committed")


def blob_text(data: bytes) -> str | None:
    if len(data) > 5_000_000 or b"\0" in data[:4096]:
        return None
    return data.decode("utf-8", "ignore")


def scan_tracked(sc: Scanner, root: Path) -> None:
    for name in git("ls-files", "-z", cwd=root).decode("utf-8", "ignore").split("\0"):
        if not name:
            continue
        sc.path(name, name)
        p = root / name
        if p.is_file():
            t = blob_text(p.read_bytes())
            if t is not None:
                sc.text(name, t)


def scan_history(sc: Scanner, root: Path, revs: list[str]) -> None:
    """Every blob reachable from these revisions, read through one `git cat-file --batch` process."""
    names: dict[str, str] = {}
    for line in git("rev-list", "--objects", *revs, cwd=root).decode("utf-8", "ignore").splitlines():
        sha, _, name = line.partition(" ")
        if name and sha not in names:
            names[sha] = name
    out = git("cat-file", "--batch", cwd=root, inp=("\n".join(names) + "\n").encode())
    pos = 0
    while pos < len(out):
        nl = out.index(b"\n", pos)
        head = out[pos:nl].split()
        pos = nl + 1
        if len(head) < 3:  # "<sha> missing"
            continue
        sha, kind, size = head[0].decode(), head[1], int(head[2])
        data, pos = out[pos:pos + size], pos + size + 1
        name = names.get(sha, "?")
        if kind != b"blob":
            continue
        sc.path(f"{name} (blob {sha[:7]})", name)
        t = blob_text(data)
        if t is not None:
            sc.text(f"{name} (blob {sha[:7]})", t)


def scan_range(sc: Scanner, root: Path, rng: str) -> None:
    out = git("log", "-p", "--no-color", "--format=commit %h", "--no-ext-diff", rng, cwd=root).decode("utf-8", "ignore")
    commit, path, added = "", "", []

    def flush() -> None:
        if path and added:
            sc.text(f"{path} @{commit}", "\n".join(added))

    for line in out.splitlines():
        if line.startswith("commit "):
            flush(); commit, path, added = line[7:], "", []
        elif line.startswith("+++ "):
            flush(); added = []
            path = line[6:] if line.startswith("+++ b/") else ""
            if path:
                sc.path(f"{path} @{commit}", path)
        elif line.startswith("+") and not line.startswith("+++"):
            added.append(line[1:])
    flush()


def pre_push_ranges(stdin: str) -> list[str]:
    """git pre-push stdin: "<local ref> <local sha> <remote ref> <remote sha>" per ref."""
    ranges = []
    for line in stdin.splitlines():
        parts = line.split()
        if len(parts) != 4 or parts[1] == ZERO:
            continue  # a deleted branch pushes nothing
        local, remote = parts[1], parts[3]
        # a new branch: everything not already on the remote
        ranges.append(f"{remote}..{local}" if remote != ZERO else f"{local} --not --remotes")
    return ranges


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--history", action="store_true")
    g.add_argument("--pre-push", action="store_true")
    g.add_argument("--range")
    args = ap.parse_args()
    root = Path(git("rev-parse", "--show-toplevel").decode().strip() or ".")
    sc = Scanner()
    if args.history:
        scan_history(sc, root, ["--all"])
    elif args.pre_push:
        for rng in pre_push_ranges(sys.stdin.read()):
            scan_range(sc, root, rng) if " " not in rng else scan_history(sc, root, rng.split())
    elif args.range:
        scan_range(sc, root, args.range)
    else:
        scan_tracked(sc, root)
    where = "this PC's live keys compared too" if sc.live else "no live keys file here: shapes only"
    if sc.findings:
        print(f"SECRET SCAN: {len(sc.findings)} finding(s) ({where}). Nothing may be pushed until they are removed:")
        for f in sc.findings:
            print("  " + f)
        print("A real key that was pushed must be revoked at its provider; a fake needs a plainly fake value "
              "(e.g. 'test-...'); a value already dealt with goes into tools/secret_scan_allow.txt as its sha256.")
        return 1
    print(f"secret scan: clean ({where})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
