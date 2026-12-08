"""The version stamp on every call (roadmap H-C): which versions made it, so a result can be traced to them.

When an outbound call is dialled, an inbound call answered or a browser test started, the settings are read together
with their revision (agent_config.settings_and_revision): a save while the phone rings can't give the call a version it
didn't use. The stamp then names the release and its content hash, the AI, speech-recognition and voice models and the
caller-memory switch. The call's session adds the hash of the prompt it built from those settings and writes the stamp
when the call ends. The after-call analysis adds the version of the scoring rules it used, and a re-analysis keeps the
earlier score instead of overwriting it.

On the same release the prompt depends only on the settings, the direction and the purpose, so rebuilding it from the
stamp's settings revision gives the saved hash (rebuilt_prompt_hash; tools/stamp_check.py measures it on real calls).
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Any

from .. import release
from ..config import get_settings
from .ai_params import thinks
from .sarvam import model_for, voice_for

settings = get_settings()

# Every call with a conversation carries all of these; a call that never connected has all but the prompt's hash.
# (A value may be None: no content hash in a development checkout, no reasoning effort for a gpt-4 model.)
FIELDS = ("settings_rev", "release", "release_kind", "git_sha", "code_sha256", "ai_model", "reasoning_effort",
          "stt_model", "voice", "voice_model", "caller_memory", "direction", "purpose", "prompt_sha256")
EARLIER_KEPT = 10  # earlier scores kept on one call
# Wave 4: the switches a test round turns on, one per round (SUPER.md "Test rounds"). The stamp names those that were
# on when the call began, so a call is never counted in the wrong round (tools/speed_report.py shows them). Not in
# FIELDS: calls made before 8 Dec 2026 have no such entry, and that is "not recorded", not "none".
ROUND_SWITCHES = ("end_of_turn_v1", "early_reply_v2", "voice_gate_v1", "next_question_v1", "message_reading",
                  "reading_asks", "reading_told", "reading_cant_hear", "reading_no_calls", "objection_policy",
                  "ledger_policy", "reply_repair", "stt_keyterms", "stt_silence_check", "voice_rest_retry")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def switches_on() -> list[str]:
    """The round switches that are on now, by name (an empty list: none)."""
    return sorted(name for name in ROUND_SWITCHES if getattr(settings, name, False) is True)


def dial(cfg: dict[str, Any], revision: int, *, direction: str, purpose: str | None) -> dict[str, Any]:
    """The stamp of a call about to start with these settings (read together with `revision`)."""
    r = release.info()
    model = settings.openai_model
    voice = voice_for(cfg)
    return {"settings_rev": int(revision), "release": r["id"], "release_kind": r["kind"], "git_sha": r["sha"],
            "code_sha256": r.get("content"), "ai_model": model,
            "reasoning_effort": (settings.llm_reasoning_effort or None) if thinks(model) else None,
            "stt_model": settings.sarvam_stt_model, "voice": voice, "voice_model": model_for(voice),
            "caller_memory": bool(cfg.get("caller_memory", True)), "direction": direction,
            "purpose": purpose or direction, "switches": switches_on()}


def prompt_hash(prompt: str) -> str:
    return hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:16]


def with_prompt(stamp: dict[str, Any], prompt: str) -> dict[str, Any]:
    """The stamp with the hash of the prompt the call was given (its fixed part: the same for every call made with
    the same settings, direction and purpose)."""
    return {**stamp, "prompt_sha256": prompt_hash(prompt)}


def missing(stamp: Any, *, connected: bool = True) -> list[str]:
    """The stamp's fields that are absent (a call that never connected has no prompt)."""
    wanted = FIELDS if connected else tuple(f for f in FIELDS if f != "prompt_sha256")
    return [f for f in wanted if not isinstance(stamp, dict) or f not in stamp]


def keep_earlier(stamp: Any, *, interest: str | None, rating: int | None, summary: str | None) -> dict[str, Any]:
    """The stamp with the call's current score added to its earlier scores, before a new analysis replaces it. A call
    with no score yet (none, or "unknown" without a rating) adds nothing."""
    out = dict(stamp) if isinstance(stamp, dict) else {}
    if interest in (None, "unknown") and rating is None:
        return out
    before = out.get("scoring") if isinstance(out.get("scoring"), dict) else {}
    earlier = list(out.get("earlier_scores") or [])
    earlier.append({"interest": interest, "rating": rating, "summary": (summary or "")[:300] or None,
                    "settings_rev": before.get("settings_rev"), "release": before.get("release"),
                    "at": before.get("at")})
    out["earlier_scores"] = earlier[-EARLIER_KEPT:]
    return out


def scored(stamp: Any, revision: int) -> dict[str, Any]:
    """The stamp with the scoring that was just done: the settings revision its rules came from, and the release."""
    out = dict(stamp) if isinstance(stamp, dict) else {}
    out["scoring"] = {"settings_rev": int(revision), "release": release.info()["id"], "ai_model": settings.openai_model,
                      "at": _now()}
    return out


def rebuilt_prompt_hash(stamp: Any) -> str | None:
    """The hash of the prompt rebuilt from the stamp's settings revision, direction and purpose (None: not enough to
    rebuild it). Meaningful on the release that made the call: another release may word the prompt differently."""
    from .agent_config import settings_at
    from .prompts import static_system_prompt

    if not isinstance(stamp, dict) or stamp.get("settings_rev") is None or not stamp.get("direction"):
        return None
    cfg = settings_at(int(stamp["settings_rev"]))
    return prompt_hash(static_system_prompt(cfg, stamp["direction"], stamp.get("purpose") or stamp["direction"]))
