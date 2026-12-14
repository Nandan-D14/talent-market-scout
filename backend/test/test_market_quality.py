import json
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.adzuna import AdzunaError, SearchPage
from backend.analysis import build_recommendations, compute_compensation_metrics
from backend.brief import JobPosting, MarketBrief, render_markdown
from backend.main import app
from backend.model import BriefSynthesis, analysis_batches, answer_followup_llm, extract_batch_skills, summarize_brief
from backend.relevance import best_title, classify_ambiguous, conflicts, identity_keys
from backend.test.llm_fakes import mock_llm_pipeline
from backend.runs.graph import workflow


class MarketQualityTest(TestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", {
            "DATABASE_URL": "", "DATABASE_URL_UNPOOLED": "",
            "ADZUNA_APP_ID": "fixture", "ADZUNA_APP_KEY": "fixture",
            "NEBIUS_API_KEY": "", "NEBIUS_MODEL": "",
        }))
        self.client = self.enterContext(TestClient(app))

    def test_retry_edge_and_partial_error_preserve_199(self):
        edges = {(edge.source, edge.target) for edge in workflow.get_graph().edges if edge.conditional}
        self.assertIn(("assess_scope", "clarify"), edges)
        self.assertIn(("evaluate_relevance", "broaden_search"), edges)

        def fetch(country, page, params):
            if params["max_days_old"] == 60:
                raise AdzunaError(503, "Rate limited")
            return SearchPage(results=[
                {"id": f"{page}-{i}", "title": "Data Analyst", "description": "SQL"}
                for i in range(49 if page == 4 else 50)
            ])

        with mock_llm_pipeline(), patch("backend.adzuna.fetch_page", side_effect=fetch):
            result = self.approve(["Data Analyst"])
        self.assertEqual(result["brief"]["posting_count"], 199)
        self.assertEqual([a["lookback_days"] for a in result["search_attempts"]], [30, 60])
        self.assertIn("Rate limited", str(result["brief"]["run_notes"]["data_gaps"]))

    def approve(self, titles):
        run = self.client.post("/api/runs", json={"role": titles[0], "location": "Dallas", "country": "us"}).json()
        result = self.client.post(f"/api/runs/{run['thread_id']}/approve", json={
            "titles": titles, "location": "Dallas", "country": "us", "max_days": 90,
        }).json()
        self.assertEqual(render_markdown(MarketBrief.model_validate(result["brief"])), result["brief_markdown"])
        return result

    def test_title_ranking_and_duplicate_urls_across_queries(self):
        jobs = [
            {"id": "1", "title": "Sr. Data Analyst", "redirect_url": "https://jobs.example/1?utm_source=a"},
            {"id": "2", "title": "Senior Data Analyst", "redirect_url": "https://jobs.example/1"},
            {"id": "3", "title": "Data Analyst"},
            {"id": "4", "title": "Senior Data Analyst"},
        ]
        titles = ["Data Analyst", "Senior Data Analyst"]
        for rows in (jobs, list(reversed(jobs))):
            with mock_llm_pipeline(), patch("backend.adzuna.fetch_page", return_value=SearchPage(results=rows)):
                brief = self.approve(titles)["brief"]
            self.assertEqual(brief["posting_count"], 3)
            self.assertEqual(brief["recommendations"]["recommended_title"], titles[1])
            self.assertEqual(sum(e["matched_title"] == titles[1] for e in brief["evidence_postings"]), 2)

    def test_tracking_and_application_identifiers_do_not_reach_exports(self):
        job = JobPosting(source_id="1", source_url="https://jobs.example/path?utm_source=demo&app_key=test&id=123")
        self.assertEqual(job.source_url, "https://jobs.example/path?id=123")
        self.assertIsNone(JobPosting(source_id="2", source_url="javascript:void(0)").source_url)

    def test_conflicts_and_fingerprints(self):
        plan = {"title_query": "Senior Java Developer", "work_arrangement": "remote"}
        for title in ("Junior Java Developer", "JavaScript Developer", "Java Developer (on-site)"):
            self.assertTrue(conflicts(JobPosting(source_id="1", title=title), plan))
        self.assertIsNone(best_title("JavaScript Developer", ["Java Developer"]))
        a = JobPosting(source_id="1", title="Dev", description="A detailed role description. " * 10, employer="Acme")
        b = a.model_copy(update={"source_id": "2"})
        self.assertTrue(identity_keys(a, "Dallas") & identity_keys(b, "Dallas"))
        self.assertFalse(identity_keys(a, "Dallas") & identity_keys(b, "Austin"))

    def test_clarification_options_and_live_city_alias(self):
        with mock_llm_pipeline():
            run = self.client.post("/api/runs", json={"message": "Engineer in Texas"}).json()
            for _ in range(3):
                run = self.client.post(f"/api/runs/{run['thread_id']}/resume", json={"message": "not sure"}).json()
            self.assertIn("Civil Engineer", run["questions"][0]["choices"])
            live = self.client.post("/api/runs", json={"role": "Data Analyst", "location": "Bengaluru"}).json()
            self.assertEqual(live["source"], "adzuna")
            self.assertEqual(live["status"], "needs_approval")
            self.assertEqual(live["search_plan"]["location"], "Bangalore")

    def test_semantic_match_requires_approved_title_and_quote(self):
        job = JobPosting(source_id="1", title="Reporting Specialist", description="Analyze business data")
        plan = {"titles": ["Data Analyst"]}
        match = {"id": "1", "title": "Data Analyst", "excerpt": "Analyze business data"}
        with (
            patch("backend.model.config.model_settings", return_value=object()),
            patch("backend.model.client.complete", side_effect=[
                json.dumps({"matches": [match | {"title": "Invented"}]}),
                json.dumps({"matches": [match]}),
            ]),
        ):
            self.assertEqual(classify_ambiguous([job], plan), ({"1": "Data Analyst"}, 0))

    def test_window_selection_uses_previous_yield_and_stays_in_scope(self):
        jobs = SearchPage(results=[{"id": "one", "title": "Data Analyst", "description": "SQL"}])
        synthesis = BriefSynthesis(
            summary="Adzuna returned 1 unique Data Analyst posting in Dallas over 90 days; highlight SQL early.",
            demand_finding="Found 1 unique posting across 90 days.",
            disclosure_finding="0.0% of analyzed postings (0 of 1) disclosed pay.",
            compensation_finding="Salary benchmark withheld due to 0 comparable disclosures.",
            skills_finding="SQL appeared in 1 of 1 posting.",
            title_rationale="Data Analyst matched the single relevant posting.",
            skills_rationale="SQL is the leading extracted skill.",
            salary_band_reason="No employer-disclosed salaries were found.",
            hiring_outlook_label="Favourable",
            hiring_outlook_reason="Only 1 posting appeared in this window.",
        )
        with (
            mock_llm_pipeline(),
            patch("backend.adzuna.fetch_page", return_value=jobs),
            patch("backend.runs.search.choose_search_title", side_effect=["Data Analyst", "BI Analyst", "BI Analyst"]) as choose,
            patch("backend.runs.report.summarize_brief", return_value=synthesis),
        ):
            result = self.approve(["Data Analyst", "BI Analyst"])
        self.assertEqual([call.args[1]["days"] for call in choose.call_args_list], [30, 60, 90])
        self.assertEqual(choose.call_args_list[1].args[1]["previous_yields"][0]["new_relevant_postings"], 1)
        self.assertEqual(result["search_attempts"][2]["title_query"], "BI Analyst")
        self.assertEqual(result["brief"]["posting_count"], 1)
        self.assertIn("SQL", result["brief"]["summary"])
        self.assertEqual(result["brief"]["summary_source"], "llm")
        self.assertEqual(result["brief"]["insights"][0]["finding"], "Found 1 unique posting across 90 days.")
        self.assertEqual(result["brief"]["insights"][0]["confidence"], "Low")
        self.assertEqual(result["brief"]["insights"][0]["supporting_postings"], 1)

    def test_edit_and_refine_keeps_approved_location_and_ignores_unsupported_figures(self):
        with mock_llm_pipeline(), patch("backend.adzuna.fetch_page", return_value=SearchPage(results=[])):
            run = self.client.post("/api/runs", json={"role": "Civil Engineer", "location": "Dallas", "country": "us"}).json()
            url = "/api/runs/" + run["thread_id"]
            approved = {"titles": ["Civil Engineer"], "location": "Austin", "country": "us", "max_days": 30}
            self.client.post(url + "/approve", json=approved).raise_for_status()
            plan = self.client.post(url + "/followup", json={"message": "Widen to 60 days"}).json()["search_plan"]
            self.assertEqual((plan["location"], plan["max_days"]), ("Austin", 60))
        with (
            patch("backend.model.config.model_settings", return_value=object()),
            patch("backend.model.client.complete", return_value="Median salary was $999,999.") as model,
        ):
            self.assertIsNone(answer_followup_llm({"question": "Does it pay 999999?", "posting_count": 3}))
            self.assertEqual(model.call_count, 3)

    def test_long_postings_and_unverified_skills(self):
        rows = [{"source_id": str(i), "title": "Analyst", "description": "Text. " * 1000 + "SQL required."}
                for i in range(201)]
        batches = list(analysis_batches(rows, 40))
        self.assertEqual(sum(map(len, batches)), 201)
        self.assertLess(max(map(len, batches)), 40)
        first = batches[0][0]
        self.assertIn("SQL required.", first["description"])
        verified = {}
        claim = {"name": "SQL", "priority": "required", "excerpt": "SQL required."}
        with (
            patch("backend.model.config.model_settings", return_value=object()),
            patch("backend.model.client.complete", side_effect=[
                json.dumps({"postings": [{"id": "0", "skills": [claim | {"name": "Docker"}]}]}),
                json.dumps({"postings": [{"id": "0", "skills": [claim]}]}),
            ]),
        ):
            self.assertEqual(extract_batch_skills([first], evidence=verified), ({"0": ["SQL"]}, None))
        self.assertEqual(verified["0"], [claim])

    def test_brief_synthesis_rejects_unsupported_figures_and_retries(self):
        from backend.narrative import sentence_options
        from backend.test.llm_fakes import _fake_brief_synthesis
        evidence = {
            "source": "adzuna",
            "demand": {"posting_count": 12, "analysis_window_days": 60},
            "compensation": {"disclosure_rate": 0.25, "comparable_count": 3, "median": 110000.0},
            "top_skills": [{"skill": "SQL", "count": 9, "share": 0.75}],
        }
        evidence["allowed_outlooks"] = ["Favourable", "Competitive"]
        valid = _fake_brief_synthesis({**evidence, "sentence_options": sentence_options(evidence)})
        bad = valid | {"demand_finding": {"fact": "999 postings"}}
        swapped = valid | {"compensation_finding": {"fact": "volume"}}
        with (
            patch.dict("os.environ", {"NEBIUS_API_KEY": "test", "NEBIUS_MODEL": "zai-org/GLM-5.3-Flash"}),
            patch("backend.model.client.complete", side_effect=[json.dumps(bad), json.dumps(swapped), json.dumps(valid)]) as model,
        ):
            result = summarize_brief(evidence)
            assert result is not None
            self.assertIn("12 unique", result.summary)
            self.assertIn("110,000", result.compensation_finding)
            self.assertEqual(model.call_count, 3)
            self.assertIn("validation_feedback", model.call_args.args[2])

    def test_salary_extreme_and_tied_title_counts(self):
        jobs = [JobPosting(source_id=str(i), salary_min=value, salary_period="annual", salary_currency="USD")
                for i, value in enumerate([100000, 101000, 102000, 103000, 104000, 9999999])]
        pay = compute_compensation_metrics(jobs, default_currency="USD")
        self.assertEqual(pay.median, 102500)
        self.assertIn("outer IQR", str(pay.conversion_assumptions))
        recs = build_recommendations(["B", "A"], [], [], pay, title_matches={"1": "A", "2": "B"})
        self.assertEqual(recs.recommended_title, "B")
