# Tara: supervisor installation and Telegram alerts — plan (14 Dec 2026)

Written for: the owner of the PC Tara runs on, before approving Stage D. Nothing here has been done. Every step that
changes this PC or the keys file is yours to approve and run.

## Part 1. The supervisor (Tara restarts herself)

### What is installed
Three Windows Task Scheduler tasks, `\Tara\Tara backend`, `\Tara\Tara tunnel`, `\Tara\Tara dashboard`, each running
`ops\heer-supervisor.ps1` from `D:\Heer-live` (whatever release the live link points to).

| Question | Answer |
|---|---|
| Administrator needed? | Yes, to install and to uninstall (right-click Windows PowerShell > Run as administrator). Not to run. |
| Which account do the tasks run as? | Your own Windows account, "S4U": no password is stored, Limited rights (not administrator). |
| When do they start? | At power-on, before anyone logs in, and again at your log-on. |
| If a part stops or stops answering? | Windows / the supervisor starts it again within about 1 minute (no limit on retries). |
| Sleep settings | On mains power only: "sleep after" and "hibernate after" set to Never; on a laptop "when the lid is closed" set to Do nothing. Battery settings untouched. The old values are saved first (`backend\data\power-before-heer.json`) and put back by the uninstall. Skippable with `-NoPower`. |
| Holding the PC awake | The backend holds Windows awake only while a call is in progress and inside the calling days/hours. |
| What it does NOT do | It does not open new ports (the backend listens on 127.0.0.1 only after the security release), does not change the firewall, does not download anything. |

### Security implications (read before approving)
1. The tasks run `D:\Heer-live\ops\heer-supervisor.ps1` as your account at every start-up. Today the folders under
   `D:\` give **"Authenticated Users: Full control"** (found in Phase 2): any other Windows account on this PC could edit
   that script and have it run as you. **Fix the folder permissions before installing** (commands below; they need an
   administrator; they are reversible with `icacls <folder> /reset /T`).
2. Tara is reachable from the internet only through the ngrok tunnel, and only its phone webhooks (`/plivo/*`,
   `/vobiz/*`). That is unchanged; with the supervisor it is simply up more of the time.
3. The PC no longer sleeps on mains power: it uses more electricity and stays reachable while plugged in.

Folder permissions (administrator PowerShell; replace DEVEN with your Windows user name; review with `-WhatIf` not
available for icacls, so check `icacls <folder>` before and after):
```
icacls "D:\Heer-releases" /inheritance:d
icacls "D:\Heer-releases" /remove:g "Authenticated Users"
icacls "D:\GP3 Voice Agent\backend" /inheritance:d
icacls "D:\GP3 Voice Agent\backend" /remove:g "Authenticated Users"
```
Your account, SYSTEM and Administrators keep their access (inherited entries are copied by `/inheritance:d`).

### Install (about 15 minutes, outside calling hours, Tara stopped or idle)
1. Check nothing is in a call: open `http://127.0.0.1:8100/api/calls/active` (must be `[]`).
2. Administrator PowerShell, then:
   ```
   cd D:\Heer-live
   powershell -NoProfile -ExecutionPolicy Bypass -File ops\install-tasks.ps1 -Root D:\Heer-live -WhatIf
   ```
   Read what it would do. Then run it without `-WhatIf`.
3. Verify (the "installed, configured AND verified" test):
   - Task Scheduler > Task Scheduler Library > Tara: three tasks, State "Running".
   - `http://127.0.0.1:8100/api/health` answers and shows the expected `release`.
   - Restart test: end the backend process in Task Manager; within about a minute `api/health` answers again.
   - Reboot test: restart the PC and wait 2 minutes at the log-in screen, then log in and open `api/health`: Tara's
     start time must be before your log-on (the dashboard is not reachable from outside, by design).

### Stopping Tara on purpose while supervised
Closing the windows no longer works (she comes back within a minute). Use, in an administrator PowerShell:
```
Get-ScheduledTask -TaskPath "\Tara\" | Disable-ScheduledTask
Get-ScheduledTask -TaskPath "\Tara\" | Stop-ScheduledTask
```
and to start again: `Get-ScheduledTask -TaskPath "\Tara\" | Enable-ScheduledTask; ... | Start-ScheduledTask`.
A deploy (`ops\deploy.ps1`) works with the supervisor running: it drains calls, switches the link and asks the
supervisor to restart.

### Uninstall (full undo)
Administrator PowerShell: `powershell -NoProfile -ExecutionPolicy Bypass -File D:\Heer-live\ops\uninstall-tasks.ps1`
(add `-WhatIf` first to see it). It stops and removes the three tasks (calls in progress are cut: do it outside calling
hours) and puts the saved sleep settings back. Afterwards Tara runs as before, from "Start Tara".

## Part 2. Telegram alerts

### Order (the token must never be written before the security release is live)
1. **Security release live and verified** (Stage A): from then on a failed alert never writes the bot token into the
   log or onto the dashboard.
2. Create the bot (you, about 5 minutes, free): in Telegram open **@BotFather**, send `/newbot`, choose a name. It
   replies with the bot token: keep it private, never paste it in a chat or a document.
3. Get the chat id: send any message to your new bot (or add it to the team's group and send a message there), then
   open `https://api.telegram.org/bot<TOKEN>/getUpdates` in your browser; the number after `"chat":{"id":` is the chat
   id (a group's starts with `-`).
4. Put two lines into `D:\GP3 Voice Agent\backend\.env` yourself (Notepad):
   ```
   ALERT_TELEGRAM_TOKEN=<the token>
   ALERT_TELEGRAM_CHAT_ID=<the chat id>
   ```
5. Test delivery separately, without restarting Tara (from `D:\Heer-live\backend`):
   ```
   .venv\Scripts\python.exe tools\send_alert.py test_alert "Test: Tara's alerts reach this chat." --severity info
   ```
   It prints `telegram: sent` and the message arrives; `failed: HTTPStatusError 401` means a wrong token, `400` a
   wrong chat id (the printed error never contains the token).
6. The running backend reads the keys file only when it starts: the alerts from Tara herself begin after her next
   restart (that restart needs your approval).
7. Optional, recommended: the outside check (the only alert that works when the PC itself is off or asleep): a free
   check at healthchecks.io (period 1 minute, grace 1 minute, its alerts to the same Telegram), its ping URL in
   `ALERT_HEARTBEAT_URL`.

### Verified means
- `send_alert.py` printed `telegram: sent` and the message arrived on the phone;
- after Tara's next restart, Settings > "Send a test alert" arrives too;
- `backend\data\logs\backend.log` contains no `api.telegram.org/bot` followed by the token (search for `bot<hidden>`).
