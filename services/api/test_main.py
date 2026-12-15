from unittest import TestCase

from fastapi.testclient import TestClient

from main import app


class HealthTests(TestCase):
    def test_health_is_public_minimal_and_uncached(self) -> None:
        with TestClient(app) as client:
            response = client.get("/health")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {"status": "ok"})
            self.assertEqual(response.headers["cache-control"], "no-store")

    def test_health_is_read_only(self) -> None:
        with TestClient(app) as client:
            self.assertEqual(client.post("/health").status_code, 405)
