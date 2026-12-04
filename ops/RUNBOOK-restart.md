# Heer: what to do when an alert comes in, and how to restart by hand

Written for: whoever on the team gets Heer's alerts (roadmap A3, 4 Dec 2026). You need the PC Heer runs on. You never
need to edit code, and nothing here costs money.

## 1. Is Heer up?

Open http://127.0.0.1:8100/api/health on Heer's PC.

- `{"status": "ok", "release": "...", ...}`: the backend runs. Note the `release`: it is the version that runs.
- No answer: the backend is down. Go to 3.
- From outside (a phone on mobile data), open the public address (`PUBLIC_BASE_URL` in `D:\GP3 Voice Agent\backend\.env`)
  followed by `/api/health`. No answer while 127.0.0.1 answers: the tunnel is down. Go to 4.

## 2. What each alert means

| Alert | What happened | What to do |
|---|---|---|
| Heer can't be reached from outside | The public address didn't answer twice in a row, a minute apart | Is the PC awake? (It sleeps after 3 minutes unless set otherwise.) Then 3 or 4 |
| The outside service (healthchecks.io or similar) says "down" | Heer stopped sending its minute ping: PC asleep or off, backend down, or tunnel down | Wake the PC, then 1 |
| Restarted without a clean shutdown | The backend stopped unexpectedly (window closed, crash, PC switched off) and started again | Nothing, unless it repeats. Calls in progress at that moment were cut |
| OpenAI / Sarvam out of credit, or a key rejected | Calls are held or end at once | Top up or fix the key, then restart the backend (3) |
| A campaign paused | A breaker or a pre-dial check stopped it; its list waits | Read the reason on the Campaigns page, fix it, resume the campaign |
| 3 calls ended in a provider error within 10 minutes | The phone line, the speech service or the AI fails | Check the providers' status pages; the campaign may pause by itself |
| A review stopped by its spending limit | A review would have spent more than its limit | Run a review by hand when it is fine, or raise the limit in Settings |

## 3. Restart the backend (and the dashboard)

1. If the scheduled supervisor tasks are installed (Task Scheduler, folder `\Heer`), they restart the backend after
   3 failed health checks by themselves. Wait 2 minutes, then check 1 again.
2. Otherwise, or if it stays down: close the "Heer backend" window if it is still open (it may be stuck).
3. Double-click the desktop shortcut **Start Heer** (it starts `D:\Heer-live\start-all.bat`: backend :8100, tunnel,
   dashboard :3100). Never use `D:\GP3 Voice Agent\start-all.bat`: it starts old code.
4. Wait about 30 seconds and check 1. The `release` should be the same as before the problem.

## 4. Restart the tunnel only

1. Close the "Heer tunnel" (ngrok) window.
2. Run `D:\Heer-live\start-tunnel.ps1` (right-click, Run with PowerShell). The address stays the same.
3. Check the public address from outside (1).

## 5. Setting up the alert channel (decision D4)

Alerts are sent only through the channels set in `D:\GP3 Voice Agent\backend\.env` (none was set on 4 Dec, so nobody
was told). Set ONE OR MORE of these, restart the backend (3), then press "Send a test alert"
(POST /api/alerts/test) and check it arrives:

- Email: `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `ALERT_EMAIL_TO`
- Google Chat or Slack: `ALERT_WEBHOOK_URL`
- Telegram (free): `ALERT_TELEGRAM_TOKEN` (from @BotFather) and `ALERT_TELEGRAM_CHAT_ID`
- Phone push (free): `ALERT_NTFY_URL` = `https://ntfy.sh/<a long secret name>`, and the ntfy app subscribed to it
- WhatsApp (Meta's Business Cloud API, needs a business account): `ALERT_WHATSAPP_TOKEN`, `ALERT_WHATSAPP_PHONE_ID`,
  `ALERT_WHATSAPP_TO`

The outside check, which is the only alert that works when the PC itself sleeps: create a free check at healthchecks.io
(period 1 minute, grace 1 minute, alerts to the same email / Telegram / WhatsApp), and put its ping URL in
`ALERT_HEARTBEAT_URL`. Heer pings it every minute, but only after its own public address answered, so a sleeping PC, a
stopped backend and a broken tunnel all show up within about 2 minutes.

## 6. Switches

- `ALERTS_ENABLED=false`: nothing is sent (alerts are only logged). The rollback.
- Leaving `ALERT_HEARTBEAT_URL` empty: the outside check still runs and alerts through the channels above, but nothing
  outside the PC is told when the PC itself is down.
