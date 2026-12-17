"""Local API for workspace-authorized demo sessions."""

import os
from contextlib import closing
from datetime import timedelta
from typing import Literal
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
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
from database import DatabaseError, check_ready, connect
from pilot_auth import (
    CallerToken,
    access_mode,
    caller_workspace,
    require_owner_workspace,
    require_pilot,
    require_pilot_origin,
    rotate_caller_link,
)
from pilot_auth import router as pilot_auth_router
from sessions import PilotLimits, register_session
from sessions import router as sessions_router

app = FastAPI(title="Voice Agent")
app.include_router(router)
app.include_router(pilot_auth_router)
app.include_router(sessions_router)


class Health(BaseModel):
    status: Literal["ok"] = "ok"


@app.get("/health")
def health(response: Response) -> Health:
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Voice-Access-Mode"] = access_mode()
    return Health()


@app.get("/ready", responses={503: {}})
def ready(response: Response) -> Health:
    check_ready()
    response.headers["Cache-Control"] = "no-store"
    return Health()


@app.exception_handler(DatabaseError)
async def unavailable_storage(_: Request, __: DatabaseError) -> Response:
    return JSONResponse(
        {"detail": "Storage is not ready"},
        status_code=503,
        headers={"Cache-Control": "no-store"},
    )


class RoomGrant(BaseModel):
    token: str
    server_url: str
    greeting: str
    version: int
    session_id: str


def _public_audio_url() -> str:
    value = os.getenv("LIVEKIT_PUBLIC_URL", "ws://127.0.0.1:7880")
    try:
        endpoint = urlsplit(value)
        _ = endpoint.port
        allowed = endpoint.scheme == "wss" or (
            endpoint.scheme == "ws"
            and endpoint.hostname in {"127.0.0.1", "::1", "localhost"}
        )
        if (
            not allowed
            or not endpoint.hostname
            or endpoint.username is not None
            or endpoint.password is not None
            or endpoint.path not in {"", "/"}
            or endpoint.query
            or endpoint.fragment
            or any(ord(char) <= 32 or char == "\\" for char in value)
        ):
            raise ValueError
    except ValueError:
        raise HTTPException(503, "Audio endpoint is not configured") from None
    return value


def _issue_room_grant(
    response: Response,
    workspace: str | None = None,
    *,
    owner_request: Request | None = None,
    caller_token: str | None = None,
) -> RoomGrant:
    pilot = access_mode() == "pilot"
    with closing(connect()) as db, db:
        if caller_token is not None:
            require_pilot()
            # Reject invalid links without holding the global pilot write lock.
            caller_workspace(caller_token, db=db)
        db.begin(write=True)
        if caller_token is not None:
            workspace = caller_workspace(caller_token, db=db)
        elif pilot:
            if owner_request is None or workspace is None:
                raise HTTPException(401, "Sign in required")
            require_owner_workspace(db, owner_request, workspace)
        if workspace is None:
            raise HTTPException(403, "Access denied for this workspace")

        key = os.getenv("LIVEKIT_API_KEY")
        secret = os.getenv("LIVEKIT_API_SECRET", "")
        if not key or len(secret) < 32:
            raise HTTPException(503, "Local audio is not configured")
        server_url = _public_audio_url()
        limits = PilotLimits.configured() if pilot else None
        caller = f"browser-{uuid4().hex}"
        room = f"demo-{uuid4().hex}"
        snapshot = settings(workspace, db=db)
        schedule = hours(workspace, db=db)
        session_id = register_session(
            workspace,
            room,
            caller,
            mode="test",
            assistant_version=snapshot.version,
            db=db,
            pilot_limits=limits,
        )
        pin_assistant(workspace, room, caller, snapshot, db=db)
        pin_hours(workspace, room, caller, schedule, db=db)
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
    response.headers["Cache-Control"] = "no-store"
    return RoomGrant(
        token=token,
        server_url=server_url,
        greeting=snapshot.greeting,
        version=snapshot.version,
        session_id=session_id,
    )


@app.post("/room-grants", responses={401: {}, 403: {}, 429: {}, 503: {}})
def room_grant(
    request: Request,
    response: Response,
    workspace: Workspace,
) -> RoomGrant:
    return _issue_room_grant(response, workspace, owner_request=request)


@app.post(
    "/workspaces/{workspace}/room-grants",
    responses={401: {}, 403: {}, 429: {}, 503: {}},
)
def workspace_room_grant(
    workspace: str,
    request: Request,
    response: Response,
    authorized: Workspace,
) -> RoomGrant:
    return _issue_room_grant(
        response, scoped_workspace(authorized, workspace), owner_request=request
    )


@app.exception_handler(RequestValidationError)
async def private_auth_validation(
    request: Request, detail: RequestValidationError
) -> Response:
    if request.url.path in {"/auth/login", "/caller/room-grants"}:
        # Pydantic's usual errors may contain the rejected credential.
        return JSONResponse(
            {"detail": "Invalid credentials payload"},
            status_code=422,
            headers={"Cache-Control": "no-store"},
        )
    return await request_validation_exception_handler(request, detail)


@app.post("/workspaces/{workspace}/caller-link")
def workspace_caller_link(
    workspace: str, authorized: Workspace, request: Request, response: Response
) -> CallerToken:
    require_pilot()
    response.headers["Cache-Control"] = "no-store"
    return rotate_caller_link(scoped_workspace(authorized, workspace), request)


@app.post("/caller/room-grants", responses={401: {}, 403: {}, 429: {}, 503: {}})
def caller_room_grant(
    body: CallerToken, request: Request, response: Response
) -> RoomGrant:
    require_pilot_origin(request)
    return _issue_room_grant(response, caller_token=body.token)
