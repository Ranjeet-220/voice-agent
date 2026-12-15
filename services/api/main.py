"""Local API for the single demo workspace."""

import os
import secrets
from datetime import timedelta
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from livekit import api
from livekit.protocol.agent_dispatch import RoomAgentDispatch
from livekit.protocol.room import RoomConfiguration
from pydantic import BaseModel

app = FastAPI(title="Voice Agent")


class Health(BaseModel):
    status: Literal["ok"] = "ok"


@app.get("/health")
def health(response: Response) -> Health:
    response.headers["Cache-Control"] = "no-store"
    return Health()


class RoomGrant(BaseModel):
    token: str


@app.post("/room-grants", responses={401: {}, 503: {}})
def room_grant(
    response: Response,
    auth: Annotated[HTTPAuthorizationCredentials, Depends(HTTPBearer())],
) -> RoomGrant:
    access = os.getenv("DEMO_ACCESS_CODE", "")
    key = os.getenv("LIVEKIT_API_KEY")
    secret = os.getenv("LIVEKIT_API_SECRET", "")
    if len(access) < 32 or not key or len(secret) < 32:
        raise HTTPException(503, "Local audio is not configured")
    if not secrets.compare_digest(auth.credentials.encode(), access.encode()):
        raise HTTPException(401, "Invalid access code")

    # This credential authorizes only the local demo workspace.
    caller = f"browser-{uuid4().hex}"
    grants = api.VideoGrants(
        room_join=True,
        room=f"demo-{uuid4().hex}",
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
    response.headers["Cache-Control"] = "no-store"
    return RoomGrant(token=token)
