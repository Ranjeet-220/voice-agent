import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from fastapi import Request
from fastapi.testclient import TestClient

from main import app
from pilot_auth import (
    CALLER_LINK_TTL,
    COOKIE_NAME,
    SESSION_TTL,
    CallerToken,
    provision_owner,
    rotate_caller_link,
)

ORIGIN = "https://pilot.example.test"
PASSWORD = "owner test password only"
OWNER = "sample-owner"
WORKSPACE = "business-a"
OTHER = "business-b"
DEMO_BEARER = {"Authorization": "Bearer " + "fake-demo-code-" * 3}


class PilotAuthTests(TestCase):
    def setUp(self) -> None:
        directory = self.enterContext(TemporaryDirectory())
        self.enterContext(
            patch.dict(
                "os.environ",
                VOICE_ACCESS_MODE="pilot",
                VOICE_PILOT_ORIGIN=ORIGIN,
                VOICE_PILOT_COOKIE_SECURE="1",
                ASSISTANT_DB=str(Path(directory) / "pilot.db"),
                LIVEKIT_API_KEY="test-livekit",
                LIVEKIT_API_SECRET="not-a-real-secret-" * 3,
                LIVEKIT_PUBLIC_URL="wss://voice.example.test",
                DEMO_ACCESS_CODE=DEMO_BEARER["Authorization"].removeprefix("Bearer "),
                WORKSPACE_ACCESS_CODES="",
            )
        )
        os.environ.pop("DATABASE_URL", None)
        provision_owner(OWNER, PASSWORD, [WORKSPACE])
        self.owner = self.enterContext(TestClient(app, base_url=ORIGIN))
        self.caller = self.enterContext(TestClient(app, base_url=ORIGIN))
        self.origin = {"Origin": ORIGIN}
        self.login_body = {"username": OWNER, "password": PASSWORD}
        self.link_path = f"/workspaces/{WORKSPACE}/caller-link"

    def _sign_in(self) -> str:
        response = self.owner.post(
            "/auth/login", headers=self.origin, json=self.login_body
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"workspaces": [WORKSPACE]})
        cookie = response.headers["set-cookie"].lower()
        for attribute in ("httponly", "secure", "samesite=strict"):
            self.assertIn(attribute, cookie)
        return self.owner.cookies[COOKIE_NAME]

    def _rotate(self) -> str:
        response = self.owner.post(self.link_path, headers=self.origin)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        return str(response.json()["token"])

    def _room_grant(self, token: str) -> int:
        return self.caller.post(
            "/caller/room-grants", headers=self.origin, json={"token": token}
        ).status_code

    def test_health_and_demo_bearer_not_accepted_in_pilot(self) -> None:
        health = self.owner.get("/health")
        self.assertEqual(health.json(), {"status": "ok"})
        self.assertEqual(health.headers["x-voice-access-mode"], "pilot")
        self.assertEqual(self.owner.get("/auth/me").status_code, 401)
        self.assertEqual(
            self.owner.get("/assistant", headers=DEMO_BEARER).status_code, 401
        )
        with patch.dict("os.environ", VOICE_ACCESS_MODE="demo"):
            self.assertEqual(
                self.owner.get("/health").headers["x-voice-access-mode"], "demo"
            )
            self.assertEqual(
                self.owner.get("/assistant", headers=DEMO_BEARER).status_code, 200
            )
            self.assertEqual(self.owner.get("/auth/me").status_code, 404)

    def test_login_scoped_owner_logout_revokes_cookie(self) -> None:
        token = self._sign_in()
        self.assertEqual(self.owner.get("/auth/me").json(), {"workspaces": [WORKSPACE]})
        self.assertEqual(
            self.owner.get(f"/workspaces/{WORKSPACE}/assistant").status_code, 200
        )
        self.assertEqual(
            self.owner.get(f"/workspaces/{OTHER}/assistant").status_code, 403
        )
        self.assertEqual(
            self.owner.post(
                f"/workspaces/{OTHER}/caller-link", headers=self.origin
            ).status_code,
            403,
        )
        self.assertEqual(
            self.owner.post("/auth/logout", headers=self.origin).status_code, 204
        )
        self.caller.cookies.set(COOKIE_NAME, token)
        self.assertEqual(self.caller.get("/auth/me").status_code, 401)

    def test_credential_reset_revokes_old_cookie_and_limits_membership(self) -> None:
        self._sign_in()
        provision_owner(OWNER, PASSWORD, [OTHER, WORKSPACE])
        self.assertEqual(self.owner.get("/auth/me").status_code, 401)
        login = self.owner.post(
            "/auth/login", headers=self.origin, json=self.login_body
        )
        self.assertEqual(login.json(), {"workspaces": [WORKSPACE, OTHER]})
        self.assertEqual(self.owner.get("/assistant").status_code, 403)
        self.assertEqual(
            self.owner.get(
                "/assistant", headers={"X-Workspace": WORKSPACE}
            ).status_code,
            200,
        )
        self.assertEqual(
            self.owner.get(
                f"/workspaces/{OTHER}/assistant", headers={"X-Workspace": WORKSPACE}
            ).status_code,
            403,
        )

    def test_wrong_password_and_expired_session(self) -> None:
        with patch("pilot_auth.time.time", return_value=1_000):
            result = self.owner.post(
                "/auth/login",
                headers=self.origin,
                json={"username": OWNER, "password": "incorrect"},
            )
            self.assertEqual(result.status_code, 401)
            self.assertNotIn("set-cookie", result.headers)
            self._sign_in()
        with patch("pilot_auth.time.time", return_value=1_000 + SESSION_TTL):
            self.assertEqual(self.owner.get("/auth/me").status_code, 401)

    def test_pilot_writes_require_exact_origin(self) -> None:
        wrong = {"Origin": "https://other.example.test"}
        for headers in ({}, wrong):
            response = self.owner.post(
                "/auth/login", headers=headers, json=self.login_body
            )
            self.assertEqual(response.status_code, 403)
        self._sign_in()
        for path, body in (
            ("/auth/logout", None),
            (self.link_path, None),
            ("/caller/room-grants", {"token": "A" * 43}),
        ):
            response = self.owner.post(path, headers=wrong, json=body)
            self.assertEqual(response.status_code, 403)
        body = {"greeting": "Test greeting", "instructions": "Test instructions"}
        path = f"/workspaces/{WORKSPACE}/assistant"
        self.assertEqual(
            self.owner.put(path, headers=wrong, json=body).status_code, 403
        )
        self.assertEqual(
            self.owner.put(path, headers=self.origin, json=body).status_code, 200
        )

    def test_caller_grant_is_scoped_and_rotation_and_expiry_are_enforced(self) -> None:
        self._sign_in()
        self.owner.put(
            f"/workspaces/{WORKSPACE}/assistant",
            headers=self.origin,
            json={
                "greeting": "Business A greeting",
                "instructions": "Use approved hours",
            },
        )
        first = self._rotate()
        grant = self.caller.post(
            "/caller/room-grants", headers=self.origin, json={"token": first}
        )
        self.assertEqual(grant.status_code, 200)
        self.assertEqual(grant.json()["greeting"], "Business A greeting")
        self.assertEqual(grant.headers["cache-control"], "no-store")
        self.assertEqual(
            self.caller.get(
                f"/workspaces/{WORKSPACE}/assistant",
                headers={"Authorization": f"Bearer {first}"},
            ).status_code,
            401,
        )
        self.assertEqual(
            self.caller.post(self.link_path, headers=self.origin).status_code, 401
        )
        second = self._rotate()
        self.assertNotEqual(first, second)
        self.assertEqual(self._room_grant(first), 401)
        self.assertEqual(self._room_grant(second), 200)
        with patch(
            "pilot_auth.time.time", return_value=4_000_000_000 + CALLER_LINK_TTL
        ):
            self.assertEqual(self._room_grant(second), 401)

    def test_sensitive_validation_does_not_echo_credentials(self) -> None:
        credential = "redaction-marker"
        login = self.owner.post(
            "/auth/login",
            headers=self.origin,
            json={**self.login_body, "unexpected": credential},
        )
        call = self.caller.post(
            "/caller/room-grants",
            headers=self.origin,
            json={"token": credential},
        )
        for result in (login, call):
            self.assertEqual(result.status_code, 422)
            self.assertNotIn(credential, result.text)

    def test_calls_are_limited_per_workspace(self) -> None:
        self._sign_in()
        token = self._rotate()
        with patch("pilot_auth.time.time", return_value=1_000):
            for _ in range(6):
                self.assertEqual(self._room_grant(token), 200)
            self.assertEqual(self._room_grant(token), 429)

    def test_full_password_worker_pool_fails_fast(self) -> None:
        with patch("pilot_auth._KDF_SLOTS") as slots:
            slots.acquire.return_value = False
            result = self.owner.post(
                "/auth/login", headers=self.origin, json=self.login_body
            )
            self.assertEqual(result.status_code, 429)
            slots.release.assert_not_called()

    def test_rotation_rechecks_session_after_initial_owner_authorization(self) -> None:
        self._sign_in()

        def rotate_after_revoking(workspace: str, request: Request) -> CallerToken:
            provision_owner(OWNER, PASSWORD, [OTHER])
            return rotate_caller_link(workspace, request)

        with patch("main.rotate_caller_link", side_effect=rotate_after_revoking):
            self.assertEqual(
                self.owner.post(self.link_path, headers=self.origin).status_code, 401
            )
