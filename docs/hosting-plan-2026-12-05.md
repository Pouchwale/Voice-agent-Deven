# Always-on hosting for Heer: stay on the PC, or move to a cloud VM in India (plan only, 5 Dec 2026)

Written for the team deciding where Heer runs. No account was opened and nothing was moved.

## Where it runs today

- One office PC runs the backend (8100), the dashboard (3100) and the ngrok tunnel. Another project uses 8000/3000.
- Measured: up about 25% of calling hours (audit, 24 Nov - 2 Dec); asleep about 60 of 140 calling hours (17-30 Nov).
  Sleep is now off (checked 5 Dec: never, on mains and battery).
- 5 Dec, 01:00: down. The backend stopped on 3 Dec without a clean shutdown (its running flag is still there; call 105
  is still "in progress"), and nothing started it again: the supervisor tasks (ops/install-tasks.ps1) are not
  installed. Nobody was told, because no alert channel is set (decision D4).
- Data: 407 MB (database, 82 recordings, logs and backup copies of the database).

## Option A: stay on the PC, made dependable (about one hour, no running cost)

1. Install the supervisor tasks from the live release, in an elevated PowerShell:
   `D:\Heer-live\ops\install-tasks.ps1` (backend, dashboard and tunnel restarted within a minute; it starts at boot).
2. Choose an alert channel (D4) and the free healthchecks.io ping, so an outage reaches a phone in about 2 minutes
   (the outside check now passes through the tunnel's policy: S3-4).
3. Keep sleep off; set Windows Update's active hours to cover calling hours; a small UPS for power cuts.
4. Keep this PC for Heer only during calling hours (the full test suite, other projects and builds compete for its
   memory: a suite run failed with MemoryError on 5 Dec while other work ran).

Risks left: one machine, one office power line and internet line; a person's PC (logins, updates, restarts); the
ngrok free URL and its limits.

## Option B: a cloud VM in India (about one day of work, then a monthly bill)

- Size: 2 vCPU, 4 GB RAM, 40 GB disk is enough for the code as it is (SQLite, up to 10 calls at once). Region: Mumbai
  or Hyderabad (Sarvam's speech recognition and voice stay close; OpenAI is far either way). Price: NOT LOOKED UP
  (check the provider's page for that size in that region; add backups and outbound data).
- What moves: the release folder (ops/deploy.ps1 builds it), the data folder (database, recordings, logs), the keys
  file (copied by a person, never through a repo), the Python and Node runtimes. The supervisor scripts are
  PowerShell: on a Windows VM they work as they are; on Linux they become systemd units (a rewrite of ops/).
- The tunnel goes away: a domain name and TLS on the VM (e.g. Caddy), a reverse proxy that exposes only /plivo/* and
  /vobiz/* (as ngrok-policy.yml does today), and the dashboard behind the password (DASHBOARD_PASSWORD must be set;
  REQUIRE_LOGIN_LOCAL becomes moot) or a VPN. PUBLIC_BASE_URL and the provider's answer URLs change to the domain.
- Data protection: customer recordings and transcripts leave the office; an India region keeps them in the country
  (DPDP). The retention setting (S3-5) should be decided before the move, and the old copies on the PC removed after.

Risks: a new place to secure and patch; a migration day with no calls; the provider's webhook URLs must change in
one step; the cost is monthly whether calls are made or not.

## Recommendation

Do Option A now: it removes the failure seen today (down for two days without anyone knowing) at no cost. Move to
Option B before calling real customers at volume, when the paid model switch (A4, due before 14 Jan 2027) and the
launch gate's other criteria are met. The steps for B are written above. They need a person to open the account
and to approve the cost.
