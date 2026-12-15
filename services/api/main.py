"""Local API for workspace-authorized demo sessions."""

import os
from datetime import timedelta
from typing import Literal
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Response
from livekit import api
from livekit.protocol.agent_dispatch import RoomAgentDispatch
from livekit.protocol.room import RoomConfiguration
from pydantic import BaseModel

from assistant import (
    Workspace,
    hours,
    pin_assistant,
    pin_hours,
    router,
    scoped_workspace,
    settings,
)
from sessions import register_session
from sessions import router as sessions_router

app = FastAPI(title="Voice Agent")
app.include_router(router)
app.include_router(sessions_router)


class Health(BaseModel):
    status: Literal["ok"] = "ok"


@app.get("/health")
def health(response: Response) -> Health:
    response.headers["Cache-Control"] = "no-store"
    return Health()


class RoomGrant(BaseModel):
    token: str
    greeting: str
    version: int
    session_id: str


def _issue_room_grant(response: Response, workspace: str) -> RoomGrant:
    key = os.getenv("LIVEKIT_API_KEY")
    secret = os.getenv("LIVEKIT_API_SECRET", "")
    if not key or len(secret) < 32:
        raise HTTPException(503, "Local audio is not configured")
    snapshot = settings(workspace)
    schedule = hours(workspace)

    # This credential authorizes only the matched local workspace.
    caller = f"browser-{uuid4().hex}"
    room = f"demo-{uuid4().hex}"
    grants = api.VideoGrants(
        room_join=True,
        room=room,
        can_publish_data=False,
        can_publish_sources=["microphone"],
        can_subscribe=True,
    )
    dispatch = RoomAgentDispatch(agent_name="local-tone", metadata=caller)
    token = (
        api.AccessToken(key, secret)
        .with_identity(caller)
        .with_ttl(timedelta(seconds=60))
        .with_grants(grants)
        .with_room_config(RoomConfiguration(agents=[dispatch]))
        .to_jwt()
    )
    pin_assistant(workspace, room, caller, snapshot)
    pin_hours(workspace, room, caller, schedule)
    session_id = register_session(
        workspace,
        room,
        caller,
        mode="test",
        assistant_version=snapshot.version,
    )
    response.headers["Cache-Control"] = "no-store"
    return RoomGrant(
        token=token,
        greeting=snapshot.greeting,
        version=snapshot.version,
        session_id=session_id,
    )


@app.post("/room-grants", responses={401: {}, 403: {}, 503: {}})
def room_grant(
    response: Response,
    workspace: Workspace,
) -> RoomGrant:
    return _issue_room_grant(response, workspace)


@app.post("/workspaces/{workspace}/room-grants", responses={401: {}, 403: {}, 503: {}})
def workspace_room_grant(
    workspace: str,
    response: Response,
    authorized: Workspace,
) -> RoomGrant:
    return _issue_room_grant(response, scoped_workspace(authorized, workspace))
