CREATE TABLE assistants (
    workspace TEXT PRIMARY KEY,
    version INTEGER NOT NULL,
    greeting TEXT NOT NULL,
    instructions TEXT NOT NULL
);

CREATE TABLE business_hours (
    workspace TEXT PRIMARY KEY,
    version INTEGER NOT NULL,
    days_json TEXT NOT NULL
);

CREATE TABLE room_assistants (
    workspace TEXT NOT NULL,
    room TEXT NOT NULL,
    caller TEXT NOT NULL,
    version INTEGER NOT NULL,
    greeting TEXT NOT NULL,
    instructions TEXT NOT NULL,
    expires_at BIGINT NOT NULL,
    PRIMARY KEY (workspace, room)
);
CREATE INDEX room_assistants_lookup ON room_assistants (room, caller, expires_at);

CREATE TABLE room_hours (
    workspace TEXT NOT NULL,
    room TEXT NOT NULL,
    caller TEXT NOT NULL,
    version INTEGER NOT NULL,
    days_json TEXT NOT NULL,
    expires_at BIGINT NOT NULL,
    PRIMARY KEY (workspace, room)
);
CREATE INDEX room_hours_lookup ON room_hours (room, caller, expires_at);

CREATE TABLE sessions (
    id TEXT PRIMARY KEY,
    workspace TEXT NOT NULL,
    room TEXT NOT NULL,
    caller TEXT NOT NULL,
    mode TEXT NOT NULL,
    status TEXT NOT NULL,
    assistant_version INTEGER NOT NULL,
    worker_claimed INTEGER NOT NULL DEFAULT 0,
    claimed_at BIGINT,
    completed_by TEXT,
    reason TEXT,
    outcome TEXT,
    duration_ms BIGINT,
    created_at BIGINT NOT NULL,
    ended_at BIGINT,
    UNIQUE (workspace, room, caller)
);
CREATE INDEX sessions_history ON sessions (workspace, mode, status, ended_at DESC, created_at DESC, id DESC);
CREATE INDEX sessions_pending ON sessions (workspace, status, (COALESCE(claimed_at, created_at)));

CREATE TABLE pilot_users (
    username TEXT PRIMARY KEY,
    salt BYTEA NOT NULL,
    digest BYTEA NOT NULL
);

CREATE TABLE pilot_memberships (
    username TEXT NOT NULL REFERENCES pilot_users (username),
    workspace TEXT NOT NULL,
    PRIMARY KEY (username, workspace)
);

CREATE TABLE pilot_owner_sessions (
    digest TEXT PRIMARY KEY,
    expires_at BIGINT NOT NULL,
    username TEXT NOT NULL REFERENCES pilot_users (username)
);
CREATE INDEX pilot_sessions_by_username ON pilot_owner_sessions (username);

CREATE TABLE pilot_caller_links (
    workspace TEXT PRIMARY KEY,
    digest TEXT NOT NULL UNIQUE,
    expires_at BIGINT NOT NULL
);

CREATE TABLE pilot_attempts (
    key TEXT PRIMARY KEY,
    bucket BIGINT NOT NULL,
    count INTEGER NOT NULL
);
