import json
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.adzuna import SearchPage
from backend.brief import MarketBrief
from backend.followup import (
    extract_window_override,
    fallback_classify_followup,
)
from backend.main import app
from backend.test.llm_fakes import approve_live_plan, mock_llm_pipeline


class FollowUpAndArtifactTest(TestCase):
    def setUp(self) -> None:
        env_patch = patch.dict("os.environ", {
            "DATABASE_URL": "", "DATABASE_URL_UNPOOLED": "",
            "NEBIUS_API_KEY": "", "NEBIUS_MODEL": "",
        })
        env_patch.start()
        self.addCleanup(env_patch.stop)

    def test_refine_older_artifact_and_replay_followup(self) -> None:
        with mock_llm_pipeline(), TestClient(app) as client:
            first = client.post("/api/runs", json={"role": "Data Analyst", "location": "Bangalore"}).json()
            first = approve_live_plan(client, first)
            url = f"/api/runs/{first['thread_id']}/followup"
            invalid = {"message": "Who is hiring?", "active_artifact_id": "brief-99"}
            self.assertEqual(client.post(url, json=invalid).status_code, 404)
            second = client.post(url, json={"message": "Civil Engineer in Dallas"}).json()
            second = approve_live_plan(client, second)
            self.assertEqual(second["brief"]["location"], "Dallas")
            payload = {"message": "Widen to 90 days", "active_artifact_id": "brief-1", "request_id": "retry-1"}
            third = client.post(url, json=payload).json()
            third = approve_live_plan(client, third)
            self.assertEqual(third["brief"]["location"], "Bangalore")
            self.assertEqual(third["brief"]["role"], "Data Analyst")
            self.assertEqual(len(third["artifacts"]), 3)
            self.assertEqual(client.post(url, json=payload).json(), third)
            self.assertEqual(client.post(url, json=payload | {"message": "Other"}).status_code, 409)

    def test_fallback_classifier_distinguishes_qa_refine_and_cross_brief_compare(self) -> None:
        with mock_llm_pipeline(), TestClient(app) as client:
            run = client.post("/api/runs", json={"role": "Data Analyst", "location": "Bangalore"}).json()
            run = approve_live_plan(client, run)
        brief = MarketBrief.model_validate(run["brief"])
        artifacts = run["artifacts"]

        self.assertEqual(fallback_classify_followup("Draft a short client email", brief, artifacts).action, "qa")
        self.assertEqual(fallback_classify_followup("Which employers are hiring most?", brief, artifacts).action, "qa")
        self.assertEqual(fallback_classify_followup("Explain the confidence ratings", brief, artifacts).action, "qa")

        self.assertEqual(fallback_classify_followup("Now check Austin instead", brief, artifacts).action, "refine_search")
        self.assertEqual(fallback_classify_followup("Widen to 90 days", brief, artifacts).action, "refine_search")
        self.assertEqual(extract_window_override("Widen to 90 days"), 90)
        self.assertEqual(extract_window_override("Try last 60 days"), 60)

        # Comparing two already-researched markets stays in Q&A without re-fetching.
        second_artifact = json.loads(json.dumps(artifacts[0]))
        second_artifact["id"] = "brief-2"
        second_artifact["version"] = 2
        second_artifact["brief"]["location"] = "Austin"
        self.assertEqual(
            fallback_classify_followup(
                "Compare Bangalore vs Austin",
                brief,
                [artifacts[0], second_artifact],
            ).action,
            "qa",
        )

    def test_live_followup_qa_preserves_artifact_and_guards_invalid_states(self) -> None:
        with (
            mock_llm_pipeline(),
            TestClient(app) as client,
        ):
            # Follow-up on paused clarification returns 409
            paused = client.post("/api/runs", json={"message": "Engineer in Texas"}).json()
            self.assertEqual(
                client.post(f"/api/runs/{paused['thread_id']}/followup", json={"message": "Who is hiring?"}).status_code,
                409,
            )

            # Completed live run produces brief-1 artifact and supports follow-up Q&A
            run = client.post("/api/runs", json={"role": "Data Analyst", "location": "Bangalore"}).json()
            run = approve_live_plan(client, run)
            self.assertEqual(run["status"], "completed")
            self.assertEqual(len(run["artifacts"]), 1)
            self.assertEqual(run["active_artifact_id"], "brief-1")
            self.assertEqual(run["history"][-1]["artifact_id"], "brief-1")

            thread_id = run["thread_id"]
            # Approve/resume remain blocked on completed threads
            self.assertEqual(client.post(f"/api/runs/{thread_id}/resume", json={"message": "hi"}).status_code, 409)
            self.assertEqual(
                client.post(
                    f"/api/runs/{thread_id}/approve",
                    json={"titles": ["Data Analyst"], "location": "Bangalore", "country": "in", "max_days": 30},
                ).status_code,
                409,
            )

            # Follow-up Q&A for employers
            qa = client.post(
                f"/api/runs/{thread_id}/followup",
                json={"message": "Which employers are hiring most?", "active_artifact_id": "brief-1"},
            )
            self.assertEqual(qa.status_code, 200)
            qa_data = qa.json()
            self.assertEqual(qa_data["status"], "completed")
            self.assertEqual(len(qa_data["artifacts"]), 1)
            self.assertIn("Apex Analytics", qa_data["history"][-1]["text"])

            # Follow-up Q&A for client email draft
            draft = client.post(
                f"/api/runs/{thread_id}/followup",
                json={"message": "Draft a client update email"},
            ).json()
            self.assertIn("Subject: Market Snapshot", draft["history"][-1]["text"])

            # GET /api/runs/{thread_id} restores full history and artifacts
            restored = client.get(f"/api/runs/{thread_id}").json()
            self.assertEqual(restored["artifacts"], draft["artifacts"])
            self.assertEqual(restored["history"], draft["history"])

    def test_live_in_thread_refinement_resets_batches_and_keeps_both_artifacts(self) -> None:
        dallas_jobs = SearchPage(
            count=22,
            results=[
                {
                    "id": "dal-1",
                    "title": "Civil Engineer",
                    "description": "Requires AutoCAD and Site Planning.",
                    "company": {"display_name": "Dallas Civic"},
                    "created": "2026-12-10T10:00:00Z",
                },
            ],
        )
        austin_jobs = SearchPage(
            count=45,
            results=[
                {
                    "id": "aus-1",
                    "title": "Civil Engineer",
                    "description": "Requires Revit and GIS experience.",
                    "company": {"display_name": "Austin Infra"},
                    "created": "2026-12-11T10:00:00Z",
                },
            ],
        )

        def fake_fetch(country, page, params):
            return austin_jobs if params.get("where") == "Austin" else dallas_jobs

        with (
            mock_llm_pipeline(),
            TestClient(app) as client,
            patch.dict("os.environ", {"ADZUNA_APP_ID": "test", "ADZUNA_APP_KEY": "test"}),
            patch("backend.adzuna.fetch_page", side_effect=fake_fetch) as fetch,
        ):
            # 1. Start and approve Dallas search -> brief-1
            start = client.post("/api/runs", json={"message": "Civil Engineer in Dallas"}).json()
            self.assertEqual(start["status"], "needs_approval")
            thread_id = start["thread_id"]

            # Follow-up is 409 while waiting for plan approval
            self.assertEqual(
                client.post(f"/api/runs/{thread_id}/followup", json={"message": "Summary?"}).status_code,
                409,
            )

            v1 = client.post(
                f"/api/runs/{thread_id}/approve",
                json={"titles": ["Civil Engineer"], "location": "Dallas", "country": "us", "max_days": 30},
            ).json()
            self.assertEqual(v1["status"], "completed")
            self.assertEqual(len(v1["artifacts"]), 1)
            self.assertEqual(v1["artifacts"][0]["id"], "brief-1")
            self.assertIn("AutoCAD", v1["brief"]["skills"])
            self.assertNotIn("Revit", v1["brief"]["skills"])
            calls_after_v1 = fetch.call_count

            # 2. Grounded Q&A makes ZERO new Adzuna calls
            qa = client.post(
                f"/api/runs/{thread_id}/followup",
                json={"message": "Who is hiring in Dallas?"},
            ).json()
            self.assertEqual(qa["status"], "completed")
            self.assertEqual(fetch.call_count, calls_after_v1)
            self.assertIn("Dallas Civic", qa["history"][-1]["text"])

            # 3. Refinement in same thread carries role forward, pauses for approval while preserving v1 artifact
            refined = client.post(
                f"/api/runs/{thread_id}/followup",
                json={"message": "Now check Austin instead"},
            ).json()
            self.assertEqual(refined["status"], "needs_approval")
            self.assertIsNone(refined["brief"])
            self.assertEqual(len(refined["artifacts"]), 1)
            self.assertEqual(refined["artifacts"][0]["id"], "brief-1")
            self.assertEqual(refined["search_plan"]["titles"], ["Civil Engineer"])
            self.assertEqual(refined["search_plan"]["location"], "Austin")
            self.assertEqual(refined["search_plan"]["country"], "us")

            # 4. Approve v2 -> batch_extractions was reset cleanly (no AutoCAD bleed from v1!)
            v2 = client.post(
                f"/api/runs/{thread_id}/approve",
                json={"titles": ["Civil Engineer"], "location": "Austin", "country": "us", "max_days": 30},
            ).json()
            self.assertEqual(v2["status"], "completed")
            self.assertEqual(len(v2["artifacts"]), 2)
            self.assertEqual(v2["active_artifact_id"], "brief-2")
            self.assertEqual(v2["brief"]["location"], "Austin")
            self.assertIn("Revit", v2["brief"]["skills"])
            self.assertNotIn("AutoCAD", v2["brief"]["skills"])

            # 5. Export supports both default (latest v2) and explicit ?artifact_id=brief-1
            exp_v1 = client.get(f"/api/runs/{thread_id}/export/json?artifact_id=brief-1")
            self.assertEqual(exp_v1.status_code, 200)
            self.assertEqual(exp_v1.json()["location"], "Dallas")

            exp_v2 = client.get(f"/api/runs/{thread_id}/export/json")
            self.assertEqual(exp_v2.status_code, 200)
            self.assertEqual(exp_v2.json()["location"], "Austin")

            self.assertEqual(
                client.get(f"/api/runs/{thread_id}/export/json?artifact_id=brief-99").status_code,
                404,
            )

            # 6. Cross-artifact comparison stays in Q&A with 0 extra Adzuna calls
            calls_after_v2 = fetch.call_count
            cmp_resp = client.post(
                f"/api/runs/{thread_id}/followup",
                json={"message": "Compare Dallas vs Austin"},
            ).json()
            self.assertEqual(cmp_resp["status"], "completed")
            self.assertEqual(fetch.call_count, calls_after_v2)
            self.assertIn("v1", cmp_resp["history"][-1]["text"])
            self.assertIn("v2", cmp_resp["history"][-1]["text"])

    def test_llm_followup_qa_uses_model_answer_when_configured(self) -> None:
        with (
            mock_llm_pipeline(),
            TestClient(app) as client,
            patch.dict("os.environ", {
                "NEBIUS_API_KEY": "test", "NEBIUS_MODEL": "test",
                "ADZUNA_APP_ID": "test", "ADZUNA_APP_KEY": "test",
            }),
            patch("backend.runs.search.choose_search_title", return_value="Data Analyst"),
            patch("backend.adzuna.fetch_page", return_value=SearchPage(
                count=5,
                results=[{
                    "id": "j1",
                    "title": "Data Analyst",
                    "description": "SQL and Python",
                    "company": {"display_name": "Acme"},
                }],
            )),
            patch("backend.runs.report.extract_batch_skills", return_value=({"j1": ["SQL", "Python"]}, None)),
            patch("backend.followup.routing.classify_followup_llm", return_value='{"action":"qa","reset_request":false}'),
            patch("backend.followup.answer.answer_followup_llm", return_value="Acme posted 1 Data Analyst role requiring SQL and Python."),
        ):
            start = client.post("/api/runs", json={"role": "Data Analyst", "location": "Austin", "country": "us"}).json()
            done = client.post(
                f"/api/runs/{start['thread_id']}/approve",
                json={"titles": ["Data Analyst"], "location": "Austin", "country": "us", "max_days": 30},
            ).json()
            self.assertEqual(done["status"], "completed")

            ans = client.post(
                f"/api/runs/{start['thread_id']}/followup",
                json={"message": "Summarize top employer and skills"},
            ).json()
            self.assertEqual(ans["status"], "completed")
            self.assertEqual(ans["history"][-1]["text"], "Acme posted 1 Data Analyst role requiring SQL and Python.")
