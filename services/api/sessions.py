"""Private per-workspace test conversation records and live session totals."""

import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from assistant import Workspace, scoped_workspace

router = APIRouter()

SessionMode = Literal["test", "live"]
SessionReason = Literal["hangup", "silence", "time_limit", "provider_failure", "error"]
SessionOutcome = Literal["answered", "no_speech", "failed"]


class SessionEndRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: SessionReason
    outcome: SessionOutcome
    duration_ms: int = Field(ge=0, le=86_400_000)


class SessionRecord(BaseModel):
    id: str
    workspace: str
    mode: SessionMode
    reason: SessionReason
    outcome: SessionOutcome
    duration_ms: int
    assistant_version: int
    ended_at: int


class LiveTotals(BaseModel):
    total_sessions: int
    total_duration_ms: int
    answered_sessions: int
    failed_sessions: int


class SessionReview(BaseModel):
    workspace: str
    live_totals: LiveTotals
    test_sessions: list[SessionRecord]


def _database() -> sqlite3.Connection:
    return sqlite3.connect(
        os.getenv("ASSISTANT_DB") or Path(__file__).with_name("assistant.sqlite3")
    )


def _prepare_sessions(db: sqlite3.Connection) -> None:
    db.execute(
        """CREATE TABLE IF NOT EXISTS sessions (
            id TEXT PRIMARY KEY,
            workspace TEXT NOT NULL,
            room TEXT NOT NULL,
            caller TEXT NOT NULL,
            mode TEXT NOT NULL,
            status TEXT NOT NULL,
            assistant_version INTEGER NOT NULL,
            reason TEXT,
            outcome TEXT,
            duration_ms INTEGER,
            created_at INTEGER NOT NULL,
            ended_at INTEGER
        )"""
    )


def register_session(
    workspace: str,
    room: str,
    caller: str,
    *,
    mode: SessionMode = "test",
    assistant_version: int = 0,
) -> str:
    """Register one pending session scoped strictly to its authorized workspace."""
    session_id = f"sess-{uuid4().hex}"
    now = int(time.time())
    with closing(_database()) as db, db:
        _prepare_sessions(db)
        db.execute(
            """INSERT INTO sessions (
                id, workspace, room, caller, mode, status,
                assistant_version, created_at
            ) VALUES (?, ?, ?, ?, ?, 'pending', ?, ?)""",
            (session_id, workspace, room, caller, mode, assistant_version, now),
        )
    return session_id


def _row_to_record(row: tuple[object, ...]) -> SessionRecord:
    return SessionRecord.model_validate(
        {
            "id": row[0],
            "workspace": row[1],
            "mode": row[2],
            "reason": row[3],
            "outcome": row[4],
            "duration_ms": row[5],
            "assistant_version": row[6],
            "ended_at": row[7],
        }
    )


def complete_session(
    workspace: str,
    room: str,
    caller: str,
    *,
    reason: SessionReason,
    outcome: SessionOutcome,
    duration_ms: int,
) -> SessionRecord:
    """Server-side single reporting boundary bound to workspace, room, and caller."""
    now = int(time.time())
    with closing(_database()) as db, db:
        _prepare_sessions(db)
        row = db.execute(
            """SELECT id, status FROM sessions
               WHERE workspace=? AND room=? AND caller=?""",
            (workspace, room, caller),
        ).fetchone()
        if row is None:
            raise PermissionError("No active session for this identity")
        session_id = str(row[0])
        db.execute(
            """UPDATE sessions
               SET status='completed', reason=?, outcome=?, duration_ms=?, ended_at=?
               WHERE id=? AND workspace=? AND status='pending'""",
            (reason, outcome, duration_ms, now, session_id, workspace),
        )
        completed = db.execute(
            """SELECT id, workspace, mode, reason, outcome, duration_ms,
                      assistant_version, ended_at
               FROM sessions WHERE id=? AND workspace=? AND status='completed'""",
            (session_id, workspace),
        ).fetchone()
    if completed is None:
        raise PermissionError("Session record unavailable")
    return _row_to_record(completed)


def finish_session_by_id(
    workspace: str,
    session_id: str,
    *,
    reason: SessionReason,
    outcome: SessionOutcome,
    duration_ms: int,
) -> SessionRecord | None:
    """Idempotently finalize one authorized workspace session without duplicating records."""
    now = int(time.time())
    with closing(_database()) as db, db:
        _prepare_sessions(db)
        db.execute(
            """UPDATE sessions
               SET status='completed', reason=?, outcome=?, duration_ms=?, ended_at=?
               WHERE id=? AND workspace=? AND status='pending'""",
            (reason, outcome, duration_ms, now, session_id, workspace),
        )
        row = db.execute(
            """SELECT id, workspace, mode, reason, outcome, duration_ms,
                      assistant_version, ended_at
               FROM sessions WHERE id=? AND workspace=? AND status='completed'""",
            (session_id, workspace),
        ).fetchone()
    return _row_to_record(row) if row is not None else None


def record_live_session(
    workspace: str,
    *,
    reason: SessionReason,
    outcome: SessionOutcome,
    duration_ms: int,
    assistant_version: int = 0,
) -> SessionRecord:
    """Server-only helper to record a completed live call for totals verification."""
    room = f"live-{uuid4().hex}"
    caller = f"caller-{uuid4().hex}"
    register_session(
        workspace,
        room,
        caller,
        mode="live",
        assistant_version=assistant_version,
    )
    return complete_session(
        workspace,
        room,
        caller,
        reason=reason,
        outcome=outcome,
        duration_ms=duration_ms,
    )


def review_sessions(workspace: str) -> SessionReview:
    """Return live totals (excluding tests) and private test records for one workspace."""
    with closing(_database()) as db, db:
        _prepare_sessions(db)
        totals_row = db.execute(
            """SELECT COUNT(*),
                      COALESCE(SUM(duration_ms), 0),
                      COALESCE(SUM(CASE WHEN outcome='answered' THEN 1 ELSE 0 END), 0),
                      COALESCE(SUM(CASE WHEN outcome='failed' THEN 1 ELSE 0 END), 0)
               FROM sessions
               WHERE workspace=? AND mode='live' AND status='completed'""",
            (workspace,),
        ).fetchone()
        rows = db.execute(
            """SELECT id, workspace, mode, reason, outcome, duration_ms,
                      assistant_version, ended_at
               FROM sessions
               WHERE workspace=? AND mode='test' AND status='completed'
               ORDER BY ended_at DESC, rowid DESC
               LIMIT 50""",
            (workspace,),
        ).fetchall()
    totals = LiveTotals(
        total_sessions=int(totals_row[0]) if totals_row else 0,
        total_duration_ms=int(totals_row[1]) if totals_row else 0,
        answered_sessions=int(totals_row[2]) if totals_row else 0,
        failed_sessions=int(totals_row[3]) if totals_row else 0,
    )
    return SessionReview(
        workspace=workspace,
        live_totals=totals,
        test_sessions=[_row_to_record(row) for row in rows],
    )


@router.get("/sessions", responses={401: {}, 403: {}, 503: {}})
def list_sessions(workspace: Workspace, response: Response) -> SessionReview:
    response.headers["Cache-Control"] = "no-store"
    return review_sessions(workspace)


@router.get("/workspaces/{workspace}/sessions", responses={401: {}, 403: {}, 503: {}})
def list_workspace_sessions(
    workspace: str, authorized: Workspace, response: Response
) -> SessionReview:
    return list_sessions(scoped_workspace(authorized, workspace), response)


@router.post(
    "/workspaces/{workspace}/sessions/{session_id}/end",
    responses={401: {}, 403: {}, 404: {}, 503: {}},
)
def end_workspace_session(
    workspace: str,
    session_id: str,
    body: SessionEndRequest,
    authorized: Workspace,
    response: Response,
) -> SessionRecord:
    scoped = scoped_workspace(authorized, workspace)
    record = finish_session_by_id(
        scoped,
        session_id,
        reason=body.reason,
        outcome=body.outcome,
        duration_ms=body.duration_ms,
    )
    if record is None:
        raise HTTPException(404, "Session not found")
    response.headers["Cache-Control"] = "no-store"
    return record
