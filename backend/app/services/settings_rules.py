"""Validation of agent-settings changes, shared by the Settings page and approved review suggestions
(both go through exactly the same rules before anything is saved)."""
from __future__ import annotations

import math
import re
from typing import Any

from ..defaults import DEFAULT_AGENT_SETTINGS, INBOUND_OFF_ACTIONS, LANGUAGE_MIXES, REVIEW_EFFORTS, SPEAKING_TONES
from .ai_prices import PRICES, base_model
from .compliance import LEGAL_END, LEGAL_START
from .knowledge import OLD_KEY as OLD_KNOWLEDGE_KEY
from .sarvam import VALID_VOICES


class SettingsError(ValueError):
    """A setting value that can't be saved (shown to the user as-is)."""


_NUMERIC_LIMITS = {
    "silence_timeout_sec": (3, 60), "silence_final_wait_sec": (1, 30), "filler_delay_ms": (200, 3000),
    "max_call_sec": (30, 1800), "tts_pace": (0.5, 2.0), "tts_temperature": (0.01, 1.0),
    "inbound_max_call_sec": (60, 3600),
    "review_every_calls": (3, 50), "review_min_evidence": (2, 5),  # one call is never proof (roadmap G1)
    "consent_valid_days": (1, 365),
    # US$ (roadmap F2): a limit is never off; above these the limit stops nothing a typo wouldn't explain
    "ai_month_cap_usd": (1, 10000), "review_month_cap_usd": (1, 10000), "review_run_cap_usd": (0.5, 1000),
}
# Lines filled in with fill_template(): an unknown {placeholder} would be spoken literally on the call.
TEMPLATE_FIELDS = ("opening_line", "closing_line", "silence_prompt_text", "silence_goodbye_text", "call_purpose",
                   "inbound_purpose", "inbound_greeting", "inbound_greeting_known", "inbound_closing_line",
                   "callback_greeting", "inbound_unavailable_message")
PLACEHOLDERS = ("agent_name", "company_name", "lead_name", "lead_name_ji", "lead_company", "lead_city")
_PLACEHOLDER = re.compile(r"\{([^{}]*)\}")
_MODEL_NAME = re.compile(r"^[a-z0-9][a-z0-9.\-]{1,62}$")
_TEXT_LIMITS = {"learned_rules": 4000}  # (others: 12000)
# Lines spoken on the phone: kept short (a 600-char line is ~40 s of speech).
_SPOKEN_LINES = ("inbound_greeting", "inbound_greeting_known", "inbound_unavailable_message", "callback_greeting",
                 "inbound_closing_line")


LANGUAGES = ("hi-IN", "en-IN", "bn-IN", "gu-IN", "kn-IN", "ml-IN", "mr-IN", "od-IN", "pa-IN", "ta-IN", "te-IN")
_TRUE, _FALSE = (True, 1, "true", "1", "yes", "on"), (False, 0, "false", "0", "no", "off")
_LIST_LIMITS = {"filler_words": (12, 40), "qualification_questions": (15, 300),
                "pronunciations": (40, 120)}  # (items, chars per item)


def validate_patch(patch: dict[str, Any], current: dict[str, Any] | None = None) -> dict[str, Any]:
    """The patch, cleaned, or SettingsError. `current` (the saved settings) lets a change to one end of the calling
    window be checked against the other end."""
    if OLD_KNOWLEDGE_KEY in patch:
        # a Settings page opened before the Knowledge base page existed: say so instead of silently dropping it
        raise SettingsError("The Knowledge base has moved to its own page (Knowledge base in the menu), in sections. "
                            "Nothing was saved: reload this page and make the change there.")
    clean: dict[str, Any] = {}
    for k, v in patch.items():
        if k not in DEFAULT_AGENT_SETTINGS or v is None:
            continue
        default = DEFAULT_AGENT_SETTINGS[k]
        if isinstance(default, bool):
            key = v.strip().lower() if isinstance(v, str) else v
            if key in _TRUE:
                v = True
            elif key in _FALSE:
                v = False
            else:
                raise SettingsError(f"{k} must be true or false")
        elif isinstance(default, (int, float)) and not isinstance(default, bool):
            try:
                num = float(v)
                if not math.isfinite(num):
                    raise ValueError
                v = num if isinstance(default, float) else int(num)
            except (TypeError, ValueError, OverflowError):
                raise SettingsError(f"{k} must be a number") from None
            lo, hi = _NUMERIC_LIMITS.get(k, (None, None))
            if lo is not None and not (lo <= v <= hi):
                raise SettingsError(f"{k} must be between {lo} and {hi}")
        elif isinstance(default, list):
            if not isinstance(v, list):
                raise SettingsError(f"{k} must be a list")
            if k in ("team_days", "call_days"):
                v = _weekdays(v, k)
            else:
                max_items, max_len = _LIST_LIMITS.get(k, (30, 500))
                v = [str(x).strip()[:max_len] for x in v if str(x).strip()][:max_items]
        else:
            v = str(v)
            if len(v) > _TEXT_LIMITS.get(k, 12000):
                raise SettingsError(f"{k} is too long (max {_TEXT_LIMITS.get(k, 12000)} characters)")
            if k in TEMPLATE_FIELDS:
                unknown = [m for m in _PLACEHOLDER.findall(v) if m not in PLACEHOLDERS]
                if unknown:
                    raise SettingsError(f"{k}: unknown placeholder {{{unknown[0]}}} (it would be read out on the "
                                        f"call). Allowed: {', '.join('{' + x + '}' for x in PLACEHOLDERS)}")
            if k == "review_model" and not _MODEL_NAME.match(v.strip()):
                raise SettingsError("review_model must be an OpenAI model name such as gpt-4o-mini or gpt-5.5")
            if k == "review_model":
                v = v.strip()
                # only a model with a price: its spending is limited (roadmap F2)
                if base_model(v) not in PRICES:
                    raise SettingsError(f"{v} has no price yet, so what its reviews cost can't be limited. Choose "
                                        f"one of: {', '.join(sorted(PRICES))}")
        if k == "pronunciations":
            bad = next((line for line in v if "=" not in line or not all(p.strip() for p in line.split("=", 1))), None)
            if bad is not None:
                raise SettingsError(f"Pronunciation '{bad}' must look like: word = how to say it")
        if k == "voice" and v and v not in VALID_VOICES:
            raise SettingsError(f"Unknown voice '{v}'")
        if k == "language_code" and v not in LANGUAGES:
            raise SettingsError(f"language_code must be one of {', '.join(LANGUAGES)}")
        if k == "agent_gender" and v not in ("female", "male"):
            raise SettingsError("agent_gender must be female or male")
        for key, allowed in (("speaking_tone", SPEAKING_TONES), ("language_mix", LANGUAGE_MIXES),
                             ("inbound_off_action", INBOUND_OFF_ACTIONS), ("review_reasoning_effort", REVIEW_EFFORTS)):
            if k == key and v not in allowed:
                raise SettingsError(f"{k} must be one of {', '.join(allowed)}")
        if k in _SPOKEN_LINES and len(v) > 600:
            raise SettingsError(f"{k} is too long (max 600 characters: it is spoken on the phone)")
        if k in _SPOKEN_LINES and not v.strip():
            raise SettingsError(f"{k} can't be empty: callers would hear silence")
        if k in ("call_window_start", "call_window_end", "team_hours_start", "team_hours_end"):
            parts = v.split(":")
            if len(parts) != 2 or not all(p.isdigit() for p in parts) or int(parts[0]) > 23 or int(parts[1]) > 59:
                raise SettingsError(f"{k} must be HH:MM")
            v = f"{int(parts[0]):02d}:{int(parts[1]):02d}"
        if k in ("call_window_start", "call_window_end") and not LEGAL_START <= v <= LEGAL_END:
            raise SettingsError(f"The calling window must stay inside {LEGAL_START} to {LEGAL_END} IST: no outbound "
                                f"call may go out outside those hours")
        clean[k] = v
    if clean.get("team_hours_start", "") >= clean.get("team_hours_end", "99:99"):
        raise SettingsError("The team's working hours must end after they start")
    if "call_window_start" in clean or "call_window_end" in clean:
        window = {**(current or {}), **clean}
        start, end = window.get("call_window_start"), window.get("call_window_end")
        if start and end and start >= end:
            raise SettingsError("The calling window must end after it starts")
    return clean


def _weekdays(value: list, key: str = "team_days") -> list[int]:
    """Days as weekday numbers (0 = Monday .. 6 = Sunday), sorted, each once; at least one. key: team_days (the
    team's working days) or call_days (the days outbound calls may go out)."""
    days: set[int] = set()
    for x in value:
        try:
            day = int(str(x).strip())
        except ValueError:
            raise SettingsError(f"{key} must be weekday numbers from 0 (Monday) to 6 (Sunday)") from None
        if not 0 <= day <= 6:
            raise SettingsError(f"{key} must be weekday numbers from 0 (Monday) to 6 (Sunday)")
        days.add(day)
    if not days:
        raise SettingsError("Choose at least one working day for the team" if key == "team_days"
                            else "Choose at least one calling day")
    return sorted(days)
