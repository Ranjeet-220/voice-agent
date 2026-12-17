import json
import os
import secrets
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import jwt
from fastapi.testclient import TestClient

from assistant import (
    pin_assistant,
    room_assistant,
    room_hours,
    room_workspace,
    settings,
)
from main import app


class AssistantTests(TestCase):
    def setUp(self) -> None:
        directory = self.enterContext(TemporaryDirectory())
        code = secrets.token_hex(24)
        self.enterContext(
            patch.dict(
                os.environ,
                DEMO_ACCESS_CODE=code,
                VOICE_ACCESS_MODE="demo",
                ASSISTANT_DB=str(Path(directory) / "test.db"),
                LIVEKIT_API_KEY="local",
                LIVEKIT_API_SECRET=secrets.token_hex(32),
            )
        )
        os.environ.pop("DATABASE_URL", None)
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

    def test_two_workspaces_hours_isolation_and_pinning(self) -> None:
        code_a = secrets.token_hex(24)
        code_b = secrets.token_hex(24)
        headers_a = {"Authorization": f"Bearer {code_a}"}
        headers_b = {"Authorization": f"Bearer {code_b}"}
        with patch.dict(
            os.environ,
            WORKSPACE_ACCESS_CODES=json.dumps(
                {"business-a": code_a, "business-b": code_b}
            ),
        ):
            res_a = self.client.put(
                "/workspaces/business-a/hours",
                headers=headers_a,
                json={
                    "days": {
                        "saturday": {"opens": "09:00", "closes": "17:30"},
                        "sunday": None,
                    }
                },
            )
            self.assertEqual(res_a.status_code, 200)
            self.assertEqual(res_a.headers["cache-control"], "no-store")
            self.assertEqual(res_a.json()["workspace"], "business-a")
            self.assertEqual(res_a.json()["version"], 1)

            res_b = self.client.put(
                "/workspaces/business-b/hours",
                headers=headers_b,
                json={
                    "days": {
                        "saturday": {"opens": "09:00", "closes": "17:30"},
                        "sunday": {"opens": "11:00", "closes": "16:00"},
                    }
                },
            )
            self.assertEqual(res_b.status_code, 200)
            self.assertEqual(res_b.json()["workspace"], "business-b")
            self.assertEqual(res_b.json()["version"], 1)

            self.assertIsNone(
                self.client.get(
                    "/workspaces/business-a/hours", headers=headers_a
                ).json()["days"]["sunday"]
            )
            self.assertEqual(
                self.client.get(
                    "/workspaces/business-b/hours", headers=headers_b
                ).json()["days"]["sunday"],
                {"opens": "11:00", "closes": "16:00"},
            )

            # Reject cross-workspace access via path or X-Workspace header.
            for method, path in (
                ("GET", "/workspaces/business-b/hours"),
                ("PUT", "/workspaces/business-b/hours"),
                ("GET", "/workspaces/business-b/assistant"),
                ("PUT", "/workspaces/business-b/assistant"),
                ("POST", "/workspaces/business-b/assistant/preview"),
                ("POST", "/workspaces/business-b/room-grants"),
            ):
                payload = (
                    {"days": {"sunday": None}}
                    if path.endswith("/hours")
                    else self.body
                    if path.endswith("/assistant")
                    else None
                )
                self.assertEqual(
                    self.client.request(
                        method, path, headers=headers_a, json=payload
                    ).status_code,
                    403,
                )
            self.assertEqual(
                self.client.get(
                    "/hours", headers=headers_a | {"X-Workspace": "business-b"}
                ).status_code,
                403,
            )

            # Reject invalid schedules.
            for bad in (
                {"days": {"sunday": {"opens": "18:00", "closes": "09:00"}}},
                {"days": {"sundy": None}},
                {"days": {"monday": {"opens": "09:00:00", "closes": "17:00"}}},
                {"days": {}, "workspace": "business-a"},
            ):
                self.assertEqual(
                    self.client.put(
                        "/workspaces/business-a/hours", headers=headers_a, json=bad
                    ).status_code,
                    422,
                )

            # Pin schedule per room grant and verify isolation & immutability.
            grant_a = self.client.post(
                "/workspaces/business-a/room-grants", headers=headers_a
            )
            self.assertEqual(grant_a.status_code, 200)
            claims_a = jwt.decode(
                grant_a.json()["token"],
                os.environ["LIVEKIT_API_SECRET"],
                algorithms=["HS256"],
            )
            room_a, caller_a = claims_a["video"]["room"], claims_a["sub"]
            self.client.put(
                "/workspaces/business-a/hours",
                headers=headers_a,
                json={"days": {"sunday": {"opens": "10:00", "closes": "14:00"}}},
            ).raise_for_status()
            pinned_a = room_hours("business-a", room_a, caller_a)
            self.assertEqual(pinned_a.version, 1)
            self.assertIsNone(pinned_a.days["sunday"])
            with self.assertRaises(PermissionError):
                room_hours("business-b", room_a, caller_a)
            with (
                patch("assistant.time.time", return_value=4_000_000_000),
                self.assertRaises(PermissionError),
            ):
                room_hours("business-a", room_a, caller_a)

        # Reject duplicate workspace codes as misconfigured.
        shared = secrets.token_hex(24)
        with patch.dict(
            os.environ,
            WORKSPACE_ACCESS_CODES=json.dumps(
                {"business-a": shared, "business-b": shared}
            ),
        ):
            self.assertEqual(
                self.client.get(
                    "/workspaces/business-a/hours",
                    headers={"Authorization": f"Bearer {shared}"},
                ).status_code,
                503,
            )

    def test_room_workspace_lookup_and_independent_versions(self) -> None:
        code_a = secrets.token_hex(24)
        code_b = secrets.token_hex(24)
        with patch.dict(
            os.environ,
            WORKSPACE_ACCESS_CODES=json.dumps(
                {"business-a": code_a, "business-b": code_b}
            ),
        ):
            headers_a = {"Authorization": f"Bearer {code_a}"}
            headers_b = {"Authorization": f"Bearer {code_b}"}
            # Advance assistant version twice and hours version once (independent counters).
            for i in range(2):
                self.client.put(
                    "/workspaces/business-a/assistant",
                    headers=headers_a,
                    json={"greeting": f"Hi {i}", "instructions": "Be helpful."},
                ).raise_for_status()
            self.client.put(
                "/workspaces/business-a/hours",
                headers=headers_a,
                json={"days": {"sunday": None}},
            ).raise_for_status()
            self.client.put(
                "/workspaces/business-b/hours",
                headers=headers_b,
                json={"days": {"sunday": {"opens": "11:00", "closes": "16:00"}}},
            ).raise_for_status()

            grant_a = self.client.post(
                "/workspaces/business-a/room-grants", headers=headers_a
            )
            claims_a = jwt.decode(
                grant_a.json()["token"],
                os.environ["LIVEKIT_API_SECRET"],
                algorithms=["HS256"],
            )
            room_a, caller_a = claims_a["video"]["room"], claims_a["sub"]

            self.assertEqual(room_workspace(room_a, caller_a), "business-a")
            pinned_assistant = room_assistant("business-a", room_a, caller_a)
            pinned_hours = room_hours("business-a", room_a, caller_a)
            self.assertEqual(pinned_assistant.version, 2)
            self.assertEqual(pinned_hours.version, 1)

            for bad in (
                ("", caller_a),
                (room_a, ""),
                (room_a, "wrong"),
                ("wrong", caller_a),
            ):
                with self.assertRaises(PermissionError):
                    room_workspace(*bad)

            # Ambiguous binding across two workspaces fails closed.
            pin_assistant("business-b", room_a, caller_a, pinned_assistant)
            with self.assertRaises(PermissionError):
                room_workspace(room_a, caller_a)
