"""S2-1: what the stored call recordings say about the audio chain (free; reads COPIES of the recordings only).

    python tools/audio_chain_check.py <folder with copies of data/recordings/*.wav> [--json out.json]

Per recording: sample rate and channels (L = customer, R = Tara), the share of customer samples that are mu-law levels (100%
means the customer track is the phone's mu-law stream decoded and stored untouched: no gain, no resample), Tara's peak, how
many of her samples reach 32,700 and how many of those are flat tops (two or more in a row = real clipping), and the median
loudness of her voiced 20 ms frames (the scale of audio.V4_VOICE_LEVEL). Map: audit-2026-12-02/super/s2/audio-chain.md.
"""
from __future__ import annotations

import argparse
import audioop
import json
import sys
import wave
from collections import Counter
from pathlib import Path

import numpy as np

MULAW_LEVELS = np.frombuffer(audioop.ulaw2lin(bytes(range(256)), 2), dtype="<i2")
HOT = 32700


def check(path: Path) -> dict:
    with wave.open(str(path)) as w:
        rate, ch, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
        x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
    cust, agent = (x[0::2], x[1::2]) if ch == 2 else (x, np.zeros(0, dtype="<i2"))
    a = agent.astype(np.int32)
    hot = np.abs(a) >= HOT
    flat = int((hot[1:] & hot[:-1]).sum()) if len(a) > 1 else 0
    f = rate // 50
    frames = a[: len(a) // f * f].reshape(-1, f).astype(np.float64) if len(a) >= f else np.zeros((0, max(f, 1)))
    rms = np.sqrt((frames ** 2).mean(axis=1)) if len(frames) else np.zeros(0)
    voiced = rms[rms > 300]
    return {
        "file": path.name, "rate": rate, "channels": ch, "width": width, "sec": round(len(cust) / rate, 1),
        "customer_on_mulaw_levels": round(float(np.isin(cust, MULAW_LEVELS).mean()), 4) if len(cust) else None,
        "her_peak": int(np.abs(a).max()) if len(a) else 0, "her_hot_samples": int(hot.sum()), "her_flat_tops": flat,
        "her_voiced_rms_median": int(np.median(voiced)) if len(voiced) else None,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("folder", type=Path)
    ap.add_argument("--json", type=Path)
    args = ap.parse_args(argv)
    rows = [check(p) for p in sorted(args.folder.glob("*.wav"))]
    if not rows:
        print("no .wav files in", args.folder, file=sys.stderr)
        return 1
    phone = [r for r in rows if r["rate"] == 8000]
    levels = sorted(r["her_voiced_rms_median"] for r in phone if r["her_voiced_rms_median"])
    summary = {
        "recordings": len(rows), "rates": dict(Counter(r["rate"] for r in rows)),
        "channels": dict(Counter(r["channels"] for r in rows)),
        "phone_customer_fully_on_mulaw_levels": sum(r["customer_on_mulaw_levels"] == 1.0 for r in phone),
        "phone_recordings": len(phone),
        "her_flat_tops_total": sum(r["her_flat_tops"] for r in rows),
        "recordings_with_a_hot_sample": sum(r["her_hot_samples"] > 0 for r in rows),
        "her_voiced_rms_median_p10_p50_p90": [levels[int(q * (len(levels) - 1))] for q in (0.1, 0.5, 0.9)] if levels
        else "NOT MEASURED",
    }
    print(json.dumps(summary, indent=1))
    if args.json:
        args.json.write_text(json.dumps({"summary": summary, "recordings": rows}, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
