# Voice pilot release runbook

## Gate before inviting anyone

- [ ] Docker build and health checks complete. Migration exited zero, web
  returns 204 and pilot mode at `/api/health`, and the worker registered.
- [ ] HTTPS reaches the private web app from a phone on cellular data. Owner
  sign-in sets a Secure, HttpOnly, SameSite cookie. A second tenant cannot
  read or change the first tenant's settings, hours or call history.
- [ ] Signed-out visitors cannot get dashboard data. A caller link only
  opens the call screen. A rotated link cannot issue another grant. Never
  capture full link fragments, grant responses or cookies as evidence.
- [ ] Make two calls to synthetic workspaces with different Sunday hours.
  Interrupt a Saturday answer with Sunday; old audio never resumes and
  answers stay workspace-correct. Reset and reconnect. Stop or close the
  tab and confirm the mic is released and each call has one final record.
- [ ] Exercise denied microphone permission and phone speaker/autoplay
  behaviour. Compare worker registration and final records against UI output.
  Keyless mocks only establish transport: check exact transcription and
  audible reply separately if a billable test is authorized.
- [ ] Confirm testing budget, opt-in data handling, role boundaries and
  rollback owner. Keep traffic low; there is no customer billing or plan
  enforcement. Keep recording off and use synthetic inputs.

## Triage

| What you see | Check first |
| --- | --- |
| Migration errors or API never ready | Postgres health and migration exit status. Validate migrations and data before retrying; do not drop the named volume. Suppress secret values in incident notes. |
| Owner sign-in is rejected | Exact browser origin, cookie Secure setting and reverse-proxy behaviour. Use the owner provision command against the same project/database. |
| UI is healthy but call stalls | Worker registered for matching LiveKit deployment and current DB. Check browser WSS, hardware permissions and mobile ICE/TURN; a WSS handshake alone is not audio. |
| Calls still use tones after setup | Confirm worker provider mode, restart worker if intended, and inspect safe startup messages. Never send keys or audio to logs. |
| Playback stutters or old audio returns | Pause invitations, record browser/device/network and timestamps without caller content, then rerun interruption/reconnect in two synthetic workspaces. |
| Unexpected provider activity | Set provider mode to mock and recreate the worker, or stop it. Review provider dashboard and rotate keys if necessary before re-enabling. |

## Stop, backup and rollback

- Stop just admission by closing the private gateway or pausing invitations.
  Stop the worker to stop calls; `docker compose --env-file .env.pilot stop`
  stops the whole stack without deleting the named volume. If maintaining
  existing calls, drain them before stopping.
- Back up the database to owner-restricted storage before migrations. Use
  the matching PostgreSQL client and an authenticated `pg_dump -Fc`; rehearse
  restore to a different empty database before relying on it. Never treat a
  copy of an active Postgres volume or the main file of a WAL SQLite DB as a
  consistent backup. See [SQLite cutover details](saas-pilot.md#postgresql-cutover).
- Record release commit, tested image digests and schema version before
  exposing staging. On failure, close ingress, stop writes and pick a known
  good app version that supports the current schema. If it does not support
  that schema, restore a verified pre-release backup into a new isolated
  database and reconcile post-backup writes before reopening. There are no
  automatic down migrations. Do not use `down --volumes` against pilot data.
- Before allowing unrelated customers or adding paid calls, implement abuse and
  spend limits, usage metering and reconciliation, retention/deletion policy,
  consent and admin controls, and alerts for failed calls and provider costs.

## Release candidate verification

- Next.js production build, TypeScript and Biome succeeded. Browser checks
  covered owner/caller isolation, sign-out, link rotation, saved-hours preview,
  scoped CSV export and phone/desktop widths.
- 49 API tests passed. A disposable PostgreSQL 17.12 instance passed both
  integration cases: consecutive migrations, backup import, rollback, workspace
  isolation, and shared admission. The deployment bootstrap was also exercised
  on PostgreSQL: the runtime role could read migration markers and write app
  settings but could not create tables or update migration records.
- Offline voice tests passed. A Windows Chrome/LiveKit smoke test used synthetic
  audio to interrupt an answer and check two different workspaces, without
  calling any paid speech or model providers.
- Compose configuration validated with dummy credentials. The full Compose
  image startup and a real microphone call to a hosted HTTPS deployment were
  not executed. Run the acceptance gates above before opening a pilot.
