# Voice Agent · New chat handover

**Open the folder named `dhananjay-voice-agent` in your coding assistant.** Its Git remote should be [dhananjay-wagh/voice-agent](https://github.com/dhananjay-wagh/voice-agent). The parent folder and the sibling `voice-agent` checkout contain earlier projects. Leave them untouched.

## Paste this into the next chat

> I’m Dhananjay. Read HANDOVER.md, AGENTS.md and README.md in this checkout. Check the Git remote, branch and local changes first. Explain the next step in plain English. If the repository still has no commits, help me prepare the initial local commit on develop before branching. Then start my next eligible task from AGENTS.md. Use offline tests and report what passed, what failed and what comes next. Do not push or merge.

## Where we left off on 14 December 2026

We chose a fresh start. The local `develop` branch had no commits. The only files were `.gitignore`, `README.md`, `AGENTS.md` and this handover. Nothing had been pushed. Ranjeet will need the initial files shared through Git before he can use them in his own clone.

The [team guide and task board](AGENTS.md#progress) is the only place to update progress. All 16 tasks were TODO at handover. No application code or running dashboard belongs to this new repository. Confirm the current state before acting on this snapshot.

## What we agreed to build

Start with a simple browser conversation. LiveKit carries audio, Silero detects speech, Deepgram converts speech to text, Gemini Flash generates the answer and Deepgram converts it back to speech. Phone numbers, billing and polished UI can wait.

The demo should let a caller interrupt a Saturday-hours answer to ask about Sunday. Two businesses with different hours must each get the right answer and see only their own test record.

## First parallel tasks

- **Dhananjay · D0** — Build a Python test in `services/voice-engine/` that replays synthetic audio in order and exits cleanly without credentials.
- **Ranjeet · R0** — Start a minimal Next.js page and FastAPI service. Show whether the API is reachable and document how to run both locally.

This clone already identifies Dhananjay. Ranjeet can set his name in his own clone using the [one-time setup](AGENTS.md#start-work). Completion notices appear in the active chat. Neither developer receives automatic messages from the other’s computer.
