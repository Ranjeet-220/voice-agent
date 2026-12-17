from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from database import DatabaseError
from main import app


class HealthTests(TestCase):
    def setUp(self) -> None:
        self.enterContext(patch.dict("os.environ", VOICE_ACCESS_MODE="demo"))

    def test_health_is_public_minimal_and_uncached(self) -> None:
        with TestClient(app) as client:
            response = client.get("/health")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {"status": "ok"})
            self.assertEqual(response.headers["cache-control"], "no-store")

    def test_health_is_read_only(self) -> None:
        with TestClient(app) as client:
            self.assertEqual(client.post("/health").status_code, 405)

    def test_readiness_is_separate_and_sanitizes_failure(self) -> None:
        with TestClient(app) as client:
            with patch("main.check_ready", side_effect=DatabaseError("private detail")):
                response = client.get("/ready")
                self.assertEqual(response.status_code, 503)
                self.assertEqual(response.json(), {"detail": "Storage is not ready"})
                self.assertEqual(client.get("/health").status_code, 200)
            with patch("main.check_ready", return_value=None):
                self.assertEqual(client.get("/ready").json(), {"status": "ok"})

    def test_explicit_invalid_database_url_does_not_use_sqlite(self) -> None:
        with TestClient(app) as client:
            for value in ("", "sqlite:///unexpected.db"):
                with (
                    self.subTest(value=value),
                    patch.dict("os.environ", DATABASE_URL=value),
                ):
                    self.assertEqual(client.get("/ready").status_code, 503)
