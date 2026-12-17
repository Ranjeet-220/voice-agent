import os
import secrets
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import jwt
from fastapi.testclient import TestClient

from database import DatabaseError
from main import app


class Grants(TestCase):
    def setUp(self) -> None:
        directory = self.enterContext(TemporaryDirectory())
        self.path = Path(directory) / "grants.db"
        self.code = secrets.token_hex(24)
        self.secret = secrets.token_hex(32)
        self.enterContext(
            patch.dict(
                os.environ,
                VOICE_ACCESS_MODE="demo",
                ASSISTANT_DB=str(self.path),
                DEMO_ACCESS_CODE=self.code,
                LIVEKIT_API_KEY="local",
                LIVEKIT_PUBLIC_URL="ws://127.0.0.1:7880",
                LIVEKIT_API_SECRET=self.secret,
            )
        )
        os.environ.pop("DATABASE_URL", None)
        self.client = self.enterContext(TestClient(app))
        self.headers = {"Authorization": f"Bearer {self.code}"}

    def test_requires_valid_code(self) -> None:
        for headers in ({}, {"Authorization": "Bearer invalid"}):
            self.assertEqual(
                self.client.post("/room-grants", headers=headers).status_code, 401
            )

    def test_missing_configuration_fails_closed(self) -> None:
        del os.environ["LIVEKIT_API_SECRET"]
        self.assertEqual(
            self.client.post("/room-grants", headers=self.headers).status_code, 503
        )

    def test_grant_rolls_back_both_pins_when_session_write_fails(self) -> None:
        self.assertEqual(
            self.client.post("/room-grants", headers=self.headers).status_code, 200
        )
        with patch("main.register_session", side_effect=DatabaseError("test failure")):
            response = self.client.post("/room-grants", headers=self.headers)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("token", response.json())
        with closing(sqlite3.connect(self.path)) as db:
            for query in (
                "SELECT COUNT(*) FROM room_assistants",
                "SELECT COUNT(*) FROM room_hours",
                "SELECT COUNT(*) FROM sessions",
            ):
                self.assertEqual(db.execute(query).fetchone()[0], 1)

    def test_configured_public_audio_url_is_returned(self) -> None:
        endpoint = "wss://audio.example.test"
        with patch.dict(os.environ, LIVEKIT_PUBLIC_URL=endpoint):
            response = self.client.post("/room-grants", headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["server_url"], endpoint)

    def test_unsafe_or_invalid_audio_url_fails_closed(self) -> None:
        for endpoint in (
            "ws://audio.example.test",
            "https://audio.example.test",
            "wss://secret:pass@audio.example.test",
            "wss://audio.example.test:bad",
            "wss://audio.example.test/?key=secret",
        ):
            with self.subTest(endpoint=endpoint):
                with patch.dict(os.environ, LIVEKIT_PUBLIC_URL=endpoint):
                    response = self.client.post("/room-grants", headers=self.headers)
                self.assertEqual(response.status_code, 503)
                self.assertNotIn("token", response.json())

    def test_grants_are_short_lived_and_scoped(self) -> None:
        rooms = set()
        for _ in range(2):
            response = self.client.post(
                "/room-grants", headers=self.headers, json={"room": "other"}
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["cache-control"], "no-store")
            self.assertEqual(response.json()["server_url"], "ws://127.0.0.1:7880")
            claims = jwt.decode(
                response.json()["token"],
                self.secret,
                algorithms=["HS256"],
                issuer="local",
            )
            self.assertTrue(0 < claims["exp"] - time.time() <= 60)
            video = claims["video"]
            self.assertTrue(video["room"].startswith("demo-"))
            rooms.add(video["room"])
            self.assertEqual(video["canPublishSources"], ["microphone"])
            self.assertFalse(video["canPublishData"])
            self.assertFalse(video.get("roomAdmin"))
            agent = claims["roomConfig"]["agents"][0]
            self.assertEqual(agent["metadata"], claims["sub"])
            self.assertEqual(agent["agentName"], "local-tone")
        self.assertEqual(len(rooms), 2)
