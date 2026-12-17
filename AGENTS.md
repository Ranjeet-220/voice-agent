# Voice Agent | Team rules and progress

This file is the single source of truth for project instructions, task status and evidence. Update it in place. Do not create a second agent guide, progress log or task board.

**Goal:** Speak to a business assistant in the browser, interrupt it and hear an accurate answer based on that business’s approved information. Keep the UI simple. Defer virtual numbers, phone calls, billing and campaigns.

## Start work

1. Work inside the [dhananjay-wagh/voice-agent](https://github.com/dhananjay-wagh/voice-agent) checkout. Read this file and [README.md](README.md). Check `git remote -v`, `git status -sb` and existing changes. Never copy old progress or overwrite unrelated work.
2. If the contributor identifies themselves, use that name for this session. Otherwise check `git config --local --get cadence.developer`, then `git config --get user.name`. Match Dhananjay or Ranjeet case-insensitively as a distinct name. If unclear, ask once. Never infer identity from the repo owner or a teammate’s name in a request.
3. On “Start my next task” or “Continue”, select work automatically from that person’s table. A specific request takes precedence. Answer questions without claiming a task.
4. Resume your own IN_PROGRESS or PARTIAL work first. Recheck named blockers, then take your earliest eligible TODO. Each developer can advance independently. A teammate’s unfinished row alone never blocks you. Use a simulated peer when possible. If a specific dependency prevents progress, record what you need and from whom, then pick independent work. Never claim another person’s row.
5. Announce the selected ID and goal. Set that row to IN_PROGRESS before editing code. Keep the two tables in sync through reviewed Git changes. A local edit is visible only in that checkout until it is shared.

To remember your name on a personal clone, run **one** command for yourself. This leaves Git commit authorship unchanged.

| Contributor | One-time command |
| --- | --- |
| Dhananjay | `git config --local cadence.developer Dhananjay` |
| Ranjeet | `git config --local cadence.developer Ranjeet` |

## How the conversation works

**Browser microphone → LiveKit → Deepgram STT → Gemini Flash → Deepgram TTS → LiveKit → Browser speaker**

- LiveKit carries audio over WebRTC. The Python voice worker uses Silero to detect speech and manage turns.
- Use Deepgram for **both** speech-to-text and text-to-speech. Check official documentation, language support, model compatibility and costs before choosing versions or writing integrations. Ask before changing providers.
- The backend authorizes the session and supplies the correct business’s assistant version and approved facts. Keep the version fixed for the session. Ask for clarification when facts are missing.
- When interrupted, cancel the previous response, clear queued playback and discard late audio. Keep listening for the corrected question.

## Ownership and Git

| Person | Scope | Branch |
| --- | --- | --- |
| Dhananjay | M3 · Python voice worker, speech providers and conversation tests in `services/voice-engine/` | `feature/voice-*` |
| Ranjeet | M1 · Next.js, TypeScript and browser controls in `apps/web/` and `packages/ui/` | `feature/frontend-*` |
| Ranjeet | M2 · FastAPI, storage, migrations, workers, CI and generated client | `feature/backend-*` |

- Agree on session data and events before editing shared interfaces. Ranjeet generates the TypeScript client from FastAPI OpenAPI. Never hand-edit generated files. Migrate only tables needed for the current stage.
- Start task branches from updated `develop`. Use `fix/*` for fixes. Review each other’s pull requests into `develop`, then promote reviewed work to `main`. Never push or merge automatically, force-push or discard someone else’s edits.
- Update only your own progress row. Coordinate changes to shared rules and contracts. When resolving conflicts, preserve both developers’ updates.

## Progress

Task numbers indicate order within each developer’s table. For example, D1 can run against a synthetic caller while R0 is pending. Ranjeet can develop browser controls against a mock worker. Keep individual acceptance checks intact.

### SaaS pilot release handoff (`saas/pilot`)

These are the next release checks. Both owners can start in parallel using mocks and synthetic records. Follow the [deployment guide](docs/deploy.md) and [runbook](docs/runbook.md). Keep the pilot invite-only; agree on the staging host and any costs before using hosted resources or live providers.

| Owner | Next work | Done when |
| --- | --- | --- |
| Dhananjay | **D5/D7:** Prepare and run voice-worker interruption, reconnect and shutdown checks against local LiveKit/mock providers. Cover the Saturday-to-Sunday correction, delayed audio and final events. | Interrupted audio stays stopped, only the corrected reply plays, Reset starts a clean session and the worker emits one end event per call. Capture the worker-side evidence. |
| Ranjeet | **R5/R7:** Rehearse the deployment and web/API flows independently against a mock worker. Prepare invite-only HTTPS staging using Compose and PostgreSQL; verify migrations, readiness, owner login, caller links, Reset, workspace isolation and test-call history. | Two synthetic workspaces stay isolated, each call gets one final record, Reset releases the mic, and test calls do not change live totals. Share the private staging URL through a private channel when ready; capture the browser/API evidence. |

**Joint release check:** Once staging is ready, run D1/R1, D5/R5 and D7/R7 together with a real microphone (include a phone on mobile data). Use the two-workspace fixture below; confirm the spoken Sunday answers come from the correct workspace, old audio never returns after reconnect, and Stop/Reset cleanly release the session. Update your own evidence rows with the date, result and remaining gaps. Synthetic passes do not replace this run. Do not promote to `main` before the joint checks and peer review.

### Required integration checks

When both sides are ready, test together and record the date, result and gaps in your own corresponding evidence cell. Prioritize an available joint check before more independent work. Each check must pass before declaring that integration complete. All three must pass before promotion to main.

- **D1 and R1** — Verify an authorized browser microphone reaches the worker, the caller hears its tone and Stop releases both ends.
- **D5 and R5** — Interrupt a reply, confirm stale audio stays stopped and reconnect with a clean session.
- **D7 and R7** — Run the two-workspace demo below and verify isolation and final records.

Mocks can verify individual components. Only a joint run counts for these integration checks.

### Task status

- **TODO** means unstarted. **IN_PROGRESS** means actively working. **PARTIAL** means unfinished with evidence. **BLOCKED** means a named dependency prevents progress. **DONE** means the acceptance check passed, applicable tests, lint, types and security checks passed, and documentation is current.
- Replace the dash in Evidence with the date, checks and results, remaining gaps or a blocker. Keep entries short. Do not record secrets, customer data, prompts or audio.

### Dhananjay · Voice engine

R5–R7 follow-up · Dhananjay · DONE · 15 December 2026 · Rejected stale and duplicate interruption signals and ensured one shutdown attempt even when session storage or callbacks fail. Passed 45 voice, 13 API and 18 browser checks with synthetic fixtures, plus the two-business Chrome demo with stale audio monitored through both corrected replies. Build, Ruff, Biome, strict voice and web types and targeted Bandit checks passed. Joint checks, physical audio and live providers remain pending.

R3/R4 follow-up · Dhananjay · DONE · 15 December 2026 · Pinned local room settings and fixed same-track playback after detachment. 9 API, 21 offline voice and 9 web tests passed. A repeat on a reused LiveKit server missed the tone. All 5 settings, playback and status checks passed twice with fresh servers and one disposable DB. Build, lint, formatting, strict types, Bandit and pip checks passed. Live providers and physical audio untested.

R5–R7 local integration · Dhananjay · DONE · 15 December 2026 · Integrated PR #8 and PR #10 (containing PR #9) onto `feature/voice-integration` with C1–C4 safeguards: server-side `room_workspace` lookup, atomic/idempotent `claim_session` with worker-authoritative completion and `409` conflict guard on worker-claimed pending test sessions, regenerated OpenAPI `schema.d.ts`, `HoursConversation` wired to pinned `room_hours` (`VOICE_MODE=hours` default, `instructions` explicit demo), segment-scoped `demo.control.v1` `interrupt`/`resume`/`answered` events rejecting late interrupted-segment packets and preventing WebRTC stale-audio buffering, playout-gated `answered` completion, and Next.js workspace/hours/sessions rewrites. Verified after final edits: 13 API unit tests, 6 voice integration tests, 7 hours/9 session-end/4 replay/8 reply/4 transcription/5 synthesis checks, local LiveKit tone check, D8 Chrome check, two-business Chrome+Next+FastAPI+LiveKit demo (`business-a` Sunday closed vs `business-b` 11 am–4 pm, interruption, isolation and 0 live totals), 18 Playwright web checks (status offline/online, assistant, hours, sessions, audio, transcripts, playback, reset), `next build`, Ruff, Biome, strict mypy (23 voice, 7 API), TypeScript, Bandit (4,714 lines), `pip check` and `npm audit`. D5/R5 and D7/R7 joint checks with Ranjeet, R5–R7 PR merges, physical audio and live paid providers remain pending.

| ID | Task | Acceptance check | Status | Evidence |
| --- | --- | --- | --- | --- |
| D0 | Build an offline audio test | A local command replays synthetic audio in order and exits cleanly without keys. | DONE | 2026-12-14 · Mock PCM replay exited cleanly. 4/4 offline tests, Ruff lint and format, strict mypy and Bandit passed. No live providers tested. |
| D1 | Connect the LiveKit worker | Receive microphone frames and return a test tone. Release the room on disconnect. | DONE | 2026-12-14 · Local LiveKit passed twice. D1/R1 passed with Chrome synthetic mic, 1 kHz response and empty room after Stop. Warm worker resolved first timeout. 4 offline tests, Ruff, strict mypy, Bandit and pip check passed. |
| D2 | Detect speech and transcribe | Silero detects turns. The Deepgram STT adapter emits partial and final text in order. | DONE | 2026-12-14 · Real Silero and LiveKit track, synthetic speech and mock Deepgram WebSocket. 4 streaming and 4 replay checks, Ruff, strict mypy, pip check and Bandit passed. Browser demo verified in R2. Paid recognition untested. |
| D3 | Generate a reply | Gemini Flash streams a reply and understands a follow-up in the same session. | DONE | 2026-12-15 · Simulated Gemini streaming, context and isolation passed. Fixed two track timeouts by queuing the clip once. 14 voice and 5 API tests passed plus 3 track repeats. Ruff import roots and web LF fixed. Lint, voice and web types, Bandit and pip check passed. Browser suite and build not rerun. Live Gemini untested. Browser replies pending R3. |
| D4 | Speak the reply | Deepgram TTS streams playable audio for two consecutive turns. | DONE | 2026-12-15 · Mock Deepgram HTTP and two synthetic spoken replies verified on a real local LiveKit track. 18 voice tests, Ruff lint and format, strict mypy, Bandit and pip check passed. Live synthesis untested. Browser playback pending R4. |
| D5 | Handle interruptions | A new question stops playback. Stale audio never resumes. Silence ends the session cleanly. | DONE | 2026-12-15 · Offline speech onset, interrupted generation, cleared LiveKit queue, Sunday correction and idle exit passed. 21 voice tests, Ruff, strict mypy, Bandit and pip check passed. D5/R5 browser interruption and reconnect pending. No live providers. |
| D6 | Use approved business facts | Two assistants give different correct Sunday answers and handle unknowns safely. | DONE | 2026-12-15 · Two offline assistants returned distinct Sunday answers across shorthand, natural phrasing, plural/possessive weekdays and curly apostrophes with unknown guardrails intact. 37 voice tests (7 hours, 9 session-end, 4 replay, 8 reply, 4 transcription, 5 synthesis), local LiveKit check, 9 API tests, 11 web checks (status offline/online, assistant, audio, transcripts, playback), web build, Ruff, Biome, strict mypy (19 voice, 5 API), TypeScript, Bandit, npm audit and pip check passed. R6 storage and browser integration pending. No live providers. |
| D7 | Finish and recover | Emit one end event with duration and reason on hangup or provider failure. Release resources. | DONE | 2026-12-15 · Single content-free SessionEnd, worker shutdown reason, listener/room cleanup and callback Exception/CancelledError isolation (preserving system exceptions) verified offline and on local LiveKit. 37 voice tests, local LiveKit hangup check, 9 API tests, 11 web checks, web build, Ruff, Biome, strict mypy (19 voice, 5 API), TypeScript, Bandit, npm audit and pip check passed. D7/R7 persistence and two-workspace flow pending R7. No live providers. |
| D8 | Integrate mock browser voice loop | Connect authorized LiveKit mic to run_dialogue with pinned settings, transcript/reply snapshots, mock speech and one SessionEnd. | DONE | 2026-12-15 · Mock loopback STT/LLM/TTS, fail-closed room_assistant lookup, demo.transcript.v1 and demo.reply.v1 snapshots, single track playback, cancelled-turn suppression and single SessionEnd verified offline and in Chrome with synthetic mic, interruption and reconnect. 41 voice tests (4 integration, 7 hours, 9 session-end, 4 replay, 8 reply, 4 transcription, 5 synthesis), local LiveKit tone check, Chrome voice check, 9 API tests, 11 web checks, web build, Ruff, Biome, strict mypy (23 voice, 5 API), TypeScript, Bandit, npm audit and pip check passed. D5/R5 and D7/R7 joint checks, R5-R7 and live providers pending. |
| D9 | Connect Deepgram streaming speech recognition | A browser caller sees their own words and gets a pinned hours reply. Mock runs stay offline. | PARTIAL | 2026-12-15 · Dhananjay verified live Deepgram recognition of one synthetic Sunday question and the expected local hours answer. 10 integration and 6 transcription checks including local HTTP 401, two-business mock Chrome demo, Ruff, strict mypy, targeted Bandit and pip check passed. Dhananjay confirmed browser microphone input with some inaccuracies. Tuning deferred. Pinned hours reply from a live browser question still needs confirmation. |
| D10 | Interpret conversational hours questions with Gemini Flash | Use pinned facts for natural questions and follow-ups, isolate rooms and reject unsupported answers. | PARTIAL | 2026-12-15 · Added opt-in Flash-Lite intent recognition and local weekday follow-ups. 71 offline tests, Ruff, strict voice types and targeted Bandit passed. After Flash timeouts and an initial classification miss, one live synthetic Sunday visit question returned the exact approved hours in 1.22 s. Live follow-ups and combined browser microphone test pending. Output is text and a tone. |
| D11 | Hindi and Indian English speech | Recognize both languages and speak pinned business hours. | PARTIAL | 2026-12-15 · 47 offline checks, strict voice types, Ruff and targeted Bandit passed. Synthetic Hindi and Indian English Flux audio returned. Nova-3 recognized Sunday in Hindi and, after two misses, English with 750 ms trailing silence. Three human tests had no completed playback. Added mic meter and readiness feedback. Two synthetic English Chrome calls produced correct Sunday hours and audio, including one after 11 s of silence. Web build and 3 playback/reset tests passed, 2 fixture tests skipped. Added fixed Hindi/Indian English selection and 400 ms endpointing. Synthetic Hello Chrome call transcribed correctly and played speech. 11 dialogue and 7 transcription checks passed, voice types and web build passed. Latest two human sessions recorded completed worker playback. Exact human transcript unverified. Acknowledgements preserve weekday context and Hindi corrections resolve locally. 12 dialogue and 10 integration checks passed after replacing a fixed test delay with playback completion. Physical interruption retest pending. |

### Ranjeet · Application and browser

| ID | Task | Acceptance check | Status | Evidence |
| --- | --- | --- | --- | --- |
| R0 | Start the web page and API | Document a clean local startup. Show API status and a useful offline message. | DONE | 2026-12-14 · Dhananjay covered R0. Local FastAPI 2/2 and Chrome 4/4 passed at 390 and 1280 px, including API stopped and simulated retry. Build, lint, strict types, Bandit, pip check and npm audit passed. |
| R1 | Connect browser audio | Authorize a short-lived room grant on the server. Start and Stop control the mic and test audio. | DONE | 2026-12-14 · Dhananjay covered R1. D1/R1 passed on local LiveKit with synthetic Chrome audio. 5 API tests, 3 online and 2 offline browser checks, build, lint, strict types, Bandit and npm audit passed. Physical devices untested. |
| R2 | Show live transcripts | Partial words update in place. Final text appears once. Handle denied mic access. | DONE | 2026-12-14 · Dhananjay covered R2. Local scripted transcripts, denied access and cleanup passed in Chrome. 6 web and 8 voice checks, build, lint, types and Bandit passed after fixing worker startup, availability and a test timeout. Silero occasionally lagged in offline replay. |
| R3 | Configure an assistant | Save a greeting and instructions in the authorized workspace. Show streamed replies. | DONE | 2026-12-15 · Local SQLite settings and scripted streaming preview passed in Chrome. 8 API and 4 web checks, build, lint, types, Bandit and dependency check passed. 2 mic tests skipped. Dhananjay handoff pending for live worker instructions and reply events. |
| R4 | Play replies | Play incoming audio once and show listening and speaking states. | DONE | 2026-12-15 · Local LiveKit and Chrome with simulated agent, 600 and 1000 Hz, one play call, two speaking intervals and Stop passed. 6 web checks passed, Windows speech skipped. Build, lint, types and fixture Bandit passed. D4 speech and physical speakers untested. |
| R5 | Reset and reconnect | Stop old playback on interruption. Reset clears the conversation and releases the mic. | PARTIAL | 2026-12-17 · Ranjeet · Mock Chrome/LiveKit. Fixed resume before track arrival, readiness after interrupted startup and stale reply handling. Verified late mic release, Reset, clean reconnect and Stop. Final run passed 5 playback and 3 reset checks with both fixtures exiting cleanly after shutdown timing changes. Build, strict TS, Biome and Python compilation passed. Earlier API 49/49. Control delivery before media setup remains unverified after a missed early interrupt. Pending joint D5/R5 on HTTPS staging with real mic and phone on mobile data. |
| R6 | Manage business information | Save separate hours for two businesses. Reject access from the wrong workspace. | PARTIAL | 2026-12-15 · Added multi-workspace authorization, `/workspaces/{workspace}/hours`, `/assistant`, `/room-grants` isolation (`403` on wrong workspace), `room_hours` pinning, regenerated OpenAPI schema, `HoursEditor` UI, API isolation tests and `hours.spec.ts`. `next typegen`, `tsc --strict --noEmit`, `next build`, `py_compile`, direct `assistant`/`room_hours` isolation check, web LF check and 4/4 `voice-engine` replay checks passed. Full API `unittest` (`jwt`/`httpx2`/`livekit-api` missing in `.venv`), `ruff`/`mypy`/Bandit, Biome lint (`fuseblk` non-exec), Chrome Playwright suite and D6/R6 worker wiring pending. |
| R7 | Review test conversations | Show duration, end reason and outcome privately. Exclude test sessions from live totals. | PARTIAL | 2026-12-15 · Added `sessions` storage/API (`register_session`, `complete_session`, `finish_session_by_id`, `review_sessions`, `/workspaces/{workspace}/sessions`, `.../end`), `session_id` in `RoomGrant`, regenerated OpenAPI client, `SessionsReview` UI, `test_sessions.py` and `sessions.spec.ts`. `next typegen`, `tsc --strict --noEmit`, `next build`, `py_compile`, direct `sessions` isolation/live-totals check, web LF check and 4/4 `voice-engine` replay checks passed. Full API `unittest` (`jwt`/`httpx2`/`livekit-api` missing in `.venv`), `ruff`/`mypy`/Bandit, Biome lint (`fuseblk` non-exec), Chrome Playwright suite and joint D7/R7 two-workspace demo pending. |

## Safety and verification

- Start with mocks and synthetic audio. Label evidence as mock or live. Passing mock tests alone does not prove a real provider works. Get explicit approval before paid provider tests, live calls, number purchases, real charges, production deployment or destructive database commands.
- Keep credentials server-side. Authorize every resource, job and query by organization. Keep recording off by default. Never log secrets, prompts, audio or personal information.
- For the final demo, use two separate workspaces. Business A closes on Sunday and business B opens from 11 am to 4 pm. Ask about Saturday, interrupt with “Actually, what about Sunday?” and check the corrected reply, private records and unchanged live totals. Record joint results in D7 and R7.

## Notify the contributor

Whenever work finishes, pauses or becomes blocked, update the row and immediately report in the active chat. Include the contributor’s name, task ID, status, checks, blockers and next action. Identify any handoff. Stop after the requested task unless asked to continue. Do not send external messages automatically.
