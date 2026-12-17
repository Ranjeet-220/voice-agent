"""Integration suite: explicitly supply a disposable VOICE_TEST_DATABASE_URL."""

import hashlib
import os
import secrets
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

import jwt
import psycopg
from fastapi.testclient import TestClient
from psycopg import sql

from assistant import DayHours, HoursUpdate, Settings, hours, room_hours, settings
from main import app
from pilot_auth import COOKIE_NAME, provision_owner
from sessions import (
    claim_session,
    complete_session,
    record_live_session,
    register_session,
)

API = Path(__file__).resolve().parent
URL = os.getenv("VOICE_TEST_DATABASE_URL")
FAILURE_URL = os.getenv("VOICE_TEST_FAILURE_URL")
ORIGIN = "http://127.0.0.1:41327"


class PostgresPilot(unittest.TestCase):
    def setUp(self) -> None:
        failure = (
            self._testMethodName == "test_import_rolls_back_all_tables_on_target_error"
        )
        wanted = "voice_pilot_failure" if failure else "voice_pilot_test"
        target = FAILURE_URL if failure else URL
        assert target
        parsed = urlsplit(target)
        if (
            parsed.scheme not in {"postgres", "postgresql"}
            or parsed.hostname not in {"127.0.0.1", "::1", "localhost"}
            or parsed.path != "/" + wanted
        ):
            self.fail("Use the named, disposable loopback PostgreSQL test databases")
        self.target = target
        with psycopg.connect(self.target) as connection:
            existing = connection.execute(
                "SELECT 1 FROM pg_tables WHERE schemaname='public' LIMIT 1"
            ).fetchone()
        self.assertIsNone(existing, "Refusing to write to a non-empty test database")
        self.env = {
            **os.environ,
            "DATABASE_URL": self.target,
            "VOICE_ACCESS_MODE": "pilot",
            "VOICE_PILOT_ORIGIN": ORIGIN,
            "VOICE_PILOT_COOKIE_SECURE": "0",
            "VOICE_PILOT_MAX_ACTIVE_CALLS": "1",
            "VOICE_PILOT_MAX_GRANTS_PER_MINUTE": "6",
            "VOICE_PILOT_MAX_GRANTS_PER_DAY": "30",
            "LIVEKIT_API_KEY": "integrationfixture",
            "LIVEKIT_API_SECRET": secrets.token_hex(32),
            "LIVEKIT_PUBLIC_URL": "ws://127.0.0.1:7880",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        self.origin = {"Origin": ORIGIN}
        self.password = secrets.token_urlsafe(20)
        self.run_cli("database.py", "migrate")
        self.run_cli("database.py", "migrate")
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.source = Path(self.temp) / "snapshot.sqlite3"
        self.seed_source()

    def run_cli(self, *args: str, ok: bool = True) -> str:
        run = subprocess.run(
            [sys.executable, "-B", str(API / args[0]), *args[1:]],
            env=self.env,
            capture_output=True,
            text=True,
            timeout=45,
            check=False,
        )
        self.assertEqual(run.returncode == 0, ok, run.stdout + run.stderr)
        return run.stdout + run.stderr

    def seed_source(self) -> None:
        with patch.dict(os.environ, {**self.env, "ASSISTANT_DB": str(self.source)}):
            os.environ.pop("DATABASE_URL")
            provision_owner("pilot-a", self.password, ["business-a"])
            provision_owner("pilot-b", self.password, ["business-b"])
            settings(
                "business-a",
                Settings(greeting="Imported A", instructions="Imported rules"),
            )
            hours(
                "business-a",
                HoursUpdate(days={"sunday": DayHours(opens="11:00", closes="16:00")}),
            )
            record_live_session(
                "business-a",
                reason="hangup",
                outcome="answered",
                duration_ms=12500,
                assistant_version=1,
            )
            register_session("business-a", "old-room", "old-caller")
            with TestClient(app, base_url=ORIGIN) as client:
                result = client.post(
                    "/auth/login",
                    json={"username": "pilot-a", "password": self.password},
                    headers=self.origin,
                )
                self.assertEqual(result.status_code, 200)
                self.old_cookie = client.cookies.get(COOKIE_NAME)
                grant = client.post(
                    "/workspaces/business-a/caller-link", headers=self.origin
                )
                self.assertEqual(grant.status_code, 200)
                self.old_link = grant.json()["token"]

    def count(self, table: str) -> int:
        with psycopg.connect(self.target) as db:
            row = db.execute(
                sql.SQL("SELECT COUNT(*) FROM {}").format(sql.Identifier(table))
            ).fetchone()
            assert row is not None
            return int(row[0])

    def test_migrate_copy_and_check_two_workspaces_and_worker_state(self) -> None:
        checksum = hashlib.sha256(self.source.read_bytes()).digest()
        self.run_cli("import_sqlite.py", "--source", str(self.source))
        self.assertEqual(self.count("assistants"), 0)
        self.run_cli("import_sqlite.py", "--source", str(self.source), "--apply")
        self.assertEqual(hashlib.sha256(self.source.read_bytes()).digest(), checksum)
        for table in ("assistants", "business_hours", "sessions"):
            self.assertEqual(self.count(table), 1)
        for table in (
            "room_assistants",
            "room_hours",
            "pilot_owner_sessions",
            "pilot_caller_links",
        ):
            self.assertEqual(self.count(table), 0)
        self.assertEqual(self.count("pilot_users"), 2)
        self.assertEqual(self.count("pilot_memberships"), 2)
        self.run_cli(
            "import_sqlite.py", "--source", str(self.source), "--apply", ok=False
        )

        with patch.dict(os.environ, self.env):
            with (
                TestClient(app, base_url=ORIGIN) as owner,
                TestClient(app, base_url=ORIGIN) as caller,
            ):
                self.assertEqual(owner.get("/ready").status_code, 200)
                caller.cookies.set(COOKIE_NAME, self.old_cookie or "expired")
                self.assertEqual(caller.get("/auth/me").status_code, 401)
                self.assertEqual(
                    caller.post(
                        "/caller/room-grants",
                        json={"token": self.old_link},
                        headers=self.origin,
                    ).status_code,
                    401,
                )
                login = owner.post(
                    "/auth/login",
                    json={"username": "pilot-a", "password": self.password},
                    headers=self.origin,
                )
                self.assertEqual(login.json(), {"workspaces": ["business-a"]})
                self.assertEqual(
                    owner.get("/workspaces/business-b/hours").status_code, 403
                )
                saved = owner.get("/workspaces/business-a/hours")
                self.assertEqual(saved.json()["days"]["sunday"]["opens"], "11:00")
                result = owner.post(
                    "/workspaces/business-a/caller-link", headers=self.origin
                )
                grant = caller.post(
                    "/caller/room-grants",
                    json={"token": result.json()["token"]},
                    headers=self.origin,
                )
                self.assertEqual(grant.status_code, 200)
                blocked_owner = owner.post(
                    "/workspaces/business-a/room-grants", headers=self.origin
                )
                self.assertEqual(blocked_owner.status_code, 429)
                data = grant.json()
                self.assertEqual(data["greeting"], "Imported A")
                claims = jwt.decode(
                    data["token"],
                    self.env["LIVEKIT_API_SECRET"],
                    algorithms=["HS256"],
                    issuer="integrationfixture",
                )
                room, identity = claims["video"]["room"], claims["sub"]
                self.assertEqual(
                    claim_session("business-a", room, identity), data["session_id"]
                )
                self.assertEqual(room_hours("business-a", room, identity).version, 1)
                record = complete_session(
                    "business-a",
                    room,
                    identity,
                    reason="hangup",
                    outcome="answered",
                    duration_ms=3000,
                )
                self.assertEqual(record.duration_ms, 3000)
                self.assertEqual(
                    owner.post(
                        "/workspaces/business-a/room-grants", headers=self.origin
                    ).status_code,
                    200,
                )
                self.assertEqual(
                    caller.get("/workspaces/business-a/sessions").status_code, 401
                )

            def update(i: int) -> int:
                return settings(
                    "business-a",
                    Settings(
                        greeting=f"Concurrent {i}", instructions="Synthetic profile"
                    ),
                ).version

            with ThreadPoolExecutor(max_workers=4) as workers:
                self.assertEqual(sorted(workers.map(update, range(4))), [2, 3, 4, 5])

    def test_import_rolls_back_all_tables_on_target_error(self) -> None:
        with psycopg.connect(self.target) as db:
            db.execute("""
            CREATE FUNCTION reject_test_hour_import() RETURNS trigger LANGUAGE plpgsql AS
            $$ BEGIN RAISE EXCEPTION 'fixture rejects hours'; END; $$
            """)
            db.execute("""
            CREATE TRIGGER reject_test_hours BEFORE INSERT ON business_hours
            FOR EACH ROW EXECUTE FUNCTION reject_test_hour_import()
            """)
        self.run_cli(
            "import_sqlite.py", "--source", str(self.source), "--apply", ok=False
        )
        for table in (
            "assistants",
            "business_hours",
            "sessions",
            "pilot_users",
            "pilot_memberships",
        ):
            self.assertEqual(self.count(table), 0)


if __name__ == "__main__":
    if not URL or not FAILURE_URL:
        raise SystemExit("Set VOICE_TEST_DATABASE_URL and VOICE_TEST_FAILURE_URL.")
    unittest.main()
