from unittest import TestCase

from fastapi.testclient import TestClient

from backend.main import app


class HealthEndpointTest(TestCase):
    def test_health_returns_ok(self) -> None:
        with TestClient(app) as client:
            response = client.get("/api/health")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})
