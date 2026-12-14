# Talent Market Scout

Talent Market Scout is a human-in-the-loop hiring-market research agent for Joveo Customer Success Managers. Given a hiring request (role, location, and optional seniority, work arrangement, and preferred currency), it clarifies ambiguous requests, pauses for review of an editable search plan, queries live Adzuna job postings via a model-bound LangChain tool, analyzes demand, compensation, and requested skills in bounded batches, and produces a validated market brief exportable as both JSON and Markdown.

See [PROJECT.md](PROJECT.md#architecture) for the full architecture, [WRITEUP.md](WRITEUP.md) for the engineering write-up, and [sample reports](samples/README.md) for two captured live runs and a worked salary example.

## Architecture at a glance

```mermaid
flowchart LR
    UI["React · chat, plan review, report"] <-->|"HTTP and live SSE progress"| API["FastAPI"]
    API --> Graph["LangGraph · clarification, approval, analysis"]
    Graph --> Tools["LangChain · model-bound tool selection"]
    Tools --> Adzuna["Adzuna · live jobs"]
    Tools --> Model["Nebius · default LLM"]
    Graph -->|"Intake, skill extraction, synthesis"| Model
    Graph <-->|"Checkpoints and preferences"| Store[("Neon Postgres or in-memory storage")]
    Graph --> Brief["Validated brief · JSON and Markdown"]
```

After approval, the graph searches one market using the plan's title variants. It aims for 200 unique relevant postings and can widen the search twice within the approved window. LangGraph `Send` schedules skill extraction in batches of up to 40 postings, with up to two batches running at once per run. The UI shows search and batch progress while Python computes pooled metrics and the model writes the report from the verified evidence.

## Run locally

You need Python 3.12, [uv](https://docs.astral.sh/uv/getting-started/installation/), and Node.js with npm (`20.19+` on the 20.x line or `22.12+`).

From the repository root, install backend dependencies and start FastAPI:

```sh
uv sync --locked
uv run --locked uvicorn backend.main:app --reload --port 8010
```

In a second terminal, start the frontend:

```sh
cd frontend
npm ci
npm run dev
```

Open [the local app](http://localhost:3000). Vite proxies `/api` to FastAPI on port 8010.

To run both parts from one container instead:

```sh
docker build -t talent-market-scout .
docker run --rm -p 8080:8080 --env-file .env talent-market-scout
```

The image builds the frontend, serves the API and the built app on port 8080, and runs as a non-root user.

- **Try a live clarification + plan-edit run:** Send **Engineer in Texas**, reply **Civil Engineer in Dallas**, optionally open **Options** or edit the plan (for example, change **Dallas** to **Austin**, choose a date window or preferred currency), and click **Approve and search**.
- **Interactive follow-up & Artifact Side Panel:** Completed briefs open in a dedicated split-pane **Artifact Panel** on the right (with version switcher pills `v1`, `v2`, … and responsive drawer support) while keeping the chat open on the left. Ask grounded follow-up questions (e.g., *"Draft a short client update email"*, *"Which employers are hiring most?"*) with zero extra Adzuna calls, or refine the search in the same thread (e.g., *"Now check Austin instead"*, *"Widen to 90 days"*).
- **Try a sample run (with an LLM API key configured):** Select **Sample postings** and send **Data Analyst in Bangalore** (runs without Adzuna calls; requires either a configured server `NEBIUS_API_KEY` or a browser **API Key** for LLM extraction and synthesis).
- **Bring Your Own LLM API Key (in-app popup):** Click **API Key** in the top header (or use the startup prompt when no server `NEBIUS_API_KEY` is configured) to enter your own Nebius, OpenAI, OpenRouter, Google Gemini, or custom OpenAI-compatible `https://` key. Keys are stored only in browser `localStorage` and forwarded per request via `X-LLM-Api-Key` / `X-LLM-Model` / `X-LLM-Base-Url` headers (never persisted on the server or written to exports).
- **Export results:** Use the **JSON** and **Markdown** download buttons inside the Artifact Panel (or `GET /api/runs/{thread_id}/export/json` and `/export/markdown`, with optional `?artifact_id=brief-1` to export earlier versions).
- **Thread recovery & cross-run preferences:** Active runs sync `?thread=<thread_id>` into the browser URL so refreshing restores the conversation and step via `GET /api/runs/{thread_id}`. If the progress stream is unavailable, the browser repeats the approval as a plain request. Preferences such as `preferred_currency`, `work_arrangement`, and `max_days` persist across runs in a LangGraph `Store` (`/api/preferences`) and prefill automatically on your next search.

### Run the checks

```sh
curl -fsS http://127.0.0.1:8010/api/health
curl -fsS http://localhost:3000/api/health
uv run --locked python -m unittest discover -s backend/test -v
cd frontend && npm run build
```

## GitHub checks and releases

The [GitHub Actions workflow](.github/workflows/ci.yml) runs the backend unit test suite and builds the frontend on pull requests and pushes to `main`. Pushing a version tag such as `v0.1.0` publishes a GitHub release with the built frontend bundle.

## Configuration

Copy [`.env.example`](.env.example) to `.env` in the repository root. Git ignores `.env` and `.neon`.

| Variable | Purpose |
| --- | --- |
| `NEBIUS_API_KEY` | Nebius API key for scope verification, tool selection, broadening, batched extraction, and synthesis |
| `NEBIUS_MODEL` | Main model ID, defaults to `zai-org/GLM-5.3-Flash` |
| `NEBIUS_BASE_URL` | API endpoint, defaults to `https://api.tokenfactory.us-north1.nebius.com/v1` in code; a trailing slash is accepted |
| `ADZUNA_APP_ID` | Adzuna application ID (`ADZUNA_ID` also works) |
| `ADZUNA_APP_KEY` | Adzuna application key (`ADZUNA_API_KEY` also works) |
| `DATABASE_URL` | Optional Neon Postgres pooled connection string for persistent LangGraph checkpoints and preferences. Falls back to in-memory storage when unset or unreachable at startup. |
| `DATABASE_URL_UNPOOLED` | Optional Neon Postgres direct connection string used once at startup for checkpointer and Store schema setup |

Live search covers 19 countries: Austria, Australia, Belgium, Brazil, Canada, France, Germany, India, Italy, Mexico, the Netherlands, New Zealand, Poland, Singapore, South Africa, Spain, Switzerland, the United Kingdom, and the United States.

### Model retries and reliability

- **Model retries** — Required model steps allow up to three attempts. Where supported, the retry includes validation feedback such as missing posting IDs or unsupported figures. The client briefly backs off after HTTP `429`. Missing credentials or exhausted attempts produce an LLM error with code `502`. A live approval stream reports this as an SSE error event, and the run can be retried from plan review.
- **Adzuna client (`httpx`):** Paginates up to 5 pages of 50 jobs per title/window, retries transient `5xx`, timeout, and network errors up to 2 times with backoff, and fails fast on `429` rate limits and `401/403` credential errors. Partial results collected before a provider error are preserved and flagged; a provider failure before any results returns an HTTP error while keeping the thread resumable at plan approval.

## Backend API overview

Interactive Swagger docs are available at [http://127.0.0.1:8010/docs](http://127.0.0.1:8010/docs).

| Endpoint | Purpose |
| --- | --- |
| `GET /api/health` | Liveness, whether a server LLM key is configured, and the default model and endpoint |
| `GET /api/runs` | List recent threads for the browser's user ID |
| `POST /api/runs` | Start a chat (`{"message": "...", "source": "adzuna", "seniority": ..., "work_arrangement": ..., "preferred_currency": ...}`) or structured (`{"role": "...", "location": "...", "country": "..."}`) run |
| `GET /api/runs/{thread_id}` | Fetch current persisted run state and conversation history |
| `POST /api/runs/{thread_id}/resume` | Resume a clarification interrupt on the same `thread_id` |
| `POST /api/runs/{thread_id}/approve` | Approve or edit the proposed search plan (1–5 distinct titles, location, country, `max_days` ∈ `{30, 60, 90}`, optional preferences) and run Adzuna search + analysis |
| `POST /api/runs/{thread_id}/approve/stream` | Stream search and analysis progress over SSE, then send either a `done` event with the run or an `error` event |
| `POST /api/runs/{thread_id}/followup` | Send `message`, optional `active_artifact_id` and optional `request_id`. Reuse the same ID and payload to retry safely. A different payload with that ID returns 409. Unknown briefs return 404 |
| `GET /api/runs/{thread_id}/export/json` | Download the validated `MarketBrief` JSON (supports optional `?artifact_id=brief-N`) |
| `GET /api/runs/{thread_id}/export/markdown` | Download the deterministic Markdown brief rendered from the same Pydantic model (supports optional `?artifact_id=brief-N`) |
| `GET / PUT / DELETE /api/preferences` | Read, update, or clear cross-run preferences in the LangGraph `Store` (scoped by `X-User-Id` header) |

## Confidence thresholds

Python calculates each insight's metrics, confidence, supporting count, and denominator from the deduplicated sample. The model writes the finding from that evidence. [Analysis code](backend/analysis.py)

| Insight type | High confidence | Medium confidence | Low confidence |
| --- | --- | --- | --- |
| **Market demand** | `≥ 50` unique postings, `≥ 70%` date coverage, `≥ 70%` employer coverage, and no search errors | `≥ 15` unique postings (caveats listed for partial errors, moderate sample, or incomplete metadata) | `< 15` unique postings |
| **Salary disclosure rate** | `≥ 50` analyzed postings (denominator = all analyzed postings) | `15–49` analyzed postings | `< 15` analyzed postings |
| **Annual compensation benchmark** | `≥ 25` comparable disclosures, `≥ 25%` coverage, and consistent spread (`IQR / median ≤ 0.60`) | `10–24` comparable disclosures (or `≥ 25` with wide spread / low coverage) | `< 10` comparable disclosures (median/quartiles withheld when `< 3`) |
| **Top requested skills** | ≥30 postings, ≥60% with a verified skill, leading skill in ≥10 | ≥10 postings, ≥25% with a verified skill, leading skill in ≥3 | Below the Medium thresholds |

Partial searches cap every insight at Medium. Coverage protects against overinterpreting a large sample of truncated descriptions. The leading skill also needs repeated observations across distinct postings.

## Using the report

Open a brief in chat, select a version, then use the section index or headline metrics to navigate. Charts open the corresponding evidence. Search and filter postings locally, 20 at a time. Filters leave report totals unchanged. Expand confidence labels for their rationale. The evidence section includes the proposed search, approved changes, automatic expansions and original posting links. Markdown shows a limited-evidence warning when fewer than 20 postings were analyzed.

**Export** downloads the selected version as JSON or Markdown. **Print** opens the browser print dialog for A4 or Letter, including Save as PDF. Printing includes methodology and the top eight skill bars and omits the conversation, controls, posting table and tool calls.

For a [worked example](samples/verified-sample-data-analyst/brief.json), take only records with `evidence_postings[].salary_calculation.included` set to true. Compute the median and inclusive quartiles on their unrounded `annual_amount` values. Round the final figures to two decimal places. A range uses its midpoint and a single bound uses the provided amount. Hourly, daily, weekly and monthly amounts use 2,080, 260, 52 and 12 respectively. Each calculation records the period source, multiplier, currency and any exclusion. A comparable salary can still be excluded when fewer than three qualify. Unclear periods are withheld and structured salaries of at least 1,000 with no period cues default to annual. Older reports keep their original metrics and show a notice where calculation evidence is unavailable.

## Outlook rules

The model chooses a label and supporting demand signals. The following application thresholds constrain that decision. A posting measures observed demand and gives no direct measurement of candidate supply.

| Relevant postings | Available outlooks |
| --- | --- |
| 0 | Favourable with an explicit warning that hiring difficulty cannot be established |
| 1–49 | Favourable or Competitive with a limited-evidence warning below 20 |
| 50–99 | Competitive. Hard to fill is also available with ≥10 distinct employers and ≥60% of dated postings in the last 30 days |
| ≥100 | Competitive or Hard to fill |

Recent activity can inform the outlook only for windows over 30 days with at least 70% date coverage. A partial search disables Hard to fill.

## How decisions are made

Both chat and structured live intake pass through LLM scope verification (`interpret`) backed by deterministic `assess_intent` guardrails; fake cities (e.g., `"Wakanda"`), city–country mismatches, or generic roles trigger targeted clarifying questions with concrete examples and clickable `choices`. Clear requests move to LLM search planning (`plan_search_llm()`), which proposes 3–5 localized titles (up to 5 total), a lookback cap (`30`/`60`/`90` days respecting remembered preferences), and a rationale shown in `Review search plan` before human approval. A model-bound LangChain `@tool` chooses the opening query per window using prior yields. If unique relevant postings stay below 200, `route_search` triggers `broaden_search` up to twice (`30 → 60 → 90` days within `max_days`), where `plan_broadening()` can add up to 2 unambiguous discipline-specific titles (`max 5` total) and records each expansion. Provider failures with partial results stop expansion and retain collected evidence.

Each unique posting votes for one approved title (ties use approved order). Skills count once per posting, with balanced parenthesis preservation (`Data Quality (DQ)`) and alias merging (`Postgres` → `PostgreSQL`, `BI` → `Business Intelligence`). Live analysis fans out batches of up to 40 rows (`28 KB` UTF-8 budget, `max_concurrency=2`) via LangGraph `Send`. Python computes demand, compensation and confidence. The LLM composes a structured draft by selecting and connecting verified clauses for each finding, recommendation and summary sentence. It selects the outlook and the supporting signals. Each clause binds a fact to its metric and unit. Invalid IDs, unsupported labels, misplaced facts or a summary outside two to three sentences trigger validation feedback and retry. JSON exports include all extracted skills and per-posting evidence, while Markdown caps the **Requested Skills** table to the top 20 skills for readability.

The selected brief supplies context for follow-ups, including approved edits. A follow-up that asks to compare two or more briefs in the same thread gets a side-by-side summary of postings, pay, top skill, and outlook for each version. The frontend generates a request ID so retries return the current thread state without duplicating turns. Sample runs use local fixtures and leave live preferences untouched.

## Known limitations

- **Relevance and coverage** — Normalized title matches use the most specific eligible variant. Up to 30 ambiguous candidates per window receive model review in groups of up to 15. The run notes record exclusions. Search order and broadening can affect which postings fit within the 200-posting target.
- **Work arrangement** — Explicit conflicts are filtered locally. Postings with missing information remain in the sample and the brief reports observed matches separately.
- **Evidence limits** — Descriptions longer than 2,400 bytes are trimmed to the opening, the lines that mention skills or qualifications, and the closing lines before extraction. A quoted mention supports the presence of a skill, while required versus preferred remains a model interpretation. JSON includes per-posting evidence and priority. Cross-ID deduplication is conservative and can miss rewritten reposts.
- **No unverified FX conversion:** Comparable salary statistics are computed strictly within a single currency and annual pay period (excluding Adzuna-predicted salaries). If a user requests a `preferred_currency` that has zero employer-disclosed postings in the target market, the brief reports the observed local currency with an explicit assumption rather than fabricating exchange rates. Salaries far outside the middle 50% are kept, and the brief records how many were retained.
- **Directional hiring outlook:** Job postings measure employer demand in the sampled window, not live candidate supply; outlook labels (`Favourable`, `Competitive`, `Hard to fill`) are explicitly framed as directional.
- **Live results and provider limits** — Adzuna results and provider availability can change between runs. Search uses up to five pages of 50 jobs per title and window, with up to two window expansions.
