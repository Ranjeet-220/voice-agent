"""Private per-workspace test conversation records and live session totals."""

import os
import time
from contextlib import closing
from dataclasses import dataclass
from typing import Literal, Self
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from assistant import Workspace, scoped_workspace
from database import Connection, connect, connection_scope

router = APIRouter()

ABANDONED_SESSION_TTL = 180
PILOT_START_LEASE_SECONDS = 120
SessionMode = Literal["test", "live"]
SessionReason = Literal["hangup", "silence", "time_limit", "provider_failure", "error"]
SessionOutcome = Literal["answered", "no_speech", "failed"]


@dataclass(frozen=True, slots=True)
class PilotLimits:
    active_calls: int
    grants_per_minute: int
    grants_per_day: int

    @classmethod
    def configured(cls) -> Self:
        return cls(
            active_calls=_limit("VOICE_PILOT_MAX_ACTIVE_CALLS", 2, 10),
            grants_per_minute=_limit("VOICE_PILOT_MAX_GRANTS_PER_MINUTE", 6, 30),
            grants_per_day=_limit("VOICE_PILOT_MAX_GRANTS_PER_DAY", 30, 500),
        )


def _limit(name: str, default: int, maximum: int) -> int:
    value = os.getenv(name, str(default))
    if not value.isascii() or not value.isdecimal() or len(value) > 3:
        raise HTTPException(503, "Call limits are not configured")
    parsed = int(value)
    if not 1 <= parsed <= maximum:
        raise HTTPException(503, "Call limits are not configured")
    return parsed


class SessionOwnedError(Exception):
    """Raised when a browser tries to finalize a worker-owned active session."""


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


def _prepare_sessions(db: Connection) -> None:
    if db.dialect != "sqlite":
        return
    db.execute(
        """CREATE TABLE IF NOT EXISTS sessions (
            id TEXT PRIMARY KEY,
            workspace TEXT NOT NULL,
            room TEXT NOT NULL,
            caller TEXT NOT NULL,
            mode TEXT NOT NULL,
            status TEXT NOT NULL,
            assistant_version INTEGER NOT NULL,
            worker_claimed INTEGER NOT NULL DEFAULT 0,
            claimed_at INTEGER,
            completed_by TEXT,
            reason TEXT,
            outcome TEXT,
            duration_ms INTEGER,
            created_at INTEGER NOT NULL,
            ended_at INTEGER,
            pilot_admitted INTEGER NOT NULL DEFAULT 0 CHECK(pilot_admitted IN (0,1))
        )"""
    )
    columns = {
        str(row[1]) for row in db.execute("PRAGMA table_info(sessions)").fetchall()
    }
    if "worker_claimed" not in columns:
        db.execute(
            "ALTER TABLE sessions ADD COLUMN worker_claimed INTEGER NOT NULL DEFAULT 0"
        )
    if "claimed_at" not in columns:
        db.execute("ALTER TABLE sessions ADD COLUMN claimed_at INTEGER")
    if "completed_by" not in columns:
        db.execute("ALTER TABLE sessions ADD COLUMN completed_by TEXT")
    if "pilot_admitted" not in columns:
        db.execute(
            """ALTER TABLE sessions ADD COLUMN pilot_admitted INTEGER
               NOT NULL DEFAULT 0 CHECK(pilot_admitted IN (0,1))"""
        )
    db.execute(
        """CREATE INDEX IF NOT EXISTS sessions_pilot_grants
           ON sessions (workspace, created_at DESC) WHERE pilot_admitted=1"""
    )
    db.execute(
        """CREATE INDEX IF NOT EXISTS sessions_pilot_pending
           ON sessions (workspace) WHERE pilot_admitted=1 AND status='pending'"""
    )


def _expire_abandoned_test_sessions(
    db: Connection, workspace: str, now: int, *, session_id: str | None = None
) -> None:
    db.execute(
        """UPDATE sessions
           SET status='completed',
               completed_by='system',
               reason='error',
               outcome='failed',
               duration_ms=COALESCE(duration_ms, 0),
               ended_at=?
           WHERE workspace=? AND mode='test' AND status='pending'
             AND (COALESCE(claimed_at, created_at)<=?
                  OR (pilot_admitted=1 AND worker_claimed=0 AND created_at<=?))
             AND (CAST(? AS TEXT) IS NULL OR id=?)""",
        (
            now,
            workspace,
            now - ABANDONED_SESSION_TTL,
            now - PILOT_START_LEASE_SECONDS,
            session_id,
            session_id,
        ),
    )


def _enforce_pilot_limits(
    db: Connection, workspace: str, now: int, limits: PilotLimits
) -> None:
    """Count actual admissions across both routes under the grant transaction lock."""
    active = db.execute(
        """SELECT COUNT(*) FROM sessions
           WHERE workspace=? AND pilot_admitted=1 AND status='pending'""",
        (workspace,),
    ).fetchone()
    usage = db.execute(
        """SELECT COUNT(*), COALESCE(SUM(CASE WHEN created_at>? THEN 1 ELSE 0 END), 0)
           FROM sessions WHERE workspace=? AND pilot_admitted=1 AND created_at>?""",
        (now - 60, workspace, now - 24 * 3600),
    ).fetchone()
    if active is None or usage is None:
        raise RuntimeError("Call reservation counts could not be read")
    if (
        int(active[0]) >= limits.active_calls
        or int(usage[0]) >= limits.grants_per_day
        or int(usage[1]) >= limits.grants_per_minute
    ):
        raise HTTPException(
            429,
            "Call capacity reached. Try again later.",
            headers={"Cache-Control": "no-store"},
        )


def register_session(
    workspace: str,
    room: str,
    caller: str,
    *,
    mode: SessionMode = "test",
    assistant_version: int = 0,
    db: Connection | None = None,
    pilot_limits: PilotLimits | None = None,
) -> str:
    """Register one pending session scoped strictly to its authorized workspace."""
    session_id = f"sess-{uuid4().hex}"
    with connection_scope(db) as conn:
        conn.lock_writes()
        _prepare_sessions(conn)
        now = int(time.time())
        _expire_abandoned_test_sessions(conn, workspace, now)
        if pilot_limits is not None:
            _enforce_pilot_limits(conn, workspace, now, pilot_limits)
        conn.execute(
            """INSERT INTO sessions (
                id, workspace, room, caller, mode, status,
                assistant_version, worker_claimed, created_at, pilot_admitted
            ) VALUES (?, ?, ?, ?, ?, 'pending', ?, 0, ?, ?)""",
            (
                session_id,
                workspace,
                room,
                caller,
                mode,
                assistant_version,
                now,
                int(pilot_limits is not None),
            ),
        )
    return session_id


def claim_session(workspace: str, room: str, caller: str) -> str:
    """Claim a worker lease; a pilot room can start at most one worker session."""
    with closing(connect()) as db:
        db.begin(write=True)
        try:
            _prepare_sessions(db)
            now = int(time.time())
            row = db.execute(
                """SELECT id, status, completed_by, pilot_admitted, worker_claimed, created_at
                   FROM sessions
                   WHERE workspace=? AND room=? AND caller=?""",
                (workspace, room, caller),
            ).fetchone()
            if row is None:
                raise PermissionError("No active session for this identity")
            session_id = str(row[0])
            status = str(row[1])
            completed_by = row[2]
            if int(row[3]) and (
                status != "pending"
                or int(row[4])
                or int(row[5]) <= now - PILOT_START_LEASE_SECONDS
            ):
                raise PermissionError("No active session for this identity")
            if status == "completed" and completed_by == "worker":
                db.commit()
                return session_id
            db.execute(
                """UPDATE sessions
                   SET worker_claimed=1, claimed_at=COALESCE(claimed_at, ?)
                   WHERE id=? AND workspace=?""",
                (now, session_id, workspace),
            )
            db.commit()
            return session_id
        except BaseException:
            db.rollback()
            raise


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
    """Authoritative worker completion bound to workspace, room, and caller."""
    now = int(time.time())
    with closing(connect()) as db:
        db.begin(write=True)
        try:
            _prepare_sessions(db)
            row = db.execute(
                """SELECT id, status, completed_by FROM sessions
                   WHERE workspace=? AND room=? AND caller=?""",
                (workspace, room, caller),
            ).fetchone()
            if row is None:
                raise PermissionError("No active session for this identity")
            session_id = str(row[0])
            status = str(row[1])
            completed_by = row[2]
            if status == "pending" or completed_by != "worker":
                # Validate worker reports before writing, just like browser reports.
                report = SessionEndRequest(
                    reason=reason, outcome=outcome, duration_ms=duration_ms
                )
                db.execute(
                    """UPDATE sessions
                       SET status='completed', worker_claimed=1,
                           completed_by='worker', reason=?, outcome=?,
                           duration_ms=?, ended_at=?
                       WHERE id=? AND workspace=?""",
                    (
                        report.reason,
                        report.outcome,
                        report.duration_ms,
                        now,
                        session_id,
                        workspace,
                    ),
                )
            completed = db.execute(
                """SELECT id, workspace, mode, reason, outcome, duration_ms,
                          assistant_version, ended_at
                   FROM sessions WHERE id=? AND workspace=? AND status='completed'""",
                (session_id, workspace),
            ).fetchone()
            db.commit()
        except BaseException:
            db.rollback()
            raise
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
    """Finalize an unclaimed authorized test session without overriding worker ownership."""
    now = int(time.time())
    with closing(connect()) as db:
        db.begin(write=True)
        try:
            _prepare_sessions(db)
            _expire_abandoned_test_sessions(db, workspace, now, session_id=session_id)
            row = db.execute(
                """SELECT mode, status, worker_claimed FROM sessions
                   WHERE id=? AND workspace=?""",
                (session_id, workspace),
            ).fetchone()
            if row is None or str(row[0]) != "test":
                db.commit()
                return None
            status = str(row[1])
            worker_claimed = int(row[2])
            if worker_claimed and status == "pending":
                db.commit()
                raise SessionOwnedError("Worker owns active session")
            if status == "pending":
                db.execute(
                    """UPDATE sessions
                       SET status='completed', completed_by='browser',
                           reason=?, outcome=?, duration_ms=?, ended_at=?
                       WHERE id=? AND workspace=? AND status='pending'
                         AND mode='test' AND worker_claimed=0""",
                    (reason, outcome, duration_ms, now, session_id, workspace),
                )
            completed = db.execute(
                """SELECT id, workspace, mode, reason, outcome, duration_ms,
                          assistant_version, ended_at
                   FROM sessions WHERE id=? AND workspace=? AND status='completed'""",
                (session_id, workspace),
            ).fetchone()
            db.commit()
        except BaseException:
            db.rollback()
            raise
    return _row_to_record(completed) if completed is not None else None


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
    now = int(time.time())
    with connection_scope() as db:
        db.lock_writes()
        _prepare_sessions(db)
        _expire_abandoned_test_sessions(db, workspace, now)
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
               ORDER BY ended_at DESC, created_at DESC, id DESC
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
    responses={401: {}, 403: {}, 404: {}, 409: {}, 503: {}},
)
def end_workspace_session(
    workspace: str,
    session_id: str,
    body: SessionEndRequest,
    authorized: Workspace,
    response: Response,
) -> SessionRecord:
    scoped = scoped_workspace(authorized, workspace)
    try:
        record = finish_session_by_id(
            scoped,
            session_id,
            reason=body.reason,
            outcome=body.outcome,
            duration_ms=body.duration_ms,
        )
    except SessionOwnedError:
        raise HTTPException(409, "Worker owns active session") from None
    if record is None:
        raise HTTPException(404, "Session not found")
    response.headers["Cache-Control"] = "no-store"
    return record
