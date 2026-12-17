"""SQLite compatibility and explicit PostgreSQL migrations for the API."""

import argparse
import hashlib
import importlib
import os
import re
import sqlite3
import time
from collections.abc import Iterable, Iterator, Sequence
from contextlib import closing, contextmanager
from pathlib import Path
from types import TracebackType
from typing import Any, Literal, Protocol, Self, cast
from urllib.parse import urlsplit

WRITE_LOCK = 2846197101
MIGRATION_LOCK = 2846197102
_MIGRATIONS = Path(__file__).with_name("migrations")
_MIGRATION_NAME = re.compile(r"(\d{4})_[a-z0-9_]+\.sql")


class DatabaseError(RuntimeError):
    """Safe storage error; deliberately excludes URLs and customer data."""


class Cursor(Protocol):
    @property
    def rowcount(self) -> int: ...

    def fetchone(self) -> tuple[Any, ...] | None: ...

    def fetchall(self) -> Sequence[tuple[Any, ...]]: ...

    def __iter__(self) -> Iterator[tuple[Any, ...]]: ...


class Connection:
    def __init__(
        self,
        raw: Any,
        dialect: Literal["sqlite", "postgresql"],
        driver_error: type[Exception],
    ) -> None:
        self._raw = raw
        self.dialect = dialect
        self._driver_error = driver_error

    def execute(self, sql: str, params: Sequence[object] = ()) -> Cursor:
        # All queries are static source literals with parameterized values.
        translated = sql if self.dialect == "sqlite" else sql.replace("?", "%s")
        try:
            result = (
                self._raw.execute(translated, params)
                if params
                else self._raw.execute(translated)
            )
            return cast(Cursor, result)
        except self._driver_error:
            raise DatabaseError("Storage query failed") from None

    def executemany(self, sql: str, params: Iterable[Sequence[object]]) -> None:
        translated = sql if self.dialect == "sqlite" else sql.replace("?", "%s")
        try:
            cursor = self._raw.cursor()
            try:
                cursor.executemany(translated, params)
            finally:
                cursor.close()
        except self._driver_error:
            raise DatabaseError("Storage write failed") from None

    def executescript(self, sql: str) -> None:
        if self.dialect != "sqlite":
            raise DatabaseError("SQLite setup cannot run on PostgreSQL")
        try:
            self._raw.executescript(sql)
        except self._driver_error:
            raise DatabaseError("Storage setup failed") from None

    def begin(self, *, write: bool = False) -> None:
        if self.dialect == "sqlite":
            self.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        elif write:
            self.lock_writes()
        else:
            self.execute("BEGIN")

    def lock_writes(self) -> None:
        """Serialize PostgreSQL critical sections for the private pilot.

        SQLite callers already take its write lock with BEGIN IMMEDIATE where
        required. A later high-throughput design can use per-tenant/row locks.
        """
        if self.dialect == "postgresql":
            self.execute("SELECT pg_advisory_xact_lock(?)", (WRITE_LOCK,))

    def commit(self) -> None:
        try:
            self._raw.commit()
        except self._driver_error:
            raise DatabaseError("Storage commit failed") from None

    def rollback(self) -> None:
        try:
            self._raw.rollback()
        except self._driver_error:
            raise DatabaseError("Storage rollback failed") from None

    def close(self) -> None:
        try:
            self._raw.close()
        except self._driver_error:
            raise DatabaseError("Storage close failed") from None

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if exc_type is None:
            self.commit()
        else:
            self.rollback()


def _postgres_url() -> str | None:
    raw = os.getenv("DATABASE_URL")
    if raw is None:
        return None
    try:
        url = urlsplit(raw)
        _ = url.port
        if (
            url.scheme not in {"postgres", "postgresql"}
            or not url.hostname
            or not url.path.removeprefix("/")
            or url.fragment
            or any(ord(c) <= 32 or c in "\\#" for c in raw)
        ):
            raise ValueError
    except ValueError:
        raise DatabaseError("DATABASE_URL must be a PostgreSQL URL") from None
    return raw


def backend() -> Literal["sqlite", "postgresql"]:
    return "sqlite" if _postgres_url() is None else "postgresql"


def connect() -> Connection:
    url = _postgres_url()
    if url is None:
        try:
            raw = sqlite3.connect(
                os.getenv("ASSISTANT_DB")
                or Path(__file__).with_name("assistant.sqlite3")
            )
        except sqlite3.Error:
            raise DatabaseError("SQLite storage is unavailable") from None
        return Connection(raw, "sqlite", sqlite3.Error)
    try:
        driver = importlib.import_module("psycopg")
    except ImportError:
        raise DatabaseError("PostgreSQL storage requires psycopg 3") from None
    try:
        pg = driver.connect(
            url,
            autocommit=False,
            connect_timeout=5,
            options="-c search_path=public -c statement_timeout=10000",
        )
        pg.isolation_level = driver.IsolationLevel.READ_COMMITTED
    except driver.Error:
        raise DatabaseError("PostgreSQL storage is unavailable") from None
    return Connection(pg, "postgresql", driver.Error)


@contextmanager
def connection_scope(existing: Connection | None = None) -> Iterator[Connection]:
    """Borrow an existing unit of work, otherwise own a connection and transaction."""
    if existing is not None:
        yield existing
    else:
        with closing(connect()) as db, db:
            yield db


def _migration_sources() -> dict[int, tuple[str, str]]:
    sources: dict[int, tuple[str, str]] = {}
    try:
        for path in sorted(_MIGRATIONS.glob("*.sql")):
            name = _MIGRATION_NAME.fullmatch(path.name)
            if name is None:
                raise DatabaseError("Unexpected migration filename")
            version = int(name[1])
            sql = path.read_text(encoding="utf-8")
            if not sql.strip() or version in sources:
                raise DatabaseError("Invalid migration source")
            sources[version] = (hashlib.sha256(sql.encode("utf-8")).hexdigest(), sql)
    except (OSError, UnicodeError):
        raise DatabaseError("Migration source could not be read") from None
    if not sources or sorted(sources) != list(range(1, len(sources) + 1)):
        raise DatabaseError("PostgreSQL migration files must be consecutive")
    return sources


def migration_manifest() -> dict[int, str]:
    return {
        version: checksum for version, (checksum, _) in _migration_sources().items()
    }


def _applied_migrations(db: Connection) -> dict[int, str]:
    return {
        int(row[0]): str(row[1])
        for row in db.execute(
            "SELECT version, checksum FROM schema_migrations ORDER BY version"
        ).fetchall()
    }


def schema_ready(db: Connection | None = None) -> bool:
    """Check the PostgreSQL schema without writing data or applying migrations."""
    if db is None and backend() == "sqlite":
        return True
    with connection_scope(db) as conn:
        if conn.dialect == "sqlite":
            return True
        row = conn.execute(
            "SELECT to_regclass('schema_migrations') IS NOT NULL"
        ).fetchone()
        if row is None or not row[0]:
            return False
        return _applied_migrations(conn) == migration_manifest()


def check_ready() -> None:
    if backend() == "postgresql" and not schema_ready():
        raise DatabaseError("PostgreSQL schema migration is required")


def migrate() -> int:
    if backend() != "postgresql":
        raise DatabaseError(
            "Set DATABASE_URL explicitly before applying PostgreSQL migrations"
        )
    sources = _migration_sources()
    with connection_scope() as db:
        db.execute("SELECT pg_advisory_xact_lock(?)", (MIGRATION_LOCK,))
        db.execute(
            """CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY, checksum TEXT NOT NULL,
                applied_at BIGINT NOT NULL
            )"""
        )
        applied = _applied_migrations(db)
        for version, checksum in applied.items():
            if version not in sources or sources[version][0] != checksum:
                raise DatabaseError(
                    "Applied PostgreSQL migration version or checksum does not match"
                )
        if sorted(applied) != list(range(1, len(applied) + 1)):
            raise DatabaseError("Applied PostgreSQL migrations are incomplete")
        count = 0
        for version, (checksum, sql) in sources.items():
            if version not in applied:
                db.execute(sql)
                db.execute(
                    "INSERT INTO schema_migrations (version, checksum, applied_at) VALUES (?, ?, ?)",
                    (version, checksum, int(time.time())),
                )
                count += 1
        return count


def _cli() -> None:
    parser = argparse.ArgumentParser(description="Manage the voice API storage schema")
    parser.add_argument("action", choices=["migrate"])
    parser.parse_args()
    try:
        print(f"Applied {migrate()} PostgreSQL schema migration(s).")
    except DatabaseError as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    _cli()
