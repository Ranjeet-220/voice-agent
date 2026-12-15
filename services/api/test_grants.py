import os
import secrets
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import jwt
from fastapi.testclient import TestClient

from main import app


class Grants(TestCase):
    def setUp(self) -> None:
        directory = self.enterContext(TemporaryDirectory())
        self.code = secrets.token_hex(24)
        self.secret = secrets.token_hex(32)
        self.enterContext(
            patch.dict(
                os.environ,
                ASSISTANT_DB=str(Path(directory) / "grants.db"),
                DEMO_ACCESS_CODE=self.code,
                LIVEKIT_API_KEY="local",
                LIVEKIT_API_SECRET=self.secret,
            )
        )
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

    def test_grants_are_short_lived_and_scoped(self) -> None:
        rooms = set()
        for _ in range(2):
            response = self.client.post(
                "/room-grants", headers=self.headers, json={"room": "other"}
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["cache-control"], "no-store")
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
