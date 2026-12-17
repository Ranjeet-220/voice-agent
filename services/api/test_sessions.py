import json
import os
import secrets
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import jwt
from fastapi.testclient import TestClient

from main import app
from sessions import (
    ABANDONED_SESSION_TTL,
    claim_session,
    complete_session,
    finish_session_by_id,
    record_live_session,
    register_session,
    review_sessions,
)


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
                VOICE_ACCESS_MODE="demo",
                ASSISTANT_DB=str(Path(directory) / "sessions.db"),
                LIVEKIT_API_KEY="local",
                LIVEKIT_API_SECRET=self.secret,
            )
        )
        os.environ.pop("DATABASE_URL", None)
        self.client = self.enterContext(TestClient(app))
        self.headers_a = {"Authorization": f"Bearer {self.code_a}"}
        self.headers_b = {"Authorization": f"Bearer {self.code_b}"}

    def test_history_cleanup_never_finalizes_a_pending_live_call(self) -> None:
        with patch("sessions.time.time", return_value=1000):
            register_session("business-a", "live-room", "live-caller", mode="live")
            stale = register_session("business-a", "old-test", "caller")
        with patch("sessions.time.time", return_value=1000 + ABANDONED_SESSION_TTL):
            review = review_sessions("business-a")
            self.assertEqual([r.id for r in review.test_sessions], [stale])
            self.assertEqual(review.live_totals.total_sessions, 0)
            register_session("business-a", "new-test", "caller")
            self.assertEqual(
                review_sessions("business-a").live_totals.total_sessions, 0
            )
            complete_session(
                "business-a",
                "live-room",
                "live-caller",
                reason="hangup",
                outcome="answered",
                duration_ms=185000,
            )
            totals = review_sessions("business-a").live_totals
            self.assertEqual(totals.total_sessions, 1)
            self.assertEqual(totals.total_duration_ms, 185000)
            self.assertEqual(totals.failed_sessions, 0)

    def test_invalid_worker_result_does_not_corrupt_history(self) -> None:
        scope = ("business-a", "worker-room", "caller")
        register_session(*scope)
        for duration in (-1, 86_400_001):
            with self.assertRaises(ValueError):
                complete_session(
                    *scope, reason="hangup", outcome="answered", duration_ms=duration
                )
        self.assertEqual(review_sessions("business-a").test_sessions, [])
        final = complete_session(
            *scope, reason="hangup", outcome="answered", duration_ms=1500
        )
        self.assertEqual(review_sessions("business-a").test_sessions, [final])

    def test_concurrent_browser_and_worker_end_keep_one_worker_record(self) -> None:
        scope = ("business-a", "race-room", "caller")
        session_id = register_session(*scope)
        with ThreadPoolExecutor(max_workers=2) as pool:
            browser = pool.submit(
                finish_session_by_id,
                "business-a",
                session_id,
                reason="error",
                outcome="failed",
                duration_ms=10,
            )
            worker = pool.submit(
                complete_session,
                *scope,
                reason="hangup",
                outcome="answered",
                duration_ms=2300,
            )
            self.assertIsNotNone(browser.result())
            final = worker.result()
        self.assertEqual(final.duration_ms, 2300)
        self.assertEqual(final.outcome, "answered")
        self.assertEqual(review_sessions("business-a").test_sessions, [final])

    def test_end_reconciles_expired_worker_claim_without_history_read(self) -> None:
        with patch("sessions.time.time", return_value=1000):
            grant = self.client.post(
                "/workspaces/business-a/room-grants", headers=self.headers_a
            )
            self.assertEqual(grant.status_code, 200)
            data = grant.json()
            claims = jwt.decode(data["token"], self.secret, algorithms=["HS256"])
            self.assertEqual(
                claim_session("business-a", claims["video"]["room"], claims["sub"]),
                data["session_id"],
            )
        end = f"/workspaces/business-a/sessions/{data['session_id']}/end"
        body = {"reason": "hangup", "outcome": "answered", "duration_ms": 800}
        with patch("sessions.time.time", return_value=999 + ABANDONED_SESSION_TTL):
            active = self.client.post(end, headers=self.headers_a, json=body)
        self.assertEqual(active.status_code, 409)
        with patch("sessions.time.time", return_value=1000 + ABANDONED_SESSION_TTL):
            stale = self.client.post(end, headers=self.headers_a, json=body)
            repeat = self.client.post(end, headers=self.headers_a, json=body)
        self.assertEqual(stale.status_code, 200)
        self.assertEqual(stale.json()["reason"], "error")
        self.assertEqual(stale.json()["outcome"], "failed")
        self.assertEqual(stale.json()["duration_ms"], 0)
        self.assertEqual(repeat.json(), stale.json())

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
        claims_a = jwt.decode(grant_a_body["token"], self.secret, algorithms=["HS256"])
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

    def test_worker_claim_ownership_and_abandoned_sessions(self) -> None:
        # Claimed session blocks browser finalization (409) and lets worker finalize authoritatively.
        grant_a = self.client.post(
            "/workspaces/business-a/room-grants", headers=self.headers_a
        )
        session_a = grant_a.json()["session_id"]
        claims_a = jwt.decode(
            grant_a.json()["token"], self.secret, algorithms=["HS256"]
        )
        room_a, caller_a = claims_a["video"]["room"], claims_a["sub"]

        self.assertEqual(claim_session("business-a", room_a, caller_a), session_a)
        # Idempotent re-claim succeeds.
        self.assertEqual(claim_session("business-a", room_a, caller_a), session_a)
        with self.assertRaises(PermissionError):
            claim_session("business-b", room_a, caller_a)

        browser_race = self.client.post(
            f"/workspaces/business-a/sessions/{session_a}/end",
            headers=self.headers_a,
            json={"reason": "hangup", "outcome": "answered", "duration_ms": 800},
        )
        self.assertEqual(browser_race.status_code, 409)

        worker_done = complete_session(
            "business-a",
            room_a,
            caller_a,
            reason="provider_failure",
            outcome="failed",
            duration_ms=1250,
        )
        self.assertEqual(worker_done.reason, "provider_failure")
        self.assertEqual(worker_done.outcome, "failed")

        # Browser posting after worker completed returns worker's authoritative record.
        after_worker = self.client.post(
            f"/workspaces/business-a/sessions/{session_a}/end",
            headers=self.headers_a,
            json={"reason": "hangup", "outcome": "answered", "duration_ms": 999},
        )
        self.assertEqual(after_worker.status_code, 200)
        self.assertEqual(after_worker.json()["reason"], "provider_failure")
        self.assertEqual(after_worker.json()["outcome"], "failed")

        # Even if browser finalized right before claim_session, worker completion overrides it.
        grant_b = self.client.post(
            "/workspaces/business-b/room-grants", headers=self.headers_b
        )
        session_b = grant_b.json()["session_id"]
        claims_b = jwt.decode(
            grant_b.json()["token"], self.secret, algorithms=["HS256"]
        )
        room_b, caller_b = claims_b["video"]["room"], claims_b["sub"]
        early_browser = self.client.post(
            f"/workspaces/business-b/sessions/{session_b}/end",
            headers=self.headers_b,
            json={"reason": "hangup", "outcome": "no_speech", "duration_ms": 100},
        )
        self.assertEqual(early_browser.status_code, 200)
        claim_session("business-b", room_b, caller_b)
        authoritative = complete_session(
            "business-b",
            room_b,
            caller_b,
            reason="provider_failure",
            outcome="failed",
            duration_ms=420,
        )
        self.assertEqual(authoritative.reason, "provider_failure")
        self.assertEqual(authoritative.outcome, "failed")

        # Browser cannot finalize live-mode sessions.
        live_id = register_session(
            "business-a", "live-room-1", "caller-live", mode="live"
        )
        self.assertEqual(
            self.client.post(
                f"/workspaces/business-a/sessions/{live_id}/end",
                headers=self.headers_a,
                json={"reason": "hangup", "outcome": "answered", "duration_ms": 500},
            ).status_code,
            404,
        )

        # Abandoned pending session expires cleanly as error/failed when reviewed later.
        grant_stale = self.client.post(
            "/workspaces/business-b/room-grants", headers=self.headers_b
        )
        stale_id = grant_stale.json()["session_id"]
        with patch("sessions.time.time", return_value=4_000_000_000):
            review = self.client.get(
                "/workspaces/business-b/sessions", headers=self.headers_b
            )
            self.assertEqual(review.status_code, 200)
            ids = {item["id"]: item for item in review.json()["test_sessions"]}
            self.assertIn(stale_id, ids)
            self.assertEqual(ids[stale_id]["reason"], "error")
            self.assertEqual(ids[stale_id]["outcome"], "failed")
