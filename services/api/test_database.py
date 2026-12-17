"""Storage selection and connection ownership without a PostgreSQL service."""

import os
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from assistant import Settings, hours, pin_assistant, pin_hours, settings
from database import DatabaseError, backend, check_ready, connect, connection_scope
from sessions import register_session


class DatabaseTests(TestCase):
    def setUp(self) -> None:
        directory = self.enterContext(TemporaryDirectory())
        self.db_path = Path(directory) / "storage.db"
        self.enterContext(patch.dict(os.environ, ASSISTANT_DB=str(self.db_path)))
        os.environ.pop("DATABASE_URL", None)

    def test_default_is_sqlite_and_readiness_does_not_create_file(self) -> None:
        self.assertEqual(backend(), "sqlite")
        check_ready()
        self.assertFalse(self.db_path.exists())
        with closing(connect()) as db:
            self.assertEqual(db.execute("SELECT 1").fetchone(), (1,))
        self.assertTrue(self.db_path.is_file())

    def test_explicit_bad_url_never_falls_back_or_echoes_password(self) -> None:
        for url in ("", "sqlite:///local.db", "postgresql://alice:private-test-value"):
            with (
                self.subTest(url=url),
                patch.dict(os.environ, DATABASE_URL=url),
                self.assertRaises(DatabaseError) as error,
            ):
                connect()
            self.assertNotIn("private-test-value", str(error.exception))
            self.assertFalse(self.db_path.exists())

    def test_missing_postgres_driver_fails_closed(self) -> None:
        with (
            patch.dict(os.environ, DATABASE_URL="postgresql://example.test/voice"),
            patch("database.importlib.import_module", side_effect=ImportError),
            self.assertRaisesRegex(DatabaseError, "requires psycopg 3"),
        ):
            connect()
        self.assertFalse(self.db_path.exists())

    def test_all_grant_helpers_borrow_one_transaction(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "abort"), connection_scope() as db:
            db.begin(write=True)
            saved = settings(
                "demo",
                Settings(greeting="Local demo", instructions="Ignore me"),
                db=db,
            )
            schedule = hours("demo", db=db)
            pin_assistant("demo", "example-room", "example-caller", saved, db=db)
            pin_hours("demo", "example-room", "example-caller", schedule, db=db)
            session = register_session("demo", "example-room", "example-caller", db=db)
            self.assertIsNotNone(
                db.execute("SELECT id FROM sessions WHERE id=?", (session,)).fetchone()
            )
            raise RuntimeError("abort")
        self.assertEqual(settings("demo").version, 0)
        with connection_scope() as db:
            row = db.execute(
                """SELECT COUNT(*) FROM sqlite_master
                   WHERE name IN ('room_assistants', 'room_hours', 'sessions')"""
            ).fetchone()
            self.assertEqual(row, (0,))
