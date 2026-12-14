from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.main import app


class HealthEndpointTest(TestCase):
    def setUp(self) -> None:
        env_patch = patch.dict("os.environ", {
            "DATABASE_URL": "",
            "DATABASE_URL_UNPOOLED": "",
            "NEBIUS_API_KEY": "",
            "NEBIUS_MODEL": "",
            "NEBIUS_BASE_URL": "",
        })
        env_patch.start()
        self.addCleanup(env_patch.stop)

    def test_health_returns_ok_and_unconfigured_status(self) -> None:
        with TestClient(app) as client:
            response = client.get("/api/health")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {
            "status": "ok",
            "llm_configured": False,
            "default_model": "zai-org/GLM-5.3-Flash",
            "default_base_url": "https://api.tokenfactory.us-north1.nebius.com/v1",
        })

    def test_health_reflects_configured_server_key_without_leaking_secret(self) -> None:
        secret = "nebius-super-secret-value"
        with patch.dict("os.environ", {"NEBIUS_API_KEY": secret}), TestClient(app) as client:
            response = client.get("/api/health")

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body["llm_configured"])
        self.assertNotIn(secret, response.text)

    def test_unknown_api_route_returns_404_instead_of_405(self) -> None:
        with TestClient(app) as client:
            response = client.post("/api/does-not-exist")

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["detail"], "API route not found")
