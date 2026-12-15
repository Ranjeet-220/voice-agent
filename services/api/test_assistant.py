import os
import secrets
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from assistant import settings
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

    def test_access(self):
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

    def test_validation(self):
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

    def test_persistence_and_preview(self):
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
