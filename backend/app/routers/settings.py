"""Agent settings, voice list/preview, provider health checks."""
from __future__ import annotations

import time
from typing import Any

from fastapi import Query, APIRouter, Body, HTTPException
from fastapi.responses import Response

from ..config import get_settings
from ..defaults import SETTING_LABELS
from ..schemas import VoicePreview
from ..services import inbound_audio, preflight, spend_caps, steady_voice, telephony
from ..services.agent_config import (UndoError, list_history, load_agent_settings, reset_agent_settings,
                                     save_agent_settings, undo_change)
from ..services.ai_params import request_settings
from ..services.ai_prices import price
from ..services.audio import wav_bytes
from ..services.knowledge import sections_out
from ..services.llm import client
from ..services.metering import metered
from ..services.sarvam import (ALL_VOICES, VALID_VOICES, check_stt_stream, check_tts, check_tts_stream,
                               model_for, tts_rest, voice_for)
from ..services.settings_rules import LANGUAGES, SettingsError, validate_patch
from ..services import knowledge, redact

router = APIRouter(prefix="/api/settings", tags=["settings"])
settings = get_settings()


@router.get("")
def get_agent_settings():
    return load_agent_settings()


def _switched_off(clean: dict[str, Any], current: dict[str, Any]) -> list[dict[str, str]]:
    return knowledge.switched_off(current, {**current, **clean})


@router.post("/check")
def check_agent_settings(patch: dict[str, Any] = Body(...)):
    """What a save would switch off (phase 3: a Knowledge base edit could silently stop a code rule). Saves nothing."""
    current = load_agent_settings()
    try:
        clean = validate_patch(patch, current=current)
    except SettingsError as e:
        raise HTTPException(422, str(e)) from None
    return {"switched_off": _switched_off(clean, current)}


@router.put("")
def put_agent_settings(patch: dict[str, Any] = Body(...), confirm_off: str | None = Query(None)):
    """confirm_off: the behaviours (knowledge.CODE_RULES keys, comma-separated) the person agreed to switch off; a save
    that would switch off any other one is refused with 409 and the list."""
    current = load_agent_settings()
    try:
        clean = validate_patch(patch, current=current)
    except SettingsError as e:
        raise HTTPException(422, str(e)) from None
    agreed = {k.strip() for k in (confirm_off or "").split(",") if k.strip()}
    lost = [r for r in _switched_off(clean, current) if r["key"] not in agreed]
    if lost:
        raise HTTPException(409, {"message": "This change would switch off: " + "; ".join(r["label"] for r in lost)
                                  + ". Confirm it to save anyway.", "switched_off": lost})
    saved = save_agent_settings(clean)
    inbound_audio.schedule_prewarm(saved)  # greetings / unavailable message ready before the next caller
    steady_voice.schedule(saved)  # her questions in a calm take, when their words, the voice or the speed changed
    return saved


@router.post("/reset")
def reset():
    saved = reset_agent_settings()
    inbound_audio.schedule_prewarm(saved)
    steady_voice.schedule(saved)
    return saved


@router.get("/labels")
def labels():
    """What each setting is called on the Settings page (the confirm popup lists what a save will change)."""
    return SETTING_LABELS


@router.get("/history")
def history(limit: int = 50, before_id: int | None = None, keys: str | None = None):
    """Every saved change, newest first (each: who, which settings, old -> new, Undo state). Kept forever;
    `before_id` loads the entries older than that one. `keys` (comma-separated setting names) keeps only the
    changes that touched one of them: the Knowledge base page's own history."""
    wanted = [k.strip() for k in (keys or "").split(",") if k.strip()][:50]
    return list_history(max(1, min(limit, 200)), before_id, wanted or None)


@router.get("/knowledge-sections")
def knowledge_sections():
    """The Knowledge base page's sections: key, title, who reads it (heer / scoring / team), the Word-file
    question numbers it answers, a hint and an honest note."""
    return sections_out()


@router.post("/history/{change_id}/undo")
def undo(change_id: int, force: bool = False):
    """Put back what that change replaced. 409 with `conflicts` when one of those settings was changed again
    later (repeat with force=true to undo anyway)."""
    try:
        saved, entry = undo_change(change_id, force=force)
    except UndoError as e:
        raise HTTPException(e.status, {"message": str(e), "conflicts": e.conflicts}) from None
    inbound_audio.schedule_prewarm(saved)
    steady_voice.schedule(saved)
    return {"settings": saved, "change": entry}


@router.get("/spend")
def spend():
    """This month's AI spending and its limits (roadmap F2), for Settings -> AI spending: also which key reviews use
    (their own OpenAI project, audit J-11) and whether the calls' model has a price (calls aren't dialled without)."""
    return {**spend_caps.month_report(load_agent_settings()), "review_own_key": bool(settings.openai_review_api_key),
            "call_model": settings.openai_model, "call_model_priced": price(settings.openai_model) is not None}


@router.get("/system")
def system_info():
    public_ok = settings.public_base_url.startswith("https://")
    return {
        "llm_model": settings.openai_model,
        "llm_max_tokens": settings.llm_max_tokens,
        "llm_temperature": settings.llm_temperature,
        "stt_model": settings.sarvam_stt_model,
        "stt_mode": settings.sarvam_stt_mode,
        "tts_model": model_for(voice_for(load_agent_settings())),  # the model of the voice in use
        "providers": {"openai": settings.openai_ready, "sarvam": settings.sarvam_ready,
                      "plivo": settings.plivo_ready, "vobiz": settings.vobiz_ready,
                      "telephony": settings.telephony_ready},
        "telephony_provider": settings.provider,  # the active phone provider: "plivo" | "vobiz"
        "telephony_name": settings.provider_name,
        "public_base_url": settings.public_base_url,
        "public_url_ok": public_ok,
    }


@router.get("/voices")
def voices():
    return ALL_VOICES


@router.post("/preview-voice")
async def preview_voice(body: VoicePreview):
    cfg = load_agent_settings()
    if body.voice:
        if body.voice not in VALID_VOICES:
            raise HTTPException(422, "Unknown voice")
        cfg["voice"] = body.voice
    if body.pace:
        cfg["tts_pace"] = body.pace
    if body.temperature:
        cfg["tts_temperature"] = body.temperature
    if body.language_code:
        if body.language_code not in LANGUAGES:
            raise HTTPException(422, f"language_code must be one of {', '.join(LANGUAGES)}")
        cfg["language_code"] = body.language_code
    text = body.text.strip() or "जी, हम brands के लिए custom printed pouches बनाते हैं। आप किस product के लिए packaging ढूँढ रहे हैं?"
    try:
        pcm = await tts_rest(text, cfg, 24000)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"Voice preview failed: {e}") from e
    return Response(content=wav_bytes(pcm, 24000), media_type="audio/wav")


@router.post("/test-providers")
async def test_providers():
    out: dict[str, Any] = {}
    if settings.openai_ready:
        t0 = time.monotonic()
        try:
            r = await metered("provider_check",  # the settings the live calls send, so the check is the same
                              {**request_settings(5, 0), "messages": [{"role": "user", "content": "Reply with: OK"}]},
                              client=client())
            out["openai"] = {"ok": True, "detail": f"{settings.openai_model}: {r.choices[0].message.content!r}",
                             "latency_ms": int((time.monotonic() - t0) * 1000)}
            # a person checked after OpenAI ran out of credit or refused the key: phone calls may be placed again
            preflight.ai_ok("Test providers: the AI model answered")
        except Exception as e:  # noqa: BLE001
            out["openai"] = {"ok": False, "detail": redact.error_text(e)}
    else:
        out["openai"] = {"ok": False, "detail": "OPENAI_API_KEY not set"}
    ok, detail, ms = await check_tts()
    out["sarvam_tts"] = {"ok": ok, "detail": detail, "latency_ms": ms}
    ok, detail, ms = await check_tts_stream(load_agent_settings())
    out["sarvam_tts_stream"] = {"ok": ok, "detail": detail, "latency_ms": ms}
    ok, detail, ms = await check_stt_stream()
    out["sarvam_stt"] = {"ok": ok, "detail": detail, "latency_ms": ms}
    ok, detail = await telephony.check_auth()  # only the active phone provider (TELEPHONY_PROVIDER)
    out[settings.provider] = {"ok": ok, "detail": detail}
    return out
