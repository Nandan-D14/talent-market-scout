from unittest import TestCase
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from backend.main import app
from backend.persistence import POOL_CONNECTION_KWARGS, open_checkpointer


class PersistenceTest(TestCase):
    def setUp(self) -> None:
        env_patch = patch.dict("os.environ", {"DATABASE_URL": "", "DATABASE_URL_UNPOOLED": ""})
        env_patch.start()
        self.addCleanup(env_patch.stop)

    def test_open_checkpointer_falls_back_to_in_memory_without_database_url(self) -> None:
        with open_checkpointer() as checkpointer:
            self.assertIsInstance(checkpointer, InMemorySaver)

        with open_checkpointer(database_url="   ") as checkpointer:
            self.assertIsInstance(checkpointer, InMemorySaver)

    def test_open_checkpointer_uses_unpooled_for_setup_and_pooled_for_runtime(self) -> None:
        pooled_url = "postgresql://user:pass@ep-demo-pooler.aws.neon.tech/neondb?sslmode=require"
        direct_url = "postgresql://user:pass@ep-demo.aws.neon.tech/neondb?sslmode=require"
        setup_conn = MagicMock(name="setup_conn")
        pool = MagicMock(name="pool")
        setup_saver = MagicMock(name="setup_saver")
        runtime_saver = MagicMock(name="runtime_saver")

        with (
            patch("backend.persistence.psycopg.connect") as mock_connect,
            patch("backend.persistence.ConnectionPool") as mock_pool_cls,
            patch("backend.persistence.PostgresSaver", side_effect=[setup_saver, runtime_saver]) as mock_saver_cls,
        ):
            mock_connect.return_value.__enter__.return_value = setup_conn
            mock_pool_cls.return_value.__enter__.return_value = pool
            mock_pool_cls.check_connection = ConnectionPool.check_connection

            with open_checkpointer(database_url=pooled_url, unpooled_url=direct_url) as checkpointer:
                self.assertIs(checkpointer, runtime_saver)

        mock_connect.assert_called_once_with(direct_url, **POOL_CONNECTION_KWARGS)
        self.assertEqual(POOL_CONNECTION_KWARGS["autocommit"], True)
        self.assertEqual(POOL_CONNECTION_KWARGS["prepare_threshold"], 0)
        self.assertIs(POOL_CONNECTION_KWARGS["row_factory"], dict_row)
        setup_saver.setup.assert_called_once_with()
        mock_pool_cls.assert_called_once_with(
            conninfo=pooled_url,
            min_size=0,
            max_size=4,
            max_idle=300.0,
            open=False,
            kwargs=POOL_CONNECTION_KWARGS,
            check=ConnectionPool.check_connection,
        )
        self.assertEqual(mock_saver_cls.call_count, 2)
        mock_saver_cls.assert_any_call(setup_conn)
        mock_saver_cls.assert_any_call(pool)

    def test_open_checkpointer_falls_back_to_database_url_for_setup_when_unpooled_missing(self) -> None:
        pooled_url = "postgresql://user:pass@ep-demo-pooler.aws.neon.tech/neondb?sslmode=require"
        setup_saver = MagicMock(name="setup_saver")
        runtime_saver = MagicMock(name="runtime_saver")

        with (
            patch("backend.persistence.psycopg.connect") as mock_connect,
            patch("backend.persistence.ConnectionPool") as mock_pool_cls,
            patch("backend.persistence.PostgresSaver", side_effect=[setup_saver, runtime_saver]),
        ):
            mock_pool_cls.check_connection = ConnectionPool.check_connection
            with open_checkpointer(database_url=pooled_url) as checkpointer:
                self.assertIs(checkpointer, runtime_saver)

        mock_connect.assert_called_once_with(pooled_url, **POOL_CONNECTION_KWARGS)
        setup_saver.setup.assert_called_once_with()

    def test_get_run_returns_persisted_state_and_404_for_unknown_thread(self) -> None:
        with TestClient(app) as client, patch("backend.model.model_settings", return_value=None):
            missing = client.get("/api/runs/does-not-exist")
            self.assertEqual(missing.status_code, 404)

            paused = client.post("/api/runs", json={"message": "Engineer in Texas"}).json()
            self.assertEqual(paused["status"], "needs_clarification")

            fetched = client.get(f"/api/runs/{paused['thread_id']}")
            self.assertEqual(fetched.status_code, 200)
            self.assertEqual(fetched.json(), paused)

            with patch("backend.workflow.summarize_brief", return_value=None):
                completed = client.post("/api/runs", json={
                    "role": "Data Analyst",
                    "location": "Bangalore",
                }).json()
            fetched_done = client.get(f"/api/runs/{completed['thread_id']}")
            self.assertEqual(fetched_done.status_code, 200)
            self.assertEqual(fetched_done.json(), completed)
