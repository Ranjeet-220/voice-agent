# Private browser pilot

Keep staging invite-only and use synthetic records. All calls are still test
calls. SQLite remains the local default; staging can use PostgreSQL. The pilot mode uses individual owner accounts;
the old demo access codes work only in explicit local demo mode (the default).

## Owner setup and caller links

1. For FastAPI, set VOICE_ACCESS_MODE=pilot and VOICE_PILOT_ORIGIN to the exact
   browser origin, for example https://pilot.example.com, with no trailing slash.
   Owner sessions are Secure, HttpOnly and SameSite=Strict, and expire after eight
   hours. Testing with explicit loopback HTTP only: set VOICE_PILOT_ORIGIN to the
   loopback web URL and VOICE_PILOT_COOKIE_SECURE=0. Never use this on a hosted pilot.
2. Using the API Python environment and the same ASSISTANT_DB, run:
   python services/api/pilot_auth.py provision --username owner-a --workspace business-a
   The command prompts for a password without putting it in your shell history.
   Repeat with another owner and another workspace. Re-provisioning the same
   username replaces its memberships and signs out its existing sessions. No
   owner signup or reset endpoint is publicly exposed.
3. Sign in at the web app. Select your workspace, then **Create new caller link**.
   Share the link privately; possession is enough to place a test call. The link
   can be reused for one hour, but a new one immediately revokes the previous
   link for future grants. It does not disconnect calls that already joined.
   A caller opens the link and presses Start. It exposes no owner settings,
   workspace selector, or history. The link fragment is removed from the
   address bar and kept in memory, so a reload requires reopening the link.
4. Keep the API on the private network. Do not log login bodies, caller token
   bodies, response bodies with grants, or owner cookies at the reverse proxy.
   This is invite-only access, not a production identity system or billing
   control. Use synthetic records until hosted acceptance is complete.

Owner passwords use salted scrypt. See the [OWASP Password Storage Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html).

- Web: serve the app over HTTPS. Set server-only VOICE_API_ORIGIN to the
  FastAPI HTTP(S) origin before **both build and start**. Rebuild if it changes:
  Next compiles its upstream rewrites at build time. Use a gateway-reachable
  bind interface rather than the default local-only npm start command.
- API: run Uvicorn from services/api on the private network. Set
  LIVEKIT_PUBLIC_URL to the browser-accessible WSS origin. Keep LiveKit signing
  credentials server-side; the browser receives a short-lived room token and
  public audio URL only. Use the owner/caller flow above in pilot mode.
- Worker: set LIVEKIT_URL to the matching worker-accessible endpoint. From the
  repository root, run
  python services/voice-engine/local_voice_demo.py --worker-only.
  Wait for Voice dialogue worker registered before placing a call. A green API
  check only proves the API and its configured storage are reachable, not the voice worker.
  Leave paid provider flags off for the keyless mock. It uses scripted turns,
  not live language recognition. Keep speaking periodically during a long test;
  the mock has a shorter silence limit than the maximum call limit.
- Data: set the same DATABASE_URL for API and worker when using PostgreSQL.
  For SQLite only, point both at the same absolute ASSISTANT_DB on local disk.
  Do not run independent SQLite files or use network SQLite.

For the original loopback demo, leave hosted settings unset.

## PostgreSQL cutover

Start with an empty PostgreSQL database. Give FastAPI and the worker the same
DATABASE_URL. Install the normal service requirements and requirements-postgres.txt.
Use TLS verification for remote PostgreSQL connections (sslmode=verify-full and a
trusted CA). Store the URL in deployment secrets, never in Git or in the browser.
See [Psycopg installation notes](https://www.psycopg.org/psycopg3/docs/basic/install.html).

Run `python services/api/database.py migrate` once with a role allowed
to create the schema. It is safe to rerun on the same version. Regular requests
do not migrate the schema. `GET /ready` checks storage;
`GET /health` checks process liveness only. The worker checks PostgreSQL
readiness before registering. If DATABASE_URL is set but unusable the app does
not fall back to SQLite. PostgreSQL currently serializes critical writes for
this small pilot; load-test before broadening access.

For an existing pilot, stop SQLite writes and take a consistent backup with the
SQLite backup API. Do not copy only the main file from a live WAL database.
Keep the source and backup unchanged. Rehearse on a backup before cutover:

1. `python services/api/import_sqlite.py --source <snapshot>` previews counts.
2. Add `--apply` to import into a migrated blank PostgreSQL destination in one
   transaction. Do not run against a database already serving calls.
3. Verify owner login, workspace isolation, saved hours, call history and a fresh
   voice call. Sign in again and create new caller links: pending calls, room
   snapshots, cookies, caller-link tokens and throttling state are not migrated.
4. Only then restart both services with the destination and enable pilot traffic.
   Rollback to SQLite after PostgreSQL accepts writes does not merge data back.
   Pause traffic and reconcile those writes before switching back.


## Phone acceptance

1. From a phone on mobile data, open staging. Wait about 30 seconds at the
   microphone prompt, accept, then sustain a conversation over one minute.
   Check denied permission and tab close release the mic and worker.
2. Ask Saturday hours and interrupt with Sunday. Stale audio must not resume,
   including after a network reconnect. Reset and start a fresh call.
3. Call two workspaces at once. Compare their Sunday answers, private records,
   and exactly one final session state each.
4. Before broadening access, move pilot data to PostgreSQL, add live-call usage
   limits and metering, set privacy and retention controls, and verify monitoring.
   Do not use demo codes as production accounts.
