# Sample reports

The [worked salary example](verified-sample-data-analyst/brief.md) uses three fictional Bangalore postings from the application's former sample mode and a real LLM call. Its [JSON export](verified-sample-data-analyst/brief.json) includes each salary calculation. The three included annual amounts are INR 1,050,000, 1,200,000 and 1,550,000. Inclusive interpolation gives a middle 50% of INR 1,125,000–1,375,000.

## Captured live runs

The original two live runs below predate per-posting salary calculations and the current skill confidence rules. Their historical values are unchanged. In particular, the Bangalore run lacks the description cues needed to reproduce its annualized upper quartile. The Austin sample's skill coverage of 19/106 would now earn Low confidence.

These two directories contain live end-to-end runs executed against Adzuna and Nebius (`zai-org/GLM-5.3-Flash`, with no credentials or `.env` values recorded). Live Adzuna counts and postings naturally vary over time.

| Directory | Scenario | Highlights |
| --- | --- | --- |
| [`clear-run-data-analyst-bangalore/`](clear-run-data-analyst-bangalore/) | Clear request: `"Data Analyst in Bangalore"` | Skips clarification, proposes 3 titles (`Data Analyst`, `Business Data Analyst`, `Data Analyst (Analytics)`), widens 30d → 60d (`Retry 1`), retrieves 95 unique relevant postings (vs. 295 Adzuna unfiltered matches), runs 3 LLM skill batches (`0` fallback) + `BriefSynthesis`, and exports [`brief.json`](clear-run-data-analyst-bangalore/brief.json), [`brief.md`](clear-run-data-analyst-bangalore/brief.md), and [`run_trace.json`](clear-run-data-analyst-bangalore/run_trace.json). |
| [`clarification-run-engineer-texas/`](clarification-run-engineer-texas/) | Ambiguous request: `"Engineer in Texas"` → `"Civil Engineer in Dallas"` → plan edited to **Austin** | Pauses for 2 clarifying questions with clickable `choices`, resumes the same `thread_id`, prefills `max_days: 60` from `Store`, edits location Dallas → Austin (`max_days: 90`), uses LLM `BroadeningDecision` (`Retry 1` adds `Structural Engineer`, `Retry 2` widens to 90d), retrieves 106 unique relevant postings (vs. 422 Adzuna unfiltered matches), runs 3 LLM skill batches (`0` fallback) + `BriefSynthesis`, and exports [`brief.json`](clarification-run-engineer-texas/brief.json), [`brief.md`](clarification-run-engineer-texas/brief.md), and [`run_trace.json`](clarification-run-engineer-texas/run_trace.json). |

Both runs achieved `skill_extraction_method: "llm"` across all 6 model batches (`0` keyword fallbacks) and `summary_source: "llm"` via numerically grounded `BriefSynthesis`. Markdown outputs cap the **Requested Skills** table to the top 20 skills while keeping all extracted skills (`45` and `25` respectively) in `brief.json`. The JSON and Markdown were exported after stripping tracking and credential query parameters from posting links, and each `run_trace.json` records the initial request, questions, proposed plan, approved edits, and search attempts.
