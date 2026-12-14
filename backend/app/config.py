"""App configuration loaded from environment variables / backend/.env.

Where the data lives (audit 2026-12-02, T-5; WS4b of the P0 plan): the live backend runs code from a release folder
(D:/Heer-releases/<id>, through the D:/Heer-live junction) while its database, recordings, logs, voice clips and .env
stay in one data folder. In order: the HEER_DATA_DIR / HEER_ENV_FILE environment variables (the supervisor sets them),
then data_dir / env_file in the release's RELEASE.json (ops/deploy.ps1 writes them), then backend/data and backend/.env
next to the code (a development checkout). main.py logs which one was used and, outside a checkout, refuses to start
without the database file.
"""
import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent  # backend/ (the junction resolved: the release folder itself)
RELEASE_FILE = BASE_DIR.parent / "RELEASE.json"     # written by ops/deploy.ps1 into every release; absent in a checkout


def read_release(path: Path = RELEASE_FILE) -> dict[str, Any]:
    """The release manifest ({} in a development checkout, or when it can't be read)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def resolve_paths(environ: Mapping[str, str], base_dir: Path, release: Mapping[str, Any]) -> dict[str, Any]:
    """data_dir and env_file, each with where it came from: "env" (HEER_DATA_DIR / HEER_ENV_FILE), "release"
    (RELEASE.json) or "default" (next to the code)."""
    out: dict[str, Any] = {}
    for key, var, default in (("data_dir", "HEER_DATA_DIR", base_dir / "data"),
                              ("env_file", "HEER_ENV_FILE", base_dir / ".env")):
        if (environ.get(var) or "").strip():
            out[key], out[f"{key}_from"] = Path(environ[var].strip()), "env"
        elif str(release.get(key) or "").strip():
            out[key], out[f"{key}_from"] = Path(str(release[key]).strip()), "release"
        else:
            out[key], out[f"{key}_from"] = default, "default"
    return out


RELEASE = read_release()
PATHS = resolve_paths(os.environ, BASE_DIR, RELEASE)
DATA_DIR: Path = PATHS["data_dir"]
ENV_FILE: Path = PATHS["env_file"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(ENV_FILE), env_file_encoding="utf-8", extra="ignore")

    # --- App ---
    app_name: str = "Voice Agent"
    database_url: str = f"sqlite:///{(DATA_DIR / 'voice_agent.db').as_posix()}"
    recordings_dir: Path = DATA_DIR / "recordings"
    cors_origins: str = "http://localhost:3100,http://127.0.0.1:3100"
    # Public HTTPS URL of THIS backend (ngrok / cloudflared / your domain). The phone provider calls it.
    public_base_url: str = "http://localhost:8100"
    timezone: str = "Asia/Kolkata"

    # --- Security ---
    # Password for dashboard access from anywhere other than this computer (tunnel, LAN, server).
    # Empty = remote dashboard access is refused; local use (localhost) needs no login.
    dashboard_password: str = ""
    require_login_local: bool = False   # True = ask for the password even on localhost
    # Security S2 (14 Dec 2026): requests must name this PC (localhost / 127.0.0.1) or the public tunnel's host
    # (PUBLIC_BASE_URL); others get 421 (DNS rebinding). ALLOWED_HOSTS adds names; HOST_CHECK=false is the rollback.
    host_check: bool = True
    allowed_hosts: str = ""
    # Plivo's own request signature (X-Plivo-Signature-V3) on every Plivo webhook: "log" records whether it matches
    # (the first real calls show that our check agrees with Plivo), "enforce" refuses a mismatch, "off" skips it.
    plivo_signature: str = "log"
    allow_international: bool = False   # False = only +91 numbers can be stored/dialed (toll-fraud guard)

    # --- LLM brain (OpenAI) ---
    openai_api_key: str = ""
    # Reviews' own key (roadmap F2, audit J-11): from a separate OpenAI project with its own monthly limit set at
    # OpenAI, so reviews can never use up the credit the calls need. Empty: reviews use OPENAI_API_KEY.
    openai_review_api_key: str = ""
    openai_model: str = "gpt-4o-mini"
    llm_max_tokens: int = 120
    llm_temperature: float = 0.6
    # How much a model that thinks before it answers (gpt-5 and later: services/ai_params.py) thinks first. "none": a
    # reply on a call never waits for it; empty: not sent (the model's own default). The gpt-4 models ignore it.
    llm_reasoning_effort: str = "none"
    # Post-call summary/scoring needs a bigger budget than a spoken reply (JSON output).
    analysis_max_tokens: int = 900
    # Roadmap D1: the call's typed state (services/call_state.py), built in shadow after every reply and saved when the
    # call ends (table call_states). It changes nothing a call does; off: not built, not saved (the rollback switch).
    call_state_v1: bool = True
    # Roadmap E: the question ledger (services/question_ledger.py) is always recorded with the call's state. On: her
    # reply first answers the oldest question of theirs still open, and none of her own questions comes while one is
    # (off until role-play calls have checked it: the rollback switch).
    ledger_policy: bool = False
    # Roadmap C: one AI reading per customer message (services/message_reading.py), in shadow: read beside the word
    # rules and compared, changing nothing she says. Every reading is a paid request (about $0.001 a message), so it
    # stays off until the user approves the evaluation and that cost on live calls.
    message_reading: bool = False
    # Roadmap C cut-over, one switch per decision, all off: on, the message's checked reading decides instead of the word
    # rules, and her reply waits for it (at most READING_DECIDES_SEC). Each one only after the evaluation shows it is
    # better than the rules for that decision. A switch on reads the messages even with MESSAGE_READING off.
    reading_asks: bool = False       # whether a message asks us something (her answer comes alone, no list question)
    reading_told: bool = False       # "I already told you"
    # roadmap B3: "I can't hear you" by its meaning. Alone (MESSAGE_READING off) it reads only the messages a broad
    # pre-check finds may be about hearing; the frozen word rule (line_talk.cant_hear) stays the fallback
    reading_cant_hear: bool = False
    reading_no_calls: bool = False   # "don't call me": only when the reading AND line_reader's reading both say so
    # SUPER S1-4: with the message reading's pushback (price, MOQ, a supplier...), her reply gets the team's own line for
    # it from the KB's "Objection answers" (services/objections.py). Reads every message (paid, like MESSAGE_READING);
    # off until its evaluation. Off, each call still records the objections a reading found (metrics "objections_heard").
    objection_policy: bool = False
    # CHAT_3's request G1: a reply that fails after part of it was said ends with one short repair line (session.REPAIR_LINE)
    # instead of stopping mid-sentence. Off: it changes what she says.
    reply_repair: bool = False
    # roadmap G2: a proposal is applied only after the paid gate passed (or a named person overrode it with a reason);
    # off = every proposal needs an override reason (the gate is never run)
    proposal_gate: bool = True

    # --- Sarvam (STT + TTS) ---
    sarvam_api_key: str = ""
    sarvam_base_url: str = "https://api.sarvam.ai"
    sarvam_ws_url: str = "wss://api.sarvam.ai"
    # Saaras v3 realtime streaming (true partial transcripts + server VAD), mode "codemix" =
    # English words in English letters, Hindi in Devanagari — ideal for Hinglish.
    sarvam_stt_model: str = "saaras:v3-realtime"
    sarvam_stt_mode: str = "codemix"
    sarvam_stt_stream_type: str = "fast"
    # End-of-turn pause for the server VAD. 350 ms = fast replies (client's choice); measured with real
    # Sarvam: final transcript ~0.4 s after the customer stops. 250 ms split sentences mid-way.
    sarvam_stt_silence_ms: int = 350
    # Vocabulary hints for speech recognition. keyterms: comma-separated words, up to 50, saaras:v4 only. Keep them empty:
    # on call 99 (2026-11-30) the list never let "quad seal" through and wrote listed words nobody had said; sound-alikes
    # are put right in services/hearing.py instead.
    # prompt: a short terminology hint applied to the final transcript (any model).
    sarvam_stt_keyterms: str = ""
    sarvam_stt_prompt: str = ""
    sarvam_tts_model: str = "bulbul:v3"

    # --- Phone provider switch: "plivo" (active) or "vobiz" (kept, switch back any time) ---
    # Both speak the same XML / audio-stream protocol; only the account REST API differs.
    telephony_provider: str = "plivo"

    # --- Plivo (telephony) ---
    plivo_auth_id: str = ""
    plivo_auth_token: str = ""
    plivo_base_url: str = "https://api.plivo.com/v1"
    plivo_from_number: str = ""
    plivo_record_calls: bool = True
    # Plivo's own noise cancellation on the call audio we receive (strength 60-100, Plivo default 85).
    plivo_noise_cancellation: bool = True
    plivo_noise_cancellation_level: int = 85

    # --- Background voices (phone calls) ---
    # Loudness = 75th percentile RMS of the voiced 20 ms frames of a sentence. Measured on two live calls:
    # customers 2700-8700, people talking near them ~2200, so loudness can't safely DROP words (a quiet
    # customer would be ignored); it only decides who may cut the agent off mid-sentence.
    background_voice_filter: bool = True
    near_field_ratio: float = 0.5      # cutting the agent off needs >= this x the customer's usual loudness
    min_voice_level: int = 900         # quieter than this is near-silent (a TV far away): never answered
    first_barge_level: int = 2500      # before we know the customer's voice: loudness needed to cut the agent off

    # --- Vobiz (telephony) ---
    vobiz_auth_id: str = ""
    vobiz_auth_token: str = ""
    vobiz_base_url: str = "https://api.vobiz.ai/api/v1"
    vobiz_from_number: str = ""
    vobiz_record_calls: bool = True
    # Inbound webhook URLs carry a secret derived from the provider's auth token and this salt. Change the
    # salt (e.g. inbound-v2) to revoke a leaked inbound URL, then click "Connect inbound" again.
    inbound_token_salt: str = "inbound-v1"
    # Back-fill inbound calls that rang while this backend/tunnel was offline (from the provider's call records).
    inbound_cdr_sync: bool = True

    # --- Alerts (services/alerts.py): a provider out of credit, a paused campaign, a restart after a crash ---
    # Email (SMTP) and/or a team chat's incoming webhook; with neither, alerts only go to the log and the alerts table.
    alerts_enabled: bool = True     # false = nothing is sent (alerts are only logged): the rollback switch
    alert_email_to: str = ""        # comma-separated addresses
    alert_email_from: str = ""      # default: smtp_user
    smtp_host: str = ""             # e.g. smtp.gmail.com (a Google Workspace account needs an app password)
    smtp_port: int = 587            # 587 = STARTTLS, 465 = TLS from the start
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_starttls: bool = True
    alert_webhook_url: str = ""     # Google Chat or Slack incoming webhook: POST {"text": ...}
    alert_repeat_min: int = 30      # the same alert is not sent again within this many minutes
    # Roadmap A3 (decision D4: which channel the team reads). Each one is off until its keys are set; any can be used.
    alert_telegram_token: str = ""  # a Telegram bot's token (@BotFather) ...
    alert_telegram_chat_id: str = ""  # ... and the chat (a person or a group) it writes to
    alert_ntfy_url: str = ""        # an ntfy topic URL (https://ntfy.sh/<a long secret name>): free push to a phone app
    alert_whatsapp_token: str = ""  # WhatsApp Business Cloud API: an access token ...
    alert_whatsapp_phone_id: str = ""  # ... the sending number's id ...
    alert_whatsapp_to: str = ""     # ... and the receiving numbers, comma-separated (country code, digits only)
    # The outside check: every minute the backend asks for its own /api/health THROUGH the public URL (the tunnel), and
    # when that answers, pings this URL (a free dead-man service such as healthchecks.io). When the pings stop (PC asleep
    # or off, backend down, tunnel down), that service alerts the team itself: the one alert nothing on this PC can send.
    alert_heartbeat_url: str = ""
    alert_heartbeat_sec: int = 60   # how often; the outside service's period should match, with about 1 minute grace
    alert_outside_check: bool = True  # false: no outside check at all (tests; a backend that is not public)
    # Roadmap B2: the early reply restarts from the newest partial transcript once the customer has stopped, and is
    # used when the final says the same words in the other script (services/early_reply.py; numbers and negations
    # exactly). Also on English calls. Off: as before. Each restart is one more AI request (~$0.002).
    early_reply_v2: bool = False
    # Roadmap B4: a quiet line in this customer's own voice (pitch, voice-like, more than a word) is answered, and a
    # dropped line of more than one word gets a short "say that again" (services/final_gate.py). Off: as before. Its
    # numbers wait for the D7 listening labels (tools/replay_bench.py --voice-gate).
    voice_gate_v1: bool = False
    # Roadmap B5: her answer starts sooner when the line sounds complete (no final 0.3 s after they stopped: the
    # partial is used) and later when it trails off (a hesitation 1.5 s, a connector 1.2 s): services/end_of_turn.py.
    # Off: as before.
    end_of_turn_v1: bool = False
    # Area 4 of the brief (next best question): her next question puts the ones that decide the lead first (product,
    # the company name, quantity, timeline, then the rest of the team's order: the user's order, 7 Dec), and once their
    # quantity is below the smallest order we make she asks no more detail questions (design, type, size, supplier...;
    # the company name she still asks). Off: the team's order, as before. Changes what she asks, so it waits for test
    # calls.
    next_question_v1: bool = False
    # SUPER S3-4: a reply stream that stops sending words for this many seconds after it began is given up (a stall
    # used to last until the AI client's 20 s read timeout: dead air on the call). 0 = off, as before. Changes when
    # she speaks, so it waits for test calls; 5 is the suggested value.
    llm_stall_sec: float = 0.0
    # SUPER S3-5: call recordings older than this many days are removed once a day (services/retention.py). 0 = keep
    # everything, as before (a decision for the team: DPDP).
    retention_recordings_days: int = 0
    # S2-2 (SUPER CHAT_2): send speech recognition the vocabulary built from the knowledge base and Settings
    # "stt_vocabulary" (services/stt_vocabulary.py) as key terms. OFF: key terms put in words nobody said on 30 Nov; the
    # STT benchmark (tools/stt_bench.py) measures it on recordings first. Off: SARVAM_STT_KEYTERMS, as before (empty).
    stt_keyterms: bool = False
    # S2-5 (SUPER CHAT_2): a sentence with no Hindi in it, on a Hindi call, is read the English way (as when the customer
    # spoke English: sarvam.english_text_cfg). ON since 5 Dec (the user: "turn on the English sentence fix"). False: as
    # before, where its digits became Hindi words and then its English words Devanagari ("गॉट इट! आई will शेड्यूल अ कॉल
    # ... between नौ टू पाँच": calls 15, 21, 23), and each such sentence is logged.
    speakable_english_v1: bool = True
    # CHAT_3's requests to CHAT_2 (S3-4 G2, G3), both OFF until test calls:
    # G2: speech recognition that has answered nothing (not even its pong) for 20 s while we send it sound is replaced
    # (sarvam.RealtimeSTT._pinger); off: a half-open socket loses the customer's words until the silence prompt.
    stt_silence_check: bool = False
    # G3: a sentence the REST voice says live (the streaming socket failed) gets 5 s and one retry; off: 20 s, no retry.
    voice_rest_retry: bool = False
    # W3-2.1 (SUPER CHAT_2, wave 3): the private STT bench folder (lines.json + clips/) the labelling page shows; empty:
    # the folder of the registered set stt-bench-lines-2026-12-05 (backend/datasets/manifest.json).
    labels_stt_bench_dir: str = ""

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def public_ws_base(self) -> str:
        base = self.public_base_url.rstrip("/")
        if base.startswith("https://"):
            return "wss://" + base[len("https://"):]
        if base.startswith("http://"):
            return "ws://" + base[len("http://"):]
        return base

    @property
    def openai_ready(self) -> bool:
        return bool(self.openai_api_key)

    @property
    def review_ai_ready(self) -> bool:
        """Reviews have a key: their own (OPENAI_REVIEW_API_KEY) or the calls' one."""
        return bool(self.openai_review_api_key or self.openai_api_key)

    @property
    def sarvam_ready(self) -> bool:
        return bool(self.sarvam_api_key)

    @property
    def vobiz_ready(self) -> bool:
        return bool(self.vobiz_auth_id and self.vobiz_auth_token and self.vobiz_from_number)

    @property
    def plivo_ready(self) -> bool:
        return bool(self.plivo_auth_id and self.plivo_auth_token and self.plivo_from_number)

    # ---- the ACTIVE phone provider (everything outside the provider modules uses these) ----
    @property
    def provider(self) -> str:
        p = (self.telephony_provider or "").strip().lower()
        return p if p in ("plivo", "vobiz") else "plivo"

    @property
    def provider_name(self) -> str:
        return {"plivo": "Plivo", "vobiz": "Vobiz"}[self.provider]

    @property
    def telephony_ready(self) -> bool:
        return self.plivo_ready if self.provider == "plivo" else self.vobiz_ready

    @property
    def caller_number(self) -> str:
        """Our phone number (caller ID for outbound, the DID customers call for inbound)."""
        return self.plivo_from_number if self.provider == "plivo" else self.vobiz_from_number

    @property
    def telephony_auth_token(self) -> str:
        return self.plivo_auth_token if self.provider == "plivo" else self.vobiz_auth_token

    @property
    def telephony_env_names(self) -> str:
        p = self.provider.upper()
        return f"{p}_AUTH_ID / {p}_AUTH_TOKEN / {p}_FROM_NUMBER"


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.recordings_dir.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    return s
