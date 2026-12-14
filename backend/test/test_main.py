from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.main import app


class HealthEndpointTest(TestCase):
    def setUp(self) -> None:
        env_patch = patch.dict("os.environ", {"DATABASE_URL": "", "DATABASE_URL_UNPOOLED": ""})
        env_patch.start()
        self.addCleanup(env_patch.stop)

    def test_health_returns_ok(self) -> None:
        with TestClient(app) as client:
            response = client.get("/api/health")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})
