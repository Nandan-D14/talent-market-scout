import json
from datetime import date
from unittest import TestCase
from unittest.mock import patch

from backend.adzuna import AdzunaPosting, to_job_posting
from backend.analysis import (
    build_hiring_outlook,
    build_insights,
    build_recommendations,
    compute_compensation_metrics,
    compute_demand_metrics,
    merge_skill_counts,
)
from backend.brief import (
    ClarificationRecord,
    JobPosting,
    MarketBrief,
    RunNotes,
    render_markdown,
)
from backend.model import BroadeningDecision, extract_batch_skills
from backend.skills import (
    dedupe_posting_skills,
    extract_keyword_skills,
    normalize_skill,
    support_for,
    validate_batch_extraction,
)


class AnalysisUnitTest(TestCase):
    def test_adzuna_to_job_posting_preserves_evidence_and_handles_missing_fields(self) -> None:
        full = to_job_posting(
            AdzunaPosting.model_validate({
                "id": 98765,
                "title": "  Data Analyst  ",
                "company": {"display_name": "Acme Corp"},
                "created": "2026-12-10T15:45:00Z",
                "description": "Analyze metrics with SQL and Postgres.",
                "redirect_url": "https://www.adzuna.com/details/98765",
                "salary_min": 95000,
                "salary_max": "115000",
                "salary_is_predicted": "0",
                "extra_unused_field": {"nested": True},
            }),
            "us",
        )
        assert full is not None
        self.assertEqual(full.source_id, "98765")
        self.assertEqual(full.title, "Data Analyst")
        self.assertEqual(full.employer, "Acme Corp")
        self.assertEqual(full.posted_at, "2026-12-10")
        self.assertEqual(full.source_url, "https://www.adzuna.com/details/98765")
        self.assertEqual(full.salary_min, 95000.0)
        self.assertEqual(full.salary_max, 115000.0)
        self.assertEqual(full.salary_currency, "USD")
        self.assertFalse(full.salary_is_predicted)

        sparse = to_job_posting(
            AdzunaPosting.model_validate({
                "id": "p-2",
                "title": None,
                "company": {},
                "created": "not-a-date",
                "description": None,
                "redirect_url": "javascript:alert(1)",
                "salary_min": "N/A",
                "salary_max": float("nan"),
                "salary_is_predicted": "1",
            }),
            "gb",
        )
        assert sparse is not None
        self.assertEqual(sparse.source_id, "p-2")
        self.assertEqual(sparse.title, "")
        self.assertIsNone(sparse.employer)
        self.assertIsNone(sparse.posted_at)
        self.assertIsNone(sparse.source_url)
        self.assertIsNone(sparse.salary_min)
        self.assertIsNone(sparse.salary_max)
        self.assertIsNone(sparse.salary_currency)
        self.assertTrue(sparse.salary_is_predicted)

        self.assertIsNone(to_job_posting(AdzunaPosting(id="   ", title="No ID"), "us"))

    def test_skill_alias_merging_and_single_count_per_posting(self) -> None:
        self.assertEqual(
            dedupe_posting_skills(["Postgres", "PostgreSQL", "psql", "js", "JavaScript", "PowerBI", "Power BI"]),
            ["JavaScript", "PostgreSQL", "Power BI"],
        )
        self.assertEqual(
            extract_keyword_skills("Data Engineer", "Uses Postgres, PostgreSQL, MS Excel, and k8s."),
            ["Excel", "Kubernetes", "PostgreSQL"],
        )

        postings = [
            JobPosting(source_id="1", title="Backend"),
            JobPosting(source_id="1", title="Backend duplicate"),
            JobPosting(source_id="2", title="Backend"),
        ]
        top_skills, skills_dict, by_posting = merge_skill_counts(
            postings,
            {
                "1": ["Postgres", "PostgreSQL", "Databricks"],
                "2": ["postgresql", "databricks", "SQL"],
            },
        )
        self.assertEqual(skills_dict, {"Databricks": 2, "PostgreSQL": 2, "SQL": 1})
        self.assertEqual(by_posting["1"], ["Databricks", "PostgreSQL"])
        self.assertEqual(top_skills[0].share, 1.0)

    def test_validate_batch_extraction_checks_posting_ids(self) -> None:
        raw = json.dumps({
            "postings": [
                {"id": "a", "skills": ["Postgres", "PostgreSQL", "SQL"]},
                {"id": 102, "skills": []},
            ],
        })
        self.assertEqual(
            validate_batch_extraction(raw, {"a", "102"}),
            {"a": ["PostgreSQL", "SQL"], "102": []},
        )
        with self.assertRaisesRegex(ValueError, "Unknown posting IDs"):
            validate_batch_extraction(
                json.dumps({"postings": [{"id": "x", "skills": ["SQL"]}]}),
                {"a"},
            )
        with self.assertRaisesRegex(ValueError, "Duplicate posting IDs"):
            validate_batch_extraction(
                json.dumps({"postings": [{"id": "a", "skills": []}, {"id": "a", "skills": []}]}),
                {"a"},
            )
        with self.assertRaisesRegex(ValueError, "Missing posting IDs"):
            validate_batch_extraction(
                json.dumps({"postings": [{"id": "a", "skills": []}]}),
                {"a", "b"},
            )

    def test_extract_batch_skills_retries_with_feedback_then_falls_back(self) -> None:
        batch = [{"source_id": "p1", "title": "Analyst", "description": "SQL and Postgres"}]
        env = {"NEBIUS_API_KEY": "test-key", "NEBIUS_MODEL": "test-model"}

        with patch.dict("os.environ", env), patch("backend.model.client.complete") as mock_complete:
            mock_complete.side_effect = [
                json.dumps({"postings": [{"id": "wrong-id", "skills": ["SQL"]}]}),
                json.dumps({"postings": [{"id": "p1", "skills": ["Postgres", "SQL"]}]}),
            ]
            result, error = extract_batch_skills(batch)
            self.assertIsNone(error)
            self.assertEqual(result, {"p1": ["PostgreSQL", "SQL"]})
            self.assertEqual(mock_complete.call_count, 2)
            retry_payload = mock_complete.call_args_list[1].args[2]
            self.assertIn("validation_feedback", retry_payload)
            self.assertIn("Unknown posting IDs", retry_payload["validation_feedback"])

        with patch.dict("os.environ", env), patch("backend.model.client.complete") as mock_complete:
            mock_complete.side_effect = ["not json", "still not json", "still invalid"]
            result, error = extract_batch_skills(batch)
            self.assertIsNone(result)
            assert error is not None
            self.assertIn("failed after 3 attempts", error)
            self.assertEqual(mock_complete.call_count, 3)

        with patch("backend.model.config.model_settings", return_value=None):
            result, error = extract_batch_skills(batch)
            self.assertIsNone(result)
            assert error is not None
            self.assertIn("No LLM API key is configured", error)

        # Final attempt drops individual paraphrased/unverified skills while retaining verified LLM skills.
        mixed_payload = json.dumps({
            "postings": [{
                "id": "p1",
                "skills": [
                    {"name": "SQL", "priority": "required", "excerpt": "SQL and Postgres"},
                    {"name": "Secret clearance", "priority": "required", "excerpt": "SQL and Postgres"},
                ],
            }]
        })
        with patch.dict("os.environ", env), patch("backend.model.client.complete", side_effect=[mixed_payload, mixed_payload, mixed_payload]) as mock_complete:
            verified: dict = {}
            result, error = extract_batch_skills(batch, evidence=verified)
            self.assertIsNone(error)
            self.assertEqual(result, {"p1": ["SQL"]})
            self.assertEqual(mock_complete.call_count, 3)
            self.assertEqual(len(verified["p1"]), 1)
            self.assertEqual(verified["p1"][0]["name"], "SQL")

    def test_normalize_skill_preserves_balanced_parentheses_and_caps_markdown_table(self) -> None:
        self.assertEqual(normalize_skill("Data Quality (DQ)"), "Data Quality (DQ)")
        self.assertEqual(normalize_skill("Civil Professional Engineer (PE)"), "Civil Professional Engineer (PE)")
        self.assertEqual(normalize_skill("(SQL)"), "SQL")
        self.assertEqual(normalize_skill("  Postgres, "), "PostgreSQL")
        self.assertEqual(normalize_skill("BI"), "Business Intelligence")
        self.assertEqual(
            support_for("Data Quality (DQ)", "Experience with Data Quality (DQ) required.").name,
            "Data Quality (DQ)",
        )

        # Markdown caps Requested Skills table at 20 while MarketBrief JSON retains all 25.
        skills_map = {f"Skill {i:02d}": 25 - i for i in range(25)}
        postings = [JobPosting(source_id="p-1", title="Analyst", employer="Acme", posted_at="2026-12-10")]
        demand = compute_demand_metrics(postings, source="adzuna", target_postings=200, analysis_window_days=30)
        comp = compute_compensation_metrics(postings, default_currency="USD")
        top_skills, skills_dict, _ = merge_skill_counts(postings, {"p-1": list(skills_map.keys())})
        brief = MarketBrief(
            role="Analyst",
            location="Austin",
            source="adzuna",
            posting_count=1,
            posting_shortfall=199,
            skills=skills_dict,
            summary="Adzuna returned 1 posting.",
            analysis_window_days=30,
            demand=demand,
            compensation=comp,
            top_skills=top_skills,
            insights=build_insights(demand, comp, top_skills, postings_with_skills=1, skill_method="llm", has_search_error=False),
            recommendations=build_recommendations(["Analyst"], [], top_skills, comp),
            hiring_outlook=build_hiring_outlook(demand, top_skills),
            run_notes=RunNotes(
                search_scope="Titles: Analyst; Location: Austin (US).",
                postings_analyzed=1,
                skill_extraction_method="llm",
            ),
        )
        self.assertEqual(len(brief.top_skills), 25)
        md = render_markdown(brief)
        self.assertIn("Showing top 20 of 25 extracted skills", md)
        skill_rows = [line for line in md.splitlines() if line.startswith("| Skill 0") or line.startswith("| Skill 1") or line.startswith("| Skill 2")]
        self.assertEqual(len(skill_rows), 20)

    def test_extract_batch_skills_succeeds_on_third_attempt(self) -> None:
        batch = [{"source_id": "p1", "title": "Analyst", "description": "SQL required"}]

        with (
            patch.dict("os.environ", {"NEBIUS_API_KEY": "test-key", "NEBIUS_MODEL": "zai-org/GLM-5.3-Flash"}),
            patch("backend.model.client.complete", side_effect=[
                "not json",
                json.dumps({"postings": [{"id": "wrong-id", "skills": []}]}),
                json.dumps({
                    "postings": [{"id": "p1", "skills": [{"name": "SQL", "priority": "required", "excerpt": "SQL required"}]}]
                }),
            ]) as mock_complete,
        ):
            skills, error = extract_batch_skills(batch)
        self.assertIsNone(error)
        self.assertEqual(skills, {"p1": ["SQL"]})
        self.assertEqual(mock_complete.call_count, 3)
        self.assertIn("Unknown posting IDs", mock_complete.call_args.args[2]["validation_feedback"])

    def test_demand_metrics_recency_and_employers(self) -> None:
        ref = date(2026, 12, 14)
        postings = [
            JobPosting(source_id="1", employer="Acme Corp", posted_at="2026-12-12"),
            JobPosting(source_id="2", employer="acme corp", posted_at="2026-12-07"),
            JobPosting(source_id="3", employer="Beta LLC", posted_at="2026-11-25"),
            JobPosting(source_id="4", employer="Beta LLC", posted_at="2026-10-20"),
            JobPosting(source_id="5", employer=None, posted_at=None),
        ]
        demand = compute_demand_metrics(
            postings, source="adzuna", target_postings=200, analysis_window_days=60, today=ref,
        )
        self.assertEqual(demand.posting_count, 5)
        self.assertEqual(demand.posting_shortfall, 195)
        self.assertEqual(demand.recency.dated_postings, 4)
        self.assertEqual(demand.recency.undated_postings, 1)
        self.assertEqual(demand.recency.last_7_days, 2)
        self.assertEqual(demand.recency.last_30_days, 3)
        self.assertEqual(demand.recency.older_than_30_days, 1)
        self.assertEqual(demand.recency.earliest_date, "2026-10-20")
        self.assertEqual(demand.recency.latest_date, "2026-12-12")
        self.assertEqual(demand.known_employer_count, 4)
        self.assertEqual(demand.unique_employer_count, 2)
        self.assertEqual([(e.name, e.count) for e in demand.top_employers], [("Acme Corp", 2), ("Beta LLC", 2)])

    def test_compensation_conversions_mixed_currency_predicted_and_withholding(self) -> None:
        postings = [
            # Annual range -> midpoint 100,000 USD
            JobPosting(source_id="1", salary_min=90000, salary_max=110000, salary_currency="USD"),
            # Hourly inferred from description -> 50 * 2080 = 104,000 USD
            JobPosting(source_id="2", description="Pays $50/hr on W2", salary_min=50, salary_currency="USD"),
            # Monthly explicit -> 10,000 * 12 = 120,000 USD
            JobPosting(source_id="3", salary_min=10000, salary_currency="USD", salary_period="monthly"),
            # Annual single bound -> 140,000 USD
            JobPosting(source_id="4", salary_max=140000, salary_currency="USD", salary_period="annual"),
            # Mixed currency (EUR) -> excluded from USD benchmark
            JobPosting(source_id="5", salary_min=80000, salary_max=90000, salary_currency="EUR"),
            # Predicted salary -> excluded from employer-disclosed count
            JobPosting(source_id="6", salary_min=110000, salary_max=130000, salary_currency="USD", salary_is_predicted=True),
            # Inverted bounds -> excluded as incomparable
            JobPosting(source_id="7", salary_min=150000, salary_max=100000, salary_currency="USD"),
            # Ambiguous sub-annual without period cue -> excluded as incomparable
            JobPosting(source_id="8", description="Great benefits", salary_min=65, salary_currency="USD"),
            # No salary
            JobPosting(source_id="9"),
        ]
        comp = compute_compensation_metrics(postings, default_currency="USD")
        self.assertEqual(comp.analyzed_postings, 9)
        self.assertEqual(comp.disclosed_count, 7)
        self.assertEqual(comp.predicted_excluded_count, 1)
        self.assertEqual(comp.comparable_count, 4)
        self.assertEqual(comp.excluded_incomparable_count, 3)
        self.assertEqual(comp.currency, "USD")
        self.assertEqual(comp.median, 112000.0)
        self.assertEqual(comp.p25, 103000.0)
        self.assertEqual(comp.p75, 125000.0)
        self.assertIsNone(comp.withheld_reason)
        joined = " ".join(comp.conversion_assumptions)
        self.assertIn("2,080", joined)
        self.assertIn("12 months", joined)
        self.assertIn("1 EUR", joined)
        self.assertIn("predicted", joined)

        # Insufficient comparable observations (< 3) must withhold estimates
        thin = compute_compensation_metrics(
            [
                JobPosting(source_id="a", salary_min=90000, salary_max=110000, salary_currency="USD"),
                JobPosting(source_id="b", salary_min=100000, salary_max=120000, salary_currency="USD"),
                JobPosting(source_id="c", salary_min=80000, salary_max=90000, salary_currency="EUR"),
            ],
            default_currency="USD",
        )
        self.assertEqual(thin.comparable_count, 2)
        self.assertIsNone(thin.median)
        self.assertIsNone(thin.p25)
        self.assertIsNone(thin.p75)
        assert thin.withheld_reason is not None
        self.assertIn("minimum 3 required", thin.withheld_reason)

    def test_monthly_pay_above_25000_is_annualized(self) -> None:
        postings = [
            JobPosting(source_id=str(i), salary_min=50000, salary_currency="INR",
                       description="Pay INR 50,000 per month")
            for i in range(3)
        ]
        comp = compute_compensation_metrics(postings)
        self.assertEqual(comp.median, 600000)
        self.assertIn("12 months", " ".join(comp.conversion_assumptions))

    def test_outlook_reports_only_identified_employers(self) -> None:
        for employer, expected in [(None, "Employer names were unavailable"), ("Acme", "1 distinct employer.")]:
            postings = [JobPosting(source_id=str(i), employer=employer) for i in range(25)]
            demand = compute_demand_metrics(
                postings, source="adzuna", target_postings=200, analysis_window_days=30,
            )
            outlook = build_hiring_outlook(demand, [])
            self.assertIn(expected, outlook.reason)
            self.assertNotIn("multi-employer", outlook.reason)

    def test_confidence_outlook_and_markdown_rendering(self) -> None:
        postings = [
            JobPosting(
                source_id=f"p-{i}",
                title="Data Engineer",
                employer=f"Org | {i % 12}",
                posted_at="2026-12-10",
                salary_min=120000 + (i % 5) * 5000,
                salary_max=140000 + (i % 5) * 5000,
                salary_currency="USD",
            )
            for i in range(60)
        ]
        demand = compute_demand_metrics(
            postings, source="adzuna", target_postings=200, analysis_window_days=30, today=date(2026, 12, 14),
        )
        comp = compute_compensation_metrics(postings, default_currency="USD")
        top_skills, skills_dict, _ = merge_skill_counts(postings, {p.source_id: ["Python", "SQL"] for p in postings})
        insights = build_insights(
            demand, comp, top_skills, postings_with_skills=60, skill_method="llm", has_search_error=False,
        )
        self.assertTrue(all(item.confidence == "High" for item in insights))

        outlook = build_hiring_outlook(demand, top_skills)
        # A 30-day query cannot establish unusually recent activity.
        self.assertEqual(outlook.label, "Competitive")

        recs = build_recommendations(
            ["Data Engineer", "Analytics Engineer"],
            [{"title_query": "Analytics Engineer", "new_relevant_postings": 40},
             {"title_query": "Data Engineer", "new_relevant_postings": 20}],
            top_skills,
            comp,
        )
        self.assertEqual(recs.recommended_title, "Analytics Engineer")
        self.assertTrue(recs.salary_band.available)

        brief = MarketBrief(
            role="Data Engineer",
            location="Austin",
            source="adzuna",
            posting_count=60,
            posting_shortfall=140,
            skills=skills_dict,
            summary="Adzuna returned 60 postings for Data Engineer in Austin.",
            summary_source="template",
            analysis_window_days=30,
            demand=demand,
            compensation=comp,
            top_skills=top_skills,
            insights=insights,
            recommendations=recs,
            hiring_outlook=outlook,
            run_notes=RunNotes(
                clarifications=[ClarificationRecord(field="role", question="Which discipline?", answer="Data Engineer")],
                search_scope="Titles: Data Engineer; Location: Austin (US); Window: up to 30 days; Target: 200.",
                search_expansions=["30-day window (Data Engineer, model): 60 new relevant posting(s)"],
                postings_analyzed=60,
                skill_extraction_method="llm",
                data_gaps=[],
                assumptions=comp.conversion_assumptions,
            ),
        )
        md = render_markdown(MarketBrief.model_validate_json(brief.model_dump_json()))
        self.assertIn("# Talent Market Brief: Data Engineer — Austin", md)
        self.assertIn("**Competitive**", md)
        self.assertIn("[High confidence | 60/60 postings]", md)
        self.assertIn("Org \\| 0", md)
        self.assertIn("Analytics Engineer", md)
        self.assertIn("Which discipline? → Data Engineer", md)

    def test_preferred_currency_prioritization_and_local_fallback_without_fx(self) -> None:
        mixed_postings = [
            JobPosting(source_id="u1", salary_min=100000, salary_max=120000, salary_currency="USD"),
            JobPosting(source_id="u2", salary_min=110000, salary_max=130000, salary_currency="USD"),
            JobPosting(source_id="u3", salary_min=120000, salary_max=140000, salary_currency="USD"),
            JobPosting(source_id="u4", salary_min=130000, salary_max=150000, salary_currency="USD"),
            JobPosting(source_id="g1", salary_min=70000, salary_max=80000, salary_currency="GBP"),
            JobPosting(source_id="g2", salary_min=75000, salary_max=85000, salary_currency="GBP"),
            JobPosting(source_id="g3", salary_min=80000, salary_max=90000, salary_currency="GBP"),
        ]
        # Preferred GBP is chosen even though USD has more observations.
        chosen = compute_compensation_metrics(
            mixed_postings, default_currency="USD", preferred_currency="GBP",
        )
        self.assertEqual(chosen.currency, "GBP")
        self.assertEqual(chosen.comparable_count, 3)
        self.assertEqual(chosen.median, 80000.0)
        self.assertIn("Prioritized requested preferred currency (GBP)", " ".join(chosen.conversion_assumptions))

        # When preferred EUR has zero observations, fall back to observed USD with no-FX note.
        fallback = compute_compensation_metrics(
            mixed_postings, default_currency="USD", preferred_currency="EUR",
        )
        self.assertEqual(fallback.currency, "USD")
        self.assertEqual(fallback.comparable_count, 4)
        self.assertIn("without applying unverified FX conversion", " ".join(fallback.conversion_assumptions))

    def test_demand_work_arrangement_matches_and_api_reported_count(self) -> None:
        postings = [
            JobPosting(source_id="1", title="Senior Data Analyst (Remote)", description="Work from home"),
            JobPosting(source_id="2", title="Data Analyst", description="Hybrid in Austin"),
            JobPosting(source_id="3", title="Data Analyst", description="Fully remote role"),
        ]
        demand = compute_demand_metrics(
            postings,
            source="adzuna",
            target_postings=200,
            analysis_window_days=30,
            api_reported_count=480,
            work_arrangement="remote",
        )
        self.assertEqual(demand.api_reported_count, 480)
        self.assertEqual(demand.work_arrangement_matches, 2)
        insights = build_insights(
            demand,
            compute_compensation_metrics(postings),
            [],
            postings_with_skills=0,
            skill_method="none",
            has_search_error=False,
        )
        self.assertIn("480 unfiltered matches", insights[0].finding)
        self.assertEqual(insights[0].supporting_postings, 3)
