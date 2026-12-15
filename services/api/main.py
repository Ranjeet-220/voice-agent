"""Local API for the single demo workspace."""

import os
from datetime import timedelta
from typing import Literal
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Response
from livekit import api
from livekit.protocol.agent_dispatch import RoomAgentDispatch
from livekit.protocol.room import RoomConfiguration
from pydantic import BaseModel

from assistant import Workspace, pin_assistant, router, settings

app = FastAPI(title="Voice Agent")
app.include_router(router)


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


@app.post("/room-grants", responses={401: {}, 503: {}})
def room_grant(
    response: Response,
    workspace: Workspace,
) -> RoomGrant:
    key = os.getenv("LIVEKIT_API_KEY")
    secret = os.getenv("LIVEKIT_API_SECRET", "")
    if not key or len(secret) < 32:
        raise HTTPException(503, "Local audio is not configured")
    snapshot = settings(workspace)

    # This credential authorizes only the local demo workspace.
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
    response.headers["Cache-Control"] = "no-store"
    return RoomGrant(token=token, greeting=snapshot.greeting, version=snapshot.version)
