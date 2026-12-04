# S3-5 Security and data (5 Dec 2026)

Read from the code at super/s3-security (66ae5ea + S3-1..S3-4), the repo's ngrok policy, the release folders and the
git history. Nothing was sent anywhere; the live tunnel was not probed (Heer was down, and no outside call is allowed).

| # | Finding | Severity | State |
|---|---|---|---|
| 1 | **Login attempt limit could be bypassed.** `routers/auth.py` keyed the 5-per-minute limit on the FIRST `X-Forwarded-For` entry, which the client writes itself: a new forged value per attempt gave unlimited password guesses. Reachable from the LAN (finding 2) once a dashboard password is set. | medium | **fixed**: the peer's address, or behind the tunnel the entry the proxy appended (tests/test_security_s3.py) |
| 2 | **The backend listens on every interface** (`--host 0.0.0.0` in start-backend.ps1 and ops/heer-supervisor.ps1:195): any PC on the office network reaches port 8100. The API still needs the password from there (none is set, so remote API access is refused), but the provider webhooks and the login endpoint are reachable. ngrok connects to localhost, so 127.0.0.1 would be enough. | medium | decision D-S3-5a (default unchanged: a dashboard used from another PC would stop working) |
| 3 | The public tunnel exposes only `/plivo/*` and `/vobiz/*` (ngrok-policy.yml); `/api`, `/ws`, `/docs` get the edge's 404. Verified from the policy file; not probed live. | ok | (S3-4 fixed the outside check that relied on /api/health) |
| 4 | Webhooks are authenticated by a per-call token in the URL: HMAC-SHA256 of the call id with the Plivo auth token, 128 bits, compared in constant time (`services/plivo.py:70-77`); inbound by a token from the auth token and a salt. The provider's own signature header is not checked; the tokens appear in the provider's and ngrok's logs. If neither the Plivo token nor the OpenAI key is set the key falls back to "dev-secret" (dev only). | low | report only |
| 5 | Dashboard sessions are stateless (an HMAC of the issue time, 7 days): logging out does not revoke a copied cookie; only changing DASHBOARD_PASSWORD does. Cookie is HttpOnly, SameSite=Lax, Secure behind https. | low | report only |
| 6 | Local use (this PC, no proxy header) needs no login (`security.py is_direct_local`); every process on this PC can use the API. REQUIRE_LOGIN_LOCAL=true closes it. | low | decision D-S3-5b (default: as now) |
| 7 | CORS: two explicit localhost origins, credentials allowed; browser requests from any other origin are refused for unsafe methods and WebSockets. | ok | - |
| 8 | **Secrets**: the 5 real secret values in backend/.env (OpenAI, Sarvam, Plivo id and token, ElevenLabs) were searched byte for byte (never printed) in the tracked files of both checkouts, all 1,346 blobs of the git history and every release folder under D:\Heer-releases (links not followed): found nowhere. Releases read the keys from the data home (RELEASE.json env_file), never a copy. Only fake test keys are in the repo. | ok | scan: audit-2026-12-02/super/s3/s3-5 |
| 9 | **Retention**: recordings, transcripts and summaries were kept forever; the provider keeps its own copy of every recording; a "delete my data" request is flagged on the call (metrics.deletion_request) and deleted by hand. New: RETENTION_RECORDINGS_DAYS (default 0 = keep everything); with N > 0 a daily sweep deletes recordings older than N days and forgets the provider's link (the dashboard would download it again). Transcripts are kept (review, sales history). | medium (DPDP) | **built, off**; decision D-S3-5c |
| 10 | Customer data is copied at every schema change (`voice_agent.before-add-columns-*.db` next to the live database) and by the lanes' DB copies in temp folders; nothing removes them. | low | decision D-S3-5c (same retention rule should cover backups) |

Not covered: the dashboard's Next.js server (3100) has no auth of its own (it serves pages; the data comes from the API,
which does); TLS is ngrok's. DPDP needs a person: consent wording on calls, the purpose and retention notice, and who
answers deletion requests within the law's time.
