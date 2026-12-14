from unittest import TestCase
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from backend.main import app
from backend.persistence import POOL_CONNECTION_KWARGS, open_checkpointer, open_persistence
from backend.test.llm_fakes import approve_live_plan, mock_llm_pipeline


class PersistenceTest(TestCase):
    def setUp(self) -> None:
        env_patch = patch.dict("os.environ", {
            "DATABASE_URL": "", "DATABASE_URL_UNPOOLED": "",
            "NEBIUS_API_KEY": "", "NEBIUS_MODEL": "",
        })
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
        self.assertEqual(POOL_CONNECTION_KWARGS["connect_timeout"], 15)
        self.assertEqual(POOL_CONNECTION_KWARGS["prepare_threshold"], 0)
        self.assertIs(POOL_CONNECTION_KWARGS["row_factory"], dict_row)
        setup_saver.setup.assert_called_once_with()
        mock_pool_cls.assert_called_once_with(
            conninfo=pooled_url,
            min_size=0,
            max_size=10,
            max_idle=120.0,
            max_lifetime=1800.0,
            timeout=15.0,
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
        with TestClient(app) as client, mock_llm_pipeline():
            missing = client.get("/api/runs/does-not-exist")
            self.assertEqual(missing.status_code, 404)

            paused = client.post("/api/runs", json={"message": "Engineer in Texas"}).json()
            self.assertEqual(paused["status"], "needs_clarification")

            fetched = client.get(f"/api/runs/{paused['thread_id']}")
            self.assertEqual(fetched.status_code, 200)
            self.assertEqual(fetched.json(), paused)

            completed = client.post("/api/runs", json={
                "role": "Data Analyst",
                "location": "Bangalore",
            }).json()
            fetched_done = client.get(f"/api/runs/{completed['thread_id']}")
            self.assertEqual(fetched_done.status_code, 200)
            self.assertEqual(fetched_done.json(), completed)
            self.assertEqual(len(paused["history"]), 2)
            self.assertEqual(paused["history"][0]["sender"], "user")
            self.assertEqual(paused["history"][1]["sender"], "assistant")

    def test_open_persistence_yields_in_memory_and_postgres_store_pair(self) -> None:
        with open_persistence() as (checkpointer, store):
            self.assertIsInstance(checkpointer, InMemorySaver)
            self.assertIsInstance(store, InMemoryStore)

        pooled_url = "postgresql://user:pass@ep-demo-pooler.aws.neon.tech/neondb?sslmode=require"
        direct_url = "postgresql://user:pass@ep-demo.aws.neon.tech/neondb?sslmode=require"
        setup_conn = MagicMock(name="setup_conn")
        pool = MagicMock(name="pool")
        setup_saver = MagicMock(name="setup_saver")
        runtime_saver = MagicMock(name="runtime_saver")
        setup_store = MagicMock(name="setup_store")
        runtime_store = MagicMock(name="runtime_store")

        with (
            patch("backend.persistence.psycopg.connect") as mock_connect,
            patch("backend.persistence.ConnectionPool") as mock_pool_cls,
            patch("backend.persistence.PostgresSaver", side_effect=[setup_saver, runtime_saver]),
            patch("backend.persistence.PostgresStore", side_effect=[setup_store, runtime_store]),
        ):
            mock_connect.return_value.__enter__.return_value = setup_conn
            mock_pool_cls.return_value.__enter__.return_value = pool
            mock_pool_cls.check_connection = ConnectionPool.check_connection

            with open_persistence(database_url=pooled_url, unpooled_url=direct_url) as (checkpointer, store):
                self.assertIs(checkpointer, runtime_saver)
                self.assertIs(store, runtime_store)

        mock_connect.assert_called_once_with(direct_url, **POOL_CONNECTION_KWARGS)
        setup_saver.setup.assert_called_once_with()
        setup_store.setup.assert_called_once_with()

    def test_preferences_store_persists_across_runs_and_isolates_users(self) -> None:
        with TestClient(app) as client, mock_llm_pipeline():
            user_a = {"X-User-Id": "csm-alice"}
            user_b = {"X-User-Id": "csm-bob"}

            self.assertEqual(client.get("/api/preferences", headers=user_a).json(), {
                "preferred_currency": None,
                "work_arrangement": None,
                "max_days": None,
            })

            # Per-run values become preferences only after approval.
            run1 = client.post(
                "/api/runs",
                headers=user_a,
                json={
                    "role": "Data Analyst",
                    "location": "Bangalore",
                    "preferred_currency": "gbp",
                    "work_arrangement": "remote",
                },
            ).json()
            self.assertEqual(run1["status"], "needs_approval")
            self.assertEqual(run1["search_plan"]["preferred_currency"], "GBP")

            self.assertIsNone(client.get("/api/preferences", headers=user_a).json()["preferred_currency"])
            completed = approve_live_plan(client, run1, headers=user_a)
            self.assertEqual(completed["status"], "completed")
            # Store remembers preferences for Alice, not Bob
            self.assertEqual(
                client.get("/api/preferences", headers=user_a).json()["preferred_currency"],
                "GBP",
            )
            self.assertIsNone(
                client.get("/api/preferences", headers=user_b).json()["preferred_currency"],
            )

            # Run 2 for Alice automatically prefills GBP in search_plan
            run2 = client.post(
                "/api/runs",
                headers=user_a,
                json={"message": "Data Analyst in London"},
            ).json()
            self.assertEqual(run2["status"], "needs_approval")
            self.assertEqual(run2["search_plan"]["preferred_currency"], "GBP")

            # PUT and DELETE update/clear preferences cleanly
            updated = client.put(
                "/api/preferences",
                headers=user_a,
                json={"preferred_currency": "EUR", "max_days": 60},
            )
            self.assertEqual(updated.status_code, 200)
            self.assertEqual(updated.json()["preferred_currency"], "EUR")
            self.assertEqual(updated.json()["max_days"], 60)

            # GET /api/runs lists saved threads per user in reverse chronological order
            alice_threads = client.get("/api/runs", headers=user_a).json()
            self.assertEqual(len(alice_threads), 2)
            self.assertEqual(alice_threads[0]["thread_id"], run2["thread_id"])
            self.assertEqual(alice_threads[1]["thread_id"], run1["thread_id"])
            self.assertEqual(alice_threads[1]["artifact_count"], 1)
            self.assertEqual(client.get("/api/runs", headers=user_b).json(), [])

            cleared = client.delete("/api/preferences", headers=user_a)
            self.assertEqual(cleared.status_code, 200)
            self.assertIsNone(cleared.json()["preferred_currency"])
