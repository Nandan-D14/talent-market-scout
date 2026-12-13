# Talent Market Scout

Talent Market Scout is a hiring-market research agent in development. It is designed to turn a role and location into a brief on job demand, compensation, and requested skills, backed by Adzuna postings. When the request is ambiguous, the planned LangGraph workflow pauses for clarification and resumes on the same thread with the recruiter's answers.

**Current status.** The React and Vite frontend and the FastAPI backend are runnable. The UI shows whether it can reach the backend. The agent workflow, live job search, market brief, and sample runs are pending.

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

## API credentials

The health check runs without credentials. For live agent testing once the integrations are implemented, copy [`.env.example`](.env.example) to `.env` in the repository root and set the following values.

| Variable | Purpose |
| --- | --- |
| `OPENAI_API_KEY` | OpenAI model access through LangChain |
| `ADZUNA_APP_ID` | Adzuna application ID |
| `ADZUNA_APP_KEY` | Adzuna application key |

Keep these values in the local `.env` file, which Git ignores. Only the backend will use them.

## Planned workflow and examples

The planned backend will use LangGraph for routing and pauses, LangChain for model-selected Adzuna queries, and Pydantic to validate a brief that can be downloaded as JSON or Markdown.

| Example input | Expected behavior once implemented |
| --- | --- |
| Data Analyst, Bangalore | Proceed to search when the request is clear and produce a brief from the available evidence. |
| Engineer, Texas | Ask for the engineering discipline and location scope, then resume the same run after the user answers. |

The planned analysis is limited to the postings retrieved for the search. Salary estimates depend on how many listings disclose comparable pay, and hiring outlook is directional because postings measure employer activity.

See [PROJECT.md](PROJECT.md) for the architecture, diagrams, requirements, and acceptance checks. The [optional feature roadmap](PROJECT.md#good-to-haves-and-stretch-goal) covers the web UI, search-plan approval, structured-output retries, parallel analysis, deployment, and cross-run preference memory.
