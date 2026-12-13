# Talent Market Scout

Talent Market Scout is a hiring-market research agent for Joveo Customer Success Managers. It is designed to turn a role and location into a brief on job demand, compensation, and requested skills, backed by Adzuna postings. When the request is ambiguous, the planned LangGraph workflow pauses for clarification and resumes on the same thread with the CSM's answers.

**Current status.** FastAPI supports sample and live Adzuna searches with clarification, search planning, model-selected tool calls, bounded search broadening, batch analysis, and a JSON brief. The React UI shows API connectivity.

## Run locally

You need Python 3.12, [uv](https://docs.astral.sh/uv/getting-started/installation/), and Node.js with npm. The frontend requires Node.js 20.19 or later on the 20.x line, or Node.js 22.12 or later.

From the repository root, install the backend dependencies and start FastAPI.

```sh
uv sync --locked
uv run --locked uvicorn backend.main:app --reload --port 8010
```

In a second terminal, start the frontend.

```sh
cd frontend
npm ci
npm run dev
```

Open [the local app](http://localhost:3000). It should display **API connected**. Vite proxies `/api` requests to FastAPI on port 8010. You can inspect the endpoint in the [interactive API docs](http://127.0.0.1:8010/docs).

### Verify the scaffold

With both servers running, check the health endpoint directly and through the Vite proxy. Both requests should return `{"status":"ok"}`.

```sh
curl -fsS http://127.0.0.1:8010/api/health
curl -fsS http://localhost:3000/api/health
```

From `frontend/`, run `npm run build` to verify the production frontend bundle.

## GitHub checks and releases

The [GitHub Actions workflow](.github/workflows/ci.yml) runs backend tests and builds the frontend on pull requests to `main` and pushes to `main`. Run the backend check locally with `uv run --locked python -m unittest discover -s backend -v`.

Push a version tag such as `v0.1.0` from the updated `main` to publish a GitHub release containing the built frontend bundle and tagged source.

## Model and jobs configuration

Use [`.env.example`](.env.example) as a reference for configuring `.env` in the repository root. For Gemini, set `GEMINI_API_KEY`. The default model is `gemini-3.5-flash-lite` through Google's OpenAI-compatible endpoint. To use another compatible provider, set its base URL, model identifier, and API key.

| Variable | Purpose |
| --- | --- |
| `GEMINI_API_KEY` | Google Gemini API key for tool calls and brief summaries |
| `LLM_BASE_URL` | Provider API root, including its version path such as `/v1`. The backend appends `/chat/completions`. |
| `LLM_MODEL` | Model identifier accepted by that endpoint. With Gemini, overrides the default model. |
| `LLM_API_KEY` | Bearer token, if required by your provider |
| `ADZUNA_APP_ID` | Adzuna application ID. `ADZUNA_ID` also works. |
| `ADZUNA_APP_KEY` | Adzuna application key. `ADZUNA_API_KEY` also works. |

Git ignores `.env`. Runs with postings can make one optional model call after analysis and ranking, using the source, role, location, posting count, target, and five top skills. The response reports `summary_source` as `llm` or `template`. A missing configuration or failed provider call uses the template.

### Search live Adzuna listings

Send the following JSON to `POST /api/runs` in the [interactive API docs](http://127.0.0.1:8010/docs).

```json
{"role": "Civil Engineer", "location": "Dallas", "country": "us"}
```

A supported `country` code selects live search and is saved in the plan even when the run first pauses for clarification. The configured model calls the LangChain `search_adzuna` tool with a title query. The graph fixes the country and location. It starts with a 30-day window and widens to 60 and then 90 days while the count of unique, relevant listings is below target. Each attempt can request up to five pages of 50 listings.

The response exposes `search_attempts` with the title query, date window, number of new relevant postings, and any provider error. The current relevance rule requires the listing title to contain all query words. If the model is unavailable or returns an invalid call, the graph uses the planned title and records `query_source: "planned"`. If Adzuna fails after returning usable postings, the run reports the error and briefs the evidence it has. Omitting `country` selects the sample workflow.

## Try the backend workflow

Open the [interactive API docs](http://127.0.0.1:8010/docs) after starting FastAPI. Sample runs work without credentials.

1. Send `{"role":"Data Analyst","location":"Bangalore"}` to `POST /api/runs` to get a completed brief with sample posting and skill counts.
2. Send `{"role":"Engineer","location":"Texas"}` to the same endpoint to get two clarification questions and a thread ID.
3. Send `{"role":"Civil Engineer","location":"Dallas"}` to `POST /api/runs/{thread_id}/resume` using that ID. The same run completes with the Dallas sample brief. You can also answer one question at a time.

While clarification is pending, the response has `"search_plan": null`. Once the request is clear, `plan_search` writes the plan to `RunState["search_plan"]` and LangGraph checkpoints it on the same thread. The sample lookup reads that plan, and the API returns it alongside the brief.

```json
{
  "title_query": "Civil Engineer",
  "location": "Dallas",
  "country": null,
  "lookback_days": 30,
  "target_postings": 200
}
```

The starter plan uses the clarified title as its single query and aims for at least 200 relevant postings. The sample lookup analyzes the available records and reports any gap in `posting_shortfall`. The fictional postings have no dates, so the 30-day lookback is reserved for live search.

LangGraph analyzes batches of 25 postings with up to two workers per run. Each worker counts skill mentions in its batch. The brief node combines all counts and ranks the skills once across the full sample before drafting the summary.

Clarification uses a small rule set and checkpoints are stored in memory until the server restarts. The example markets use fictional postings. Other markets return an empty sample.

## Planned workflow

The planned brief will expand the current JSON output to include compensation, demand, and recommendations, with Markdown export from the same Pydantic model.

| Example input | Expected behavior once implemented |
| --- | --- |
| Data Analyst, Bangalore | Proceed to search when the request is clear and produce a brief from the available evidence. |
| Engineer, Texas | Ask for the engineering discipline and location scope, then resume the same run after the user answers. |

The planned analysis is limited to the postings retrieved for the search. Salary estimates depend on how many listings disclose comparable pay, and hiring outlook is directional because postings measure employer activity.

See [PROJECT.md](PROJECT.md) for the architecture, diagrams, requirements, and acceptance checks. The [optional feature roadmap](PROJECT.md#good-to-haves-and-stretch-goal) covers the web UI, search-plan approval, structured-output retries, parallel analysis, deployment, and cross-run preference memory.
