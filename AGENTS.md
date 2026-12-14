# Voice Agent | Team rules and progress

This file is the single source of truth for project instructions, task status and evidence. Update it in place. Do not create a second agent guide, progress log or task board.

**Goal:** Speak to a business assistant in the browser, interrupt it and hear an accurate answer based on that business’s approved information. Keep the UI simple. Defer virtual numbers, phone calls, billing and campaigns.

## Start work

1. Work inside the [dhananjay-wagh/voice-agent](https://github.com/dhananjay-wagh/voice-agent) checkout. Read this file and [README.md](README.md). Check `git remote -v`, `git status -sb` and existing changes. Never copy old progress or overwrite unrelated work.
2. If the contributor identifies themselves, use that name for this session. Otherwise check `git config --local --get cadence.developer`, then `git config --get user.name`. Match Dhananjay or Ranjeet case-insensitively as a distinct name. If unclear, ask once. Never infer identity from the repo owner or a teammate’s name in a request.
3. On “Start my next task” or “Continue”, select work automatically from that person’s table. A specific request takes precedence. Answer questions without claiming a task.
4. Find the earliest stage where either row is unfinished. Both people can work in parallel within that stage. Resume your IN_PROGRESS or PARTIAL row first, otherwise take your TODO row. If your row is DONE, report the pending handoff. If it is BLOCKED, check whether the blocker is resolved. Never skip a gate or claim another person’s row automatically.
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

Fresh start on 14 December 2026. Each row shows the current state. A stage is complete when **both** rows with the same number are DONE.

- **TODO** means unstarted. **IN_PROGRESS** means actively working. **PARTIAL** means unfinished with evidence. **BLOCKED** means a named dependency prevents progress. **DONE** means the acceptance check passed, applicable tests, lint, types and security checks passed, and documentation is current.
- Replace the dash in Evidence with the date, checks and results, remaining gaps or a blocker. Keep entries short. Do not record secrets, customer data, prompts or audio.

### Dhananjay · Voice engine

| ID | Task | Acceptance check | Status | Evidence |
| --- | --- | --- | --- | --- |
| D0 | Build an offline audio test | A local command replays synthetic audio in order and exits cleanly without keys. | TODO | — |
| D1 | Connect the LiveKit worker | Receive microphone frames and return a test tone. Release the room on disconnect. | TODO | — |
| D2 | Detect speech and transcribe | Silero detects turns. The Deepgram STT adapter emits partial and final text in order. | TODO | — |
| D3 | Generate a reply | Gemini Flash streams a reply and understands a follow-up in the same session. | TODO | — |
| D4 | Speak the reply | Deepgram TTS streams playable audio for two consecutive turns. | TODO | — |
| D5 | Handle interruptions | A new question stops playback. Stale audio never resumes. Silence ends the session cleanly. | TODO | — |
| D6 | Use approved business facts | Two assistants give different correct Sunday answers and handle unknowns safely. | TODO | — |
| D7 | Finish and recover | Emit one end event with duration and reason on hangup or provider failure. Release resources. | TODO | — |

### Ranjeet · Application and browser

| ID | Task | Acceptance check | Status | Evidence |
| --- | --- | --- | --- | --- |
| R0 | Start the web page and API | Document a clean local startup. Show API status and a useful offline message. | DONE | 2026-12-14 · Dhananjay covered R0. Local FastAPI 2/2 and Chrome 4/4 passed at 390 and 1280 px, including API stopped and simulated retry. Build, lint, strict types, Bandit, pip check and npm audit passed. |
| R1 | Connect browser audio | Authorize a short-lived room grant on the server. Start and Stop control the mic and test audio. | TODO | — |
| R2 | Show live transcripts | Partial words update in place. Final text appears once. Handle denied mic access. | TODO | — |
| R3 | Configure an assistant | Save a greeting and instructions in the authorized workspace. Show streamed replies. | TODO | — |
| R4 | Play replies | Play incoming audio once and show listening and speaking states. | TODO | — |
| R5 | Reset and reconnect | Stop old playback on interruption. Reset clears the conversation and releases the mic. | TODO | — |
| R6 | Manage business information | Save separate hours for two businesses. Reject access from the wrong workspace. | TODO | — |
| R7 | Review test conversations | Show duration, end reason and outcome privately. Exclude test sessions from live totals. | TODO | — |

## Safety and verification

- Start with mocks and synthetic audio. Label evidence as mock or live. Passing mock tests alone does not prove a real provider works. Get explicit approval before paid provider tests, live calls, number purchases, real charges, production deployment or destructive database commands.
- Keep credentials server-side. Authorize every resource, job and query by organization. Keep recording off by default. Never log secrets, prompts, audio or personal information.
- For the final demo, use two separate workspaces. Business A closes on Sunday and business B opens from 11 am to 4 pm. Ask about Saturday, interrupt with “Actually, what about Sunday?” and check the corrected reply, private records and unchanged live totals. Record joint results in D7 and R7.

## Notify the contributor

Whenever work finishes, pauses or becomes blocked, update the row and immediately report in the active Codex chat. Include the contributor’s name, task ID, status, checks, blockers and next action. Identify any handoff. Stop after the requested task unless asked to continue. Do not send external messages automatically.
