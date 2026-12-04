# S3-4 Failure handling: every outside call, its gaps, what was fixed (5 Dec 2026)

Code read: `D:\Heer-dev-s3\backend\app` (66ae5ea + S3-1..S3-3). Paths below are relative to `backend/app/`.
Inventory by a read-only sweep, then each gap I fixed was proven with a failing test first.

## The inventory in one page

| Service | Timeouts | Retries | Breaker | Fallback |
|---|---|---|---|---|
| OpenAI live reply (`llm.py:305`, `session.py:3654-3743`) | client 20 s per read; hedge at 1.2 s, filler 2.5 s, give up 8.5 s with no first word | SDK 1 + one hedge request | quota/auth only (`preflight.ai_down`) | 1st failure: "say that again" line if nothing was said yet; 2nd: error line, call ends |
| OpenAI readers (line, message, order, ask, end, call notes) | 1.8-8 s `wait_for` | SDK 1 | no | word rules decide (each returns None) |
| OpenAI after-call analysis (`analysis.py:328`) | 20 s | app retries only on connection/timeout, 30/120/600 s; none on 429/5xx; none for a manual re-run | no | status "failed" |
| OpenAI review agent | 240 s | SDK 2 + 1 app retry on a cut/non-JSON answer | spend guard | error 502 |
| Sarvam STT websocket (`sarvam.py:597`) | open 8 s | reconnect up to 4 tries (0.3-1.5 s), forever while the phone line is breaking | no | error clip, call ends |
| Sarvam TTS websocket (`sarvam.py:324`) | open 8 s, finish 20 s, 5 s no-audio stall check | no reconnect | no | REST per sentence |
| Sarvam REST TTS (`sarvam.py:263`) | 20 s (shared client) | none | soft (`suspect_voice` -> credit check before next dial) | per caller: greeting -> call ends; system line -> silently not heard |
| Plivo / Vobiz REST | 8-15 s | dial: dialer re-queues after 2 min; hang-up: 6 backups up to 120 s | YES for dialing: campaign pauses after 3 provider errors (dialer.py:43-48) | outcome provider_error / provider_stopped / failed |
| Provider webhooks (`routers/telephony.py`) | stream: 15 s for `start`, then the phone-line watchdog (30 s no audio) | provider's own | - | every webhook is idempotent as far as the code shows (answer, ring, hangup, inbound answer with a lock + unique index, recording) |
| Alerts (SMTP, webhook, Telegram, ntfy, WhatsApp) | 10 s | none | - | kept in the alerts table |

## Fixed here (each: failing test first, `tests/test_resilience.py`, breaks in `breaks-run.txt`)

1. **The outside check could never pass (A3).** It asked for `/api/health` through the tunnel, but `ngrok-policy.yml`
   lets only `/plivo/*` and `/vobiz/*` through: the edge answers 404. Once A3 is live: a false "tunnel down" alert
   within 2 minutes and no dead-man ping ever (so healthchecks.io would alert too). Now it asks the provider's
   `/ping` (the route preflight.py already uses through the same link) and requires this backend's "ok". The test
   fakes the tunnel from the real policy file. (`services/alerts.py tunnel_answers`)
2. **A failed alert silenced the next one.** The repeat hold (ALERT_REPEAT_MIN, default 30 min) started when the
   alert was queued; when every channel failed, the same alert was held back though nobody received it. Now the hold
   is lifted when no channel delivered. (`services/alerts.py _deliver`)
3. **No call id on most log lines.** Only lines that passed the uuid by hand named the call; every Sarvam STT/TTS
   error, every reader, llm.py, metering: none. With up to 10 calls at once a failure could not be tied to a call. Now
   `call_manager.register()` sets a context variable; every task the call starts inherits it, and every line written
   inside a call reads `name: [call <uuid>] message` (`[call <uuid> line <n>]` once the session reports its line).
   Lines outside a call are unchanged. (`services/resilience.py`, `call_manager.register`, main.py +2 lines)
4. **An unreadable Vobiz dial answer cost the lead an attempt.** A 2xx reply that was not JSON raised a bare
   ValueError, counted as a failed call. Now it is a retryable VobizError (the lead keeps its attempt; the dialer
   tries again later). (`services/vobiz.py make_call`)
5. **A reply stream that stops in the middle** (after its first words) waited until the client's 20 s read timeout:
   up to 20 s of dead air. New switch `LLM_STALL_SEC` (default 0 = off, as before): when set (5 suggested), a stream
   that sends nothing for that long raises a TimeoutError, which the session already handles as an OpenAI timeout.
   Off because it changes when she speaks; it waits for test calls. (`services/llm.py stalls_after`, config.py +1)

## Gaps left (not in CHAT_3's files, or a decision): severity for a live call

| # | Where | Gap | Severity | Owner / next step |
|---|---|---|---|---|
| G1 | `session.py:3563` | when a reply fails after part of it was said, no repair line is played (CUT_LINE only `if not spoken`); with LLM_STALL_SEC on this is the path a stall takes | high | Request to CHAT_1 |
| G2 | `sarvam.py:597-598, 669-672` | STT socket: `ping_interval=None`, the app's ping is sent but its reply never checked; a half-open socket goes unnoticed (their words are lost) until the silence prompt | high | Request to CHAT_2 |
| G3 | `sarvam.py:189, 263` | REST TTS: 20 s timeout, no retry, on the live path (fallback sentences, greeting): up to 20 s of silence per sentence | high | Request to CHAT_2 |
| G4 | `session.py:3796` | a fresh TTS connect per sentence waits up to 8 s before REST | medium | CHAT_2 (S2-4 covers warm sockets) |
| G5 | `session.py:4425-4428` | a system line whose TTS failed is put in the history as said, but nobody heard it | medium | Request to CHAT_2 |
| G6 | `provider_errors.py:26, 79` | `RETRYABLE` / `Failure.retryable` is read by nothing; the real decision is call_manager.py:475 | low (dead code, misleading) | CHAT_3, after the integration (S1-5-style audit) |
| G7 | all of OpenAI / Sarvam | no circuit breaker for transient 5xx/timeouts: each call fails alone (quota/auth latch exists; dialing pauses after 3 provider errors) | medium | decision D-S3-4a below |
| G8 | `call_manager.py:1233, 1303` | Vobiz has no `end_code` / `ended_call`: the lost-webhook sweep does nothing on Vobiz (Plivo is the active provider) | low | only if Vobiz comes back |
| G9 | `analysis.py:333` | after-call analysis: no retry on 429/5xx; none for a manual re-run | low | Request to CHAT_1 |
| G10 | session / line ids | the customer line id is never on a log line | low | Request to CHAT_1/CHAT_2: one call `resilience.on_line(n)` in `_line_begins` |
| G11 | `routers/telephony.py:109` | hang-up work runs after the 200 OK; an exception there is never retried by the provider (Plivo's sweep covers it) | low | watch in logs |
| G12 | the live system, 5 Dec ~01:00 IST | Heer's backend, dashboard and tunnel were all down; call 105 was still "in progress" from 3 Dec (no clean shutdown); no supervisor task installed | operational | the user: "Start Heer"; install the tasks (audit 2 Dec) |

UNVERIFIED (from the code only): the 20 s applies per streamed read (httpx semantics); two identical hang-up webhooks
at the same instant could both pass the first read (low).
