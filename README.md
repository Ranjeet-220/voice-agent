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
