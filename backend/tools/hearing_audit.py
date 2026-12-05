"""S2-2: is every sound-alike fix in services/hearing.py backed by a real line, and does none change a number or a "not"?

    python tools/hearing_audit.py --db <COPY of voice_agent.db> [--json out.json]

Free; reads a database COPY only. Real lines: every customer line stored in transcript_turns (lines stored before
hearing.py went in, 30 Nov, are the recogniser's own words; later ones are already put right and still count for the
number / negation check), plus the recogniser output of calls 21-99 quoted in tests/test_hearing.py (REAL_HEARD below,
taken from that file's first table, the replay of call 99's recording without key terms).

For each word the rules accept for "quad", "center", "3 side", "seal" and the further-off names, the report says on which
real lines it was the word put right. A word with none is listed as WITHOUT EVIDENCE (reported, not deleted). Separately,
every real line is put right with every pouch type "already named" (the widest the rules ever go), and any change to its
digits or its negation words is listed.
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services import hearing  # noqa: E402

# tests/test_hearing.py, test_clear_sound_alikes_become_the_pouch_type: what the recogniser wrote on real calls
REAL_HEARD = [
    ("call 99 replay", "अरे मुझे cord fill pouch चाहिए।"),
    ("call 99 replay", "मुझे cord seal pouch चाहिए।"),
    ("call 99 replay", "अरे मुझे code seal चाहिए, code seal."),
    ("call 99 replay", "हाँ तो मुझे code seal bag ही चाहिए।"),
    ("call 99 live partial", "अरे मुझे कॉर्ड सील चाहिए कॉर्ड सील"),
    ("calls 21-99", "Stand up field. Stand up field."),
    ("calls 21-99", "Okay, but हमें 3 side wheel नहीं चाहिए।"),
    ("calls 21-99", "three side silk pouch"),
    ("calls 21-99", "मुझे center filled pouch नहीं चाहिए"),
    ("calls 21-99", "आपका MQ कितना है"),
    ("calls 21-99", "ओके आपका क्या MOV रहता है?"),
    ("call 99 replay (far off)", "corduroy pouch"),
    ("call 99 replay (far off)", "Godrej pouch"),
]
ALL_TYPES = frozenset({"quad seal", "center seal", "3 side seal", "standup pouch"})
NEGATION = re.compile(r"(?<![\w\u0900-\u097f])(?:नहीं|नही|ना|न|मत|not|no|don't|dont|never)(?![\w\u0900-\u097f])", re.I)
DIGITS = re.compile(r"\d+")


def _alternatives(group: str) -> list[str]:
    """The top-level alternatives of '(?:a|b(?:c)?|d)'."""
    s = group[3:-1] if group.startswith("(?:") and group.endswith(")") else group
    out, depth, cur = [], 0, ""
    for ch in s:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "|" and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    return out + [cur]


def word_groups() -> dict[str, list[str]]:
    side_num, side_word = re.findall(r"\(\?:([^()]*(?:\([^()]*\)[^()]*)*)\)", hearing._SIDE[3:-1])[:2]
    far = hearing.FAR_OFF["quad seal"]
    far_words = far[3:far.index(r")\s+(?=")]
    return {
        "quad": _alternatives(hearing._QUAD),
        "quad (everyday words, only before seal / fill)": _alternatives(hearing._QUAD_WORD),
        "center": _alternatives(hearing._CENTER),
        "3 (in 3 side)": _alternatives("(?:" + side_num + ")"),
        "side": _alternatives("(?:" + side_word + ")"),
        "seal": _alternatives(hearing._SEAL),
        "sounds like seal": _alternatives(hearing._LIKE_SEAL),
        "quad seal, further off (only once named)": _alternatives("(?:" + far_words + ")"),
        "MOQ": ["MQ", "MOV"],
        "standup": ["stand up field"],
    }


def _changed_spans(before: str, after: str) -> list[str]:
    """The stretches of `before` that put_right replaced (word level)."""
    import difflib

    a, b = before.split(), after.split()
    return [" ".join(a[i1:i2]) for op, i1, i2, _, _ in difflib.SequenceMatcher(None, a, b).get_opcodes()
            if op in ("replace", "delete") and i2 > i1]


# the right word itself (heard right, kept): needs no evidence of being misheard
RIGHT = {"quad", "क्वाड", "cent(?:er|re)(?:ed)?", "सेंटर", "3", "three", "तीन", "थ्री", "side[ds]?", "साइड",
         "seal(?:ed|s)?", "सील(?:्ड)?"}


def _rule_spans(line: str, named: frozenset[str]) -> list[str]:
    """What each rule matched and changed in the line (the whole stretch: "center filled", "cord seal")."""
    out = []
    for pattern, _right, fine in hearing._CLEAR:
        out += [m.group(0) for m in pattern.finditer(line) if not fine.fullmatch(m.group(0))]
    for name, pattern in hearing._FAR.items():
        if name in named:
            out += [m.group(0) for m in pattern.finditer(line)]
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", type=Path, required=True)
    ap.add_argument("--json", type=Path)
    args = ap.parse_args(argv)
    con = sqlite3.connect(f"file:{args.db.as_posix()}?mode=ro", uri=True)
    rows = con.execute("select call_id, text from transcript_turns where role='user' and text is not null").fetchall()
    lines = [(f"call {cid}", unicodedata.normalize("NFC", t)) for cid, t in rows] + REAL_HEARD
    groups = word_groups()
    evidence: dict[str, dict[str, list[str]]] = {g: {w: [] for w in words} for g, words in groups.items()}
    risky: list[dict] = []
    for src, line in lines:
        for named in (frozenset(), ALL_TYPES):
            fixed = hearing.put_right(line, named)
            if fixed == unicodedata.normalize("NFC", line):
                continue
            if named == ALL_TYPES:
                nb, na = len(NEGATION.findall(line)), len(NEGATION.findall(fixed))
                db, da = sorted(DIGITS.findall(line)), sorted(DIGITS.findall(fixed))
                if nb != na or db != da:
                    risky.append({"source": src, "line": line, "put_right": fixed,
                                  "negations": [nb, na], "digits": [db, da]})
            for span in _rule_spans(unicodedata.normalize("NFC", line), named):
                for g, words in groups.items():
                    for w in words:
                        if re.search(rf"(?<![\w\u0900-\u097f])(?:{w})(?![\w\u0900-\u097f])", span, re.I):
                            ref = f"{src}: {line}"
                            if ref not in evidence[g][w]:
                                evidence[g][w].append(ref)
    without = {g: [w for w, refs in ws.items() if not refs and w not in RIGHT] for g, ws in evidence.items()}
    report = {"real_lines": len(lines), "db_lines": len(rows), "evidence": evidence,
              "without_evidence": {g: ws for g, ws in without.items() if ws},
              "number_or_negation_changed": risky}
    print(json.dumps({"real_lines": len(lines), "without_evidence": report["without_evidence"],
                      "with_evidence": {g: [w for w, r in ws.items() if r] for g, ws in evidence.items()},
                      "number_or_negation_changed": risky}, ensure_ascii=False, indent=1))
    if args.json:
        args.json.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
