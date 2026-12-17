"""Small, explicit private-pilot authentication store."""

import argparse
import getpass
import hashlib
import hmac
import os
import re
import secrets
import time
from contextlib import closing
from threading import BoundedSemaphore
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from database import Connection, connect

router = APIRouter(prefix="/auth")
COOKIE_NAME = "voice_pilot_session"
SESSION_TTL = 8 * 3600
CALLER_LINK_TTL = 3600
_NAME = re.compile(r"^[a-z0-9][a-z0-9_.-]{2,63}$")
_WORKSPACE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_TOKEN = re.compile(r"^[A-Za-z0-9_-]{43}$")
_LOOPBACK = {"localhost", "127.0.0.1", "::1"}
_DUMMY_SALT = b"\0" * 16
PASSWORD_DIGEST_BYTES = 64
_DUMMY_DIGEST = b"\0" * PASSWORD_DIGEST_BYTES
_KDF_SLOTS = BoundedSemaphore(4)


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class Owner(BaseModel):
    workspaces: list[str]


class CallerToken(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=43, max_length=43)


def access_mode() -> Literal["demo", "pilot"]:
    value = os.getenv("VOICE_ACCESS_MODE", "demo")
    if value == "demo":
        return "demo"
    if value == "pilot":
        return "pilot"
    raise HTTPException(503, "Access mode is not configured")


def require_pilot() -> None:
    if access_mode() != "pilot":
        raise HTTPException(404, "Not found")


def require_pilot_origin(request: Request) -> bool:
    """Require the configured browser origin; return whether the cookie is Secure."""
    require_pilot()
    origin = os.getenv("VOICE_PILOT_ORIGIN", "")
    secure = os.getenv("VOICE_PILOT_COOKIE_SECURE", "1")
    try:
        parsed = urlsplit(origin)
        _ = parsed.port
        local = parsed.hostname in _LOOPBACK
        if (
            not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path
            or parsed.query
            or parsed.fragment
            or any(ord(char) <= 32 or char in "\\?#" for char in origin)
            or parsed.scheme not in {"http", "https"}
            or (parsed.scheme == "http" and not local)
            or secure not in {"0", "1"}
            or (secure == "0" and not (local and parsed.scheme == "http"))
        ):
            raise ValueError
    except ValueError:
        raise HTTPException(503, "Pilot origin is not configured") from None
    if request.headers.get("origin") != origin:
        raise HTTPException(403, "Request origin is not allowed")
    return secure == "1"


def _open() -> Connection:
    db = connect()
    if db.dialect != "sqlite":
        return db
    try:
        db.executescript(
            """
            PRAGMA foreign_keys = ON;
            CREATE TABLE IF NOT EXISTS pilot_users (
                username TEXT PRIMARY KEY, salt BLOB NOT NULL, digest BLOB NOT NULL
            );
            CREATE TABLE IF NOT EXISTS pilot_memberships (
                username TEXT NOT NULL REFERENCES pilot_users(username),
                workspace TEXT NOT NULL, PRIMARY KEY(username, workspace)
            );
            CREATE TABLE IF NOT EXISTS pilot_owner_sessions (
                digest TEXT PRIMARY KEY, expires_at INTEGER NOT NULL,
                username TEXT NOT NULL REFERENCES pilot_users(username)
            );
            CREATE INDEX IF NOT EXISTS pilot_sessions_by_username
                ON pilot_owner_sessions(username);
            CREATE TABLE IF NOT EXISTS pilot_caller_links (
                workspace TEXT PRIMARY KEY, digest TEXT NOT NULL UNIQUE,
                expires_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS pilot_attempts (
                key TEXT PRIMARY KEY, bucket INTEGER NOT NULL, count INTEGER NOT NULL
            );
            """
        )
    except BaseException:
        db.close()
        raise
    return db


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _token_digest(token: str | None) -> str | None:
    return _digest(token) if token and _TOKEN.fullmatch(token) else None


def _password_digest(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=2**15,
        r=8,
        p=3,
        maxmem=64 * 1024**2,
        dklen=PASSWORD_DIGEST_BYTES,
    )


def _membership(db: Connection, username: str) -> list[str]:
    return [
        str(row[0])
        for row in db.execute(
            "SELECT workspace FROM pilot_memberships WHERE username=? ORDER BY workspace",
            (username,),
        )
    ]


def _take_budget(db: Connection, key: str, now: int, limit: int) -> None:
    bucket = now // 60
    db.execute("DELETE FROM pilot_attempts WHERE bucket<?", (bucket - 1,))
    result = db.execute(
        """INSERT INTO pilot_attempts (key, bucket, count) VALUES (?, ?, 1)
           ON CONFLICT(key) DO UPDATE SET bucket=excluded.bucket,
               count=CASE WHEN pilot_attempts.bucket=excluded.bucket THEN pilot_attempts.count+1 ELSE 1 END
           WHERE pilot_attempts.bucket<>excluded.bucket OR pilot_attempts.count<?
           RETURNING count""",
        (key, bucket, limit),
    ).fetchone()
    if result is None:
        raise HTTPException(429, "Too many requests. Try again shortly")


def _owner_workspaces(db: Connection, request: Request, now: int) -> list[str]:
    digest = _token_digest(request.cookies.get(COOKIE_NAME))
    if digest is None:
        raise HTTPException(401, "Sign in required")
    rows = db.execute(
        """SELECT m.workspace FROM pilot_owner_sessions s
           LEFT JOIN pilot_memberships m ON m.username=s.username
           WHERE s.digest=? AND s.expires_at>? ORDER BY m.workspace""",
        (digest, now),
    ).fetchall()
    if not rows:
        raise HTTPException(401, "Sign in required")
    return [str(row[0]) for row in rows if row[0] is not None]


def _valid_owner(request: Request) -> list[str]:
    with closing(_open()) as db:
        return _owner_workspaces(db, request, int(time.time()))


def authorized_workspace(request: Request, requested: str | None) -> str:
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        require_pilot_origin(request)
    workspaces = _valid_owner(request)
    if requested is None and len(workspaces) == 1:
        return workspaces[0]
    if requested is None or requested not in workspaces:
        raise HTTPException(403, "Access denied for this workspace")
    return requested


@router.post("/login")
def login(body: Credentials, request: Request, response: Response) -> Owner:
    secure = require_pilot_origin(request)
    username = body.username.strip().lower()
    now = int(time.time())
    token = secrets.token_urlsafe(32)
    with closing(_open()) as db:
        with db:
            _take_budget(db, "login:all", now, 30)
            _take_budget(db, "login:" + _digest(username), now, 8)
        row = db.execute(
            "SELECT salt, digest FROM pilot_users WHERE username=?", (username,)
        ).fetchone()
        salt, expected = row if row else (_DUMMY_SALT, _DUMMY_DIGEST)
        if not _KDF_SLOTS.acquire(blocking=False):
            raise HTTPException(429, "Too many requests. Try again shortly")
        try:
            valid = hmac.compare_digest(_password_digest(body.password, salt), expected)
        except UnicodeEncodeError:
            valid = False
        finally:
            _KDF_SLOTS.release()
        if not valid or row is None:
            raise HTTPException(401, "Invalid username or password")
        with db:
            db.lock_writes()
            db.execute("DELETE FROM pilot_owner_sessions WHERE expires_at<=?", (now,))
            if (
                db.execute(
                    "SELECT 1 FROM pilot_users WHERE username=? AND salt=? AND digest=?",
                    (username, salt, expected),
                ).fetchone()
                is None
            ):
                raise HTTPException(401, "Invalid username or password")
            old = _token_digest(request.cookies.get(COOKIE_NAME))
            if old is not None:
                db.execute("DELETE FROM pilot_owner_sessions WHERE digest=?", (old,))
            db.execute(
                """INSERT INTO pilot_owner_sessions (digest, expires_at, username)
                   VALUES (?, ?, ?)""",
                (_digest(token), now + SESSION_TTL, username),
            )
            workspaces = _membership(db, username)
    response.headers["Cache-Control"] = "no-store"
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=SESSION_TTL,
        httponly=True,
        secure=secure,
        samesite="strict",
        path="/",
    )
    return Owner(workspaces=workspaces)


@router.get("/me")
def me(request: Request, response: Response) -> Owner:
    require_pilot()
    response.headers["Cache-Control"] = "no-store"
    return Owner(workspaces=_valid_owner(request))


@router.post("/logout", status_code=204)
def logout(request: Request) -> Response:
    secure = require_pilot_origin(request)
    digest = _token_digest(request.cookies.get(COOKIE_NAME))
    if digest is not None:
        with closing(_open()) as db, db:
            db.lock_writes()
            db.execute("DELETE FROM pilot_owner_sessions WHERE digest=?", (digest,))
    response = Response(status_code=204, headers={"Cache-Control": "no-store"})
    response.delete_cookie(
        COOKIE_NAME, path="/", secure=secure, httponly=True, samesite="strict"
    )
    return response


def rotate_caller_link(workspace: str, request: Request) -> CallerToken:
    token = secrets.token_urlsafe(32)
    with closing(_open()) as db, db:
        db.begin(write=True)
        now = int(time.time())
        if workspace not in _owner_workspaces(db, request, now):
            raise HTTPException(403, "Access denied for this workspace")
        db.execute(
            """INSERT INTO pilot_caller_links (workspace, digest, expires_at)
               VALUES (?, ?, ?) ON CONFLICT(workspace) DO UPDATE
               SET digest=excluded.digest, expires_at=excluded.expires_at""",
            (workspace, _digest(token), now + CALLER_LINK_TTL),
        )
    return CallerToken(token=token)


def require_owner_workspace(db: Connection, request: Request, workspace: str) -> None:
    if workspace not in _owner_workspaces(db, request, int(time.time())):
        raise HTTPException(403, "Access denied for this workspace")


def caller_workspace(token: str, *, db: Connection) -> str:
    digest = _token_digest(token)
    if (
        db.dialect == "sqlite"
        and db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='pilot_caller_links'"
        ).fetchone()
        is None
    ):
        raise HTTPException(401, "Caller link is invalid or expired")
    row = db.execute(
        """SELECT workspace FROM pilot_caller_links
           WHERE digest=? AND expires_at>?""",
        (digest, int(time.time())),
    ).fetchone()
    if row is None:
        raise HTTPException(401, "Caller link is invalid or expired")
    return str(row[0])


def provision_owner(username: str, password: str, workspaces: list[str]) -> None:
    if not _NAME.fullmatch(username):
        raise ValueError("Username must be 3-64 lowercase letters, numbers, . _ or -")
    if not 15 <= len(password) <= 256:
        raise ValueError("Password must be 15-256 characters")
    if not workspaces or any(not _WORKSPACE.fullmatch(item) for item in workspaces):
        raise ValueError("Provide valid workspace names")
    salt = secrets.token_bytes(16)
    digest = _password_digest(password, salt)
    with closing(_open()) as db, db:
        db.lock_writes()
        db.execute(
            """INSERT INTO pilot_users (username, salt, digest) VALUES (?, ?, ?)
               ON CONFLICT(username) DO UPDATE SET salt=excluded.salt, digest=excluded.digest""",
            (username, salt, digest),
        )
        db.execute("DELETE FROM pilot_owner_sessions WHERE username=?", (username,))
        db.execute("DELETE FROM pilot_memberships WHERE username=?", (username,))
        db.executemany(
            "INSERT INTO pilot_memberships (username, workspace) VALUES (?, ?)",
            ((username, workspace) for workspace in sorted(set(workspaces))),
        )


def _cli() -> None:
    parser = argparse.ArgumentParser(
        description="Provision a private pilot owner offline"
    )
    parser.add_argument("action", choices=["provision"])
    parser.add_argument("--username", required=True)
    parser.add_argument("--workspace", action="append", required=True)
    args = parser.parse_args()
    password = getpass.getpass("New password: ")
    if password != getpass.getpass("Repeat password: "):
        parser.error("Passwords do not match")
    try:
        provision_owner(args.username, password, args.workspace)
    except ValueError as exc:
        parser.error(str(exc))
    print("Owner provisioned. Prior owner sessions revoked.")


if __name__ == "__main__":
    _cli()
