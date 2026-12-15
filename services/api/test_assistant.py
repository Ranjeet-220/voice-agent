import os
import secrets
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import jwt
from fastapi.testclient import TestClient

from assistant import room_assistant, settings
from main import app


class AssistantTests(TestCase):
    def setUp(self) -> None:
        directory = self.enterContext(TemporaryDirectory())
        code = secrets.token_hex(24)
        self.enterContext(
            patch.dict(
                os.environ,
                DEMO_ACCESS_CODE=code,
                ASSISTANT_DB=str(Path(directory) / "test.db"),
                LIVEKIT_API_KEY="local",
                LIVEKIT_API_SECRET=secrets.token_hex(32),
            )
        )
        self.client = self.enterContext(TestClient(app))
        self.headers = {"Authorization": f"Bearer {code}"}
        self.body = {"greeting": " Welcome! ", "instructions": "Be brief."}

    def test_access(self) -> None:
        for method, path in (
            ("GET", "/assistant"),
            ("PUT", "/assistant"),
            ("POST", "/assistant/preview"),
        ):
            for headers in ({}, {"Authorization": "Bearer wrong"}):
                self.assertEqual(
                    self.client.request(
                        method, path, headers=headers, json=self.body
                    ).status_code,
                    401,
                )
        del os.environ["DEMO_ACCESS_CODE"]
        self.assertEqual(
            self.client.get("/assistant", headers=self.headers).status_code, 503
        )

    def test_validation(self) -> None:
        for patch_data in (
            {"workspace": "other"},
            {"instructions": " "},
            {"greeting": "x" * 301},
            {"instructions": "x" * 2001},
        ):
            self.assertEqual(
                self.client.put(
                    "/assistant", headers=self.headers, json=self.body | patch_data
                ).status_code,
                422,
            )
        self.assertEqual(settings("demo").version, 0)

    def test_rooms_pin_default_and_saved_versions(self) -> None:
        self.client.headers.update(self.headers)

        def grant() -> tuple[str, str]:
            body = self.client.post("/room-grants").json()
            claims = jwt.decode(
                body["token"], os.environ["LIVEKIT_API_SECRET"], algorithms=["HS256"]
            )
            self.assertNotIn("instructions", body)
            self.assertNotIn("Be brief.", str(claims))
            return claims["video"]["room"], claims["sub"]

        initial = grant()
        self.client.put("/assistant", json=self.body).raise_for_status()
        room, caller = grant()
        self.client.put(
            "/assistant", json=self.body | {"instructions": "New"}
        ).raise_for_status()
        latest = grant()
        self.assertEqual(room_assistant("demo", *initial).version, 0)
        pinned = room_assistant("demo", room, caller)
        self.assertEqual(pinned.version, 1)
        self.assertTrue(pinned.instructions == "Be brief.")
        self.assertEqual(room_assistant("demo", *latest).version, 2)
        for scope in (
            ("other", room, caller),
            ("demo", room, latest[1]),
            ("demo", latest[0], caller),
        ):
            with self.assertRaises(PermissionError):
                room_assistant(*scope)
        with (
            patch("assistant.time.time", return_value=4_000_000_000),
            self.assertRaises(PermissionError),
        ):
            room_assistant("demo", room, caller)

    def test_persistence_and_preview(self) -> None:
        self.client.headers.update(self.headers)
        result = self.client.put("/assistant", json=self.body)
        self.assertEqual(result.headers["cache-control"], "no-store")
        self.assertEqual(
            result.json(), self.body | {"greeting": "Welcome!", "version": 1}
        )
        self.assertEqual(self.client.get("/assistant").json(), result.json())
        self.assertEqual(settings("other").version, 0)
        grant = self.client.post("/room-grants").json()
        self.assertNotIn("instructions", grant)
        self.assertEqual(grant["greeting"], "Welcome!")
        response = self.client.post("/assistant/preview")
        self.assertTrue(response.text.startswith("Welcome!"))
        self.assertNotIn("Be brief.", response.text)
        self.client.put("/assistant", json=self.body | {"greeting": "Hi!"})
        self.assertEqual(grant["version"], 1)
        self.assertEqual(self.client.post("/room-grants").json()["version"], 2)
