# Talent Market Scout

Talent Market Scout is a hiring-market research agent for Joveo Customer Success Managers. It is designed to turn a role and location into a brief on job demand, compensation, and requested skills, backed by Adzuna postings. LangGraph pauses when it needs clarification and waits for approval of an editable plan before any live search.

**Current status.** FastAPI supports sample and live Adzuna searches with clarification, search planning, model-selected tool calls, bounded search broadening, batch analysis, and a JSON brief. The React UI starts searches, handles clarification, and displays the resulting brief.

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

Open [the local app](http://localhost:3000). For live search, send **Engineer in Texas**, then reply **Civil Engineer in Dallas**. Change Dallas to Austin in the plan, choose a date limit, and click **Approve and search**. Expand **Search attempts** in the brief to inspect the titles and windows. To try a fixture without credentials, choose **Sample postings** and send **Data Analyst in Bangalore**. Vite proxies `/api` to FastAPI on port 8010.

### Verify the scaffold

With both servers running, check the health endpoint directly and through the Vite proxy. Both requests should return `{"status":"ok"}`.

```sh
curl -fsS http://127.0.0.1:8010/api/health
curl -fsS http://localhost:3000/api/health
```

From `frontend/`, run `npm run build` to verify the production frontend bundle.

## Deploy to Google Cloud Run

The root Dockerfile builds the React frontend and packages it with FastAPI. The service serves the UI at `/` and the API at `/api` on the same URL.

1. Enable billing, Cloud Run, Cloud Build, Artifact Registry, and Secret Manager in the target GCP project.
2. In Cloud Run, create a service using continuous deployment from a repository. Choose **Cloud Build**, authorize the GitHub integration for this repository, and set the branch expression to `^main$`. Use the root `Dockerfile` with the repository root as its build context. Merge the Dockerfile to `main` before the first build. [Google Cloud setup](https://docs.cloud.google.com/run/docs/continuous-deployment)
3. Add `OPENROUTER_MODEL` as a runtime environment variable. Store `OPENROUTER_API_KEY`, `ADZUNA_APP_ID`, and `ADZUNA_APP_KEY` in Secret Manager, and expose them as environment variables of the same names. For persistent checkpoints, also set `DATABASE_URL` and, if applicable, `DATABASE_URL_UNPOOLED`. Grant the runtime service account Secret Manager Secret Accessor on those secrets. [Configure secrets](https://docs.cloud.google.com/run/docs/configuring/services/secrets)
4. Use request-based billing and zero minimum instances for a low-traffic demo. Keep the service at one maximum instance when using in-memory checkpoints, which reset when the instance stops. Choose public access if reviewers need to open the URL without a Google account.
5. Open the service URL and `/api/health`, then verify a brief and both downloads. For subsequent releases, merge `developer` into `main`. Pushes to `developer` do not match the deployment trigger.

## GitHub checks and releases

The [GitHub Actions workflow](.github/workflows/ci.yml) runs backend tests and builds the frontend on pull requests to `main` and pushes to `main`. Run the backend check locally with `uv run --locked python -m unittest discover -s backend/test -v`.

Push a version tag such as `v0.1.0` from the updated `main` to publish a GitHub release containing the built frontend bundle and tagged source.

## Model and jobs configuration

Use [`.env.example`](.env.example) as a reference for configuring `.env` in the repository root. Set both OpenRouter variables to enable model-selected search queries and brief summaries.

| Variable | Purpose |
| --- | --- |
| `OPENROUTER_API_KEY` | OpenRouter API key |
| `OPENROUTER_MODEL` | OpenRouter model ID that supports tool calling |
| `ADZUNA_APP_ID` | Adzuna application ID. `ADZUNA_ID` also works. |
| `ADZUNA_APP_KEY` | Adzuna application key. `ADZUNA_API_KEY` also works. |
| `DATABASE_URL` | Optional Neon Postgres pooled connection string for persistent LangGraph checkpoints. Falls back to in-memory checkpoints when unset. |
| `DATABASE_URL_UNPOOLED` | Optional Neon Postgres direct connection string used once at startup to run checkpoint schema setup. |

Git ignores `.env`. The model receives the request, previous hiring details, and pending questions for interpretation. The user can answer several questions at once. The agent infers the country when possible and asks about missing or ambiguous details. OpenRouter also selects the first approved title through a LangChain tool and can summarize aggregate results.

An invalid or unavailable model response gets one retry. Without usable model output, the backend uses simple role and location parsing, a limited country lookup, approved title order, or a summary template. If the model is unconfigured, it uses these fallbacks directly. Live responses include `notices` for fallbacks.

## Try the backend workflow

Use the [interactive API docs](http://127.0.0.1:8010/docs). The following example keeps the same `thread_id` throughout.

1. Send `{"message":"Engineer in Texas"}` to `POST /api/runs`. The response has `status: "needs_clarification"` and questions about discipline and location. A clear request like `{"message":"Data Analyst in Bangalore"}` can go straight to review.
2. Send `{"message":"Civil Engineer in Dallas"}` to `POST /api/runs/{thread_id}/resume`. If questions remain, reply again on that thread. Once clear, the run returns `needs_approval` and a proposed `search_plan`. No jobs have been fetched yet.
3. Send the editable fields to `POST /api/runs/{thread_id}/approve`. For example, this runs the search in Austin with a 60-day cap.

```json
{
  "titles": ["Civil Engineer"],
  "location": "Austin",
  "country": "us",
  "max_days": 60
}
```

Approval accepts one to three distinct titles, a location, a supported Adzuna country code, and a maximum of 30, 60, or 90 days. Each search starts at 30 days. If there are fewer than 200 unique relevant postings, the backend widens to 60 and then 90 days within the cap. Each round tries the approved titles until the target is reached or a provider error occurs. Each title can request up to five pages of 50 jobs per round.

The backend matches all query words against listing titles and deduplicates by Adzuna ID across queries. The response reports `search_attempts`, `posting_shortfall`, and any provider errors. With partial results it returns the available evidence. With a provider failure before any usable results, retry approval on the same thread. A successful search with zero matches returns a completed brief.

### Sample and structured requests

Send `{"message":"Data Analyst in Bangalore","source":"sample"}` for fictional data. The original structured API accepts `{"role":"Data Analyst","location":"Bangalore"}` for sample data and adds `"country":"in"` for live review. Structured requests use field-specific answers such as `{"role":"Civil Engineer","location":"Dallas"}` on the resume endpoint. Only live searches require approval.

When `DATABASE_URL` is configured, LangGraph checkpoints persist to Neon Postgres across backend restarts and can be retrieved with `GET /api/runs/{thread_id}` (otherwise checkpoints stay in memory until restart). The graph analyzes batches of 15 postings with up to two workers. Skill extraction uses the configured model with keyword fallback, and the brief ranks skills after merging batch counts.

## Planned workflow

The planned brief will expand the current JSON output to include compensation, demand, and recommendations, with Markdown export from the same Pydantic model.

| Example input | Expected behavior once implemented |
| --- | --- |
| Data Analyst, Bangalore | Proceed to search when the request is clear and produce a brief from the available evidence. |
| Engineer, Texas | Ask for the engineering discipline and location scope, then resume the same run after the user answers. |

The planned analysis is limited to the postings retrieved for the search. Salary estimates depend on how many listings disclose comparable pay, and hiring outlook is directional because postings measure employer activity.

See [PROJECT.md](PROJECT.md) for the architecture, diagrams, requirements, and acceptance checks. The [feature roadmap](PROJECT.md#good-to-haves-and-stretch-goal) also covers deployment and cross-run preference memory.
