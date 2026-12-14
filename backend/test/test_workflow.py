import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from backend.adzuna import AdzunaError, SearchPage
from backend.intake import Intent
from backend.main import app
from backend.model import BriefSynthesis, BroadeningDecision, SearchPlanDraft, summarize_brief
from backend.runs import graph as run_graph
from backend.test.llm_fakes import mock_llm_pipeline


def _adzuna_http_response(payload: dict) -> MagicMock:
    response = MagicMock()
    response.status_code = 200
    response.json.return_value = payload
    return response


class WorkflowTest(TestCase):
    def setUp(self) -> None:
        env_patch = patch.dict("os.environ", {
            "DATABASE_URL": "", "DATABASE_URL_UNPOOLED": "",
            "NEBIUS_API_KEY": "", "NEBIUS_MODEL": "",
        })
        env_patch.start()
        self.addCleanup(env_patch.stop)

    def test_new_runs_reject_sample_mode(self) -> None:
        with TestClient(app) as client:
            for request in (
                {"message": "Data Analyst in Bangalore"},
                {"role": "Data Analyst", "location": "Bangalore"},
            ):
                with self.subTest(request=request):
                    response = client.post("/api/runs", json=request | {"source": "sample"})
                    self.assertEqual(response.status_code, 422)
                    self.assertIn("Sample mode has been removed", response.text)

    def test_historical_sample_report_remains_readable_and_exportable(self) -> None:
        fixture = Path(__file__).resolve().parents[2] / "samples" / "verified-sample-data-analyst" / "brief.json"
        brief = json.loads(fixture.read_text(encoding="utf-8"))
        thread_id = "historical-sample"
        url = f"/api/runs/{thread_id}"
        with TestClient(app) as client:
            run_graph.workflow.update_state(
                {"configurable": {"thread_id": thread_id}},
                {"source": "sample", "phase": "completed", "brief": brief},
                as_node="build_brief",
            )

            response = client.get(url)
            self.assertEqual(response.status_code, 200)
            run = response.json()
            self.assertEqual(run["status"], "completed")
            self.assertEqual(run["brief"]["source"], "sample")
            self.assertEqual(run["brief"]["posting_count"], brief["posting_count"])

            json_export = client.get(url + "/export/json")
            self.assertEqual(json_export.status_code, 200)
            self.assertIn("application/json", json_export.headers["content-type"])
            self.assertIn("talent-market-brief-data-analyst-bangalore.json", json_export.headers["content-disposition"])
            self.assertEqual(json_export.json(), run["brief"])

            md_export = client.get(url + "/export/markdown")
            self.assertEqual(md_export.status_code, 200)
            self.assertIn("text/markdown", md_export.headers["content-type"])
            self.assertEqual(md_export.text, run["brief_markdown"])

            followup = client.post(url + "/followup", json={"message": "Who is hiring?"})
            self.assertEqual(followup.status_code, 409)
            self.assertIn("Start a live Adzuna run", followup.text)
            self.assertEqual(client.get("/api/runs/does-not-exist/export/json").status_code, 404)

    def test_clarification_resumes_same_thread_and_fetches_adzuna(self) -> None:
        adzuna_payload = {
            "count": 310,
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
            mock_llm_pipeline(),
            TestClient(app) as client,
            patch.dict("os.environ", {"ADZUNA_APP_ID": "test-id", "ADZUNA_APP_KEY": "test-key"}),
            patch("backend.adzuna.httpx.get") as adzuna,
        ):
            adzuna.side_effect = lambda *args, **kwargs: _adzuna_http_response(adzuna_payload)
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
            self.assertEqual(completed["brief"]["demand"]["api_reported_count"], 310)
            self.assertEqual(completed["search_attempts"][0]["api_total_count"], 310)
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
            self.assertEqual(call.args[0], "https://api.adzuna.com/v1/api/jobs/us/search/1")
            params = call.kwargs["params"]
            self.assertEqual(params["what"], "Civil Engineer")
            self.assertEqual(params["where"], "Dallas")
            self.assertEqual(params["max_days_old"], days)

    def test_free_form_approval_limits_and_retry(self) -> None:
        intake = {
            "role": "Senior Python Developer", "location": "Dallas", "country": "us",
            "variants": ["Senior Python Engineer", "Senior Software Developer"],
        }
        intake_response = {"choices": [{"message": {"content": json.dumps(intake)}}]}
        plan_response = {
            "choices": [{
                "message": {
                    "content": json.dumps({
                        "titles": ["Senior Python Developer", "Senior Python Engineer", "Senior Software Developer"],
                        "max_days": 90,
                        "rationale": "Targets senior Python roles and adjacent variants across Dallas.",
                    }),
                },
            }],
        }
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
        synthesis = BriefSynthesis(
            summary="Adzuna returned 3 Senior Python Developer postings in Austin over 60 days; 0.0% disclosed pay.",
            demand_finding="Found 3 unique postings over 60 days.",
            disclosure_finding="0.0% of postings disclosed salary.",
            compensation_finding="Salary benchmark withheld due to 0 comparable disclosures.",
            skills_finding="Python appeared in 3 postings and PostgreSQL appeared in 1 posting.",
            title_rationale="Senior Python Developer led approved volume across 3 postings.",
            skills_rationale="Python and PostgreSQL are required in the matched listings.",
            salary_band_reason="Withheld without at least 3 disclosed salaries.",
            hiring_outlook_label="Favourable",
            hiring_outlook_reason="Low observed competition across 3 postings.",
        )
        broadening = BroadeningDecision(added_titles=[], rationale="Broaden window to 60 days for recall.")
        with (
            TestClient(app) as client,
            patch.dict("os.environ", {
                "NEBIUS_API_KEY": "test", "NEBIUS_MODEL": "test",
                "ADZUNA_APP_ID": "test", "ADZUNA_APP_KEY": "test",
            }),
            patch("backend.model.client.request_completion") as completion,
            patch("backend.runs.search_tools.ChatOpenAI") as chat,
            patch("backend.adzuna.httpx.get") as adzuna,
            patch("backend.runs.search.plan_broadening", return_value=broadening),
            patch("backend.runs.report.summarize_brief", return_value=synthesis),
        ):
            location_response = {"choices": [{"message": {"content": json.dumps({
                "status": "valid", "canonical_location": "Austin",
            })}}]}
            completion.side_effect = [{}, intake_response, plan_response, location_response, skill_response]
            run = client.post("/api/runs", json={"message": "Hire a senior Python developer in Dallas"}).json()
            self.assertEqual(completion.call_count, 3)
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

            failed_tool = client.post(url + "/approve", json=approval)
            self.assertEqual(failed_tool.status_code, 502)
            self.assertIn("LLM failed", failed_tool.json()["detail"])
            self.assertEqual(model.call_count, 3)

            model.return_value.tool_calls = [{"name": "search_adzuna", "args": {"title": "Senior Python Developer"}}]

            def results(url, *, params, **kwargs):
                title = params["what"]
                jobs = [
                    {"id": "shared", "title": title, "description": "Requires Python and Postgres"},
                    {"id": title, "title": title, "description": "Python with FastAPI and Docker"},
                ]
                return _adzuna_http_response({"count": 50, "results": jobs})

            adzuna.side_effect = results
            result = client.post(url + "/approve", json=approval).json()
            self.assertEqual(model.call_count, 5)
            self.assertEqual(result["brief"]["posting_count"], 3)
            self.assertEqual(result["brief"]["posting_shortfall"], 197)
            self.assertEqual(result["brief"]["skills"]["Python"], 3)
            self.assertEqual(result["brief"]["skills"]["PostgreSQL"], 1)
            self.assertEqual(result["brief"]["run_notes"]["skill_extraction_method"], "llm")
            self.assertEqual(result["thread_id"], run["thread_id"])
            self.assertEqual(client.post(url + "/approve", json=approval).status_code, 409)
            queries = [call.kwargs["params"] for call in adzuna.call_args_list]
            self.assertEqual(
                [(q["what"], q["where"], q["max_days_old"]) for q in queries],
                [(title, "Austin", days) for days in (30, 60) for title in approval["titles"]],
            )

    def test_multi_batch_llm_retry_failure_blocks_fallback_and_retry_succeeds(self) -> None:
        # 43 postings -> 2 batches (40 + 3).
        # First approve fails Batch 2 3x -> 502 LLM failed (no partial/keyword fallback).
        # Retry succeeds with LLM extraction across all 43 postings and mixed salary checks.
        jobs = []
        for idx in range(43):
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

        batch1_ids = [f"job-{i}" for i in range(40)]
        batch1_calls = {"count": 0}
        batch2_fail = {"enabled": True}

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
            if batch2_fail["enabled"]:
                return "invalid json"
            return json.dumps({
                "postings": [
                    {"id": pid, "skills": ["Postgres", "PostgreSQL", "SQL", "PowerBI"]}
                    for pid in ids
                ],
            })

        synthesis = BriefSynthesis(
            summary="Adzuna returned 43 Data Analyst postings in Austin; PostgreSQL and SQL appeared in 43.",
            demand_finding="43 relevant Data Analyst postings were analyzed over 30 days.",
            disclosure_finding="6 of 43 postings disclosed employer salary, with 1 predicted excluded.",
            compensation_finding="5 comparable USD postings yielded an annual median benchmark.",
            skills_finding="PostgreSQL and SQL appeared in all 43 postings.",
            title_rationale="Data Analyst matches all 43 postings.",
            skills_rationale="PostgreSQL and SQL are required across the sample.",
            salary_band_reason="Derived from 5 comparable USD postings.",
            hiring_outlook_label="Competitive",
            hiring_outlook_reason="43 postings indicate steady hiring competition.",
        )

        with (
            TestClient(app) as client,
            patch.dict("os.environ", {
                "NEBIUS_API_KEY": "test", "NEBIUS_MODEL": "test",
                "ADZUNA_APP_ID": "test", "ADZUNA_APP_KEY": "test",
            }),
            patch("backend.runs.intake.interpret", return_value=Intent(role="Data Analyst", location="Austin", country="us")),
            patch("backend.runs.intake.plan_search_llm", return_value=SearchPlanDraft(
                titles=["Data Analyst"],
                max_days=30,
                rationale="Focused Data Analyst search in Austin over 30 days.",
            )),
            patch("backend.runs.search.choose_search_title", return_value="Data Analyst"),
            patch("backend.runs.search.plan_broadening", return_value=None),
            patch("backend.runs.report.summarize_brief", return_value=synthesis),
            patch("backend.model.client.complete", side_effect=fake_complete),
            patch("backend.adzuna.fetch_page", return_value=SearchPage(results=jobs)),
        ):
            run = client.post("/api/runs", json={
                "role": "Data Analyst", "location": "Austin", "country": "us",
            }).json()
            approve_url = f"/api/runs/{run['thread_id']}/approve"
            plan = {"titles": ["Data Analyst"], "location": "Austin", "country": "us", "max_days": 30}

            failed = client.post(approve_url, json=plan)
            self.assertEqual(failed.status_code, 502)
            self.assertIn("LLM failed", failed.json()["detail"])

            batch2_fail["enabled"] = False
            result = client.post(approve_url, json=plan).json()

            self.assertEqual(result["status"], "completed")
            brief = result["brief"]
            self.assertEqual(brief["posting_count"], 43)
            self.assertEqual(brief["skills"]["PostgreSQL"], 43)
            self.assertEqual(brief["skills"]["SQL"], 43)
            self.assertEqual(brief["skills"]["Power BI"], 3)
            self.assertEqual(brief["run_notes"]["skill_extraction_method"], "llm")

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
            self.assertEqual(len(brief["evidence_postings"]), 43)

            md_export = client.get(f"/api/runs/{run['thread_id']}/export/markdown")
            self.assertEqual(md_export.status_code, 200)
            self.assertIn("llm", md_export.text)
            self.assertIn("2,080 hours/year", md_export.text)

    def test_clarification_loop_keeps_previous_answers_and_accepts_whole_state(self) -> None:
        with TestClient(app) as client, mock_llm_pipeline():
            run = client.post("/api/runs", json={"message": "Engineer in Texas"}).json()
            self.assertEqual([q["field"] for q in run["questions"]], ["role", "location"])
            url = f"/api/runs/{run['thread_id']}"
            approval = {"titles": ["Engineer"], "location": "Dallas", "country": "us", "max_days": 30}
            self.assertEqual(client.post(url + "/approve", json=approval).status_code, 409)
            for answer in ["Civil Engineer", "not sure"]:
                result = client.post(url + "/resume", json={"message": answer}).json()
                self.assertEqual([q["field"] for q in result["questions"]], ["location"])
            final = client.post(url + "/resume", json={"message": "all of Texas"}).json()
            self.assertEqual(final["notices"], [])
            self.assertEqual(final["status"], "needs_approval")
            self.assertEqual(final["search_plan"]["location"], "Texas")
            self.assertEqual(final["search_plan"]["titles"], ["Civil Engineer"])
            self.assertEqual(final["search_plan"]["country"], "us")

    def test_infer_or_clarify_country(self) -> None:
        with TestClient(app) as client, mock_llm_pipeline():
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
            mock_llm_pipeline(),
            TestClient(app) as client,
            patch.dict("os.environ", {"ADZUNA_APP_ID": "test", "ADZUNA_APP_KEY": "test"}),
            patch("backend.runs.search.choose_search_title", return_value="Software Engineer"),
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
            mock_llm_pipeline(),
            TestClient(app) as client,
            patch.dict("os.environ", {"ADZUNA_APP_ID": "test", "ADZUNA_APP_KEY": "test"}),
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
            patch.dict("os.environ", {"NEBIUS_API_KEY": "test", "NEBIUS_MODEL": "test"}),
            patch("backend.model.client.complete", return_value="Fictional sample from Adzuna.") as model,
        ):
            self.assertIsNone(summarize_brief({"source": "adzuna"}))
            self.assertEqual(model.call_count, 3)

    def test_partial_model_answer_retains_resolved_fields(self) -> None:
        with (
            TestClient(app) as client,
            patch.dict("os.environ", {"NEBIUS_API_KEY": "test", "NEBIUS_MODEL": "test"}),
            patch("backend.model.client.complete") as completion,
            patch("backend.runs.intake.plan_search_llm", return_value=SearchPlanDraft(
                titles=["Data Analyst"],
                max_days=90,
                rationale="Data Analyst roles in Bangalore over up to 90 days.",
            )),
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

    def test_optional_fr01_fields_flow_through_plan_and_brief(self) -> None:
        with TestClient(app) as client, mock_llm_pipeline():
            run = client.post(
                "/api/runs",
                json={
                    "message": "Remote Data Analyst in London in GBP",
                    "seniority": "Senior",
                },
            ).json()
            self.assertEqual(run["status"], "needs_approval")
            plan = run["search_plan"]
            self.assertEqual(plan["country"], "gb")
            self.assertEqual(plan["seniority"], "Senior")
            self.assertEqual(plan["work_arrangement"], "remote")
            self.assertEqual(plan["preferred_currency"], "GBP")
            self.assertEqual(plan["titles"][0], "Senior Data Analyst")
            self.assertIn("Data Analyst", plan["titles"])

    def test_step2_llm_coaches_invalid_location_with_choices_on_chat_and_structured(self) -> None:
        invalid_payload = json.dumps({
            "role": "Data Analyst",
            "location": None,
            "country": "us",
            "questions": [{
                "field": "location",
                "prompt": "“Wakanda” does not appear to be a real city. Enter a real city such as Austin or Dallas.",
                "choices": ["Austin", "Dallas", "Chicago"],
            }],
        })
        valid_payload = json.dumps({"role": "Data Analyst", "location": "Austin", "country": "us"})
        with (
            TestClient(app) as client,
            patch.dict("os.environ", {"NEBIUS_API_KEY": "test", "NEBIUS_MODEL": "test"}),
            patch("backend.model.client.complete", side_effect=[invalid_payload, valid_payload, invalid_payload]),
            patch("backend.runs.intake.plan_search_llm", return_value=SearchPlanDraft(
                titles=["Data Analyst"],
                max_days=90,
                rationale="Data Analyst roles in Austin over up to 90 days.",
            )),
        ):
            # Chat mode catches fake city and returns coaching prompt + choices
            chat_run = client.post("/api/runs", json={"message": "Data Analyst in Wakanda"}).json()
            self.assertEqual(chat_run["status"], "needs_clarification")
            self.assertEqual(chat_run["questions"][0]["field"], "location")
            self.assertIn("Wakanda", chat_run["questions"][0]["prompt"])
            self.assertEqual(chat_run["questions"][0]["choices"], ["Austin", "Dallas", "Chicago"])

            resumed = client.post(
                f"/api/runs/{chat_run['thread_id']}/resume",
                json={"message": "Austin"},
            ).json()
            self.assertEqual(resumed["status"], "needs_approval")
            self.assertEqual(resumed["search_plan"]["location"], "Austin")

            # Structured live request also invokes LLM scope validation
            structured_run = client.post("/api/runs", json={
                "role": "Data Analyst",
                "location": "Wakanda",
                "country": "us",
            }).json()
            self.assertEqual(structured_run["status"], "needs_clarification")
            self.assertEqual(structured_run["questions"][0]["field"], "location")
            self.assertEqual(structured_run["questions"][0]["choices"], ["Austin", "Dallas", "Chicago"])

    def test_step3_broaden_search_adds_llm_titles_and_respects_caps(self) -> None:
        decisions = [
            BroadeningDecision(
                added_titles=["BI Analyst", "Business Analyst"],
                rationale="Broaden from 30d to 60d and add adjacent analyst titles.",
            ),
            BroadeningDecision(
                added_titles=["Analytics Consultant", "Operations Analyst"],
                rationale="Expand to 90d with analytics synonyms.",
            ),
        ]
        with (
            mock_llm_pipeline(),
            TestClient(app) as client,
            patch.dict("os.environ", {
                "NEBIUS_API_KEY": "test", "NEBIUS_MODEL": "test",
                "ADZUNA_APP_ID": "test", "ADZUNA_APP_KEY": "test",
            }),
            patch("backend.runs.search.plan_broadening", side_effect=decisions) as broaden,
            patch("backend.runs.report.extract_batch_skills", return_value=({}, None)),
            patch("backend.adzuna.fetch_page", return_value=SearchPage(results=[
                {"id": "j1", "title": "Data Analyst", "description": "SQL"},
            ])),
        ):
            run = client.post("/api/runs", json={"role": "Data Analyst", "location": "Austin", "country": "us"}).json()
            done = client.post(
                f"/api/runs/{run['thread_id']}/approve",
                json={"titles": ["Data Analyst", "Reporting Analyst"], "location": "Austin", "country": "us", "max_days": 90},
            ).json()
        self.assertEqual(broaden.call_count, 2)
        self.assertEqual(len(done["search_plan"]["titles"]), 5)
        self.assertEqual(
            done["search_plan"]["titles"],
            ["Data Analyst", "Reporting Analyst", "BI Analyst", "Business Analyst", "Analytics Consultant"],
        )
        expansions = "\n".join(done["brief"]["run_notes"]["search_expansions"])
        self.assertIn("Retry 1 (widened to 60d): Added BI Analyst, Business Analyst", expansions)
        self.assertIn("Retry 2 (widened to 90d): Added Analytics Consultant", expansions)

    def test_mixed_chat_and_manual_payload_rejected_with_422(self) -> None:
        with TestClient(app) as client:
            mixed = client.post("/api/runs", json={
                "message": "Data Analyst in Bangalore",
                "role": "Data Analyst",
                "location": "Bangalore",
            })
            self.assertEqual(mixed.status_code, 422)

            empty = client.post("/api/runs", json={"source": "adzuna"})
            self.assertEqual(empty.status_code, 422)

    def test_manual_form_clear_goes_directly_to_plan_and_ambiguous_resumes_via_chat(self) -> None:
        with TestClient(app) as client, mock_llm_pipeline():
            # 1. Clear manual input with explicit source="adzuna" (country auto-inferred) -> direct to needs_approval
            clear = client.post("/api/runs", json={
                "role": "Data Analyst",
                "location": "Bangalore",
                "source": "adzuna",
            })
            self.assertEqual(clear.status_code, 200)
            clear_data = clear.json()
            self.assertEqual(clear_data["status"], "needs_approval")
            self.assertEqual(clear_data["search_plan"]["titles"], ["Data Analyst"])
            self.assertEqual(clear_data["search_plan"]["location"], "Bangalore")
            self.assertEqual(clear_data["search_plan"]["country"], "in")

            # 2. Ambiguous manual input -> needs_clarification, resumable via ChatAnswer
            ambiguous = client.post("/api/runs", json={
                "role": "Engineer",
                "location": "Texas",
                "country": "us",
                "source": "adzuna",
            })
            self.assertEqual(ambiguous.status_code, 200)
            paused = ambiguous.json()
            self.assertEqual(paused["status"], "needs_clarification")
            self.assertEqual([q["field"] for q in paused["questions"]], ["role", "location"])

            resumed = client.post(
                f"/api/runs/{paused['thread_id']}/resume",
                json={"message": "Civil Engineer in Dallas"},
            )
            self.assertEqual(resumed.status_code, 200)
            ready = resumed.json()
            self.assertEqual(ready["status"], "needs_approval")
            self.assertEqual(ready["search_plan"]["titles"], ["Civil Engineer"])
            self.assertEqual(ready["search_plan"]["location"], "Dallas")
            self.assertEqual(ready["search_plan"]["country"], "us")

            # 3. Partial manual input (role only, missing location) -> needs_clarification for location
            partial = client.post("/api/runs", json={
                "role": "Data Analyst",
                "source": "adzuna",
            })
            self.assertEqual(partial.status_code, 200)
            partial_data = partial.json()
            self.assertEqual(partial_data["status"], "needs_clarification")
            self.assertEqual([q["field"] for q in partial_data["questions"]], ["location"])
