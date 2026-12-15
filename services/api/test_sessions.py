import json
import os
import secrets
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import jwt
from fastapi.testclient import TestClient

from main import app
from sessions import complete_session, record_live_session


class SessionTests(TestCase):
    def setUp(self) -> None:
        directory = self.enterContext(TemporaryDirectory())
        self.code_a = secrets.token_hex(24)
        self.code_b = secrets.token_hex(24)
        self.secret = secrets.token_hex(32)
        self.enterContext(
            patch.dict(
                os.environ,
                WORKSPACE_ACCESS_CODES=json.dumps(
                    {"business-a": self.code_a, "business-b": self.code_b}
                ),
                ASSISTANT_DB=str(Path(directory) / "sessions.db"),
                LIVEKIT_API_KEY="local",
                LIVEKIT_API_SECRET=self.secret,
            )
        )
        self.client = self.enterContext(TestClient(app))
        self.headers_a = {"Authorization": f"Bearer {self.code_a}"}
        self.headers_b = {"Authorization": f"Bearer {self.code_b}"}

    def test_private_test_records_exclude_live_totals_and_block_cross_workspace(
        self,
    ) -> None:
        record_live_session(
            "business-a",
            reason="hangup",
            outcome="answered",
            duration_ms=12_500,
            assistant_version=2,
        )

        grant_a = self.client.post(
            "/workspaces/business-a/room-grants", headers=self.headers_a
        )
        self.assertEqual(grant_a.status_code, 200)
        grant_a_body = grant_a.json()
        claims_a = jwt.decode(
            grant_a_body["token"], self.secret, algorithms=["HS256"]
        )
        room_a, caller_a = claims_a["video"]["room"], claims_a["sub"]

        # Mismatched identity or workspace cannot complete the session.
        for bad_scope in (
            ("business-b", room_a, caller_a),
            ("business-a", "demo-wrong", caller_a),
            ("business-a", room_a, "browser-wrong"),
        ):
            with self.assertRaises(PermissionError):
                complete_session(
                    *bad_scope,
                    reason="hangup",
                    outcome="answered",
                    duration_ms=1000,
                )

        # Cross-workspace HTTP attempts are rejected.
        self.assertEqual(
            self.client.get(
                "/workspaces/business-b/sessions", headers=self.headers_a
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(
                "/sessions", headers=self.headers_a | {"X-Workspace": "business-b"}
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                f"/workspaces/business-b/sessions/{grant_a_body['session_id']}/end",
                headers=self.headers_b,
                json={"reason": "hangup", "outcome": "answered", "duration_ms": 900},
            ).status_code,
            404,
        )

        # Complete via single reporting boundary and verify idempotency.
        ended = complete_session(
            "business-a",
            room_a,
            caller_a,
            reason="hangup",
            outcome="answered",
            duration_ms=3400,
        )
        duplicate = complete_session(
            "business-a",
            room_a,
            caller_a,
            reason="error",
            outcome="failed",
            duration_ms=9999,
        )
        self.assertEqual(ended, duplicate)

        # Record a separate test session in business-b via HTTP endpoint.
        grant_b = self.client.post(
            "/workspaces/business-b/room-grants", headers=self.headers_b
        )
        session_b = grant_b.json()["session_id"]
        end_b = self.client.post(
            f"/workspaces/business-b/sessions/{session_b}/end",
            headers=self.headers_b,
            json={"reason": "silence", "outcome": "no_speech", "duration_ms": 1500},
        )
        self.assertEqual(end_b.status_code, 200)

        review_a = self.client.get(
            "/workspaces/business-a/sessions", headers=self.headers_a
        )
        self.assertEqual(review_a.status_code, 200)
        self.assertEqual(review_a.headers["cache-control"], "no-store")
        body_a = review_a.json()
        self.assertEqual(
            body_a["live_totals"],
            {
                "total_sessions": 1,
                "total_duration_ms": 12_500,
                "answered_sessions": 1,
                "failed_sessions": 0,
            },
        )
        self.assertEqual(len(body_a["test_sessions"]), 1)
        self.assertEqual(body_a["test_sessions"][0]["duration_ms"], 3400)
        self.assertEqual(body_a["test_sessions"][0]["reason"], "hangup")
        self.assertEqual(body_a["test_sessions"][0]["outcome"], "answered")
        serialized_a = json.dumps(body_a)
        self.assertNotIn(caller_a, serialized_a)
        self.assertNotIn(room_a, serialized_a)

        review_b = self.client.get(
            "/workspaces/business-b/sessions", headers=self.headers_b
        )
        body_b = review_b.json()
        self.assertEqual(body_b["live_totals"]["total_sessions"], 0)
        self.assertEqual(len(body_b["test_sessions"]), 1)
        self.assertEqual(body_b["test_sessions"][0]["reason"], "silence")
        self.assertEqual(body_b["test_sessions"][0]["outcome"], "no_speech")

        # Invalid payloads fail validation.
        self.assertEqual(
            self.client.post(
                f"/workspaces/business-b/sessions/{session_b}/end",
                headers=self.headers_b,
                json={"reason": "unknown", "outcome": "answered", "duration_ms": -1},
            ).status_code,
            422,
        )
