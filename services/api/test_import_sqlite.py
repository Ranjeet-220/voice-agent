"""Offline tests for importing a frozen synthetic SQLite backup."""

import io
import json
import sqlite3
import unittest
from collections.abc import Generator
from contextlib import closing, contextmanager, redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from import_sqlite import (
    APP_TABLES,
    MIGRATION_LOCK,
    WRITER_LOCK,
    ImportFailure,
    _apply,
    _scan,
    _source,
    main,
)

SOURCE_DDL = """
CREATE TABLE assistants (workspace TEXT, version INTEGER, greeting TEXT, instructions TEXT);
CREATE TABLE business_hours (workspace TEXT, version INTEGER, days_json TEXT);
CREATE TABLE sessions (
    id TEXT, workspace TEXT, room TEXT, caller TEXT, mode TEXT, status TEXT,
    assistant_version INTEGER, reason TEXT, outcome TEXT, duration_ms INTEGER,
    created_at INTEGER, ended_at INTEGER
);
CREATE TABLE pilot_users (username TEXT, salt BLOB, digest BLOB);
CREATE TABLE pilot_memberships (username TEXT, workspace TEXT);
CREATE TABLE room_assistants (hidden TEXT);
CREATE TABLE room_hours (hidden TEXT);
CREATE TABLE pilot_owner_sessions (hidden TEXT);
CREATE TABLE pilot_caller_links (hidden TEXT);
CREATE TABLE pilot_attempts (hidden TEXT);
"""


class FakePgError(Exception):
    """Represent a driver failure without touching PostgreSQL."""


class FakeResult:
    def __init__(self, rows: list[tuple[object, ...]]) -> None:
        self.rows = rows

    def fetchall(self) -> list[tuple[object, ...]]:
        return self.rows

    def fetchone(self) -> tuple[object, ...] | None:
        return self.rows[0] if self.rows else None


class FakePg:
    def __init__(self) -> None:
        self.version = 1
        self.checksum = "expected-checksum"
        self.nonempty: str | None = None
        self.fail_insert = False
        self.committed: list[tuple[str, tuple[object, ...]]] = []
        self.staged: list[tuple[str, tuple[object, ...]]] = []
        self.commands: list[tuple[str, tuple[object, ...]]] = []
        self.connection_calls = 0

    @contextmanager
    def connect(
        self, _: str, *, connect_timeout: int, options: str
    ) -> Generator["FakePg", None, None]:
        self.connection_calls += 1
        assert connect_timeout == 5
        assert options == "-c search_path=public -c statement_timeout=10000"
        try:
            yield self
        except BaseException:
            self.staged.clear()
            raise
        else:
            self.committed.extend(self.staged)
            self.staged.clear()

    def execute(self, sql: str, params: tuple[object, ...] = ()) -> FakeResult:
        self.commands.append((sql, params))
        if sql.startswith("SELECT version"):
            return FakeResult([(self.version, self.checksum)])
        if sql.startswith("SELECT 1 FROM"):
            return FakeResult([(1,)] if sql.split()[3] == self.nonempty else [])
        if sql.startswith("INSERT INTO"):
            table = sql.split()[2]
            if table == "pilot_memberships" and self.fail_insert:
                raise FakePgError("private target details")
            self.staged.append((table, params))
        return FakeResult([])


class ImportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.snapshot = self.directory / "pilot #snapshot.sqlite"
        with closing(sqlite3.connect(self.snapshot)) as db, db:
            db.executescript(SOURCE_DDL)
            db.execute(
                "INSERT INTO assistants VALUES (?, ?, ?, ?)",
                ("business-a", 5, "Private greeting", "Private instructions"),
            )
            db.execute(
                "INSERT INTO business_hours VALUES (?, ?, ?)",
                ("business-a", 7, json.dumps({"sunday": None})),
            )
            db.executemany(
                "INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        "completed-1",
                        "business-a",
                        "room",
                        "caller",
                        "test",
                        "completed",
                        5,
                        "hangup",
                        "answered",
                        1000,
                        2000,
                        2001,
                    ),
                    (
                        "pending-1",
                        "business-a",
                        "room2",
                        "caller2",
                        "test",
                        "pending",
                        5,
                        None,
                        None,
                        None,
                        3000,
                        None,
                    ),
                ],
            )
            db.execute(
                "INSERT INTO pilot_users VALUES (?, ?, ?)",
                ("owner-a", b"s" * 16, b"d" * 64),
            )
            db.execute("INSERT INTO pilot_memberships VALUES ('owner-a','business-a')")
            for table in APP_TABLES[5:]:
                db.execute(f"INSERT INTO {table} VALUES ('volatile synthetic state')")
        self.pg = FakePg()
        self.enterContext(
            patch.dict(
                "sys.modules",
                {
                    "database": SimpleNamespace(
                        DatabaseError=RuntimeError,
                        migration_manifest=lambda: {1: "expected-checksum"},
                    )
                },
            )
        )
        self.enterContext(
            patch.dict(
                "sys.modules",
                {
                    "psycopg": SimpleNamespace(
                        connect=self.pg.connect, Error=FakePgError
                    )
                },
            )
        )

    def _apply(self) -> dict[str, int]:
        with _source(self.snapshot) as (source, verify):
            return _apply("postgresql://synthetic.invalid/pilot", source, verify)

    def test_dry_run_keeps_snapshot_bytes_and_never_connects(self) -> None:
        original = self.snapshot.read_bytes()
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(main(["--source", str(self.snapshot)]), 0)
        self.assertIn("sessions: 1", out.getvalue())
        self.assertIn("pending_sessions_skipped: 1", out.getvalue())
        self.assertNotIn("Private greeting", out.getvalue())
        self.assertNotIn("owner-a", out.getvalue())
        self.assertEqual(self.pg.connection_calls, 0)
        self.assertEqual(self.snapshot.read_bytes(), original)
        self.assertEqual(list(self.directory.iterdir()), [self.snapshot])

    def test_apply_imports_only_durable_and_maps_older_columns(self) -> None:
        counts = self._apply()
        self.assertEqual(counts["pending_sessions_skipped"], 1)
        self.assertEqual(
            [table for table, _ in self.pg.committed], list(APP_TABLES[:5])
        )
        self.assertEqual(self.pg.committed[2][1][7:10], (0, None, None))
        self.assertEqual(self.pg.committed[3][1][1:], (b"s" * 16, b"d" * 64))
        self.assertEqual(
            self.pg.commands[2:4],
            [
                ("SELECT pg_advisory_xact_lock(%s)", (MIGRATION_LOCK,)),
                ("SELECT pg_advisory_xact_lock(%s)", (WRITER_LOCK,)),
            ],
        )
        self.assertIn("ACCESS EXCLUSIVE MODE", self.pg.commands[5][0])

    def test_nonempty_even_if_only_volatile_rows_and_unmigrated_target(self) -> None:
        self.pg.nonempty = "pilot_caller_links"
        with self.assertRaisesRegex(ImportFailure, "already contains"):
            self._apply()
        self.pg.nonempty = None
        self.pg.version = 2
        with self.assertRaisesRegex(ImportFailure, "migrations"):
            self._apply()
        self.pg.version = 1
        self.pg.checksum = "wrong-checksum"
        with self.assertRaisesRegex(ImportFailure, "migrations"):
            self._apply()
        self.assertEqual(self.pg.committed, [])

    def test_insert_error_and_later_validation_error_roll_back(self) -> None:
        self.pg.fail_insert = True
        with self.assertRaisesRegex(ImportFailure, "PostgreSQL import failed"):
            self._apply()
        self.assertEqual(self.pg.committed, [])
        self.pg.fail_insert = False
        with closing(sqlite3.connect(self.snapshot)) as db, db:
            db.execute("UPDATE pilot_memberships SET username='other'")
        with self.assertRaisesRegex(ImportFailure, "without a pilot owner"):
            self._apply()
        self.assertEqual(self.pg.committed, [])

    def test_old_snapshot_may_omit_optional_tables(self) -> None:
        with closing(sqlite3.connect(self.snapshot)) as db, db:
            for table in (
                "pilot_memberships",
                "pilot_users",
                "sessions",
                "business_hours",
            ):
                db.execute(f"DROP TABLE {table}")
        with _source(self.snapshot) as (source, _):
            counts = _scan(source)
        self.assertEqual(sum(counts.values()), 1)

    def test_validation_failure_cannot_echo_bad_hours_or_write_target(self) -> None:
        with closing(sqlite3.connect(self.snapshot)) as db, db:
            db.execute("UPDATE business_hours SET days_json='private malformed hours'")
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(main(["--source", str(self.snapshot)]), 1)
        self.assertIn("business_hours", err.getvalue())
        self.assertNotIn("private malformed hours", err.getvalue())
        self.assertEqual(self.pg.connection_calls, 0)

    def test_legacy_duplicate_room_binding_rejected_in_dry_run_and_apply(self) -> None:
        with closing(sqlite3.connect(self.snapshot)) as db, db:
            db.execute("""INSERT INTO sessions
                SELECT 'completed-2', workspace, room, caller, mode, status,
                    assistant_version, reason, outcome, duration_ms, created_at, ended_at
                FROM sessions WHERE id='completed-1'""")
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(main(["--source", str(self.snapshot)]), 1)
        self.assertIn("Duplicate completed session", err.getvalue())
        self.assertNotIn("business-a", err.getvalue())
        self.assertEqual(self.pg.connection_calls, 0)
        with self.assertRaisesRegex(ImportFailure, "Duplicate completed session"):
            self._apply()
        self.assertEqual(self.pg.committed, [])

    def test_live_or_changed_source_rejected(self) -> None:
        sidecar = Path(str(self.snapshot) + "-wal")
        sidecar.write_bytes(b"stub")
        with self.assertRaisesRegex(ImportFailure, "standalone"):
            self._apply()
        sidecar.unlink()
        with _source(self.snapshot) as (_, verify):
            sidecar.write_bytes(b"stub")
            with self.assertRaisesRegex(ImportFailure, "standalone"):
                verify()
