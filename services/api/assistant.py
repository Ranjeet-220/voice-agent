"""Assistant settings for the single local demo workspace."""

import asyncio
import os
import secrets
import sqlite3
import time
from collections.abc import AsyncIterator
from contextlib import closing
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

router = APIRouter()


def authorize(
    auth: Annotated[HTTPAuthorizationCredentials, Depends(HTTPBearer())],
) -> str:
    access = os.getenv("DEMO_ACCESS_CODE", "")
    if len(access) < 32:
        raise HTTPException(503, "Local access is not configured")
    if not secrets.compare_digest(auth.credentials.encode(), access.encode()):
        raise HTTPException(401, "Invalid access code")
    return "demo"


Workspace = Annotated[str, Depends(authorize)]


class Settings(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    greeting: str = Field(min_length=1, max_length=300)
    instructions: str = Field(min_length=1, max_length=2000)


class Assistant(Settings):
    version: int


def _database() -> sqlite3.Connection:
    return sqlite3.connect(
        os.getenv("ASSISTANT_DB") or Path(__file__).with_name("assistant.sqlite3")
    )


def settings(workspace: str, update: Settings | None = None) -> Assistant:
    with closing(_database()) as db, db:
        db.execute(
            """CREATE TABLE IF NOT EXISTS assistants (
                workspace TEXT PRIMARY KEY, version INTEGER NOT NULL,
                greeting TEXT NOT NULL, instructions TEXT NOT NULL
            )"""
        )
        if update:
            db.execute(
                """INSERT INTO assistants VALUES (?, 1, ?, ?)
                   ON CONFLICT(workspace) DO UPDATE SET version=version+1,
                   greeting=excluded.greeting, instructions=excluded.instructions""",
                (workspace, update.greeting, update.instructions),
            )
        row = db.execute(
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


def _prepare_rooms(db: sqlite3.Connection) -> None:
    db.execute(
        """CREATE TABLE IF NOT EXISTS room_assistants (
            workspace TEXT NOT NULL, room TEXT NOT NULL, caller TEXT NOT NULL,
            version INTEGER NOT NULL, greeting TEXT NOT NULL, instructions TEXT NOT NULL,
            expires_at INTEGER NOT NULL, PRIMARY KEY(workspace, room)
        )"""
    )


def pin_assistant(workspace: str, room: str, caller: str, snapshot: Assistant) -> None:
    """Cover the 60-second grant and 30-second demo with a startup margin."""
    now = int(time.time())
    with closing(_database()) as db, db:
        _prepare_rooms(db)
        db.execute(
            "DELETE FROM room_assistants WHERE workspace=? AND expires_at<=?",
            (workspace, now),
        )
        db.execute(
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


def room_assistant(workspace: str, room: str, caller: str) -> Assistant:
    """Server-only lookup using the authorized workspace and dispatched identities."""
    with closing(_database()) as db, db:
        _prepare_rooms(db)
        row = db.execute(
            """SELECT version, greeting, instructions FROM room_assistants
               WHERE workspace=? AND room=? AND caller=? AND expires_at>?""",
            (workspace, room, caller, int(time.time())),
        ).fetchone()
    if row is None:
        raise PermissionError("No active assistant for this session")
    return Assistant(version=row[0], greeting=row[1], instructions=row[2])


@router.get("/assistant")
def read_assistant(workspace: Workspace, response: Response) -> Assistant:
    response.headers["Cache-Control"] = "no-store"
    return settings(workspace)


@router.put("/assistant")
def save_assistant(
    workspace: Workspace, body: Settings, response: Response
) -> Assistant:
    response.headers["Cache-Control"] = "no-store"
    return settings(workspace, body)


@router.post("/assistant/preview", response_class=StreamingResponse)
def preview(workspace: Workspace) -> StreamingResponse:
    snapshot = settings(workspace)

    async def chunks() -> AsyncIterator[str]:
        # Simulate a worker replying to the demo Sunday question.
        yield snapshot.greeting + "\n\n"
        for part in (
            "I don’t have ",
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
