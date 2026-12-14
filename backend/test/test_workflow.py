import json
from io import BytesIO
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from backend.adzuna import AdzunaError, SearchPage
from backend.main import app
from backend.model import summarize_brief


class WorkflowTest(TestCase):
    def setUp(self) -> None:
        env_patch = patch.dict("os.environ", {"DATABASE_URL": "", "DATABASE_URL_UNPOOLED": ""})
        env_patch.start()
        self.addCleanup(env_patch.stop)

    def test_clear_request_returns_sample_brief_and_exports(self) -> None:
        with TestClient(app) as client, patch("backend.workflow.summarize_brief", return_value=None):
            response = client.post("/api/runs", json={
                "role": "Data Analyst",
                "location": "Bangalore",
            })

            self.assertEqual(response.status_code, 200)
            run = response.json()
            self.assertEqual(run["status"], "completed")
            self.assertEqual(run["questions"], [])
            brief = run["brief"]
            self.assertEqual(brief["source"], "sample")
            self.assertEqual(brief["posting_count"], 3)
            self.assertEqual(brief["skills"]["PostgreSQL"], 2)
            self.assertEqual(brief["skills"]["Power BI"], 2)
            self.assertEqual(brief["skills"]["Excel"], 2)
            self.assertEqual(brief["compensation"]["currency"], "INR")
            self.assertEqual(brief["compensation"]["comparable_count"], 3)
            self.assertEqual(brief["compensation"]["median"], 1200000.0)
            self.assertTrue(brief["recommendations"]["salary_band"]["available"])
            self.assertIn(brief["hiring_outlook"]["label"], {"Favourable", "Competitive", "Hard to fill"})
            self.assertEqual(brief["run_notes"]["skill_extraction_method"], "keyword_sample")
            self.assertIn("# Talent Market Brief: Data Analyst — Bangalore", run["brief_markdown"])

            thread_id = run["thread_id"]
            json_export = client.get(f"/api/runs/{thread_id}/export/json")
            self.assertEqual(json_export.status_code, 200)
            self.assertIn("application/json", json_export.headers["content-type"])
            self.assertIn("talent-market-brief-data-analyst-bangalore.json", json_export.headers["content-disposition"])
            self.assertEqual(json_export.json(), brief)

            md_export = client.get(f"/api/runs/{thread_id}/export/markdown")
            self.assertEqual(md_export.status_code, 200)
            self.assertIn("text/markdown", md_export.headers["content-type"])
            self.assertIn("talent-market-brief-data-analyst-bangalore.md", md_export.headers["content-disposition"])
            self.assertEqual(md_export.text, run["brief_markdown"])

            missing = client.get("/api/runs/does-not-exist/export/json")
            self.assertEqual(missing.status_code, 404)

    def test_clarification_resumes_same_thread_and_fetches_adzuna(self) -> None:
        adzuna_payload = {
            "results": [
                {
                    "id": "a",
                    "title": "Civil Engineer",
                    "description": "AutoCAD",
                    "company": {"display_name": "Metro Works"},
                    "created": "2026-12-10T10:00:00Z",
                    "redirect_url": "https://www.adzuna.com/details/a",
                },
                {
                    "id": "b",
                    "title": "Civil Engineer II",
                    "description": "AutoCAD and site planning",
                    "company": {"display_name": "Metro Works"},
                },
                {"id": "c", "title": "Sales Engineer", "description": "Excel"},
            ],
        }
        with (
            TestClient(app) as client,
            patch.dict("os.environ", {"ADZUNA_APP_ID": "test-id", "ADZUNA_APP_KEY": "test-key"}),
            patch("backend.model.model_settings", return_value=None),
            patch("backend.workflow.choose_search_title", return_value=None),
            patch("backend.workflow.summarize_brief", return_value=None),
            patch("backend.adzuna.urlopen") as adzuna,
        ):
            adzuna.side_effect = lambda *args, **kwargs: BytesIO(json.dumps(adzuna_payload).encode())
            response = client.post("/api/runs", json={
                "role": "Engineer",
                "location": "Texas",
                "country": "us",
            })
            self.assertEqual(response.status_code, 200)
            paused = response.json()
            self.assertEqual(paused["status"], "needs_clarification")
            self.assertEqual([question["field"] for question in paused["questions"]], ["role", "location"])
            self.assertIsNone(paused["search_plan"])
            adzuna.assert_not_called()

            # Export before completion returns 409
            self.assertEqual(client.get(f"/api/runs/{paused['thread_id']}/export/markdown").status_code, 409)

            resume_path = f"/api/runs/{paused['thread_id']}/resume"
            response = client.post(resume_path, json={"role": "Civil Engineer"})
            self.assertEqual(response.status_code, 200)
            partial = response.json()
            self.assertEqual(partial["thread_id"], paused["thread_id"])
            self.assertEqual(partial["status"], "needs_clarification")
            self.assertEqual([question["field"] for question in partial["questions"]], ["location"])
            adzuna.assert_not_called()

            response = client.post(resume_path, json={"location": "Dallas"})
            self.assertEqual(response.status_code, 200)
            review = response.json()
            self.assertEqual(review["status"], "needs_approval")
            self.assertEqual(review["thread_id"], paused["thread_id"])
            adzuna.assert_not_called()
            response = client.post(f"/api/runs/{paused['thread_id']}/approve", json={
                "titles": ["Civil Engineer"], "location": "Dallas", "country": "us", "max_days": 90,
            })
            self.assertEqual(response.status_code, 200)
            completed = response.json()
            self.assertEqual(completed["thread_id"], paused["thread_id"])
            self.assertEqual(completed["status"], "completed")
            self.assertEqual(completed["search_plan"]["location"], "Dallas")
            self.assertEqual(completed["brief"]["source"], "adzuna")
            self.assertEqual(completed["brief"]["posting_count"], 2)
            self.assertEqual(completed["brief"]["skills"], {"AutoCAD": 2, "Site Planning": 1})
            self.assertEqual([attempt["new_relevant_postings"] for attempt in completed["search_attempts"]], [2, 0, 0])
            self.assertEqual(completed["brief"]["demand"]["top_employers"][0]["name"], "Metro Works")
            self.assertEqual(completed["brief"]["demand"]["recency"]["dated_postings"], 1)
            self.assertEqual(completed["brief"]["demand"]["recency"]["undated_postings"], 1)
            self.assertEqual(
                [item["answer"] for item in completed["brief"]["run_notes"]["clarifications"]],
                ["Civil Engineer", "Dallas"],
            )
            self.assertFalse(completed["brief"]["recommendations"]["salary_band"]["available"])

        self.assertEqual(adzuna.call_count, 3)
        for call, days in zip(adzuna.call_args_list, (30, 60, 90), strict=True):
            url = urlsplit(call.args[0].full_url)
            self.assertEqual(url.netloc, "api.adzuna.com")
            self.assertEqual(url.path, "/v1/api/jobs/us/search/1")
            params = parse_qs(url.query)
            self.assertEqual(params["what"], ["Civil Engineer"])
            self.assertEqual(params["where"], ["Dallas"])
            self.assertEqual(params["max_days_old"], [str(days)])

    def test_free_form_approval_limits_and_retry(self) -> None:
        intake = {
            "role": "Senior Python Developer", "location": "Dallas", "country": "us",
            "variants": ["Senior Python Engineer", "Senior Software Developer"],
        }
        intake_response = {"choices": [{"message": {"content": json.dumps(intake)}}]}
        skill_response = {
            "choices": [{
                "message": {
                    "content": json.dumps({
                        "postings": [
                            {"id": "shared", "skills": ["Python", "Postgres", "PostgreSQL"]},
                            {"id": "Senior Python Developer", "skills": ["Python", "FastAPI"]},
                            {"id": "Senior Python Engineer", "skills": ["Python", "Docker"]},
                        ],
                    }),
                },
            }],
        }
        with (
            TestClient(app) as client,
            patch.dict("os.environ", {
                "OPENROUTER_API_KEY": "test", "OPENROUTER_MODEL": "test",
                "ADZUNA_APP_ID": "test", "ADZUNA_APP_KEY": "test",
            }),
            patch("backend.model.httpx.post") as completion,
            patch("backend.model.ChatOpenAI") as chat,
            patch("backend.adzuna.urlopen") as adzuna,
            patch("backend.workflow.summarize_brief", return_value=None),
        ):
            completion.return_value.json.side_effect = [{}, intake_response, skill_response]
            run = client.post("/api/runs", json={"message": "Hire a senior Python developer in Dallas"}).json()
            self.assertEqual(completion.call_count, 2)
            self.assertEqual(run["status"], "needs_approval")
            self.assertEqual(len(run["search_plan"]["titles"]), 3)
            self.assertEqual(run["search_plan"]["country"], "us")
            url = f"/api/runs/{run['thread_id']}"
            self.assertEqual(client.post(url + "/resume", json={"message": "yes"}).status_code, 409)
            approval = {
                "titles": ["Senior Python Developer", "Senior Python Engineer"],
                "location": "Austin", "country": "us", "max_days": 60,
            }
            for invalid in ({"titles": []}, {"max_days": 120}, {"country": "xx"}, {"location": " "}):
                self.assertEqual(client.post(url + "/approve", json=approval | invalid).status_code, 422)
            adzuna.assert_not_called()

            model = chat.return_value.bind_tools.return_value.invoke
            model.return_value.invalid_tool_calls = []
            model.return_value.tool_calls = [{"name": "search_adzuna", "args": {"title": "Senior Software Developer"}}]

            def results(request, **kwargs):
                title = parse_qs(urlsplit(request.full_url).query)["what"][0]
                jobs = [{"id": "shared", "title": title}, {"id": title, "title": title}]
                return BytesIO(json.dumps({"results": jobs}).encode())

            adzuna.side_effect = results
            result = client.post(url + "/approve", json=approval).json()
            self.assertEqual(model.call_count, 2)
            self.assertTrue(any("approved search order" in note for note in result["notices"]))
            self.assertEqual(result["brief"]["posting_count"], 3)
            self.assertEqual(result["brief"]["posting_shortfall"], 197)
            self.assertEqual(result["brief"]["skills"]["Python"], 3)
            self.assertEqual(result["brief"]["skills"]["PostgreSQL"], 1)
            self.assertEqual(result["brief"]["run_notes"]["skill_extraction_method"], "llm")
            self.assertEqual(result["thread_id"], run["thread_id"])
            self.assertEqual(client.post(url + "/approve", json=approval).status_code, 409)
            queries = [parse_qs(urlsplit(call.args[0].full_url).query) for call in adzuna.call_args_list]
            self.assertEqual(
                [(q["what"][0], q["where"][0], q["max_days_old"][0]) for q in queries],
                [(title, "Austin", days) for days in ("30", "60") for title in approval["titles"]],
            )

    def test_multi_batch_llm_retry_fallback_and_mixed_salaries(self) -> None:
        # 18 postings -> 2 batches (15 + 3). Batch 1 succeeds on retry; Batch 2 falls back to keywords.
        jobs = []
        for idx in range(18):
            job: dict = {
                "id": f"job-{idx}",
                "title": "Data Analyst",
                "company": {"display_name": f"Company {idx % 4}"},
                "created": "2026-12-11T12:00:00Z",
                "description": "Need SQL, Postgres, and PowerBI experience.",
                "redirect_url": f"https://www.adzuna.com/details/job-{idx}",
            }
            if idx < 4:
                job["salary_min"] = 90000 + idx * 10000
                job["salary_max"] = 110000 + idx * 10000
                job["salary_is_predicted"] = "0"
            elif idx == 4:
                # Hourly disclosed pay in description ($60/hr -> 124,800)
                job["description"] = "Contract role paying $60/hr using SQL and PostgreSQL."
                job["salary_min"] = 60
                job["salary_is_predicted"] = "0"
            elif idx == 5:
                # Predicted salary should be excluded from employer disclosures
                job["salary_min"] = 100000
                job["salary_max"] = 120000
                job["salary_is_predicted"] = "1"
            elif idx == 6:
                # Mixed currency (EUR) should be excluded from USD benchmark
                job["salary_min"] = 85000
                job["salary_max"] = 95000
                job["salary_currency"] = "EUR"
            jobs.append(job)

        batch1_ids = [f"job-{i}" for i in range(15)]
        batch1_calls = {"count": 0}

        def fake_complete(settings, instruction, data, *, as_json=False):
            ids = [item["id"] for item in data["postings"]]
            if ids == batch1_ids:
                batch1_calls["count"] += 1
                if batch1_calls["count"] == 1:
                    return json.dumps({"postings": [{"id": "hallucinated", "skills": ["SQL"]}]})
                return json.dumps({
                    "postings": [
                        {"id": pid, "skills": ["Postgres", "PostgreSQL", "SQL"]}
                        for pid in ids
                    ],
                })
            # Batch 2 always fails validation to trigger keyword fallback
            return "invalid json"

        with (
            TestClient(app) as client,
            patch.dict("os.environ", {
                "OPENROUTER_API_KEY": "test", "OPENROUTER_MODEL": "test",
                "ADZUNA_APP_ID": "test", "ADZUNA_APP_KEY": "test",
            }),
            patch("backend.workflow.choose_search_title", return_value="Data Analyst"),
            patch("backend.workflow.summarize_brief", return_value=None),
            patch("backend.model.complete", side_effect=fake_complete),
            patch("backend.adzuna.fetch_page", return_value=SearchPage(results=jobs)),
        ):
            run = client.post("/api/runs", json={
                "role": "Data Analyst", "location": "Austin", "country": "us",
            }).json()
            result = client.post(f"/api/runs/{run['thread_id']}/approve", json={
                "titles": ["Data Analyst"], "location": "Austin", "country": "us", "max_days": 30,
            }).json()

            self.assertEqual(result["status"], "completed")
            brief = result["brief"]
            self.assertEqual(brief["posting_count"], 18)
            self.assertEqual(brief["skills"]["PostgreSQL"], 18)
            self.assertEqual(brief["skills"]["SQL"], 18)
            self.assertEqual(brief["skills"]["Power BI"], 3)  # From keyword fallback on batch 2
            self.assertEqual(brief["run_notes"]["skill_extraction_method"], "mixed")
            self.assertTrue(any("keyword extraction" in gap for gap in brief["run_notes"]["data_gaps"]))
            self.assertTrue(any("keyword extraction fallback" in notice for notice in result["notices"]))

            comp = brief["compensation"]
            self.assertEqual(comp["disclosed_count"], 6)
            self.assertEqual(comp["predicted_excluded_count"], 1)
            self.assertEqual(comp["comparable_count"], 5)
            self.assertEqual(comp["excluded_incomparable_count"], 1)
            self.assertEqual(comp["currency"], "USD")
            self.assertIsNotNone(comp["median"])
            self.assertIsNotNone(comp["p25"])
            self.assertIsNotNone(comp["p75"])
            self.assertTrue(brief["recommendations"]["salary_band"]["available"])
            self.assertEqual(len(brief["evidence_postings"]), 18)

            md_export = client.get(f"/api/runs/{run['thread_id']}/export/markdown")
            self.assertEqual(md_export.status_code, 200)
            self.assertIn("mixed", md_export.text)
            self.assertIn("2,080 hours/year", md_export.text)

    def test_offline_intake_keeps_previous_answers_and_accepts_whole_state(self) -> None:
        with TestClient(app) as client, patch("backend.model.model_settings", return_value=None):
            run = client.post("/api/runs", json={"message": "Engineer in Texas"}).json()
            self.assertEqual([q["field"] for q in run["questions"]], ["role", "location"])
            url = f"/api/runs/{run['thread_id']}"
            approval = {"titles": ["Engineer"], "location": "Dallas", "country": "us", "max_days": 30}
            self.assertEqual(client.post(url + "/approve", json=approval).status_code, 409)
            for answer in ["Civil Engineer", "not sure"]:
                result = client.post(url + "/resume", json={"message": answer}).json()
                self.assertEqual([q["field"] for q in result["questions"]], ["location"])
            final = client.post(url + "/resume", json={"message": "all of Texas"}).json()
            self.assertTrue(final["notices"])
            self.assertEqual(final["status"], "needs_approval")
            self.assertEqual(final["search_plan"]["location"], "Texas")
            self.assertEqual(final["search_plan"]["titles"], ["Civil Engineer"])
            self.assertEqual(final["search_plan"]["country"], "us")

    def test_infer_or_clarify_country(self) -> None:
        with TestClient(app) as client, patch("backend.model.model_settings", return_value=None):
            run = client.post("/api/runs", json={"message": "I need a senior Python developer in Bangalore"}).json()
            self.assertEqual(run["status"], "needs_approval")
            self.assertEqual(run["search_plan"]["country"], "in")
            self.assertEqual(len(run["search_plan"]["titles"]), 2)
            ambiguous = client.post("/api/runs", json={"message": "Data Analyst in Cambridge"}).json()
            self.assertEqual(ambiguous["questions"][0]["field"], "country")
            url = f"/api/runs/{ambiguous['thread_id']}/resume"
            run = client.post(url, json={"message": "United Kingdom"}).json()
            self.assertEqual(run["search_plan"]["country"], "gb")
            self.assertEqual(run["search_plan"]["location"], "Cambridge")

    def test_provider_error_allows_retry_and_zero_results_complete(self) -> None:
        with (
            TestClient(app) as client,
            patch.dict("os.environ", {"ADZUNA_APP_ID": "test", "ADZUNA_APP_KEY": "test"}),
            patch("backend.model.model_settings", return_value=None),
            patch("backend.workflow.choose_search_title", return_value="Software Engineer"),
            patch("backend.adzuna.fetch_page") as fetch,
        ):
            fetch.side_effect = [
                AdzunaError(503, "Adzuna rate limit reached"),
                SearchPage(results=[]), SearchPage(results=[]),
            ]
            run = client.post("/api/runs", json={
                "role": "Software Developer", "location": "Dallas", "country": "us",
            }).json()
            url = f"/api/runs/{run['thread_id']}/approve"
            plan = {
                "titles": ["Software Developer", "Software Engineer"],
                "location": "Austin", "country": "us", "max_days": 30,
            }
            failure = client.post(url, json=plan)
            self.assertEqual(failure.status_code, 503)
            self.assertIn("rate limit", failure.json()["detail"])
            final = client.post(url, json=plan).json()
            self.assertEqual(final["status"], "completed")
            self.assertEqual(final["brief"]["posting_count"], 0)
            self.assertEqual(final["brief"]["posting_shortfall"], 200)
            self.assertEqual(final["brief"]["run_notes"]["skill_extraction_method"], "none")
            self.assertFalse(final["brief"]["recommendations"]["salary_band"]["available"])
            self.assertEqual([attempt["title_query"] for attempt in final["search_attempts"]],
                             ["Software Engineer", "Software Developer"])
            self.assertEqual(final["search_attempts"][0]["query_source"], "model")

    def test_target_stops_remaining_titles_and_windows(self) -> None:
        def page_of_jobs(country, page, params):
            return SearchPage(results=[
                {"id": f"{page}-{index}", "title": "Software Engineer"} for index in range(50)
            ])

        with (
            TestClient(app) as client,
            patch.dict("os.environ", {"ADZUNA_APP_ID": "test", "ADZUNA_APP_KEY": "test"}),
            patch("backend.model.model_settings", return_value=None),
            patch("backend.adzuna.fetch_page", side_effect=page_of_jobs) as fetch,
        ):
            run = client.post("/api/runs", json={"message": "Software Engineer in Dallas"}).json()
            result = client.post(f"/api/runs/{run['thread_id']}/approve", json={
                "titles": ["Software Engineer", "Software Developer"],
                "location": "Dallas", "country": "us", "max_days": 90,
            }).json()
            self.assertEqual(result["brief"]["posting_count"], 200)
            self.assertEqual(result["brief"]["posting_shortfall"], 0)
            self.assertEqual(len(result["search_attempts"]), 1)
            self.assertEqual(fetch.call_count, 4)

    def test_live_summary_rejects_fictional_attribution(self) -> None:
        with (
            patch.dict("os.environ", {"OPENROUTER_API_KEY": "test", "OPENROUTER_MODEL": "test"}),
            patch("backend.model.complete", return_value="Fictional sample from Adzuna.") as model,
        ):
            self.assertIsNone(summarize_brief({"source": "adzuna"}))
            self.assertEqual(model.call_count, 2)

    def test_partial_model_answer_retains_resolved_fields(self) -> None:
        with (
            TestClient(app) as client,
            patch.dict("os.environ", {"OPENROUTER_API_KEY": "test", "OPENROUTER_MODEL": "test"}),
            patch("backend.intake.complete") as completion,
        ):
            completion.side_effect = [
                '{"role":"Data Analyst","questions":[{"field":"location","prompt":"Which city?"}]}',
                '{"location":"Bangalore","country":"in"}',
            ]
            run = client.post("/api/runs", json={"message": "Looking for a Data Analyst"}).json()
            self.assertEqual(run["questions"][0]["prompt"], "Which city?")
            url = f"/api/runs/{run['thread_id']}/resume"
            final = client.post(url, json={"message": "Bangalore"}).json()
            self.assertEqual(final["status"], "needs_approval")
            self.assertEqual(final["search_plan"]["titles"], ["Data Analyst"])
            self.assertEqual(final["search_plan"]["country"], "in")
