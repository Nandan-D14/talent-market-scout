import json
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.adzuna import SearchPage
from backend.main import app
from backend.test.llm_fakes import _fake_brief_synthesis
from backend.model import (
    ModelSettings,
    supports_reasoning_effort,
    build_model_override,
    validate_base_url,
)
from backend.runs.graph import workflow


class ByokValidationTest(TestCase):
    def test_validate_base_url_accepts_public_https_and_strips_slash(self) -> None:
        self.assertEqual(
            validate_base_url("  https://api.openai.com/v1/ "),
            "https://api.openai.com/v1",
        )
        self.assertEqual(
            validate_base_url("https://generativelanguage.googleapis.com/v1beta/openai"),
            "https://generativelanguage.googleapis.com/v1beta/openai",
        )

    def test_validate_base_url_rejects_ssrf_and_non_https_targets(self) -> None:
        invalid_urls = [
            "http://api.openai.com/v1",
            "https://localhost/v1",
            "https://localhost:8080/v1",
            "https://127.0.0.1/v1",
            "https://[::1]/v1",
            "https://[::ffff:127.0.0.1]/v1",
            "https://169.254.169.254/latest/meta-data",
            "https://10.0.0.1/v1",
            "https://service.internal/v1",
            "https://user:pass@api.openai.com/v1",
            "https://api.openai.com/v1?foo=bar",
        ]
        for bad_url in invalid_urls:
            with self.subTest(url=bad_url):
                with self.assertRaises(ValueError):
                    validate_base_url(bad_url)

    def test_build_model_override_requires_api_key(self) -> None:
        self.assertIsNone(
            build_model_override("", model="gpt-4o-mini", base_url="https://api.openai.com/v1")
        )
        self.assertIsNone(
            build_model_override("   ", model="gpt-4o-mini", base_url="http://127.0.0.1")
        )
        override = build_model_override(
            "sk-user-key",
            model="gpt-4o-mini",
            base_url="https://api.openai.com/v1/",
        )
        self.assertEqual(
            override,
            ModelSettings(
                model="gpt-4o-mini",
                api_key="sk-user-key",
                base_url="https://api.openai.com/v1",
            ),
        )

    def testsupports_reasoning_effort(self) -> None:
        self.assertTrue(supports_reasoning_effort(ModelSettings(
            model="zai-org/GLM-5.3-Flash",
            api_key="k",
            base_url="https://api.tokenfactory.us-north1.nebius.com/v1",
        )))
        self.assertFalse(supports_reasoning_effort(ModelSettings(
            model="gpt-4o-mini",
            api_key="k",
            base_url="https://api.openai.com/v1",
        )))
        self.assertFalse(supports_reasoning_effort(ModelSettings(
            model="gemini-2.5-flash",
            api_key="k",
            base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        )))


class ByokPropagationTest(TestCase):
    def setUp(self) -> None:
        env_patch = patch.dict("os.environ", {
            "DATABASE_URL": "",
            "DATABASE_URL_UNPOOLED": "",
            "NEBIUS_API_KEY": "",
            "NEBIUS_MODEL": "",
            "NEBIUS_BASE_URL": "",
            "ADZUNA_APP_ID": "test",
            "ADZUNA_APP_KEY": "test",
        })
        env_patch.start()
        self.addCleanup(env_patch.stop)

    def test_invalid_base_url_header_returns_422(self) -> None:
        with TestClient(app) as client:
            resp = client.post(
                "/api/runs",
                headers={
                    "X-LLM-Api-Key": "sk-test",
                    "X-LLM-Base-Url": "http://127.0.0.1:8080/v1",
                },
                json={"message": "Data Analyst in Austin"},
            )
        self.assertEqual(resp.status_code, 422)

    def test_byok_headers_propagate_across_start_and_parallel_stream_without_persisting_key(self) -> None:
        byok_key = "byok-secret-test-key"
        byok_model = "gpt-4o-mini"
        byok_url = "https://api.openai.com/v1"
        byok_headers = {
            "X-User-Id": "byok-csm",
            "X-LLM-Api-Key": byok_key,
            "X-LLM-Model": byok_model,
            "X-LLM-Base-Url": byok_url,
        }

        # 45 postings force 2 parallel batches via LangGraph Send("analyze_batch", ...)
        postings = [
            {
                "id": f"job-{i}",
                "title": "Civil Engineer",
                "company": {"display_name": f"Civic Works {i % 5}"},
                "description": f"Requires AutoCAD and Civil 3D on project {i}.",
                "created": "2026-12-10T10:00:00Z",
            }
            for i in range(45)
        ]
        jobs_page = SearchPage(count=45, results=postings)
        seen_settings: list[tuple[str, str, str]] = []
        seen_payload_keys: list[set[str]] = []

        async def fake_completion(settings: ModelSettings, payload: dict) -> dict:
            seen_settings.append((settings.api_key, settings.model, settings.base_url))
            seen_payload_keys.append(set(payload.keys()))
            user_data = json.loads(payload["messages"][1]["content"])
            if "postings" in user_data:
                return {
                    "choices": [{
                        "message": {
                            "content": json.dumps({
                                "postings": [
                                    {
                                        "id": row["id"],
                                        "skills": [
                                            {"name": "AutoCAD", "priority": "required", "excerpt": "AutoCAD"}
                                        ],
                                    }
                                    for row in user_data["postings"]
                                ]
                            })
                        }
                    }]
                }
            if "demand" in user_data:
                return {
                    "choices": [{
                        "message": {
                            "content": json.dumps(_fake_brief_synthesis(user_data))
                        }
                    }]
                }
            if "candidate_variants" in user_data:
                return {
                    "choices": [{
                        "message": {
                            "content": json.dumps({
                                "titles": ["Civil Engineer", "Senior Civil Engineer", "Civil Engineer II"],
                                "max_days": 90,
                                "rationale": "Covers Civil Engineer roles and equivalents in Austin up to 90 days.",
                            })
                        }
                    }]
                }
            if "previous" not in user_data and "role" in user_data:
                return {
                    "choices": [{
                        "message": {
                            "content": json.dumps({
                                "variants": ["Senior Civil Engineer", "Civil Engineer II"],
                            })
                        }
                    }]
                }
            return {
                "choices": [{
                    "message": {
                        "content": json.dumps({
                            "role": "Civil Engineer",
                            "location": "Austin",
                            "country": "us",
                            "seniority": None,
                            "work_arrangement": None,
                            "preferred_currency": None,
                            "whole_region": False,
                            "variants": ["Senior Civil Engineer", "Civil Engineer II"],
                            "questions": [],
                        })
                    }
                }]
            }

        with (
            TestClient(app) as client,
            patch("backend.model.client.request_completion", side_effect=fake_completion),
            patch("backend.runs.search_tools.ChatOpenAI") as chat,
            patch("backend.adzuna.fetch_page", return_value=jobs_page),
        ):
            model = chat.return_value.bind_tools.return_value.invoke
            model.return_value.invalid_tool_calls = []
            model.return_value.tool_calls = [{"name": "search_adzuna", "args": {"title": "Civil Engineer"}}]

            start = client.post(
                "/api/runs",
                headers=byok_headers,
                json={"message": "Civil Engineer in Austin"},
            )
            self.assertEqual(start.status_code, 200)
            start_data = start.json()
            self.assertEqual(start_data["status"], "needs_approval")
            thread_id = start_data["thread_id"]

            stream_resp = client.post(
                f"/api/runs/{thread_id}/approve/stream",
                headers=byok_headers,
                json={
                    "titles": ["Civil Engineer"],
                    "location": "Austin",
                    "country": "us",
                    "max_days": 30,
                },
            )
            self.assertEqual(stream_resp.status_code, 200)
            self.assertIn("event: done", stream_resp.text)

            # Verify ChatOpenAI received user's BYOK config without reasoning_effort
            self.assertTrue(chat.called)
            chat_kwargs = chat.call_args.kwargs
            self.assertEqual(chat_kwargs["api_key"], byok_key)
            self.assertEqual(chat_kwargs["model"], byok_model)
            self.assertEqual(chat_kwargs["base_url"], byok_url)
            self.assertNotIn("extra_body", chat_kwargs)

            # Verify intake + search planning + 2 parallel Send batches + brief synthesis all used BYOK settings
            self.assertGreaterEqual(len(seen_settings), 5)
            for key_seen, model_seen, url_seen in seen_settings:
                self.assertEqual((key_seen, model_seen, url_seen), (byok_key, byok_model, byok_url))
            for keys in seen_payload_keys:
                self.assertNotIn("reasoning_effort", keys)

            done_line = [
                line for line in stream_resp.text.splitlines()
                if line.startswith("data: ") and '"status":"completed"' in line
            ]
            self.assertEqual(len(done_line), 1)
            done_run = json.loads(done_line[0][6:])
            self.assertEqual(done_run["brief"]["run_notes"]["skill_extraction_method"], "llm")
            self.assertIn("Adzuna returned 45 unique Civil Engineer postings in Austin", done_run["brief"]["summary"])

            # Verify BYOK API key never leaks to RunResponse, checkpoint state, or exports
            json_export = client.get(f"/api/runs/{thread_id}/export/json")
            md_export = client.get(f"/api/runs/{thread_id}/export/markdown")
            snapshot = workflow.get_state({"configurable": {"thread_id": thread_id}})
            self.assertNotIn(byok_key, start.text)
            self.assertNotIn(byok_key, stream_resp.text)
            self.assertNotIn(byok_key, json_export.text)
            self.assertNotIn(byok_key, md_export.text)
            self.assertNotIn(byok_key, repr(snapshot.values))
