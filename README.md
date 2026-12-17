# Voice Agent

An invite-only browser receptionist for small businesses. Owners sign in,
save weekly opening hours, preview an answer without a microphone, and share
a short-lived caller link. Callers do not need an account and cannot see the
owner dashboard.

**Start here:** [Deploy the private pilot](docs/deploy.md) or use the
[local pilot guide](docs/saas-pilot.md). The sections below explain the
developer fixtures; they are not all required to start the packaged pilot.

## What the pilot does

- A responsive owner dashboard and a focused browser call page, with private
  workspace controls and sortable test-call history.
- Approved weekly hours, saved-hours preview, and per-business call limits.
- Keyless mock calls for setup. Live speech uses Deepgram and Gemini only when
  explicitly configured. It answers approved hours questions in Hindi and
  Indian English; it does not take bookings or make outbound calls.
- PostgreSQL support for staging, plus a read-only SQLite importer and a local
  SQLite demo. The app stores call metadata, not raw audio or transcripts.

Before admitting real callers, verify the hosted browser flow with a real
microphone on a phone outside the deployment network. Telephone numbers,
customer subscriptions, and billing are not included.

For team ownership and historical fixture checks, see [AGENTS.md](AGENTS.md).

## Assistant settings and streamed preview

Use the local API and web setup below. Before starting Uvicorn, set `DEMO_ACCESS_CODE` to a random ASCII value of at least 32 characters. In PowerShell use `$env:DEMO_ACCESS_CODE = Read-Host "Local demo access code" -MaskInput`. In Bash use `read -rsp 'Local demo access code: ' DEMO_ACCESS_CODE && export DEMO_ACCESS_CODE`. No LiveKit or model credentials are needed for preview.

1. Enter that code in **Local access code**, open **Assistant settings** and select **Load settings**.
2. Edit the greeting (up to 300 characters) and instructions (up to 2,000). Select **Save changes**. Reload and load settings again to verify persistence.
3. Select **Preview reply**. The greeting appears first, followed by a scripted reply about Sunday hours. The script does not interpret instructions. Changing the access code clears the editor.

FastAPI stores the current version for the single demo workspace in `services/api/assistant.sqlite3`. Set `ASSISTANT_DB` to choose another local path. Keep this file private. Use synthetic settings only. Changing the access code rotates access to the same workspace. Each room grant includes its starting greeting and version. Instructions stay out of room tokens and grants.

Each grant also stores a server-side copy of the greeting, instructions and version for that room. The local worker can retrieve it with `room_assistant(workspace, room, caller)` from `services/api/assistant.py` using the trusted workspace and dispatched identities. Use the same local database path as the API. The lookup rejects mismatched identities and expires after 120 seconds. The worker reads it during startup and retains the snapshot in memory. Issuing a new grant removes expired copies for that workspace. Never fall back to the latest settings if lookup fails. The scripted demo still does not interpret instructions.

For the browser test, start the API with a disposable database path and a temporary access code. Set `R3_TEST_CODE` in the web test terminal to that same code. Run `npm run build` and `npm test -- tests/assistant.spec.ts` from `apps/web`. This test replaces the settings in the test workspace.

## Browser reply playback

After the microphone connects, **Listening** changes to **Assistant speaking** when the agent track carries sound. This includes test tones. Short gaps under 280 ms keep the speaking indicator steady. Stop clears the player and releases the microphone. Only agent audio is played. The meter reads samples in memory and has no speaker output.

### Two-turn local playback check

Use a fresh, dedicated LiveKit server on loopback for each run. The one-shot fixture refuses to join a server with an existing room, including a room left over from a previous run. Install the API requirements and `livekit==1.2.1` in a Python environment. Build the web app with `npm ci` and `npm run build` in `apps/web`. The following Bash commands use that environment from the repository root with `livekit-server` on PATH. Run in a fresh subshell.

```bash
(
set -e
export LIVEKIT_API_KEY=r4local
export LIVEKIT_API_SECRET=$(python -c 'import secrets; print(secrets.token_hex(32))')
export DEMO_ACCESS_CODE=$(python -c 'import secrets; print(secrets.token_hex(20))')
LIVEKIT_KEYS="r4local: $LIVEKIT_API_SECRET" livekit-server --bind 127.0.0.1 --node-ip 127.0.0.1 &
server=$!
python -m uvicorn main:app --app-dir services/api --host 127.0.0.1 --port 8000 --no-access-log &
api_pid=$!
trap 'kill "$server" "$api_pid" 2>/dev/null || true' EXIT
sleep 2
python apps/web/tests/two_tones.py &
fixture=$!
unset LIVEKIT_API_SECRET LIVEKIT_API_KEY
sleep 2
kill -0 "$fixture" "$server" "$api_pid"
(cd apps/web && R4_TEST_CODE="$DEMO_ACCESS_CODE" npm test -- tests/playback.spec.ts)
wait "$fixture"
)
```

The simulated agent cannot subscribe to the microphone. It sends 600 Hz and 1,000 Hz tones on one track. Chrome uses a silent Web Audio microphone and muted speakers. The test checks both frequencies, a single playback start, two speaking intervals and cleanup. A separate check reattaches the same track and delivers a late playback failure from its previous attachment. These checks do not verify speech synthesis or physical speakers.

## Browser microphone, test tone and demo transcript

Use PowerShell, Python 3.11, Node.js 24, Chrome and [LiveKit Server](https://docs.livekit.io/transport/self-hosting/local/) 1.14.0. Run this local demo in place of the standalone API below. Use a fresh shell at the repository root with ports 7880 and 8000 free. Choose a random 32-character or longer ASCII access code in your password manager. Use it only for this demo.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r services/api/requirements.txt -r services/voice-engine/requirements.txt
$env:DEMO_ACCESS_CODE = Read-Host "Local demo access code" -MaskInput
$env:LIVEKIT_API_KEY = "locald1"
$env:LIVEKIT_API_SECRET = [guid]::NewGuid().ToString("N")
$env:LIVEKIT_KEYS = "locald1: " + $env:LIVEKIT_API_SECRET
$binary = if (Test-Path .\.venv\server\livekit-server.exe) { ".\.venv\server\livekit-server.exe" } else { "livekit-server" }
$server = Start-Process $binary -ArgumentList '--bind 127.0.0.1 --node-ip 127.0.0.1' -WindowStyle Hidden -PassThru
try {
    Start-Sleep -Seconds 1
    if ($server.HasExited) { throw "Local LiveKit failed to start" }
    .\.venv\Scripts\python.exe services/voice-engine/local_demo.py
} finally {
    if (!$server.HasExited) { Stop-Process -InputObject $server }
    Remove-Item Env:LIVEKIT_KEYS, Env:LIVEKIT_API_SECRET, Env:LIVEKIT_API_KEY, Env:DEMO_ACCESS_CODE
}
```

Use PowerShell 7.1 or newer for masked input. Wait for the worker and API to start. In a second terminal follow **Local web page** below. Enter the same code in the page, lower your speaker volume, select **Start** and grant microphone access. If blocked, allow microphone access for this site in browser settings and select **Start** again.

After the one-second tone, speak for a few seconds and pause. Silero detects speech locally. A loopback test server supplies scripted text for each detected turn. The panel updates a partial line in place and finishes with “When do you open on Sunday?” regardless of what you say. No paid transcription runs. Select **Stop** to release the microphone, end playback and clear the transcript. The browser allows 45 seconds for permission and startup, and uses a 135-second connected-call watchdog. The dialogue worker normally ends the call first at its 120-second job limit. Use Ctrl+C in both terminals to shut down.

This loopback demo has one workspace. Its access code authorizes a fresh room with a 60-second join token and microphone-only publishing. The signing secret stays on the server. Keep the service local. A shared or deployed version needs user sign-in and organization membership checks.

For a synthetic microphone test, stop the web dev server, leave the demo running and run these commands from `apps/web` in the second terminal. Chrome uses fake audio devices. The tests cover invalid credentials, tone frequency, microphone release, denied permission and duplicate transcript updates. The full speech test requires Windows with a local English speech voice and `pwsh.exe` on PATH.

```powershell
npm.cmd run build
$env:DEMO_ACCESS_CODE = Read-Host "Local demo access code" -MaskInput
try { npm.cmd test } finally { Remove-Item Env:DEMO_ACCESS_CODE }
```

After API contract changes, run `npm.cmd run generate` from `apps/web` with FastAPI running to refresh the OpenAPI types in `packages/api-client`.

## Local API

In PowerShell from the repository root, use Python 3.11 to create a dedicated environment.

```powershell
Set-Location services/api
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m unittest -v
.\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000 --no-access-log
```

[GET /health](http://127.0.0.1:8000/health) returns `{"status":"ok"}`. It checks the API process only. No database, provider keys or microphone are needed. Stop the server with Ctrl+C.

## Local web page

Leave FastAPI running. Open a second PowerShell terminal at the repository root with Node.js 24 and npm installed.

```powershell
Set-Location apps/web
npm.cmd ci
npm.cmd run dev
```

Open [Voice Agent](http://127.0.0.1:3000). The page checks the API on load and when you select **Check again**. Stop FastAPI and retry to see **API offline**. Restart FastAPI and retry to see **API connected**. By default the Next.js server checks the local endpoint on port 8000 with a 2.5 second timeout.

### Browser tests

With Chrome installed, stop the web development server and keep FastAPI running. From `apps/web`, run `npm.cmd run lint`, `npm.cmd run typecheck`, `npm.cmd run build` and `npm.cmd test`. Playwright starts the built site on port 41327, checks the real connection and simulates a failed request before retrying at phone and desktop widths.

To test with FastAPI stopped, run the following in the same directory.

```powershell
$env:EXPECT_OFFLINE = "1"
try { npm.cmd test } finally { Remove-Item Env:EXPECT_OFFLINE }
```

## Private staging

See [the staging checklist](docs/saas-pilot.md). Do not expose this demo as a public SaaS.

## Offline audio replay

From the repository root, run the tests with Python 3.11 using only the standard library.

```sh
python -m unittest discover -s services/voice-engine -v
```

The test sends a tone, silence and a second tone to an in-memory receiver in 20 ms frames. It runs without network access, credentials, a microphone or speakers. Expect four tests and an `OK` result.

## Offline speech and transcription check

From the repository root in Windows PowerShell with a local English speech voice and Python 3.11, run the following. Skip environment creation if the root environment already exists.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r services/voice-engine/requirements.txt
.\services\voice-engine\check_transcription.ps1
```

Expect four passing checks. Windows synthesizes speech in memory. The real [Silero detector](https://docs.livekit.io/agents/logic/turns/vad/) identifies turns, and LiveKit's [Deepgram plugin](https://docs.livekit.io/agents/models/stt/deepgram/) sends speech to a local WebSocket test server. It returns scripted partial and final results. The checks cover silence, two turns, a LiveKit audio track and cancellation. They need no microphone, running LiveKit server or provider account.

The adapter in `services/voice-engine/transcription.py` accepts a microphone track or 16 kHz mono PCM frames. Its callback receives a turn number, text and a final flag. Replace partial text until a segment is final, then retain that segment. A [final segment](https://developers.deepgram.com/docs/understand-endpointing-interim-results) can arrive before Silero ends the turn.

The demo worker sends reliable LiveKit packets on `demo.transcript.v1` only to the authorized caller. Segment numbers advance after each final and revision numbers increase across the session. The browser accepts only agent messages and ignores stale or repeated updates. No transcript history is stored.

The English Nova-3 configuration is unverified against the paid service. Review [Deepgram pricing](https://deepgram.com/pricing) and get approval before a live test. Keep credentials server-side and never log transcripts or audio.

## Offline Gemini Flash reply check

After installing the voice engine requirements into the root Python 3.11 environment, run these commands from the repository root.

```powershell
.\.venv\Scripts\python.exe services/voice-engine/check_replies.py -v
.\services\voice-engine\check_transcription.ps1
```

The first command exercises the [Google Gen AI SDK](https://googleapis.github.io/python-genai/) with an in-memory HTTP transport. The simulated provider answers a follow-up about Sunday only when the SDK sends the prior Saturday question and answer. Other tests cover cancellation, session isolation, incomplete replies, rejected requests and blank input.

The second command queues one synthetic clip in LiveKit so that Python scheduling delays cannot insert gaps between speech frames. Silero detects the turn, the local Deepgram fixture supplies partial and final text, and the simulated Gemini endpoint receives one completed question. Neither command requires a provider key.

Run `ruff check services` from the repository root. The Ruff configuration treats `services/api` as an import root. Git checks out web TypeScript and CSS with LF line endings for `npm.cmd run lint`. If an existing Windows checkout still has CRLF files, save those files with LF before running Biome.

Use a separate `Conversation` for each authorized session. `run_dialogue` in `services/voice-engine/dialogue.py` forwards transcript updates immediately and streams reply text after the turn closes. The adapter keeps up to eight completed question and answer pairs in memory. Failed or cancelled turns do not enter the history.

The demo worker currently sends transcripts only. The browser can render agent reply snapshots on the proposed `demo.reply.v1` topic using the existing caption fields and independent revision numbers. Coordinate the topic and server-side instructions handoff with the voice worker before live integration. Live model behavior, latency and costs are unverified. Check [Gemini pricing](https://ai.google.dev/gemini-api/docs/pricing) and obtain approval before a paid test.

## Offline spoken replies (D4)

From the repository root with the voice dependencies installed and an English Windows speech voice available, run

```powershell
.\services\voice-engine\check_synthesis.ps1
```

The check uses Windows speech in memory for two distinct replies. A loopback server simulates the [Deepgram Speak endpoint](https://developers.deepgram.com/reference/text-to-speech/speak-request). It splits samples across HTTP chunks and waits for the first audio submission before sending the rest. The test verifies both replies on a local LiveKit track. No speaker, API key or paid request is needed.

For R4, publish one reply track per authorized room from a dedicated `rtc.AudioSource(16000, 1)`. Pass the session's `Speaker` to `run_dialogue` using the `speaker` keyword. The caller owns the HTTP session, source and track cleanup. Text streams immediately. Each completed answer triggers one synthesis request, and audio plays as it arrives. Without a speaker the existing text path stays active. Browser playback of replies is pending R4.

The adapter requests [Aura-2 Thalia in US English](https://developers.deepgram.com/docs/tts-models) with [headerless linear16 audio](https://developers.deepgram.com/docs/tts-media-output-settings) and model improvement opt-out. Verify [character pricing](https://deepgram.com/pricing) including opt-out terms and obtain explicit approval before testing live synthesis.

## Voice interruptions and silence (D5)

When Silero detects speech, `run_dialogue` cancels the current reply before the corrected transcript arrives. The speaker clears queued LiveKit audio on cancellation. Only the next completed question starts a new reply. Set `silence_seconds` to change the default 30-second idle limit. The timer pauses during detected caller speech, transcript finalization, generation and playout. On timeout the dialogue returns and releases its listener. The room owner remains responsible for disconnecting and closing the session resources.

Run the following in the same Windows environment as D4.

```powershell
.\.venv\Scripts\python.exe services/voice-engine/check_replies.py -v
.\services\voice-engine\check_transcription.ps1
.\services\voice-engine\check_synthesis.ps1
```

The offline tests check Silero events separately from simulated interruptions. One mock delays the Saturday audio until after playback is cancelled. Only the Sunday clip should reach the source after cancellation. R5 still needs to verify browser playback stops and reconnecting starts a clean session.

## Browser interruption, reset and reconnect (R5)

When an interruption arrives during assistant playback (`TrackMuted`, an interrupt packet on `demo.control.v1` or `demo.reply.v1`, or a new caller segment on `demo.transcript.v1` while speaking), the browser immediately pauses and detaches the `<audio>` element, clears unfinished reply captions, and drops back to **Listening** so stale audio stays stopped until a new reply (`demo.reply.v1`, `TrackUnmuted`, or a new `TrackSubscribed`) resumes playback.

Select **Reset** during an active session (or after a session stops) to clear the transcript, greeting, and reply history, release the microphone, close playback, and disconnect cleanly so **Start** opens a fresh session.

With a fresh empty local LiveKit server and FastAPI running (as in the R4 check above), run the R5 fixture and browser test from the repository root:

```bash
python apps/web/tests/interrupt_tones.py &
(cd apps/web && R5_TEST_CODE="$DEMO_ACCESS_CODE" npm test -- tests/reset.spec.ts)
```

## Approved opening hours (D6)

Run `.\.venv\Scripts\python.exe services/voice-engine/check_hours.py -v` from the project root with the voice dependencies installed. The offline check asks two assistants about Saturday, then corrects the question to Sunday. One business is closed on Sunday. The other opens from 11 am to 4 pm.

For R6, the backend must authorize the session and fetch the approved schedule for that organization, assistant and published version. Use the trusted session scope and the separately scoped schedule to construct `HoursConversation` in `services/voice-engine/business_hours.py`. Pass it as the conversation to `run_dialogue`. A mismatch fails before answering. Each session keeps its original schedule even when the source data changes. Never take the scope or hours from caller speech.

The hours responder supports common English weekday questions (including shorthand like `Hours Sunday?`, plural/possessive weekday forms, curly apostrophes and polite phrasing) and a single opening interval per day in local business time. Use lowercase weekday keys and `None` for confirmed closures. Omit unknown days. Missing facts, ambiguous questions and unsupported requests prompt clarification without inventing business information. This mode uses the approved schedule directly without contacting Gemini. The browser demo still uses its original fixtures. Workspace storage and the joint browser test remain pending.

## Workspace business hours (R6)

To run with separate businesses (`business-a` and `business-b`), set `WORKSPACE_ACCESS_CODES` to a JSON object mapping each workspace ID to its own random ASCII code of at least 32 characters alongside `ASSISTANT_DB` before starting FastAPI.

- Endpoints `/workspaces/{workspace}/hours`, `/workspaces/{workspace}/assistant`, `/workspaces/{workspace}/assistant/preview`, and `/workspaces/{workspace}/room-grants` authorize the bearer token to its single server-side workspace and return `403` when accessing another workspace.
- Each room grant snapshots and pins that workspace's approved schedule in `room_hours` alongside `room_assistants`; the voice worker can read it via `room_hours(workspace, room, caller)` in `services/api/assistant.py`.
- In the browser, choose the workspace under **Workspace**, enter its access code, and open **Business hours** to load and save `Unset`, `Open` (`HH:MM`–`HH:MM`), or `Closed` per weekday.
- For the two-business browser check, start FastAPI with `WORKSPACE_ACCESS_CODES` for `business-a` and `business-b`, set `R6_TEST_CODE_A` and `R6_TEST_CODE_B` in `apps/web`, and run `npm test -- tests/hours.spec.ts`.

## Reviewing test conversations (R7)

Each room grant registers a `test`-mode session bound to its authorized workspace, room, and caller.

- Completing a session via `complete_session(workspace, room, caller, ...)` in `services/api/sessions.py` or `POST /workspaces/{workspace}/sessions/{session_id}/end` records duration, end reason (`hangup`, `silence`, `time_limit`, `provider_failure`, `error`), and outcome (`answered`, `no_speech`, `failed`) once without caller identity, transcripts, instructions, or provider error details.
- `GET /workspaces/{workspace}/sessions` returns private test records for that workspace only (`403` across workspaces) alongside `live_totals` aggregated strictly from `mode='live'` sessions so test conversations never alter live totals.
- In the browser, open **Test conversations** and select **Load records** (or run `R7_TEST_CODE_A=... R7_TEST_CODE_B=... npm test -- tests/sessions.spec.ts`).
- Loading history and creating test calls expire only abandoned test sessions. A pending live call stays out of the totals until its final report arrives. Worker and browser reports accept durations from 0 to 86,400,000 milliseconds.
- Refreshing clears the previous list and CSV export until the server confirms access. The browser rejects records from another workspace or from a live call.
- To exercise duplicate completion and private history in Chrome, use a fresh, disposable SQLite database with two workspace codes and local LiveKit signing keys. Set `R7_DISPOSABLE_DB=1` alongside both R7 test codes before running the browser check. This test creates and ends two synthetic sessions without connecting to an audio server.

## Session completion (D7)

Run `.\.venv\Scripts\python.exe services/voice-engine/check_session_end.py -v` from the repository root. Run the local LiveKit check below to verify the worker leaves the room after hangup.

The demo worker reports a single shutdown reason and elapsed milliseconds to its own LiveKit job after the room tasks and listeners are released. The 120-second dialogue worker cap includes room setup. The standalone dialogue accepts an optional synchronous `on_end` callback for the owning session. The callback receives a frozen `SessionEnd` with a monotonic duration and one of `hangup`, `silence`, `time_limit`, `provider_failure` or `error`. A failing `on_end` callback (`Exception` or `asyncio.CancelledError`) during error or cancellation unwinding is suppressed so it cannot hide the original provider exception or cancellation, while unrelated system exceptions still propagate. An interruption cancels one reply without ending the session. Caller-owned clients, tracks and sources still need to be closed by their owner.

For R7, use one reporting boundary per session. Bind the callback to the backend-authorized workspace and session, and keep test records separate from live totals. The event contains no identity, transcript, instructions or provider error text. This local check does not persist records or verify the two-workspace browser flow.

## Mock browser voice integration (D8)

Run `.\.venv\Scripts\python.exe services/voice-engine/check_voice_integration.py -v` for offline checks, and `.\services\voice-engine\check_browser_voice.ps1` (after building `apps/web`) for the Chrome synthetic-microphone check.

`services/voice-engine/bridge.py` connects the authorized LiveKit microphone to `run_dialogue`, performs a fail-closed `room_assistant` lookup via `ASSISTANT_DB`, publishes `demo.transcript.v1` and `demo.reply.v1` snapshots with independent monotonic revisions (dropping queued stale output from interrupted turns), streams mock synthesized speech over one `assistant-reply` track using an explicit loopback TTS endpoint, and emits one authoritative `SessionEnd` after cleanup. The mock demo uses a 10-second silence timeout while preserving the 30-second `run_dialogue` default.

`services/voice-engine/local_voice_demo.py` registers under `agent_name="local-tone"` to stay compatible with the existing API without modifying it. Do not run `local_demo.py` and `local_voice_demo.py` simultaneously against the same LiveKit server. Mock mode uses dummy `"offline"` credentials and loopback/in-memory transports only.

## Optional Deepgram recognition (D9)

The default runner and automated tests use scripted recognition even if a key is set. Live recognition sends detected speech to [Deepgram Nova-3](https://developers.deepgram.com/reference/speech-to-text/listen-streaming) in US English with 16 kHz mono PCM, interim results and model improvement opt-out. Check [pricing](https://deepgram.com/pricing) and opt-out terms before approving any billable run. Use a dedicated loopback server, synthetic business data and a fresh access code. Keep keys out of browser fields, shell history and source files.

**One synthetic check.** With separate approval for this check, run the following from the repository root in PowerShell 7. It uses the current process key or asks for it at a masked prompt. A prompted key is removed on exit. The check sends a single Windows-generated Sunday question, verifies the final transcript against a closed Sunday schedule, and prints only the result. No microphone is used.

```powershell
.\services\voice-engine\check_deepgram.ps1 -Live
```

**Browser use needs separate approval.** Follow the local microphone setup above with a disposable `ASSISTANT_DB`. In the worker terminal set `$env:VOICE_MODE = "hours"` and `$env:DEEPGRAM_API_KEY = Read-Host "Deepgram key" -MaskInput`. Replace the `local_demo.py` invocation inside the server startup block with the command below. Run only one worker. Clear the key from that shell after stopping it.

```powershell
.\.venv\Scripts\python.exe services/voice-engine/local_voice_demo.py --deepgram-stt
```

Every authorized session on this worker uses billable recognition. Save the workspace hours before Start. Ask about a weekday other than Saturday or Sunday to distinguish the real transcript from scripted turns. The worker uses the room's pinned schedule, shows the answer as text and plays a local tone. No live language model or speech synthesis is enabled. Missing credentials or incompatible instructions mode prevent startup. Restart without the flag to return to mock recognition.

## Conversational business hours (D10)

Run `.\.venv\Scripts\python.exe services/voice-engine/check_gemini_hours.py` from the repository root for offline tests. They use an in-memory transport and fake credentials.

For an approved live browser test, use the D9 setup above with one worker and both keys in its terminal. Replace the D9 worker command with the following. Set `local` only when the computer clock matches the business time zone for every demo workspace. A supported IANA zone also works when zone data is installed. Without this setting, the agent asks for a weekday when it hears “today” or “tomorrow”.

```powershell
if (-not $env:GEMINI_API_KEY) { $env:GEMINI_API_KEY = Read-Host "Gemini key" -MaskInput }
$env:VOICE_BUSINESS_TIMEZONE = "local"
.\.venv\Scripts\python.exe services/voice-engine/local_voice_demo.py --deepgram-stt --gemini-hours
```

Every session uses billable Deepgram recognition. Familiar hours questions and common follow-ups resolve locally. For other phrasing, the worker can send the latest caller text and previous weekday to [Gemini 3.1 Flash-Lite](https://ai.google.dev/gemini-api/docs/models/gemini-3.1-flash-lite). Use synthetic questions only. Check [Gemini pricing](https://ai.google.dev/gemini-api/docs/pricing#gemini-3.1-flash-lite) before use. The model selects an intent. The worker supplies hours from the schedule saved before Start. It waits up to six seconds for classification and falls back to local rules without retrying.

Try “Could I drop by your clinic on Sunday during regular opening hours?” followed by “When do you close?” and “What about Saturday?” Verify the text against the saved schedule. Audio is still a tone. Booking appointments and confirming holiday exceptions are outside this mode. Stop the worker and clear the demo keys and time zone from the terminal after testing.

## Hindi and Indian English spoken replies (D11)

On Windows, `services/voice-engine/start_hours_demo.ps1` starts the local bilingual demo after the Python environment, LiveKit executable and web production build are installed. Run it from PowerShell. It asks for the Deepgram key once and saves it encrypted for the current Windows account under `LOCALAPPDATA/VoiceAgent/deepgram.dpapi`. Use `-UpdateKey` to replace it. Gemini uses the shell's `GEMINI_API_KEY` or a masked prompt. The launcher opens a temporary workspace with sample hours and displays a fresh browser access code. Keep its terminal open until testing finishes. Provider usage can incur charges after Start. The browser uses the microphone you select. The key file and temporary database stay outside Git.

For an approved browser test, follow the D10 setup and add `--bilingual` to the worker command. Use one worker only.

```powershell
.\.venv\Scripts\python.exe services/voice-engine/local_voice_demo.py --deepgram-stt --gemini-hours --bilingual
```

This sends detected speech to [Nova-3 multilingual](https://developers.deepgram.com/docs/models-languages-overview) with Hindi and English hints. The agent waits for a 750 ms pause to finish a turn. It can send the current question and previous weekday to Gemini. The worker sends completed replies with schedule information to [Flux TTS](https://developers.deepgram.com/docs/flux-tts/quickstart) over HTTPS for 16 kHz mono playback. All three services can incur charges. Review [Deepgram pricing](https://deepgram.com/pricing) before starting. Use synthetic hours and questions.

Save Sunday hours and try “क्या आप रविवार को खुले हैं?” followed by “When do you close?” and “और शनिवार को?” Hindi script and common Romanized Hindi phrases select Anjali. English selects Priya. Mixed-language detection is approximate. The agent asks for a weekday when it hears “कल” because the direction is ambiguous. Day and time values always come from the session's approved schedule. A test marked `no_speech` means no reply finished playback, even if some speech was detected. Inspect transcript and reply captions before Stop clears them.

Wait for **Listening** before speaking. The meter shows local input volume only. If it stays flat, check the microphone name and browser input selection. The bilingual worker waits up to 22 seconds of idle time. The browser allows up to 45 seconds for setup, then a 135-second browser watchdog. The dialogue worker normally ends the call first at its 120-second job limit.

For short English greetings, select **English (India)** under **Spoken language** before Start. Hindi-only recognition is available as **हिन्दी (Hindi)**. Use the automatic choice for mixed speech. The preference is fixed for the call and can be changed after Stop. Draft captions may change while recognition is in progress. Recognition waits 400 ms between fragments in bilingual mode, and the worker ends the turn after 750 ms of silence.

## Integrated two-workspace flow and shared contracts

To test the integrated R5–R7 + D8 two-workspace voice flow locally (using a disposable `ASSISTANT_DB`, loopback FastAPI + Next.js + LiveKit, synthetic Chrome speech and mock TTS/LLM), run `.\services\voice-engine\check_two_businesses.ps1` after building `apps/web`. Shared contract decisions on `feature/voice-integration` for Ranjeet's review:

- **Worker session ownership (C1):** In `services/api/sessions.py`, `claim_session(workspace, room, caller)` atomically and idempotently claims a pending session (`worker_claimed`, `claimed_at`), `complete_session` records `completed_by` and overwrites competing browser reports once worker-claimed, `_expire_abandoned_test_sessions` cleans stale pending test claims after `ABANDONED_SESSION_TTL = 180`, and `POST /workspaces/{workspace}/sessions/{session_id}/end` is restricted to `mode='test'` while returning HTTP `409 Conflict` (`SessionOwnedError`) if called while the worker owns an active pending session. Regenerated `packages/api-client/schema.d.ts` reflects the `409` response.
- **Independent pinned versions and approved hours mode (C2):** `assistant` and `business_hours` maintain independent monotonic version counters pinned separately per `(workspace, room, caller)` and validated under a trusted `"reception"` assistant identity. `VOICE_MODE` defaults to `"hours"` (using `HoursConversation` from pinned `room_hours`, returning clarification on missing/empty schedules without inventing hours); `VOICE_MODE="instructions"` preserves D8's explicit instruction mock demo.
- **Segment-scoped interruption control and playout-gated outcome (C3):** On speech onset, the worker emits `{"type": "interrupt", "segment": N}` on `demo.control.v1`, and emits `{"type": "answered", "segment": N}` only after `answer_turn` completes `Speaker.speak()` playout without cancellation. In `apps/web/app/audio-check.tsx` and `playback.ts`, late `demo.reply.v1` packets or `resume` events from cancelled segments (`segment < minReplySegment`, including higher `revision` values or interruptions before the first reply packet) are rejected, a silent unmounted audio drain keeps WebRTC frames from buffering during `interrupt()` until `resume()`, and browser `outcome: "answered"` requires a valid `demo.control.v1` `"answered"` event after playout completion (never test tones or `final: true` text alone).
- **Trusted workspace lookup and Next.js forwarding (C4):** Dispatch keeps `RoomAgentDispatch(agent_name="local-tone", metadata=caller)` while `services/api/assistant.py` resolves the workspace server-side via fail-closed `room_workspace(room, caller)`. `apps/web/next.config.ts` forwards `/hours`, `/sessions`, and `/workspaces/:workspace/*` directly to FastAPI.

## Local LiveKit check

Use Python 3.11 and a dedicated [local LiveKit server](https://docs.livekit.io/transport/self-hosting/local/) (tested with Windows x64 server 1.14.0). In PowerShell, run these commands from the repository root with your virtual environment active and `livekit-server` on PATH.

```powershell
python -m pip install -r services/voice-engine/requirements.txt
$env:LIVEKIT_API_KEY = "locald1"
$env:LIVEKIT_API_SECRET = [guid]::NewGuid().ToString("N")
$env:LIVEKIT_KEYS = "locald1: " + $env:LIVEKIT_API_SECRET
$server = Start-Process livekit-server -ArgumentList '--bind 127.0.0.1 --node-ip 127.0.0.1' -WindowStyle Hidden -PassThru
try {
    Start-Sleep -Seconds 1
    if ($server.HasExited) { throw "Local server failed to start" }
    python services/voice-engine/check_livekit.py
} finally {
    if (!$server.HasExited) { Stop-Process -InputObject $server }
}
```

Use a fresh shell and close it afterward to discard the temporary credentials. The check registers a named worker, dispatches it into a unique room and publishes a synthetic 400 Hz microphone track. It verifies the 1 kHz reply and waits for the worker job to end after hangup. No physical audio device or cloud account is needed. The authorized browser test remains a separate D1/R1 checkpoint.
