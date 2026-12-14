import json
import os
import statistics
from datetime import date, timedelta
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.adzuna import SearchPage
from backend.analysis import (
    build_insights, compute_compensation_metrics, compute_demand_metrics, permitted_outlooks,
)
from backend.brief import CompensationMetrics, JobPosting, MarketBrief, SkillCount, render_markdown
from backend.main import app
from backend.narrative import NarrativeDraft, sentence_options
from backend.test.llm_fakes import _fake_brief_synthesis, mock_llm_pipeline


def demand(count, *, known=10, recent=60, dated=100, window=60):
    today = date(2026, 12, 14)
    return compute_demand_metrics([
        JobPosting(
            source_id=str(i), employer=f"Employer {i % known}",
            posted_at=(today - timedelta(days=5 if i < recent else 40)).isoformat() if i < dated else None,
        ) for i in range(count)
    ], source="adzuna", target_postings=200, analysis_window_days=window, today=today)


class ReportTests(TestCase):
    def test_pay_audit_trail(self):
        def job(i, low, **kwargs):
            return JobPosting(source_id=str(i), salary_min=low, salary_currency="USD", **kwargs)

        records = {}
        metrics = compute_compensation_metrics([
            job(1, 40, description="Pay $40/hr"), job(2, 300, salary_period="daily"),
            job(3, 2000, description="Paid per week"), job(4, 9000, salary_period="monthly"),
            job(5, 110000, salary_max=130000), job(6, 90000, salary_is_predicted=True),
            job(7, 2500, description="Weekly or monthly"), job(8, 3000, original_period="quarterly"),
            JobPosting(source_id="9", salary_min=60000, salary_currency="EUR"),
            job(10, 90, description="per hour /day"), job(11, None),
            job(12, 1600000, description="Prepare monthly reporting dashboards"),
        ], evidence=records)
        self.assertEqual([r.annual_amount for r in records.values() if r.included],
                         [83200, 78000, 104000, 108000, 120000])
        self.assertEqual([records[str(i)].period_source for i in (1, 2, 5)], ["inferred", "explicit", "assumed"])
        self.assertEqual(metrics.comparable_count, 5)
        self.assertEqual(metrics.median, 104000)
        for i in range(6, 13):
            self.assertTrue(records[str(i)].exclusion_reason)
        thin = {}
        self.assertIsNone(compute_compensation_metrics([job(1, 70000)], evidence=thin).median)
        self.assertTrue(thin["1"].comparable)
        self.assertFalse(thin["1"].included)

    def test_outlook_boundaries(self):
        self.assertEqual(permitted_outlooks(demand(0)), ["Favourable"])
        for n in (1, 19, 20, 49):
            self.assertEqual(permitted_outlooks(demand(n)), ["Favourable", "Competitive"])
        for d in (demand(50, known=9), demand(50, recent=29), demand(50, dated=34),
                  demand(99, window=30)):
            self.assertEqual(permitted_outlooks(d), ["Competitive"])
        for d in (demand(50, recent=21, dated=35), demand(100, dated=0)):
            self.assertEqual(permitted_outlooks(d), ["Competitive", "Hard to fill"])
            self.assertEqual(permitted_outlooks(d, partial=True), ["Competitive"])

    def test_skill_support_and_partial_search(self):
        for n, covered, count, expected in [
            (106, 19, 2, "Low"), (30, 18, 10, "High"), (30, 18, 9, "Medium"),
            (30, 17, 10, "Medium"), (12, 3, 3, "Medium"), (12, 3, 2, "Low"),
            (9, 9, 9, "Low"), (100, 24, 10, "Low"), (100, 25, 10, "Medium"),
        ]:
            with self.subTest(n=n, covered=covered, count=count):
                skills = [SkillCount(skill="SQL", count=count, share=count / n)]
                result = build_insights(demand(n), CompensationMetrics(analyzed_postings=n), skills,
                                        postings_with_skills=covered, skill_method="llm", has_search_error=False)
                self.assertEqual(result[-1].confidence, expected)
        partial = build_insights(demand(100), CompensationMetrics(analyzed_postings=100), skills,
                                 postings_with_skills=80, skill_method="llm", has_search_error=True)
        self.assertTrue(all(i.confidence != "High" for i in partial))

    def test_narrative_rejects_invented_or_misplaced_claims(self):
        evidence = {"demand": demand(106).model_dump(), "source": "adzuna", "allowed_outlooks": ["Competitive"]}
        options = sentence_options(evidence)
        valid = _fake_brief_synthesis({**evidence, "sentence_options": options})
        for change in [
            {"summary_sentences": [{"fact": "scope"}]},
            {"summary_sentences": valid["summary_sentences"] * 2},
            {"skills_finding": {"fact": "Java"}},
            {"demand_finding": {"fact": "106 employers"}},
            {"compensation_finding": {"fact": "employers"}},
            {"title_rationale": {"fact": "Invented Inc"}},
            {"salary_band_reason": {"fact": "EUR 100000"}},
            {"hiring_outlook_label": "Hard to fill"},
            {"hiring_outlook_reason": {"fact": "talent shortage"}},
            {"hiring_outlook_reason": {"fact": "recent"}},
            {"hiring_outlook_reason": {"fact": "volume", "second": "leader", "join": "and"}},
        ]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                NarrativeDraft.model_validate(valid | change).render(options, ["Competitive"])
        result = NarrativeDraft.model_validate(valid).render(options, ["Competitive"])
        self.assertEqual(result.summary.count("."), 2)
        self.assertEqual(result.hiring_outlook_reason.count("."), 1)

    def test_recalculate_from_export_and_preserve_approval(self):
        page = SearchPage(count=7, results=[
            {"id": str(i), "title": "Civil Engineer", "salary_min": 9000 + i * 500,
             "salary_max": 10000 + i * 500, "description": "Monthly pay. AutoCAD required."}
            for i in range(7)
        ])
        with (patch.dict(os.environ, {"DATABASE_URL": "", "DATABASE_URL_UNPOOLED": "",
                                     "ADZUNA_APP_ID": "fixture", "ADZUNA_APP_KEY": "fixture"}),
              TestClient(app) as client, mock_llm_pipeline(), patch("backend.adzuna.fetch_page", return_value=page)):
            start = client.post("/api/runs", json={"message": "Civil Engineer in Dallas"}).json()
            url = "/api/runs/" + start["thread_id"]
            approved = client.post(url + "/approve", json={
                "titles": ["Civil Engineer"], "location": "Austin", "country": "us", "max_days": 60,
            })
            self.assertEqual(approved.status_code, 200)
            report = client.get(url + "/export/json").json()
            markdown = client.get(url + "/export/markdown").text
        notes = report["run_notes"]
        self.assertEqual(notes["proposed_plan"]["location"], "Dallas")
        self.assertEqual(notes["approved_plan"]["location"], "Austin")
        self.assertIn("Location: Dallas → Austin", markdown)
        self.assertTrue(notes["automatic_expansions"])
        rows = [row["salary_calculation"] for row in report["evidence_postings"]]
        values = [r["annual_amount"] for r in rows if r["included"]]
        self.assertEqual(len(values), 7)
        self.assertEqual(rows[0]["period_source"], "inferred")
        quartiles = statistics.quantiles(values, n=4, method="inclusive")
        self.assertEqual(quartiles, [report["compensation"][key] for key in ("p25", "median", "p75")])
        self.assertEqual(markdown, render_markdown(MarketBrief.model_validate(report)))
        self.assertEqual(json.loads(approved.text)["brief"], report)
