"""S2-5: listening samples of the sentences SPEAKABLE_ENGLISH_V1 says differently: "today" and "with the fix".

    python tools/voice_samples.py --db <COPY of voice_agent.db> --out <folder> [--lines 30]
                                  --max-requests N --max-chars C

Picks her stored reply sentences that are English only (sarvam.english_sentence) and that speakable() writes
differently with the switch off and on, and asks Sarvam's voice (the REST text-to-speech, the settings in the database
copy: her live voice, at the phone's 8 kHz) for each version once. Paid: every request is counted before it is sent
(tools/ai_budget.py); without the user's limits it only shows its plan. Writes <folder>/<n>_today.wav,
<n>_fixed.wav and index.html, a listening page with the text each version was sent as.
"""
from __future__ import annotations

import argparse
import asyncio
import html
import json
import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services import sarvam  # noqa: E402
from app.services.audio import wav_bytes  # noqa: E402
from tools.ai_budget import BudgetStop, add_sarvam_arguments, approved_sarvam, sarvam_take  # noqa: E402

RATE = 8000
LINES = 30


def spoken(text: str, cfg: dict, fixed: bool) -> str:
    before = sarvam.settings.speakable_english_v1
    sarvam.settings.speakable_english_v1 = fixed
    try:
        return sarvam.speakable(text, cfg)
    finally:
        sarvam.settings.speakable_english_v1 = before


def pick(db: Path, n: int = LINES) -> tuple[dict, list[dict]]:
    con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    cfg = json.loads(con.execute("select data from agent_settings where id=1").fetchone()[0])
    seen, out = set(), []
    for cid, text in con.execute("select call_id, text from transcript_turns where role='agent' and text is not null "
                                 "order by id"):
        for sent in re.split(r"(?<=[.?!।])\s+", text):
            if sent in seen or len(sent) > 110 or not sarvam.english_sentence(sent):
                continue
            seen.add(sent)
            today, fixed = spoken(sent, cfg, False), spoken(sent, cfg, True)
            if today != fixed:
                out.append({"n": len(out) + 1, "call_id": cid, "written": sent, "today": today, "fixed": fixed})
            if len(out) >= n:
                return cfg, out
    return cfg, out


async def take(text: str, cfg: dict) -> bytes:
    """One take of text that is already written for the voice (no second speakable pass)."""
    sarvam_take("tts", sarvam.model_for(sarvam.voice_for(cfg)), chars=len(text))  # paid: counted (or stopped) first
    return await sarvam._synthesize(text, cfg, RATE)


def page(out: Path, lines: list[dict]) -> None:
    rows = "\n".join(
        f'<tr><td>{x["n"]}<br><small>call {x["call_id"]}</small></td><td>{html.escape(x["written"])}</td>'
        f'<td><audio controls preload="none" src="{x["n"]:02d}_today.wav"></audio><br><small>{html.escape(x["today"])}'
        f'</small></td><td><audio controls preload="none" src="{x["n"]:02d}_fixed.wav"></audio><br><small>'
        f'{html.escape(x["fixed"])}</small></td></tr>' for x in lines)
    (out / "index.html").write_text(f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>English sentences on Hindi
calls: today vs SPEAKABLE_ENGLISH_V1</title><style>body{{font-family:system-ui,sans-serif;max-width:1200px;margin:24px auto;
padding:0 12px}}td{{padding:6px;vertical-align:top;border-bottom:1px solid #ddd}}small{{color:#666}}</style></head><body>
<h1>Her English sentences on Hindi calls</h1><p>Her live voice at phone quality (8 kHz). "Today": digits turned into Hindi
words and the English words spelled in Hindi letters. "With the fix": read as an English reply. Which sounds right?</p>
<table><tr><th>#</th><th>She wrote</th><th>Today</th><th>With the fix (SPEAKABLE_ENGLISH_V1)</th></tr>{rows}</table>
</body></html>""", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--lines", type=int, default=LINES)
    add_sarvam_arguments(ap)
    args = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    cfg, lines = pick(args.db, args.lines)
    chars = sum(len(x["today"]) + len(x["fixed"]) for x in lines)
    approved_sarvam(args, "voice_samples", f"{len(lines)} sentences x 2 versions: {2 * len(lines)} requests, "
                                           f"{chars:,} characters")
    args.out.mkdir(parents=True, exist_ok=True)

    async def all_takes() -> None:  # one event loop for every request: the voice's HTTP client belongs to it
        for x in lines:
            for which in ("today", "fixed"):
                path = args.out / f"{x['n']:02d}_{which}.wav"
                if path.exists():
                    continue  # a stopped run goes on where it stopped
                path.write_bytes(wav_bytes(await take(x[which], cfg), RATE))

    try:
        asyncio.run(all_takes())
    except BudgetStop as e:
        sys.exit(f"STOPPED at the approved limit, nothing more was sent: {e}")
    (args.out / "lines.json").write_text(json.dumps(lines, ensure_ascii=False, indent=1), encoding="utf-8")
    page(args.out, lines)
    print(f"{len(lines)} pairs written: {args.out / 'index.html'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
