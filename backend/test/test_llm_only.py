import json
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.adzuna import SearchPage
from backend.main import app
from backend.model import plan_search_llm
from backend.test.llm_fakes import mock_llm_pipeline


def _parse_sse(raw_body: str) -> list[tuple[str, dict]]:
    frames: list[tuple[str, dict]] = []
    for block in raw_body.strip().split("\n\n"):
        if not block.strip():
            continue
        event = "message"
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if data_lines:
            frames.append((event, json.loads("\n".join(data_lines))))
    return frames


class StrictLlmOnlyTest(TestCase):
    def setUp(self) -> None:
        env_patch = patch.dict("os.environ", {
            "DATABASE_URL": "",
            "DATABASE_URL_UNPOOLED": "",
            "NEBIUS_API_KEY": "",
            "NEBIUS_MODEL": "",
            "ADZUNA_APP_ID": "test",
            "ADZUNA_APP_KEY": "test",
        })
        env_patch.start()
        self.addCleanup(env_patch.stop)

    def test_unconfigured_key_fails_initial_and_sample_runs_with_502(self) -> None:
        with TestClient(app) as client:
            chat_live = client.post("/api/runs", json={"message": "Data Analyst in Austin"})
            self.assertEqual(chat_live.status_code, 502)
            self.assertIn("LLM failed", chat_live.json()["detail"])

            chat_sample = client.post("/api/runs", json={"message": "Data Analyst in Bangalore", "source": "sample"})
            self.assertEqual(chat_sample.status_code, 502)
            self.assertIn("LLM failed", chat_sample.json()["detail"])

            structured_sample = client.post("/api/runs", json={"role": "Data Analyst", "location": "Bangalore"})
            self.assertEqual(structured_sample.status_code, 502)
            self.assertIn("LLM failed", structured_sample.json()["detail"])

    def test_clarification_resume_rolls_back_on_llm_failure_and_succeeds_on_retry(self) -> None:
        with mock_llm_pipeline(), TestClient(app) as client:
            paused = client.post("/api/runs", json={"message": "Engineer in Texas"}).json()
            self.assertEqual(paused["status"], "needs_clarification")
            thread_id = paused["thread_id"]
            initial_turns = len(paused["history"])

            with patch("backend.workflow.interpret", return_value=None):
                failed = client.post(f"/api/runs/{thread_id}/resume", json={"message": "Civil Engineer in Dallas"})
            self.assertEqual(failed.status_code, 502)
            self.assertIn("LLM failed", failed.json()["detail"])

            # Paused state preserved without duplicate user turn
            restored = client.get(f"/api/runs/{thread_id}")
            self.assertEqual(restored.status_code, 200)
            self.assertEqual(restored.json()["status"], "needs_clarification")
            self.assertEqual(len(restored.json()["history"]), initial_turns)

            # Retry on same thread succeeds
            resumed = client.post(f"/api/runs/{thread_id}/resume", json={"message": "Civil Engineer in Dallas"})
            self.assertEqual(resumed.status_code, 200)
            self.assertEqual(resumed.json()["status"], "needs_approval")
            user_turns = [t["text"] for t in resumed.json()["history"] if t["sender"] == "user"]
            self.assertEqual(user_turns, ["Engineer in Texas", "Civil Engineer in Dallas"])

    def test_tool_broadening_relevance_and_synthesis_fail_without_fallback_and_remain_retryable(self) -> None:
        jobs = SearchPage(
            count=15,
            results=[
                {"id": "j1", "title": "Civil Engineer", "description": "Requires AutoCAD."},
                {"id": "j2", "title": "Structural Designer", "description": "AutoCAD drafting."},
            ],
        )
        approval = {
            "titles": ["Civil Engineer"],
            "location": "Austin",
            "country": "us",
            "max_days": 60,
        }
        with (
            mock_llm_pipeline(),
            patch("backend.adzuna.fetch_page", return_value=jobs),
            TestClient(app) as client,
        ):
            start = client.post("/api/runs", json={"message": "Civil Engineer in Austin"}).json()
            thread_id = start["thread_id"]

            # 1. Tool selection fails -> 502 (never uses approved order silently)
            with patch("backend.workflow.choose_search_title", return_value=None):
                resp = client.post(f"/api/runs/{thread_id}/approve", json=approval)
            self.assertEqual(resp.status_code, 502)
            self.assertIn("LLM failed", resp.json()["detail"])

            # 2. Ambiguous relevance fails -> 502 (never excludes silently as unverified)
            with patch("backend.workflow.classify_ambiguous", return_value=({}, 1)):
                resp = client.post(f"/api/runs/{thread_id}/approve", json=approval)
            self.assertEqual(resp.status_code, 502)
            self.assertIn("LLM failed", resp.json()["detail"])

            # 3. Search broadening fails -> 502
            with patch("backend.workflow.plan_broadening", return_value=None):
                resp = client.post(f"/api/runs/{thread_id}/approve", json=approval)
            self.assertEqual(resp.status_code, 502)
            self.assertIn("LLM failed", resp.json()["detail"])

            # 4. Brief synthesis fails -> 502 (never returns template brief)
            with patch("backend.workflow.summarize_brief", return_value=None):
                resp = client.post(f"/api/runs/{thread_id}/approve", json=approval)
            self.assertEqual(resp.status_code, 502)
            self.assertIn("LLM failed", resp.json()["detail"])
            self.assertEqual(client.get(f"/api/runs/{thread_id}/export/json").status_code, 409)

            # 5. Streaming skill extraction failure emits SSE error 502 without persisting partial batches
            with patch("backend.workflow.extract_batch_skills", return_value=(None, "skill extraction failed after 3 attempts (invalid schema)")):
                sse_fail = client.post(f"/api/runs/{thread_id}/approve/stream", json=approval)
            self.assertEqual(sse_fail.status_code, 200)
            frames = _parse_sse(sse_fail.text)
            self.assertEqual(frames[-1][0], "error")
            self.assertEqual(frames[-1][1]["status_code"], 502)
            self.assertIn("LLM failed", frames[-1][1]["detail"])

            # 6. Retry once LLM recovers completes with strictly LLM outputs
            sse_ok = client.post(f"/api/runs/{thread_id}/approve/stream", json=approval)
            ok_frames = _parse_sse(sse_ok.text)
            self.assertEqual(ok_frames[-1][0], "done")
            done_run = ok_frames[-1][1]
            self.assertEqual(done_run["status"], "completed")
            self.assertEqual(done_run["brief"]["run_notes"]["skill_extraction_method"], "llm")
            self.assertEqual(done_run["brief"]["summary_source"], "llm")

    def test_followup_rolls_back_request_id_and_history_on_llm_failure_then_retries(self) -> None:
        with mock_llm_pipeline(), TestClient(app) as client:
            run = client.post("/api/runs", json={"role": "Data Analyst", "location": "Bangalore"}).json()
            thread_id = run["thread_id"]
            baseline_turns = len(run["history"])
            followup_payload = {
                "message": "Who is hiring?",
                "request_id": "req-followup-1",
            }

            with patch("backend.workflow.classify_followup", return_value=None):
                r1 = client.post(f"/api/runs/{thread_id}/followup", json=followup_payload)
            self.assertEqual(r1.status_code, 502)
            self.assertIn("LLM failed", r1.json()["detail"])

            with patch("backend.workflow.answer_followup", return_value=None):
                r2 = client.post(f"/api/runs/{thread_id}/followup", json=followup_payload)
            self.assertEqual(r2.status_code, 502)
            self.assertIn("LLM failed", r2.json()["detail"])

            restored = client.get(f"/api/runs/{thread_id}").json()
            self.assertEqual(len(restored["history"]), baseline_turns)

            # Exact same request_id retries cleanly once LLM recovers
            ok = client.post(f"/api/runs/{thread_id}/followup", json=followup_payload)
            self.assertEqual(ok.status_code, 200)
            ok_data = ok.json()
            self.assertEqual(ok_data["status"], "completed")
            self.assertEqual(len(ok_data["history"]), baseline_turns + 2)

    def test_plan_search_llm_retries_validation_feedback_and_enforces_rollback(self) -> None:
        env = {"NEBIUS_API_KEY": "test-key", "NEBIUS_MODEL": "zai-org/GLM-5.3-Flash"}
        with patch.dict("os.environ", env), patch("backend.model.complete") as mock_complete:
            mock_complete.side_effect = [
                json.dumps({"titles": ["Civil Engineer", "civil engineer"], "max_days": 60, "rationale": "Duplicate titles should fail."}),
                json.dumps({"titles": ["Civil Engineer"], "max_days": 30, "rationale": "Wrong window should fail override."}),
                json.dumps({"titles": ["Civil Engineer", "Structural Engineer"], "max_days": 60, "rationale": "Targeted Civil and Structural variants across 60 days."}),
            ]
            draft = plan_search_llm({
                "role": "Civil Engineer",
                "location": "Austin",
                "window_override": 60,
                "remembered_max_days": 90,
            })
        assert draft is not None
        self.assertEqual(mock_complete.call_count, 3)
        self.assertEqual(draft.max_days, 60)
        self.assertIn("validation_feedback", mock_complete.call_args_list[1].args[2])
        self.assertIn("validation_feedback", mock_complete.call_args_list[2].args[2])

        with mock_llm_pipeline(), TestClient(app) as client:
            # 1. Initial start failure in plan_search -> 502 LLM failed
            with patch("backend.workflow.plan_search_llm", return_value=None):
                start_fail = client.post("/api/runs", json={"message": "Civil Engineer in Austin"})
            self.assertEqual(start_fail.status_code, 502)
            self.assertIn("LLM failed", start_fail.json()["detail"])

            # 2. Failure during clarify -> plan_search rolls back to clarify without duplicating user turn
            paused = client.post("/api/runs", json={"message": "Engineer in Texas"}).json()
            tid = paused["thread_id"]
            baseline_turns = len(paused["history"])
            with patch("backend.workflow.plan_search_llm", return_value=None):
                resume_fail = client.post(f"/api/runs/{tid}/resume", json={"message": "Civil Engineer in Dallas"})
            self.assertEqual(resume_fail.status_code, 502)
            self.assertIn("LLM failed", resume_fail.json()["detail"])

            restored = client.get(f"/api/runs/{tid}").json()
            self.assertEqual(restored["status"], "needs_clarification")
            self.assertEqual(len(restored["history"]), baseline_turns)

            resumed = client.post(f"/api/runs/{tid}/resume", json={"message": "Civil Engineer in Dallas"})
            self.assertEqual(resumed.status_code, 200)
            resumed_data = resumed.json()
            self.assertEqual(resumed_data["status"], "needs_approval")
            self.assertTrue(resumed_data["search_plan"]["rationale"])

            # 3. Failure during followup refine -> plan_search rolls back cleanly to completed brief
            with patch("backend.adzuna.fetch_page", return_value=SearchPage(results=[
                {"id": "j1", "title": "Civil Engineer", "description": "AutoCAD"},
            ])):
                live_start = client.post("/api/runs", json={"message": "Civil Engineer in Dallas"}).json()
                live_done = client.post(
                    f"/api/runs/{live_start['thread_id']}/approve",
                    json={"titles": ["Civil Engineer"], "location": "Dallas", "country": "us", "max_days": 30},
                ).json()
            sid = live_done["thread_id"]
            sample_turns = len(live_done["history"])
            refine_payload = {"message": "Now check Austin instead", "request_id": "refine-plan-1"}
            with patch("backend.workflow.plan_search_llm", return_value=None):
                ref_fail = client.post(f"/api/runs/{sid}/followup", json=refine_payload)
            self.assertEqual(ref_fail.status_code, 502)
            self.assertIn("LLM failed", ref_fail.json()["detail"])

            restored_sample = client.get(f"/api/runs/{sid}").json()
            self.assertEqual(restored_sample["status"], "completed")
            self.assertEqual(len(restored_sample["history"]), sample_turns)

            ref_ok = client.post(f"/api/runs/{sid}/followup", json=refine_payload)
            self.assertEqual(ref_ok.status_code, 200)
            self.assertEqual(ref_ok.json()["status"], "needs_approval")
            self.assertTrue(ref_ok.json()["search_plan"]["rationale"])
