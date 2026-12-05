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

## 7. Deploy day (one page)

For whoever puts a new release live, with the user's OK (W3-3.5). Nothing here costs money; the test calls afterwards
do (the A2 sheet). The new release's code is in `D:\Heer-dev-super-int` (Claude names the release id to expect).

**Before**

1. Pick a quiet time, best outside calling hours. Note what runs now: http://127.0.0.1:8100/api/health, `release`.
2. In a normal PowerShell, the dry run (builds and checks the release, the dashboard and the replay gate; changes
   nothing live; about 3 minutes):

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File D:\Heer-dev-super-int\ops\deploy.ps1 -Source D:\Heer-dev-super-int -DryRun
   ```

   It must end with `REPLAY GATE PASSED` and `Dry run: release <id> is built and checked`. Any `throw` or `FAILED`
   line: stop, send the output to the team.

**The switch: with the supervisor installed** (`RUNBOOK-always-on.md`; `"supervised": true` in health)

3. Run the same line without `-DryRun`. It pauses new calls, waits until no call is in progress (at most 15
   minutes, then it gives up and changes nothing), switches `D:\Heer-live` to the new release, restarts the backend
   and the dashboard, and checks that health names the new release. If the new release does not come up, it goes
   back to the old one by itself.

**The switch: without the supervisor** (Heer started with the "Start Heer" shortcut; the deploy refuses to restart
a backend it can't start again)

3. Wait until http://127.0.0.1:8100/api/calls/active says `[]`. Close the three Heer windows (backend, tunnel,
   dashboard).
4. Run the same line without `-DryRun`: with nothing running it only switches `D:\Heer-live` (seconds).
5. Double-click **Start Heer**.

**After**

6. http://127.0.0.1:8100/api/health names the new release; the dashboard opens; `D:\Heer-releases\history.log` has a
   "deployed" or "switched" line.
7. One test call from the dashboard to a team phone (or the A2 sheet's 8 calls, with the user's OK for their cost).

**Rollback** (any time; the database stays as it is: the older release reads the new columns' data without using it)

- With the supervisor: `powershell -NoProfile -ExecutionPolicy Bypass -File D:\Heer-live\ops\rollback.ps1` (pauses
  new calls, waits, switches back, restarts, checks health). The replay gate does not stop a rollback.
- Without it: close the three windows, run the same line, double-click **Start Heer**.
- The release it goes back to is in `D:\Heer-releases\previous.txt`; `deploy.ps1 -List` lists all.

**Rehearsed on copies, 5 Dec 2026** (`ops/rehearse-deploy-day.py`: the live release 22ca3a8c6496, then the new one,
then the rollback, on a copy of the live database, its own ports, no keys, outbound internet blocked):

| Step | Took | What it showed |
|---|---|---|
| The old release (22ca3a8c6496) up under its supervisor on the copy | 24 s | as on the PC today |
| Dry run of the new release (fd52b9aaa4fe): build, the backend loads, the dashboard builds, the replay gate | 99 s | gate: 335 turns, 25 differences, all approved; nothing live changed |
| Deploy with a call in progress | 67 s | new calls paused after 35 s (checks first); it waited for the call; switched 19 s after the call ended; Heer did not answer for 13 s; the database got its new columns after a backup copy; every row still there |
| Rollback | 25 s | Heer did not answer for 13 s; the old release read calls, leads, campaigns and the dashboard figures (all 200) and saved a new lead on the migrated database; integrity check ok |

So on deploy day: about 2 minutes for the dry run, and Heer is silent for about 13 seconds at each switch (no call
is ever cut: the switch waits for calls to end). The first rehearsal run failed at the dry run's dashboard build
while the PC had under 1 GB of memory free: nothing live changed, and a second run passed. **Close other programs and
check no test run is going on before the dry run.**
