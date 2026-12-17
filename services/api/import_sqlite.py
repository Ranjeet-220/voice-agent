"""Import only durable pilot data from a standalone, read-only SQLite snapshot."""

import argparse
import json
import os
import re
import sqlite3
import sys
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any

from pilot_auth import PASSWORD_DIGEST_BYTES

APP_TABLES = (
    "assistants",
    "business_hours",
    "sessions",
    "pilot_users",
    "pilot_memberships",
    "room_assistants",
    "room_hours",
    "pilot_owner_sessions",
    "pilot_caller_links",
    "pilot_attempts",
)
DURABLE = APP_TABLES[:5]
MIGRATION_LOCK = 2846197102
WRITER_LOCK = 2846197101

WORKSPACE = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")
USERNAME = re.compile(r"[a-z0-9][a-z0-9_.-]{2,63}")
DAY = frozenset(
    ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
)
CLOCK = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")
REASONS = frozenset(("hangup", "silence", "time_limit", "provider_failure", "error"))
OUTCOMES = frozenset(("answered", "no_speech", "failed"))
MAX_INT = 2**31 - 1
MAX_BIGINT = 2**63 - 1

COLUMNS = {
    "assistants": ("workspace", "version", "greeting", "instructions"),
    "business_hours": ("workspace", "version", "days_json"),
    "sessions": (
        "id",
        "workspace",
        "room",
        "caller",
        "mode",
        "status",
        "assistant_version",
        "worker_claimed",
        "claimed_at",
        "completed_by",
        "reason",
        "outcome",
        "duration_ms",
        "created_at",
        "ended_at",
    ),
    "pilot_users": ("username", "salt", "digest"),
    "pilot_memberships": ("username", "workspace"),
}
LEGACY_SESSION_DEFAULTS = {
    "worker_claimed": "0",
    "claimed_at": "NULL",
    "completed_by": "NULL",
}
Counts = dict[str, int]
Row = tuple[Any, ...]


class ImportFailure(Exception):
    """A safe error that includes no source values, path or connection details."""


def _identity(path: Path) -> tuple[int, int, int, int]:
    if any(
        Path(str(path) + suffix).exists() for suffix in ("-wal", "-shm", "-journal")
    ):
        raise ImportFailure(
            "Source must be a standalone SQLite backup without sidecars."
        )
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


@contextmanager
def _source(path: Path) -> Iterator[tuple[sqlite3.Connection, Callable[[], None]]]:
    path = path.resolve(strict=True)
    if not path.is_file():
        raise ImportFailure("Source must be a regular SQLite snapshot file.")
    initial = _identity(path)

    def verify_unchanged() -> None:
        if _identity(path) != initial:
            raise ImportFailure("Source snapshot changed during import.")

    # An immutable backup prevents SQLite from creating journaling sidecars.
    # It must not be a live or writable source database.
    with closing(
        sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)
    ) as db:
        db.execute("PRAGMA query_only = ON")
        db.execute("PRAGMA trusted_schema = OFF")
        db.execute("BEGIN")
        if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise ImportFailure("Source SQLite integrity check failed.")
        yield db, verify_unchanged


def _require(condition: bool, table: str) -> None:
    if not condition:
        raise ImportFailure(f"Invalid durable row in {table}.")


def _text(value: object, maximum: int | None = None) -> bool:
    return (
        isinstance(value, str)
        and bool(value.strip())
        and "\x00" not in value
        and (maximum is None or len(value) <= maximum)
    )


def _int(value: object, maximum: int = MAX_BIGINT) -> bool:
    return type(value) is int and 0 <= value <= maximum


def _match(value: object, pattern: re.Pattern[str]) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _unique_json(items: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in items:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def _valid_hours(raw: object) -> bool:
    if not isinstance(raw, str):
        return False
    try:
        days = json.loads(raw, object_pairs_hook=_unique_json)
    except (ValueError, RecursionError):
        return False
    if not isinstance(days, dict) or not days.keys() <= DAY:
        return False
    for slot in days.values():
        if slot is None:
            continue
        if (
            not isinstance(slot, dict)
            or set(slot) != {"opens", "closes"}
            or not _match(slot["opens"], CLOCK)
            or not _match(slot["closes"], CLOCK)
            or slot["opens"] >= slot["closes"]
        ):
            return False
    return True


def _validate(table: str, row: Row) -> None:
    if table == "assistants":
        workspace, version, greeting, instructions = row
        valid = (
            _match(workspace, WORKSPACE)
            and _int(version, MAX_INT)
            and _text(greeting, 300)
            and _text(instructions, 2000)
        )
    elif table == "business_hours":
        workspace, version, days = row
        valid = (
            _match(workspace, WORKSPACE)
            and _int(version, MAX_INT)
            and _valid_hours(days)
        )
    elif table == "pilot_users":
        username, salt, digest = row
        valid = (
            _match(username, USERNAME)
            and isinstance(salt, bytes)
            and len(salt) == 16
            and isinstance(digest, bytes)
            and len(digest) == PASSWORD_DIGEST_BYTES
        )
    elif table == "pilot_memberships":
        username, workspace = row
        valid = _match(username, USERNAME) and _match(workspace, WORKSPACE)
    else:
        (
            session,
            workspace,
            room,
            caller,
            mode,
            status,
            version,
            claimed,
            claimed_at,
            completed_by,
            reason,
            outcome,
            duration,
            created_at,
            ended_at,
        ) = row
        valid = (
            all(_text(value) for value in (session, room, caller))
            and _match(workspace, WORKSPACE)
            and mode in ("test", "live")
            and status == "completed"
            and _int(version, MAX_INT)
            and _int(claimed, 1)
            and (claimed_at is None or _int(claimed_at))
            and completed_by in (None, "browser", "system", "worker")
            and isinstance(reason, str)
            and reason in REASONS
            and isinstance(outcome, str)
            and outcome in OUTCOMES
            and _int(duration, 86_400_000)
            and _int(created_at)
            and _int(ended_at)
        )
    _require(valid, table)


def _scan(
    db: sqlite3.Connection, emit: Callable[[str, Row], None] | None = None
) -> Counts:
    catalogue = dict(db.execute("SELECT name, type FROM sqlite_schema"))
    tables = set(DURABLE) & catalogue.keys()
    if not tables:
        raise ImportFailure("Source has no recognized durable pilot tables.")
    counts = dict.fromkeys(DURABLE, 0)
    counts["pending_sessions_skipped"] = 0
    owners: set[str] = set()
    session_bindings: set[tuple[str, str, str]] = set()
    for table in DURABLE:
        if table not in tables:
            continue
        if catalogue[table] != "table":
            raise ImportFailure(f"Unexpected source object type for {table}.")
        present = {
            column
            for (column,) in db.execute(
                "SELECT name FROM pragma_table_info(?)", (table,)
            )
        }
        required = set(COLUMNS[table])
        missing = required - present
        defaults = LEGACY_SESSION_DEFAULTS if table == "sessions" else {}
        if not missing <= defaults.keys():
            raise ImportFailure(f"Missing required source columns in {table}.")
        # Identifiers and fallback SQL both come exclusively from the constants above.
        selected = ", ".join(
            col if col in present else defaults[col] for col in COLUMNS[table]
        )
        unique: set[object] = set()
        for row in db.execute(f"SELECT {selected} FROM {table}"):
            if table == "sessions" and row[5] == "pending":
                counts["pending_sessions_skipped"] += 1
                continue
            _validate(table, row)
            key = row[:2] if table == "pilot_memberships" else row[0]
            if key in unique:
                raise ImportFailure(f"Duplicate durable key in {table}.")
            unique.add(key)
            if table == "sessions":
                binding = (row[1], row[2], row[3])
                if binding in session_bindings:
                    raise ImportFailure(
                        "Duplicate completed session workspace/room/caller binding."
                    )
                session_bindings.add(binding)
            if table == "pilot_users":
                owners.add(row[0])
            if table == "pilot_memberships" and row[0] not in owners:
                raise ImportFailure(
                    "Source contains a membership without a pilot owner."
                )
            if emit is not None:
                emit(table, row)
            counts[table] += 1
    return counts


def _insert_sql(table: str) -> str:
    columns = COLUMNS[table]
    names = ", ".join(columns)
    values = ", ".join("%s" for _ in columns)
    return f"INSERT INTO {table} ({names}) VALUES ({values})"


def _import_transaction(
    target: Any, source: sqlite3.Connection, verify_source: Callable[[], None]
) -> Counts:
    # Use the same ordering as deployment: stabilize the schema, then serialize
    # with application writers. The table locks also fence direct SQL writers.
    target.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED READ WRITE")
    target.execute("SET LOCAL lock_timeout = '5s'")
    target.execute("SELECT pg_advisory_xact_lock(%s)", (MIGRATION_LOCK,))
    target.execute("SELECT pg_advisory_xact_lock(%s)", (WRITER_LOCK,))
    from database import DatabaseError, migration_manifest

    try:
        expected = migration_manifest()
    except DatabaseError:
        raise ImportFailure(
            "Local PostgreSQL migration manifest is unavailable."
        ) from None
    applied = target.execute(
        "SELECT version, checksum FROM schema_migrations ORDER BY version"
    ).fetchall()
    if applied != sorted(expected.items()):
        raise ImportFailure("Target migrations are missing or incompatible.")
    target.execute("LOCK TABLE " + ", ".join(APP_TABLES) + " IN ACCESS EXCLUSIVE MODE")
    for table in APP_TABLES:
        if target.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() is not None:
            raise ImportFailure(
                "Target already contains application data; no import performed."
            )

    def insert(table: str, row: Row) -> None:
        target.execute(_insert_sql(table), row)

    counts = _scan(source, insert)
    verify_source()
    return counts


def _apply(
    url: str, source: sqlite3.Connection, verify_source: Callable[[], None]
) -> Counts:
    try:
        import psycopg
    except ImportError:
        raise ImportFailure("Install the API requirements before applying.") from None
    try:
        with psycopg.connect(
            url,
            connect_timeout=5,
            options="-c search_path=public -c statement_timeout=10000",
        ) as target:
            return _import_transaction(target, source, verify_source)
    except psycopg.Error:
        # Drivers may include SQL parameters, user names, or credentials in errors.
        raise ImportFailure(
            "PostgreSQL import failed. Check connectivity, migrations and permissions."
        ) from None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source", required=True, type=Path, help="Standalone SQLite backup"
    )
    parser.add_argument(
        "--apply", action="store_true", help="Import into an empty migrated target"
    )
    args = parser.parse_args(argv)
    target = os.environ.get("DATABASE_URL", "") if args.apply else ""
    if args.apply and not target.strip():
        print("Import failed: set DATABASE_URL for the target.", file=sys.stderr)
        return 1
    try:
        with _source(args.source) as (db, verify_source):
            if args.apply:
                counts = _apply(target, db, verify_source)
            else:
                counts = _scan(db)
                verify_source()
    except ImportFailure as exc:
        print(f"Import failed: {exc}", file=sys.stderr)
        return 1
    except (OSError, sqlite3.Error, ValueError):
        print(
            "Import failed: could not safely read the SQLite snapshot.", file=sys.stderr
        )
        return 1
    print("Applied." if args.apply else "Dry run only; no PostgreSQL connection made.")
    for key, count in counts.items():
        print(f"{key}: {count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
