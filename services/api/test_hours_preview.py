"""Saved-hours preview must not create calls or use provider credentials."""

import json
import os
import secrets
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from main import app


class SavedHoursPreviewTests(TestCase):
    def setUp(self) -> None:
        root = self.enterContext(TemporaryDirectory())
        self.path = Path(root) / "preview.db"
        codes = {name: secrets.token_hex(25) for name in ("business-a", "business-b")}
        self.enterContext(
            patch.dict(
                os.environ,
                ASSISTANT_DB=str(self.path),
                VOICE_ACCESS_MODE="demo",
                WORKSPACE_ACCESS_CODES=json.dumps(codes),
                DEMO_ACCESS_CODE="",
            )
        )
        os.environ.pop("DATABASE_URL", None)
        self.client = self.enterContext(TestClient(app))
        self.headers = {"Authorization": f"Bearer {codes['business-a']}"}
        self.url = "/workspaces/business-a/hours/preview"

    def test_only_saved_hours_are_used_and_no_call_rows_are_written(self) -> None:
        response = self.client.put(
            "/workspaces/business-a/hours",
            headers=self.headers,
            json={
                "days": {
                    "saturday": None,
                    "sunday": {"opens": "11:00", "closes": "16:30"},
                }
            },
        )
        self.assertEqual(response.status_code, 200)
        expected = {
            "saturday": ("closed", "We are closed on Saturday."),
            "sunday": ("open", "We are open on Sunday from 11 am to 4:30 pm."),
            "monday": ("unconfirmed", "Hours for Monday are not confirmed."),
        }
        for day, (status, answer) in expected.items():
            with self.subTest(day=day):
                result = self.client.post(
                    self.url, json={"day": day}, headers=self.headers
                )
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.headers["Cache-Control"], "no-store")
                self.assertEqual(
                    result.json(),
                    {"day": day, "status": status, "answer": answer, "version": 1},
                )
        with closing(sqlite3.connect(self.path)) as db:
            call_tables = db.execute(
                "SELECT name FROM sqlite_master WHERE name IN "
                "('room_hours','room_assistants','sessions')"
            ).fetchall()
        self.assertEqual(call_tables, [])

    def test_permissions_and_invalid_weekdays(self) -> None:
        self.assertEqual(
            self.client.post(self.url, json={"day": "sunday"}).status_code, 401
        )
        self.assertEqual(
            self.client.post(
                "/workspaces/business-b/hours/preview",
                json={"day": "sunday"},
                headers=self.headers,
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                self.url, json={"day": "tomorrow"}, headers=self.headers
            ).status_code,
            422,
        )

    def test_stale_editor_cannot_overwrite_newer_hours(self) -> None:
        path = "/workspaces/business-a/hours"
        closed: dict[str, object] = {"days": {"sunday": None}}
        opened: dict[str, object] = {
            "days": {"sunday": {"opens": "11:00", "closes": "16:00"}}
        }
        for version, update, stale in [(0, closed, opened), (1, opened, closed)]:
            headers = self.headers | {"X-Hours-Version": str(version)}
            self.assertEqual(
                self.client.put(path, headers=headers, json=update).status_code, 200
            )
            conflict = self.client.put(path, headers=headers, json=stale)
            self.assertEqual(conflict.status_code, 409)
            saved = self.client.get(path, headers=self.headers).json()
            self.assertEqual(saved["days"], update["days"])
            self.assertEqual(saved["version"], version + 1)
