# Voice Agent

We’re building an AI receptionist you can talk to in a browser. The first demo will let you ask about opening hours, interrupt the answer and hear the corrected reply.

**Start here:** [AGENTS.md](AGENTS.md) contains the team rules, task list and progress. Open this repository in Codex and say **“Start my next task.”** If Codex asks who you are, reply with Dhananjay or Ranjeet.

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

Open [Voice Agent](http://127.0.0.1:3000). The page checks the API on load and when you select **Check again**. Stop FastAPI and retry to see **API offline**. Restart FastAPI and retry to see **API connected**. The Next.js server checks the fixed local endpoint on port 8000 with a 2.5 second timeout.

### Browser tests

With Chrome installed, stop the web development server and keep FastAPI running. From `apps/web`, run `npm.cmd run lint`, `npm.cmd run typecheck`, `npm.cmd run build` and `npm.cmd test`. Playwright starts the built site on port 41327, checks the real connection and simulates a failed request before retrying at phone and desktop widths.

To test with FastAPI stopped, run the following in the same directory.

```powershell
$env:EXPECT_OFFLINE = "1"
try { npm.cmd test } finally { Remove-Item Env:EXPECT_OFFLINE }
```
