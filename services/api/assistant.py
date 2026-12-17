"""Workspace-scoped assistant settings and approved business hours."""

import asyncio
import json
import os
import re
import secrets
import time
from collections.abc import AsyncIterator
from typing import Annotated, Literal, Self

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, model_validator

from database import Connection, connection_scope
from pilot_auth import access_mode, authorized_workspace

router = APIRouter()

WORKSPACE_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
DayName = Literal[
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
]


def _configured_workspaces() -> dict[str, str]:
    codes: dict[str, str] = {}
    demo = os.getenv("DEMO_ACCESS_CODE", "")
    if demo:
        if len(demo) < 32:
            raise HTTPException(503, "Local access is not configured")
        codes["demo"] = demo

    raw_workspaces = os.getenv("WORKSPACE_ACCESS_CODES", "").strip()
    if raw_workspaces:
        try:
            parsed = json.loads(raw_workspaces)
        except ValueError:
            raise HTTPException(503, "Local access is not configured") from None
        if not isinstance(parsed, dict):
            raise HTTPException(503, "Local access is not configured")
        for workspace, secret in parsed.items():
            if (
                not isinstance(workspace, str)
                or not isinstance(secret, str)
                or not WORKSPACE_PATTERN.fullmatch(workspace)
                or len(secret) < 32
                or (workspace in codes and codes[workspace] != secret)
            ):
                raise HTTPException(503, "Local access is not configured")
            codes[workspace] = secret

    if not codes or len(set(codes.values())) != len(codes):
        raise HTTPException(503, "Local access is not configured")
    return codes


def authorize(
    request: Request,
    auth: Annotated[
        HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))
    ],
    x_workspace: Annotated[str | None, Header(alias="X-Workspace")] = None,
) -> str:
    if access_mode() == "pilot":
        path_workspace = request.path_params.get("workspace")
        if path_workspace and x_workspace is not None and path_workspace != x_workspace:
            raise HTTPException(403, "Access denied for this workspace")
        return authorized_workspace(request, path_workspace or x_workspace)
    if auth is None:
        raise HTTPException(
            401, "Not authenticated", headers={"WWW-Authenticate": "Bearer"}
        )
    codes = _configured_workspaces()
    token_bytes = auth.credentials.encode()
    matched: str | None = None
    for workspace, secret in codes.items():
        if secrets.compare_digest(token_bytes, secret.encode()):
            matched = workspace
    if matched is None:
        raise HTTPException(401, "Invalid access code")
    if x_workspace is not None:
        requested = x_workspace.strip()
        if not WORKSPACE_PATTERN.fullmatch(requested) or requested != matched:
            raise HTTPException(403, "Access denied for this workspace")
    return matched


Workspace = Annotated[str, Depends(authorize)]


def scoped_workspace(authorized: str, workspace: str) -> str:
    if not WORKSPACE_PATTERN.fullmatch(workspace) or workspace != authorized:
        raise HTTPException(403, "Access denied for this workspace")
    return authorized


class Settings(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    greeting: str = Field(min_length=1, max_length=300)
    instructions: str = Field(min_length=1, max_length=2000)


class Assistant(Settings):
    version: int


class DayHours(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    opens: str = Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    closes: str = Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")

    @model_validator(mode="after")
    def check_order(self) -> Self:
        if self.opens >= self.closes:
            raise ValueError("Opening time must be earlier than closing time")
        return self


class HoursUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    days: dict[DayName, DayHours | None]


class BusinessHours(HoursUpdate):
    workspace: str
    version: int


def settings(
    workspace: str, update: Settings | None = None, *, db: Connection | None = None
) -> Assistant:
    with connection_scope(db) as conn:
        if conn.dialect == "sqlite":
            conn.execute(
                """CREATE TABLE IF NOT EXISTS assistants (
                    workspace TEXT PRIMARY KEY, version INTEGER NOT NULL,
                    greeting TEXT NOT NULL, instructions TEXT NOT NULL
                )"""
            )
        if update:
            conn.lock_writes()
            conn.execute(
                """INSERT INTO assistants VALUES (?, 1, ?, ?)
                   ON CONFLICT(workspace) DO UPDATE SET version=assistants.version+1,
                   greeting=excluded.greeting, instructions=excluded.instructions""",
                (workspace, update.greeting, update.instructions),
            )
        row = conn.execute(
            "SELECT version, greeting, instructions FROM assistants WHERE workspace=?",
            (workspace,),
        ).fetchone()
    if row is None:
        return Assistant(
            version=0,
            greeting="Hello! How can I help you today?",
            instructions="Be concise and ask for clarification when details are missing.",
        )
    return Assistant(version=row[0], greeting=row[1], instructions=row[2])


def hours(
    workspace: str,
    update: HoursUpdate | None = None,
    *,
    db: Connection | None = None,
    expected_version: int | None = None,
) -> BusinessHours:
    with connection_scope(db) as conn:
        if conn.dialect == "sqlite":
            conn.execute(
                """CREATE TABLE IF NOT EXISTS business_hours (
                    workspace TEXT PRIMARY KEY, version INTEGER NOT NULL,
                    days_json TEXT NOT NULL
                )"""
            )
        if update is not None:
            conn.lock_writes()
            serialized = json.dumps(
                update.model_dump(mode="json")["days"], sort_keys=True
            )
            # Compare and write in one statement, including first-time setup.
            if expected_version == 0:
                result = conn.execute(
                    """INSERT INTO business_hours VALUES (?, 1, ?)
                       ON CONFLICT(workspace) DO NOTHING""",
                    (workspace, serialized),
                )
            elif expected_version is not None:
                result = conn.execute(
                    """UPDATE business_hours SET version=version+1, days_json=?
                       WHERE workspace=? AND version=?""",
                    (serialized, workspace, expected_version),
                )
            else:
                result = conn.execute(
                    """INSERT INTO business_hours VALUES (?, 1, ?)
                       ON CONFLICT(workspace) DO UPDATE SET version=business_hours.version+1,
                       days_json=excluded.days_json""",
                    (workspace, serialized),
                )
            if result.rowcount != 1:
                raise HTTPException(409, "Hours changed. Reload before saving.")
        row = conn.execute(
            "SELECT version, days_json FROM business_hours WHERE workspace=?",
            (workspace,),
        ).fetchone()
    if row is None:
        return BusinessHours(workspace=workspace, version=0, days={})
    validated = HoursUpdate.model_validate({"days": json.loads(row[1])})
    return BusinessHours(workspace=workspace, version=row[0], days=validated.days)


def _prepare_rooms(db: Connection) -> None:
    if db.dialect != "sqlite":
        return
    db.execute(
        """CREATE TABLE IF NOT EXISTS room_assistants (
            workspace TEXT NOT NULL, room TEXT NOT NULL, caller TEXT NOT NULL,
            version INTEGER NOT NULL, greeting TEXT NOT NULL, instructions TEXT NOT NULL,
            expires_at INTEGER NOT NULL, PRIMARY KEY(workspace, room)
        )"""
    )


def _prepare_room_hours(db: Connection) -> None:
    if db.dialect != "sqlite":
        return
    db.execute(
        """CREATE TABLE IF NOT EXISTS room_hours (
            workspace TEXT NOT NULL, room TEXT NOT NULL, caller TEXT NOT NULL,
            version INTEGER NOT NULL, days_json TEXT NOT NULL,
            expires_at INTEGER NOT NULL, PRIMARY KEY(workspace, room)
        )"""
    )


def pin_assistant(
    workspace: str,
    room: str,
    caller: str,
    snapshot: Assistant,
    *,
    db: Connection | None = None,
) -> None:
    """Cover the 60-second grant and 30-second demo with a startup margin."""
    now = int(time.time())
    with connection_scope(db) as conn:
        conn.lock_writes()
        _prepare_rooms(conn)
        conn.execute(
            "DELETE FROM room_assistants WHERE workspace=? AND expires_at<=?",
            (workspace, now),
        )
        conn.execute(
            """INSERT INTO room_assistants
               (workspace, room, caller, version, greeting, instructions, expires_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                workspace,
                room,
                caller,
                snapshot.version,
                snapshot.greeting,
                snapshot.instructions,
                now + 120,
            ),
        )


def pin_hours(
    workspace: str,
    room: str,
    caller: str,
    snapshot: BusinessHours,
    *,
    db: Connection | None = None,
) -> None:
    """Pin the authorized schedule for one room session."""
    now = int(time.time())
    serialized = json.dumps(snapshot.model_dump(mode="json")["days"], sort_keys=True)
    with connection_scope(db) as conn:
        conn.lock_writes()
        _prepare_room_hours(conn)
        conn.execute(
            "DELETE FROM room_hours WHERE workspace=? AND expires_at<=?",
            (workspace, now),
        )
        conn.execute(
            """INSERT INTO room_hours
               (workspace, room, caller, version, days_json, expires_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                workspace,
                room,
                caller,
                snapshot.version,
                serialized,
                now + 120,
            ),
        )


def room_workspace(room: str, caller: str) -> str:
    """Server-only workspace lookup from trusted room and caller identities."""
    if not room or not caller:
        raise PermissionError("Missing session identity")
    now = int(time.time())
    with connection_scope() as db:
        _prepare_rooms(db)
        _prepare_room_hours(db)
        assistant_rows = db.execute(
            """SELECT DISTINCT workspace FROM room_assistants
               WHERE room=? AND caller=? AND expires_at>?""",
            (room, caller, now),
        ).fetchall()
        hours_rows = db.execute(
            """SELECT DISTINCT workspace FROM room_hours
               WHERE room=? AND caller=? AND expires_at>?""",
            (room, caller, now),
        ).fetchall()
    if len(assistant_rows) != 1:
        raise PermissionError("No active workspace for this session")
    workspace = str(assistant_rows[0][0])
    if not WORKSPACE_PATTERN.fullmatch(workspace):
        raise PermissionError("Invalid workspace binding")
    if hours_rows and (len(hours_rows) != 1 or str(hours_rows[0][0]) != workspace):
        raise PermissionError("Ambiguous workspace binding")
    return workspace


def room_assistant(workspace: str, room: str, caller: str) -> Assistant:
    """Server-only lookup using the authorized workspace and dispatched identities."""
    with connection_scope() as db:
        _prepare_rooms(db)
        row = db.execute(
            """SELECT version, greeting, instructions FROM room_assistants
               WHERE workspace=? AND room=? AND caller=? AND expires_at>?""",
            (workspace, room, caller, int(time.time())),
        ).fetchone()
    if row is None:
        raise PermissionError("No active assistant for this session")
    return Assistant(version=row[0], greeting=row[1], instructions=row[2])


def room_hours(workspace: str, room: str, caller: str) -> BusinessHours:
    """Server-only schedule lookup using the authorized workspace and identities."""
    with connection_scope() as db:
        _prepare_room_hours(db)
        row = db.execute(
            """SELECT version, days_json FROM room_hours
               WHERE workspace=? AND room=? AND caller=? AND expires_at>?""",
            (workspace, room, caller, int(time.time())),
        ).fetchone()
    if row is None:
        raise PermissionError("No active schedule for this session")
    validated = HoursUpdate.model_validate({"days": json.loads(row[1])})
    return BusinessHours(workspace=workspace, version=row[0], days=validated.days)


@router.get("/assistant")
def read_assistant(workspace: Workspace, response: Response) -> Assistant:
    response.headers["Cache-Control"] = "no-store"
    return settings(workspace)


@router.get("/workspaces/{workspace}/assistant", responses={401: {}, 403: {}, 503: {}})
def read_workspace_assistant(
    workspace: str, authorized: Workspace, response: Response
) -> Assistant:
    return read_assistant(scoped_workspace(authorized, workspace), response)


@router.put("/assistant")
def save_assistant(
    workspace: Workspace, body: Settings, response: Response
) -> Assistant:
    response.headers["Cache-Control"] = "no-store"
    return settings(workspace, body)


@router.put("/workspaces/{workspace}/assistant", responses={401: {}, 403: {}, 503: {}})
def save_workspace_assistant(
    workspace: str, authorized: Workspace, body: Settings, response: Response
) -> Assistant:
    return save_assistant(scoped_workspace(authorized, workspace), body, response)


@router.post("/assistant/preview", response_class=StreamingResponse)
def preview(workspace: Workspace) -> StreamingResponse:
    snapshot = settings(workspace)

    async def chunks() -> AsyncIterator[str]:
        # Simulate a worker replying to the demo Sunday question.
        yield snapshot.greeting + "\n\n"
        for part in (
            "I don't have ",
            "confirmed Sunday hours. ",
            "Which location do you mean?",
        ):
            await asyncio.sleep(0.25)
            yield part

    return StreamingResponse(
        chunks(),
        media_type="text/plain",
        headers={
            "Cache-Control": "no-store, no-transform",
            "Content-Encoding": "identity",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post(
    "/workspaces/{workspace}/assistant/preview",
    response_class=StreamingResponse,
    responses={401: {}, 403: {}, 503: {}},
)
def preview_workspace(workspace: str, authorized: Workspace) -> StreamingResponse:
    return preview(scoped_workspace(authorized, workspace))


@router.get("/hours", responses={401: {}, 403: {}, 503: {}})
def read_hours(workspace: Workspace, response: Response) -> BusinessHours:
    response.headers["Cache-Control"] = "no-store"
    return hours(workspace)


@router.get("/workspaces/{workspace}/hours", responses={401: {}, 403: {}, 503: {}})
def read_workspace_hours(
    workspace: str, authorized: Workspace, response: Response
) -> BusinessHours:
    return read_hours(scoped_workspace(authorized, workspace), response)


HoursVersion = Annotated[
    int | None, Header(alias="X-Hours-Version", ge=0, le=9_007_199_254_740_991)
]
HOURS_ERRORS: dict[int | str, dict[str, object]] = {
    401: {},
    403: {},
    409: {"description": "Hours changed since the editor loaded them"},
    503: {},
}


@router.put("/hours", responses=HOURS_ERRORS)
def save_hours(
    workspace: Workspace,
    body: HoursUpdate,
    response: Response,
    version: HoursVersion = None,
) -> BusinessHours:
    response.headers["Cache-Control"] = "no-store"
    return hours(workspace, body, expected_version=version)


@router.put("/workspaces/{workspace}/hours", responses=HOURS_ERRORS)
def save_workspace_hours(
    workspace: str,
    authorized: Workspace,
    body: HoursUpdate,
    response: Response,
    version: HoursVersion = None,
) -> BusinessHours:
    return save_hours(scoped_workspace(authorized, workspace), body, response, version)


class HoursPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    day: DayName


class SavedHoursPreview(BaseModel):
    day: DayName
    status: Literal["open", "closed", "unconfirmed"]
    answer: str
    version: int


def _display_hour(value: str) -> str:
    hour, minutes = map(int, value.split(":"))
    clock = str(hour % 12 or 12)
    if minutes:
        clock = f"{clock}:{minutes:02}"
    return f"{clock} {'am' if hour < 12 else 'pm'}"


@router.post("/workspaces/{workspace}/hours/preview")
def preview_saved_hours(
    workspace: str,
    request: HoursPreviewRequest,
    authorized: Workspace,
    response: Response,
) -> SavedHoursPreview:
    saved = hours(scoped_workspace(authorized, workspace))
    day = request.day
    window = saved.days.get(day)
    label = day.capitalize()
    status: Literal["open", "closed", "unconfirmed"]
    if day not in saved.days:
        status = "unconfirmed"
        answer = f"Hours for {label} are not confirmed."
    elif window is None:
        status = "closed"
        answer = f"We are closed on {label}."
    else:
        status = "open"
        answer = (
            f"We are open on {label} from {_display_hour(window.opens)} "
            f"to {_display_hour(window.closes)}."
        )
    response.headers["Cache-Control"] = "no-store"
    return SavedHoursPreview(
        day=day, status=status, answer=answer, version=saved.version
    )
