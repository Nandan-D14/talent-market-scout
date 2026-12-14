import json
from unittest import TestCase
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from backend.adzuna import AdzunaError, SearchPage
from backend.main import app
from backend.model import LocationDecision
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


class StreamingApprovalTest(TestCase):
    def setUp(self) -> None:
        env_patch = patch.dict("os.environ", {
            "DATABASE_URL": "", "DATABASE_URL_UNPOOLED": "",
            "NEBIUS_API_KEY": "", "NEBIUS_MODEL": "",
        })
        env_patch.start()
        self.addCleanup(env_patch.stop)

    def test_edited_location_validation_for_both_approval_endpoints(self) -> None:
        with (
            mock_llm_pipeline(),
            TestClient(app) as client,
            patch.dict("os.environ", {"ADZUNA_APP_ID": "test", "ADZUNA_APP_KEY": "test"}),
            patch("backend.adzuna.fetch_page", return_value=SearchPage(count=0, results=[])) as fetch,
            patch("backend.runs.execution.validate_search_location") as validate,
        ):
            run = client.post("/api/runs", json={"message": "Data Analyst in Bangalore"}).json()
            url = f"/api/runs/{run['thread_id']}/approve"
            plan = {"titles": ["Data Analyst"], "location": "Wakanda", "country": "in", "max_days": 30}
            validate.return_value = LocationDecision(status="not_found", canonical_location=None)
            rejected = client.post(url, json=plan)
            self.assertEqual(rejected.status_code, 422)
            self.assertIn("Location needs review", rejected.json()["detail"])

            validate.return_value = LocationDecision(
                status="ambiguous", canonical_location=None, suggestions=["London, Ohio", "London, Kentucky"],
            )
            rejected_stream = client.post(url + "/stream", json={**plan, "location": "London", "country": "us"})
            frames = _parse_sse(rejected_stream.text)
            self.assertEqual(frames[0][1]["stage"], "checking_location")
            self.assertEqual(frames[-1][0], "error")
            self.assertEqual(frames[-1][1]["status_code"], 422)
            self.assertIn("London, Ohio", frames[-1][1]["detail"])
            fetch.assert_not_called()
            restored = client.get(url.removesuffix("/approve")).json()
            self.assertEqual(restored["status"], "needs_approval")
            self.assertEqual(restored["search_plan"]["location"], "Bangalore")

            validate.return_value = None
            self.assertEqual(client.post(url, json=plan).status_code, 502)
            fetch.assert_not_called()

            validate.return_value = LocationDecision(status="valid", canonical_location="Kolar Gold Fields")
            corrected = client.post(url + "/stream", json={**plan, "location": "KGF"})
            event, result = _parse_sse(corrected.text)[-1]
            self.assertEqual(event, "done")
            self.assertEqual(result["brief"]["location"], "Kolar Gold Fields")
            self.assertEqual(fetch.call_args.args[2]["where"], "Kolar Gold Fields")

    def test_approve_stream_emits_ordered_progress_and_final_run_response(self) -> None:
        jobs_page = SearchPage(
            count=25,
            results=[
                {
                    "id": "job-1",
                    "title": "Civil Engineer",
                    "company": {"display_name": "Austin Civic Works"},
                    "description": "AutoCAD, Civil 3D, and Site Planning.",
                    "created": "2026-12-10T10:00:00Z",
                },
                {
                    "id": "job-2",
                    "title": "Senior Civil Engineer",
                    "company": {"display_name": "Brazos Design"},
                    "description": "AutoCAD and Project Management.",
                    "created": "2026-12-11T10:00:00Z",
                },
            ],
        )

        with (
            mock_llm_pipeline(),
            TestClient(app) as client,
            patch.dict("os.environ", {"ADZUNA_APP_ID": "test", "ADZUNA_APP_KEY": "test"}),
            patch("backend.adzuna.fetch_page", return_value=jobs_page),
        ):
            user_headers = {"X-User-Id": "stream-csm"}
            start = client.post(
                "/api/runs",
                headers=user_headers,
                json={"message": "Civil Engineer in Austin"},
            ).json()
            self.assertEqual(start["status"], "needs_approval")
            thread_id = start["thread_id"]

            resp = client.post(
                f"/api/runs/{thread_id}/approve/stream",
                headers=user_headers,
                json={
                    "titles": ["Civil Engineer"],
                    "location": "Austin",
                    "country": "us",
                    "max_days": 60,
                },
            )
            self.assertEqual(resp.status_code, 200)
            self.assertIn("text/event-stream", resp.headers["content-type"])

            frames = _parse_sse(resp.text)
            progress_events = [payload for event, payload in frames if event == "progress"]
            done_events = [payload for event, payload in frames if event == "done"]

            self.assertEqual(len(done_events), 1)
            stages = [item["stage"] for item in progress_events]
            self.assertIn("selecting_title", stages)
            self.assertIn("fetching_page", stages)
            self.assertIn("evaluating_relevance", stages)
            self.assertIn("broadening", stages)
            self.assertIn("analyzing_batch", stages)
            self.assertIn("aggregating", stages)
            self.assertIn("summarizing", stages)

            calls = [item for item in progress_events if item["stage"] == "tool_call"]
            self.assertEqual(
                [(item["call_id"], item["status"]) for item in calls],
                [(1, "started"), (1, "done"), (2, "started"), (2, "done")],
            )
            self.assertEqual(calls[0]["title"], "Civil Engineer")
            self.assertEqual(calls[0]["location"], "Austin")
            self.assertEqual(calls[1]["fetched"], 2)
            self.assertEqual(calls[1]["api_total_count"], 25)
            self.assertEqual(calls[3]["fetched"], 0)

            page_events = [item for item in progress_events if item["stage"] == "fetching_page"]
            self.assertTrue(page_events[0]["sample_jobs"])
            self.assertEqual(page_events[0]["sample_jobs"][0]["title"], "Civil Engineer")
            self.assertEqual(page_events[0]["sample_jobs"][0]["employer"], "Austin Civic Works")

            batch_statuses = [item["status"] for item in progress_events if item["stage"] == "analyzing_batch"]
            self.assertEqual(batch_statuses, ["started", "done"])

            final_run = done_events[0]
            self.assertEqual(final_run["thread_id"], thread_id)
            self.assertEqual(final_run["status"], "completed")
            self.assertEqual(final_run["brief"]["posting_count"], 2)
            self.assertEqual(len(final_run["artifacts"]), 1)

            # Thread list updated after stream completion
            saved = client.get("/api/runs", headers=user_headers).json()
            self.assertEqual(len(saved), 1)
            self.assertEqual(saved[0]["status"], "completed")
            self.assertEqual(saved[0]["artifact_count"], 1)

    def test_approve_stream_validates_preconditions_and_handles_provider_errors(self) -> None:
        with (
            mock_llm_pipeline(),
            TestClient(app) as client,
            patch.dict("os.environ", {"ADZUNA_APP_ID": "test", "ADZUNA_APP_KEY": "test"}),
        ):
            valid_plan = {
                "titles": ["Civil Engineer"],
                "location": "Austin",
                "country": "us",
                "max_days": 30,
            }
            # 404 unknown thread
            self.assertEqual(
                client.post("/api/runs/missing-id/approve/stream", json=valid_plan).status_code,
                404,
            )

            # 409 when thread is waiting on clarification
            paused = client.post("/api/runs", json={"message": "Engineer in Texas"}).json()
            self.assertEqual(
                client.post(f"/api/runs/{paused['thread_id']}/approve/stream", json=valid_plan).status_code,
                409,
            )

            # 422 on invalid approval payload
            ready = client.post("/api/runs", json={"message": "Civil Engineer in Austin"}).json()
            self.assertEqual(
                client.post(
                    f"/api/runs/{ready['thread_id']}/approve/stream",
                    json={**valid_plan, "max_days": 120},
                ).status_code,
                422,
            )

            # Provider error emits SSE error event and preserves resumability at review_plan
            with patch("backend.adzuna.fetch_page", side_effect=AdzunaError(503, "Adzuna rate limit reached")):
                err_resp = client.post(
                    f"/api/runs/{ready['thread_id']}/approve/stream",
                    json=valid_plan,
                )
            self.assertEqual(err_resp.status_code, 200)
            frames = _parse_sse(err_resp.text)
            calls = [data for event, data in frames if event == "progress" and data["stage"] == "tool_call"]
            self.assertEqual([call["status"] for call in calls], ["started", "failed"])
            self.assertIn("rate limit", calls[-1]["error"])
            self.assertEqual(frames[-1][0], "error")
            self.assertEqual(frames[-1][1]["status_code"], 503)
            self.assertIn("rate limit", frames[-1][1]["detail"])

            # Retrying the same thread succeeds cleanly once Adzuna recovers
            with patch("backend.adzuna.fetch_page", return_value=SearchPage(count=0, results=[])):
                retry_resp = client.post(
                    f"/api/runs/{ready['thread_id']}/approve/stream",
                    json=valid_plan,
                )
            retry_frames = _parse_sse(retry_resp.text)
            self.assertEqual(retry_frames[-1][0], "done")
            self.assertEqual(retry_frames[-1][1]["status"], "completed")

    def test_approve_stream_emits_retrying_adzuna_event_on_transient_failure(self) -> None:
        transient = MagicMock(status_code=503)
        ok_resp = MagicMock(status_code=200)
        ok_resp.json.return_value = {
            "count": 1,
            "results": [{"id": "1", "title": "Data Analyst", "description": "SQL"}],
        }

        with (
            mock_llm_pipeline(),
            TestClient(app) as client,
            patch.dict("os.environ", {"ADZUNA_APP_ID": "test", "ADZUNA_APP_KEY": "test"}),
            patch("backend.adzuna.time.sleep"),
            patch("backend.adzuna.httpx.get", side_effect=[transient, ok_resp]),
        ):
            start = client.post("/api/runs", json={"message": "Data Analyst in Austin"}).json()
            resp = client.post(
                f"/api/runs/{start['thread_id']}/approve/stream",
                json={"titles": ["Data Analyst"], "location": "Austin", "country": "us", "max_days": 30},
            )
            frames = _parse_sse(resp.text)
            retry_events = [
                payload for event, payload in frames
                if event == "progress" and payload.get("stage") == "retrying_adzuna"
            ]
            self.assertEqual(len(retry_events), 1)
            self.assertEqual(retry_events[0]["attempt"], 2)
            self.assertEqual(frames[-1][0], "done")
            self.assertEqual(frames[-1][1]["brief"]["posting_count"], 1)
