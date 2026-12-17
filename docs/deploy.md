# Deploy the private voice pilot

This release is for a small invite-only pilot using **synthetic test calls**.
It is not a public assistant platform, a production identity service or a billing
system. Keep the web gateway private/invite-only. The stack always uses
`VOICE_ACCESS_MODE=pilot`; it does not enable demo-code access.

## 1. Prerequisites and secrets

- Docker Engine running, Docker Compose v2.20+ (or later Compose major), Git,
  an x86-64 Linux container host, and an external LiveKit project or server.
  Docker Desktop on Windows must be running in Linux-containers mode.
- Use the LiveKit project you control. Configure a browser-reachable WSS URL
  (`LIVEKIT_PUBLIC_URL`) and a worker-reachable URL (`LIVEKIT_URL`) connected to
  the **same project**. They can be the same WSS origin. The worker needs outbound
  network access; the caller needs working media connectivity as well as WSS.
- Copy `.env.example` to the gitignored `.env.pilot`. Fill a random hex
  `POSTGRES_PASSWORD` and a different `VOICE_DB_RUNTIME_PASSWORD` (32 random
  bytes each is a good default), plus your LiveKit key and secret. The LiveKit secret must be at least 32 characters. Leave
  provider settings on mock to prevent paid Deepgram/Gemini requests. External
  LiveKit itself can still incur charges.
- Example password generation (copy the result into the ignored file; do not
  paste it into chat): `python -c "import secrets; print(secrets.token_hex(32))"`.
  Use a secrets manager or restrict the file to the operator in a real staging
  setup. No secrets are build arguments. Do not paste `docker compose config`
  output or container inspection results: those can include expanded secrets.

The Postgres server uses a named volume and never publishes its port. API and
worker get the same connection, and only the web process is exposed on host
loopback. The one-off migration uses a dedicated database administrator;
the API and worker share a limited data role that cannot alter the schema.
For an externally managed database, keep migration and runtime roles separate
and use TLS with `sslmode=verify-full`.

## 2. Start and check readiness

From the repository root:

```sh
docker compose --env-file .env.pilot up -d --build
docker compose --env-file .env.pilot ps -a
docker compose --env-file .env.pilot logs --tail 30 migrate api worker web
```

PostgreSQL becomes healthy first, then the one-off migration must **exit 0**
before the API starts. Its readiness probe checks the actual schema. Web
becomes healthy when its same-origin health proxy sees pilot-mode API and
storage. The worker starts after API readiness; separately verify the worker
log contains **Voice dialogue worker registered** for the current process and
a call actually connects. A healthy web container does not prove LiveKit
registration, ICE/TURN connectivity, playback or a provider response.

`VOICE_API_ORIGIN` is the same Compose constant (`http://api:8000`) at Next.js
build and runtime. Do not override just one: Next.js bakes rewrites into
the built image. If moving the API, change the shared value and rebuild.

## 3. Provision the first owners

Once the API is healthy, provision interactively. The password is read without
echo and is never passed as a command-line argument.

```sh
docker compose --env-file .env.pilot exec api python services/api/pilot_auth.py provision --username owner-a --workspace business-a
docker compose --env-file .env.pilot exec api python services/api/pilot_auth.py provision --username owner-b --workspace business-b
```

Reprovisioning a username **replaces** its membership list, changes its password
and invalidates its sessions. Log in at the configured browser origin
(`http://127.0.0.1:3000` by default, not `http://localhost:3000`). Add synthetic
hours, then create a caller link and test from a separate browser profile.
Caller links are bearer credentials. Do not paste them into logs or screenshots.

## 4. Host staging behind HTTPS

- Leave web bound to loopback. Put a TLS reverse proxy on the same host in
  front of the loopback port or connect an existing private proxy to the web
  service on the Docker network. Do not publish API, PostgreSQL, or the worker.
  Maintain one canonical HTTPS browser origin for all web and rewritten API paths.
- Set `VOICE_PILOT_ORIGIN=https://pilot.example.com` (exact scheme, hostname and
  non-default port if any; no trailing slash). Set `VOICE_PILOT_COOKIE_SECURE=1`.
  Loopback HTTP with the insecure-cookie option is for local testing only.
  When changing the loopback port, also change the exact local origin.
- Forward the browser's Origin unchanged. Pass Set-Cookie normally. Do not
  cache authenticated responses or log bodies, access codes, cookies, room
  grants or transcripts. Restrict ingress to invited pilot users and testers.
  A local web health check is not a substitute for checking the external TLS
  URL. The browser-facing LiveKit origin must use WSS when staging uses HTTPS.
- Confirm the LiveKit deployment supports the advertised ICE/TURN connectivity
  from a second network; no inbound media ports are managed by this Compose file.
  Do not open public dashboard access merely to reach a phone.

## 5. Optional paid speech

Use mock mode to verify the deployment first. Its scripted Saturday/Sunday
transcripts and tones test transport and approved-hours routing, not whether
words were recognized. A real call test is a separate release gate.

Only after authorizing billable testing and agreeing what audio/text goes to
the providers, set `VOICE_PROVIDER=live`, supply server-side
`DEEPGRAM_API_KEY` and `GEMINI_API_KEY`, and set `VOICE_BUSINESS_TIMEZONE` to the
pilot's IANA zone. Use synthetic callers and a capped provider project. Restart
only the worker with `docker compose --env-file .env.pilot up -d --force-recreate worker`.
To stop paid requests, change back to `mock` and recreate the worker again.
For multiple business timezones, set `VOICE_WORKSPACE_TIMEZONES` to JSON
such as `{"business-a":"Asia/Kolkata"}`. The worker speaks the pinned saved
greeting and answers approved weekly hours. The advanced instructions field
is for scripted preview only, not a live free-form prompt.

Owner and caller routes share the same private admission limits (2 active
calls, 6 grants per minute, 30 grants per rolling 24 hours per workspace by
default). Every issued grant counts, including unused grants. These controls
limit worker-slot exposure, not exact provider spend or customer billing.

See [runbook](runbook.md) for deployment acceptance, troubleshooting and rollback.
