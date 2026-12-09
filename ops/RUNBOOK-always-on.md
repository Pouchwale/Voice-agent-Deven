# Tara always on: install the supervisor on this PC (and the cloud option)

Written for: the person responsible for Tara's PC, doing this once (W3-3.3, 5 Dec 2026). About 15 minutes, no cost.
Nothing here has been done for you: the steps below change Windows settings and need an administrator, so a person
runs them.

## What you get

- **Tara comes back by herself.** Three Task Scheduler tasks (backend, tunnel, dashboard) start at power-on, before
  anyone logs in, and restart a part within about a minute when it stops or stops answering.
- **The PC doesn't sleep on Tara.** On mains power "sleep after", "hibernate after" and (on a laptop) "lid closed" are
  set to never / do nothing; the old values are saved and put back by the undo. From the next deploy on, the backend's
  supervisor also holds Windows awake while a call is in progress and inside the calling days and window, and lets the
  PC's own settings apply again outside them (this is in the release after 22ca3a8c6496, not in the one running now).
- **Somebody hears about it.** A part that can't start 3 times in a row sends ONE alert ("... is down since HH:MM"),
  repeated at most every 30 minutes; a lost tunnel sends one; a backend that had to be restarted says why once it is
  up. The dashboard shows "Tara is down since HH:MM" at the top of every page while the backend doesn't answer (next
  deploy). Alerts need a channel: `RUNBOOK-restart.md`, section 5.

## Before you start

1. Pick a quiet moment: no call in progress. Open http://127.0.0.1:8100/api/calls/active on the PC: it must say `[]`.
2. Tara should be running from the shortcut "Start Tara" as usual. Open http://127.0.0.1:8100/api/health and write
   down `release` (on 5 Dec: `22ca3a8c6496`).
3. The PC is plugged in.

## Steps

1. Start menu, type `PowerShell`, right-click **Windows PowerShell**, **Run as administrator**.
2. Go to the live release:

   ```powershell
   cd D:\Heer-live
   ```

3. See what it would do, without changing anything:

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File ops\install-tasks.ps1 -Root D:\Heer-live -WhatIf
   ```

   Read the list. It must name the release from step 2 and show no line starting `PROBLEM:`. If one does, stop and
   send the output to the team.
4. Do it:

   ```powershell
   powershell -NoProfile -ExecutionPolicy Bypass -File ops\install-tasks.ps1 -Root D:\Heer-live
   ```

   It says that parts already run in start-all windows. That is expected.
5. Check again that no call is in progress (Before you start, 1). Then close the three windows "Start Tara" opened
   (backend, tunnel, dashboard). Within about 30 seconds the supervisors start each part again, now in the background.
6. Check:
   - http://127.0.0.1:8100/api/health answers within a minute, with the same `release` and `"supervised": true`.
   - http://127.0.0.1:3100 opens the dashboard.
   - Task Scheduler (Start menu, `Task Scheduler`) > Task Scheduler Library > **Tara**: three tasks, each **Running**.
   - A test call from the dashboard to a team phone connects (optional: it costs a few rupees).

From now on don't use the "Start Tara" shortcut while the tasks are installed: the supervisors already run Tara (the
shortcut would only start windows that wait). After a PC restart nobody needs to do anything.

Keep `-Root D:\Heer-live` in these lines: the scripts of the release running on 5 Dec (22ca3a8c6496) stop at once
without it ("Cannot bind argument to parameter 'Path'": Windows PowerShell 5.1 leaves the script's own folder empty
at that point). Releases from 5 Dec evening on work either way.

## If something is wrong

- The logs are in `D:\GP3 Voice Agent\backend\data\logs\supervisor-backend.log` (and `-tunnel`, `-dashboard`). Each
  start, stop, restart, alert and (next deploy) "keeping the PC awake" line is there with its time.
- **Undo everything** (elevated PowerShell, outside calling hours: it stops Tara):

  ```powershell
  cd D:\Heer-live
  powershell -NoProfile -ExecutionPolicy Bypass -File ops\uninstall-tasks.ps1 -Root D:\Heer-live
  ```

  Then start Tara with the "Start Tara" shortcut as before.

## Rehearsed on a copy (5 Dec 2026)

`ops/check-supervisor.py` ran the supervisor with real processes on spare ports, a throwaway database, no keys,
outbound internet blocked and the alert channel replaced by a listener on this PC. Results:
| What was tried | Result |
|---|---|
| The supervisor starts the backend | healthy after 12 s |
| The backend killed | back after 11 s |
| The backend frozen (not answering) | restarted after 36 s, then it said why in an alert |
| The supervisor stopped | the backend stops with it (nothing left on the port) |
| The port already taken (a "Start Tara" window) | no second copy; it starts 9 s after the port is free |
| A backend that can't start | one alert after 38 s: "... is down since HH:MM and has failed to start 3 times"; no second alert |
| The tunnel lost | restarted, one alert after 19 s |
| Keep-awake | Windows held awake (read back from Windows) while the backend said so, let go when it said no and when the supervisor stopped |
| The dashboard with the backend down | "Tara is down since 1:57 pm" at the top of the page, both designs |

All 9 checks passed. What the copy can't show: whether this PC's Modern Standby honours the keep-awake request when
nobody uses it for hours. The "sleep after: never" setting from step 4 covers that on mains power.

**Why this matters, seen on 5 Dec:** Tara stopped at about 13:42 while the PC was short of memory (Windows logged
low-memory warnings from 13:25 to 13:54) and stayed down: nothing started it again and nobody was told. With the
tasks installed it would have been back within a minute, with one alert.

## The cloud option: a small server in India

Not needed to start; worth it before calling real customers at volume (the full comparison is in
`docs/hosting-plan-2026-12-05.md`). What changes:

- **Where Tara runs:** a Linux virtual server in Mumbai (AWS Lightsail ap-south-1) or Bangalore (DigitalOcean BLR1);
  2 vCPU, 4 GB memory, 80 GB disk is enough for today's load (SQLite, up to 10 calls at once).
- **No PC, no sleep, no tunnel:** the server has its own public address, so ngrok goes; a web server in front (Caddy)
  gives it a domain name and https, and passes only `/plivo/*` and `/vobiz/*` to the public, as the tunnel's policy
  does today. The dashboard needs `DASHBOARD_PASSWORD`. Plivo's answer URLs change to the new domain once, on the move day.
- **The supervisor:** the PowerShell scripts become two systemd services (restart on failure is built in); the
  keep-awake part is not needed.
- **Data:** the database, recordings and logs move once (a copy, checked, then the PC's copy removed); the keys file
  is copied by a person, never through the code. Customer data stays in India (DPDP); decide how long recordings are
  kept (RETENTION_RECORDINGS_DAYS) before the move.

**Monthly cost** (public list prices read on 5 Dec 2026; check the provider's page for the region before buying):

| Item | Price | Note |
|---|---|---|
| AWS Lightsail Linux, 2 vCPU / 4 GB / 80 GB | about $24 a month (about Rs 2,000) | AWS's bundle list. Mumbai plans include half the usual data allowance (2 TB instead of 4 TB, far more than Tara uses). The exact Mumbai price: NOT MEASURED (shown in the console when the region is picked) |
| DigitalOcean Basic Droplet, 2 vCPU / 4 GB | about $24 a month | DigitalOcean says Droplet prices are the same in every region; the $24 figure is from a third-party comparison, not their own page |
| Windows instead of Linux (scripts as they are) | about $44 a month on Lightsail | AWS lists 4 GB Windows plans at about $44 |
| Backups (snapshots) | NOT MEASURED | priced per GB stored; read it on the provider's page |
| Domain name | NOT MEASURED | a yearly fee to a domain registrar |

No account was opened. Opening one, the cost and the move day are the team's decision (Decisions waiting, S3-6).

Sources: [AWS Lightsail pricing](https://aws.amazon.com/lightsail/pricing),
[Lightsail instance bundles](https://docs.aws.amazon.com/lightsail/latest/userguide/amazon-lightsail-bundles.html),
[DigitalOcean Droplet pricing](https://digitalocean.com/pricing/droplets),
[DigitalOcean pricing docs](https://docs.digitalocean.com/products/droplets/details/pricing/),
[a 2026 third-party comparison](https://www.fluence.network/blog/digitalocean-droplets-vs-fluence/).
