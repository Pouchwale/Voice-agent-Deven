"""S2-3: how well speech recognition hears real customer lines under named settings (Sarvam realtime STT).

Free steps (no request):
    python tools/stt_bench.py pick  --db <COPY of voice_agent.db> --recordings <COPY of data/recordings> --out <folder>
        chooses up to 40 customer lines from stored phone calls (numbers, packaging words, English words, Gujarati,
        short and long ones), cuts each from the customer track (customer audio: PRIVATE, stays in <folder>), and writes
        sheet.html: a private labelling page where a person writes what was really said (Download gives labels.json).
    python tools/stt_bench.py plan  --out <folder> [--configs ...]
        what a run would send: streams, minutes of audio, rupees (Sarvam's listed price, PRICE_INR_PER_MIN).
    python tools/stt_bench.py score --out <folder> [--labels labels.json]
        scores the stored results; with no labels, word error rate etc. are NOT MEASURED.

Paid step (Sarvam speech recognition, only with the user's approved limits, through tools/ai_budget.py):
    python tools/stt_bench.py run --out <folder> --configs live vocabulary ... --max-requests N --max-audio-min M

Each line is streamed exactly as on a call (the live URL parameters with the config's changes, mu-law 8 kHz, 100 ms
pieces in real time, then line silence). Measured per config:
- words inserted that nobody said (the 30 Nov failure): with labels, any output word not in the label; without labels,
  any key term (the vocabulary) in the output that the "live" config's output of the same line lacks;
- packaging terms recognised: share of the vocabulary terms in the label also in the output (labels needed);
- numbers kept exactly: the label's numbers equal the output's (labels needed);
- script: the share of Devanagari / Latin / Gujarati letters in the output (Hindi-English and Gujarati switching);
- time to the final transcript: from the end of the line's last voiced audio sent to the first final after it;
- word error rate: word-level edit distance / label words (labels needed).
"""
from __future__ import annotations

import argparse
import asyncio
import audioop
import base64
import html
import json
import re
import sqlite3
import sys
import time
import urllib.parse
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import get_settings  # noqa: E402
from app.services import stt_vocabulary  # noqa: E402
from app.services.sarvam import _headers, stt_hints  # noqa: E402
from tools.ai_budget import BudgetStop, add_sarvam_arguments, approved_sarvam, sarvam_take  # noqa: E402

settings = get_settings()
PRICE_INR_PER_MIN = 0.49  # Sarvam's listed realtime speech-to-text price, pay as you go (sarvam.ai/api-pricing, 5 Dec 2026)
LINES = 40
RATE = 8000
PIECE = 800            # 100 ms of mu-law
TAIL_SEC = 2.0         # line silence after the line, so its last sentence ends
LEAD_SEC = 0.3         # sound kept before the line's first voiced frame
VOICED_RMS = 400       # a 20 ms frame of the customer track louder than this is voice
GAP_SEC = 1.0          # this much quiet before a line's voice marks where the line began
MAX_LINE_SEC = 15.0
SPEED = 1.0            # real time, as on a call (tests stream faster)
NUMBER = re.compile(r"\d[\d,]*")

# Named settings: what each changes against the live one (backend/.env). Key terms only in "vocabulary".
CONFIGS: dict[str, dict] = {
    "live": {},
    "vocabulary": {"keyterms": "VOCABULARY"},   # stt_vocabulary.build() of the settings in the database copy
    "transcribe": {"mode": "transcribe"},       # Hindi in Devanagari, English as heard (no codemix spelling)
    "auto-language": {"language_code": "auto"},  # Sarvam picks the language per stream (Gujarati callers; "unknown" is refused)
}


# ------------------------------------------------------------------------------------------------ picking lines
def customer_pcm(path: Path) -> bytes:
    with wave.open(str(path)) as w:
        frames, width, rate, ch = w.readframes(w.getnframes()), w.getsampwidth(), w.getframerate(), w.getnchannels()
    pcm = audioop.tomono(frames, width, 1, 0) if ch == 2 else frames
    if width != 2:
        pcm = audioop.lin2lin(pcm, width, 2)
    if rate != RATE:
        pcm, _ = audioop.ratecv(pcm, 2, 1, rate, RATE, None)
    return pcm


def cut_line(pcm: bytes, final_ms: int) -> tuple[int, int] | None:
    """(start, voice end) in samples of the customer line whose final transcript came at `final_ms`: the voiced stretch
    before it, back to the first quiet gap of GAP_SEC. None when no voice is found."""
    f = RATE // 50
    end_f = min(len(pcm) // 2 // f, final_ms // 20)
    levels = [audioop.rms(pcm[i * f * 2:(i + 1) * f * 2], 2) for i in range(max(0, end_f - int(MAX_LINE_SEC * 50) - 60),
                                                                           end_f)]
    first = end_f - len(levels)
    voiced = [first + i for i, v in enumerate(levels) if v > VOICED_RMS]
    if not voiced:
        return None
    last = voiced[-1]
    start = last
    for i in reversed(voiced):
        if (start - i) * 20 > GAP_SEC * 1000:
            break
        start = i
    start = max(0, start - int(LEAD_SEC * 50))
    if (last - start) * 20 > MAX_LINE_SEC * 1000:
        start = last - int(MAX_LINE_SEC * 50)
    return start * f, (last + 1) * f


def kind_of(text: str, terms: list[str]) -> set[str]:
    kinds = set()
    if NUMBER.search(text):
        kinds.add("number")
    low = text.lower()
    if any(t.lower() in low for t in terms) or re.search(r"pouch|seal|पाउच|सील|bag|MOQ", text, re.I):
        kinds.add("packaging")
    if re.search(r"[\u0a80-\u0aff]", text):
        kinds.add("gujarati")
    if re.search(r"[A-Za-z]{3,}", text) and re.search(r"[\u0900-\u097f]", text):
        kinds.add("hindi-english")
    return kinds


def pick(db: Path, recordings: Path, out: Path, n: int = LINES) -> list[dict]:
    con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    cfg = json.loads(con.execute("select data from agent_settings where id=1").fetchone()[0])
    terms = stt_vocabulary.build(cfg).terms
    rows = con.execute("select t.id, t.call_id, t.offset_ms, t.text, c.recording_path from transcript_turns t join calls c "
                       "on c.id=t.call_id where t.role='user' and c.channel='phone' and c.recording_path is not null "
                       "and length(t.text) > 3 order by t.call_id, t.id").fetchall()
    # fill the set kind by kind, the rarest first, then the rest by spread over calls (deterministic)
    by_kind: dict[str, list] = {"gujarati": [], "number": [], "packaging": [], "hindi-english": [], "other": []}
    for r in rows:
        kinds = kind_of(r[3], terms) or {"other"}
        for k in kinds:
            by_kind[k].append(r)
    quota = {"gujarati": 6, "number": 10, "packaging": 10, "hindi-english": 8, "other": n}
    chosen, seen = [], set()
    for kind, want in quota.items():
        pool = by_kind[kind]
        step = max(1, len(pool) // max(1, want))
        for r in pool[::step]:
            if len(chosen) >= n or sum(1 for c in chosen if kind in c["kinds"]) >= want:
                break
            if r[0] in seen:
                continue
            path = recordings / Path(r[4]).name
            if not path.exists():
                continue
            pcm = customer_pcm(path)
            span = cut_line(pcm, r[2])
            if span is None:
                continue
            seen.add(r[0])
            clip = f"line{len(chosen) + 1:02d}.wav"
            (out / "clips").mkdir(parents=True, exist_ok=True)
            with wave.open(str(out / "clips" / clip), "wb") as w:
                w.setnchannels(1), w.setsampwidth(2), w.setframerate(RATE)
                w.writeframes(pcm[span[0] * 2:span[1] * 2])
            chosen.append({"n": len(chosen) + 1, "turn_id": r[0], "call_id": r[1], "heard_live": r[3], "clip": clip,
                           "sec": round((span[1] - span[0]) / RATE, 2), "kinds": sorted(kind_of(r[3], terms) or {"other"})})
    (out / "lines.json").write_text(json.dumps({"vocabulary": terms, "lines": chosen}, ensure_ascii=False, indent=1),
                                    encoding="utf-8")
    write_sheet(out, chosen)
    return chosen


def write_sheet(out: Path, lines: list[dict]) -> None:
    rows = "\n".join(
        f'<tr><td>{x["n"]}</td><td><audio controls preload="none" src="clips/{x["clip"]}"></audio></td>'
        f'<td><textarea data-n="{x["n"]}" rows="2" placeholder="exactly what they said, in any script"></textarea>'
        f'<details><summary>what Tara heard</summary>{html.escape(x["heard_live"])}</details></td></tr>'
        for x in lines)
    (out / "sheet.html").write_text(f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>STT labels (PRIVATE)</title>
<style>body{{font-family:system-ui,sans-serif;max-width:1100px;margin:24px auto;padding:0 12px}}td{{padding:6px;vertical-align:top;
border-bottom:1px solid #ddd}}textarea{{width:520px}}details{{color:#666;font-size:13px}}</style></head><body>
<h1>What did the customer really say?</h1><p>PRIVATE: real customer audio. Play each line and write exactly what was said
(numbers as digits). Open "what Tara heard" only after writing. Your words are kept in this browser; press Download when
done and send the file.</p><table>{rows}</table><button id="dl">Download labels.json</button>
<script>
const key='stt-bench-labels';const saved=JSON.parse(localStorage.getItem(key)||'{{}}');
document.querySelectorAll('textarea').forEach(t=>{{t.value=saved[t.dataset.n]||'';t.oninput=()=>{{saved[t.dataset.n]=t.value;
localStorage.setItem(key,JSON.stringify(saved));}};}});
document.getElementById('dl').onclick=()=>{{const a=document.createElement('a');a.href=URL.createObjectURL(new Blob(
[JSON.stringify(saved,null,1)],{{type:'application/json'}}));a.download='labels.json';a.click();}};
</script></body></html>""", encoding="utf-8")


# ------------------------------------------------------------------------------------------------ streaming (paid)
def url_for(over: dict, vocabulary: list[str]) -> str:
    model = over.get("model", settings.sarvam_stt_model)
    keyterms = vocabulary if over.get("keyterms") == "VOCABULARY" else over.get("keyterms", settings.sarvam_stt_keyterms)
    q = {"model": model, "language_code": over.get("language_code", "hi-IN"),
         "mode": over.get("mode", settings.sarvam_stt_mode), "stream_type": settings.sarvam_stt_stream_type,
         "encoding": "mulaw", "sample_rate": str(RATE), "endpointing": "vad",
         "silence_duration_ms": str(over.get("silence_duration_ms", settings.sarvam_stt_silence_ms)),
         "min_speech_duration_ms": "200"}
    q.update(stt_hints(model, keyterms, over.get("prompt", settings.sarvam_stt_prompt)))
    return f"{settings.sarvam_ws_url}/speech-to-text-realtime/ws?{urllib.parse.urlencode(q)}"


async def stream(pcm: bytes, url: str, model: str, *, speed: float | None = None) -> dict:
    """One line through realtime STT in real time. Returns its finals and the seconds from the end of the line's audio
    to the first final after it (None: no final)."""
    from websockets.asyncio.client import connect

    mu = audioop.lin2ulaw(pcm, 2)
    sarvam_take("stt", model, audio_sec=len(mu) / RATE + TAIL_SEC)  # paid: counted before it is sent (or stopped)
    finals: list[tuple[float, str]] = []
    voice_end = None
    async with connect(url, additional_headers=_headers(), open_timeout=10, max_size=2 ** 21) as ws:
        async def reader():
            async for msg in ws:
                if isinstance(msg, bytes):
                    continue
                data = json.loads(msg)
                ev = data.get("event") or data.get("type")
                if ev == "transcript.final" and (data.get("text") or "").strip():
                    finals.append((time.monotonic(), data["text"].strip()))
                elif ev == "error":
                    raise RuntimeError(str(data.get("message") or data)[:200])

        task = asyncio.create_task(reader())
        total = len(mu) + int(TAIL_SEC * RATE)
        for i in range(0, total, PIECE):
            part = mu[i:i + PIECE] if i < len(mu) else b"\xff" * PIECE  # 0xff = mu-law silence
            await ws.send(json.dumps({"event": "audio_input", "audio": base64.b64encode(part).decode()}))
            if i + PIECE >= len(mu) and voice_end is None:
                voice_end = time.monotonic()
            await asyncio.sleep(PIECE / RATE / (speed or SPEED))
            if task.done():
                break
        deadline = time.monotonic() + 3.0
        while not finals and time.monotonic() < deadline and not task.done():
            await asyncio.sleep(0.02)
        await asyncio.sleep(0.2)
        if task.done() and not task.cancelled() and task.exception():
            raise task.exception()
        task.cancel()
    after = [t for t, _ in finals if voice_end is not None and t >= voice_end]
    return {"text": " ".join(x for _, x in finals), "to_final_ms": int((after[0] - voice_end) * 1000) if after else None}


def plan(out: Path, configs: list[str]) -> dict:
    lines = json.loads((out / "lines.json").read_text(encoding="utf-8"))["lines"]
    sec = sum(x["sec"] + TAIL_SEC for x in lines)
    minutes = sec * len(configs) / 60
    return {"lines": len(lines), "configs": configs, "requests": len(lines) * len(configs), "audio_min": round(minutes, 1),
            "inr": round(minutes * PRICE_INR_PER_MIN, 2), "price_inr_per_min": PRICE_INR_PER_MIN}


def run(out: Path, configs: list[str], args: argparse.Namespace) -> None:
    data = json.loads((out / "lines.json").read_text(encoding="utf-8"))
    p = plan(out, configs)
    approved_sarvam(args, "stt_bench", f"{p['requests']} streams, {p['audio_min']} minutes of audio, about Rs {p['inr']}")
    results_path = out / "results.json"
    results = json.loads(results_path.read_text(encoding="utf-8")) if results_path.exists() else {}
    for name in configs:
        over = CONFIGS[name]
        url = url_for(over, data["vocabulary"])
        for x in data["lines"]:
            key = f"{name}/{x['n']}"
            if key in results:
                continue  # a run that stopped goes on where it stopped: nothing is paid twice
            pcm = customer_pcm(out / "clips" / x["clip"])
            try:
                results[key] = asyncio.run(stream(pcm, url, over.get("model", settings.sarvam_stt_model)))
            except BudgetStop as e:
                results_path.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
                sys.exit(f"STOPPED at the approved limit, nothing more was sent: {e}")
            except Exception as e:  # noqa: BLE001
                results[key] = {"error": str(e)[:200]}
            results_path.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")


# ------------------------------------------------------------------------------------------------ scoring (free)
def words(text: str) -> list[str]:
    return [w for w in re.split(r"[\s,.?!।|]+", (text or "").lower()) if w]


def wer(truth: str, heard: str) -> float | None:
    t, h = words(truth), words(heard)
    if not t:
        return None
    d = list(range(len(h) + 1))
    for i, tw in enumerate(t, 1):
        prev, d[0] = d[0], i
        for j, hw in enumerate(h, 1):
            prev, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, prev + (tw != hw))
    return d[len(h)] / len(t)


def numbers(text: str) -> list[str]:
    return [n.replace(",", "") for n in NUMBER.findall(text or "")]


def script_share(text: str) -> dict[str, float]:
    dev = len(re.findall(r"[\u0900-\u097f]", text or ""))
    lat = len(re.findall(r"[A-Za-z]", text or ""))
    guj = len(re.findall(r"[\u0a80-\u0aff]", text or ""))
    total = dev + lat + guj
    return {k: round(v / total, 3) if total else 0.0 for k, v in (("devanagari", dev), ("latin", lat), ("gujarati", guj))}


def _has(term: str, text: str) -> bool:
    return re.search(rf"(?<![\w]){re.escape(term.lower())}(?![\w])", (text or "").lower()) is not None


def score(out: Path, labels: dict[str, str] | None) -> dict:
    data = json.loads((out / "lines.json").read_text(encoding="utf-8"))
    results = json.loads((out / "results.json").read_text(encoding="utf-8")) if (out / "results.json").exists() else {}
    vocab, lines = data["vocabulary"], data["lines"]
    labels = {str(k): v for k, v in (labels or {}).items() if str(v).strip()}
    report: dict = {"lines": len(lines), "labelled": sum(1 for x in lines if str(x["n"]) in labels), "configs": {}}
    configs = sorted({k.split("/")[0] for k in results}, key=lambda c: list(CONFIGS).index(c) if c in CONFIGS else 99)
    for name in configs:
        rows = [(x, results.get(f"{name}/{x['n']}")) for x in lines]
        rows = [(x, r) for x, r in rows if r and "error" not in r]
        live = {x["n"]: (results.get(f"live/{x['n']}") or {}).get("text", "") for x in lines}
        inserted_terms = [t for x, r in rows for t in vocab if _has(t, r["text"]) and not _has(t, live[x["n"]])] \
            if name != "live" else []
        times = sorted(r["to_final_ms"] for _, r in rows if r.get("to_final_ms") is not None)
        lab = [(x, r, labels[str(x["n"])]) for x, r in rows if str(x["n"]) in labels]
        c: dict = {"streams": len(rows), "errors": sum(1 for x in lines if "error" in (results.get(f"{name}/{x['n']}") or {})),
                   "terms_not_in_live_output": len(inserted_terms), "terms_not_in_live_output_examples": inserted_terms[:10],
                   "to_final_ms_p50": times[len(times) // 2] if times else "NOT MEASURED",
                   "to_final_ms_p95": times[int(0.95 * (len(times) - 1))] if times else "NOT MEASURED",
                   "script": script_share(" ".join(r["text"] for _, r in rows))}
        if lab:
            wers = [w for _, r, t in lab if (w := wer(t, r["text"])) is not None]
            truth_terms = [(t, r) for _, r, t in lab]
            want = [(term, r) for t, r in truth_terms for term in vocab if _has(term, t)]
            c["wer"] = round(sum(wers) / len(wers), 3) if wers else "NOT MEASURED"
            c["inserted_words"] = sum(len(set(words(r["text"])) - set(words(t))) for _, r, t in lab)
            c["packaging_terms_recognised"] = (f"{sum(_has(term, r['text']) for term, r in want)}/{len(want)}" if want
                                               else "NOT MEASURED (no term in the labels)")
            with_numbers = [(t, r) for _, r, t in lab if numbers(t)]
            c["numbers_exact"] = (f"{sum(numbers(t) == numbers(r['text']) for t, r in with_numbers)}/{len(with_numbers)}"
                                  if with_numbers else "NOT MEASURED (no number in the labels)")
        else:
            c.update(wer="NOT MEASURED (no labels yet)", inserted_words="NOT MEASURED (no labels yet)",
                     packaging_terms_recognised="NOT MEASURED (no labels yet)",
                     numbers_exact="NOT MEASURED (no labels yet)")
        report["configs"][name] = c
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("step", choices=("pick", "plan", "run", "score"))
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--db", type=Path)
    ap.add_argument("--recordings", type=Path)
    ap.add_argument("--lines", type=int, default=LINES)
    ap.add_argument("--configs", nargs="*", default=list(CONFIGS))
    ap.add_argument("--labels", type=Path)
    add_sarvam_arguments(ap)
    args = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    unknown = [c for c in args.configs if c not in CONFIGS]
    if unknown:
        ap.error(f"unknown config {unknown[0]}: one of {', '.join(CONFIGS)}")
    if args.step == "pick":
        if not (args.db and args.recordings):
            ap.error("pick needs --db and --recordings (copies)")
        lines = pick(args.db, args.recordings, args.out, args.lines)
        print(f"{len(lines)} lines picked; labelling page: {args.out / 'sheet.html'} (PRIVATE: customer audio)")
    elif args.step == "plan":
        print(json.dumps(plan(args.out, args.configs), indent=1))
    elif args.step == "run":
        run(args.out, args.configs, args)
    else:
        labels = json.loads(args.labels.read_text(encoding="utf-8")) if args.labels else None
        report = score(args.out, labels)
        (args.out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
