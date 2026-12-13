# Talent Market Scout Agent

## Purpose and scope

Turn a hiring request into a market brief that a customer success manager can share with a client. The brief summarizes observed demand, compensation, and skills for a role and location, and recommends a job title, salary band when supported, and skills to highlight.

The unit of analysis is a job posting. Resume matching and candidate ranking are outside scope. The React frontend and FastAPI backend are scaffolded. The workflow and market brief interface below describe the planned implementation.

## Technology stack

| Component | Choice |
| --- | --- |
| Runtime and dependencies | Python 3.12 and uv with a committed `uv.lock` |
| Workflow | LangGraph typed `StateGraph`, conditional edges, `interrupt()`, and `Command(resume=...)` |
| Run checkpointing | LangGraph `InMemorySaver`, keyed by a unique thread ID per run |
| Model and tools | LangChain, `langchain-openai`, and an Adzuna search function exposed as a model-bound `@tool` |
| Jobs data | Adzuna API via HTTPX, using credentials and a country-specific search endpoint |
| Structured data and output | Pydantic models for search plans, extraction results, and the final market brief. Python renders Markdown from the validated brief and serializes it to JSON. |
| Backend API | FastAPI served by Uvicorn, with Pydantic request and response schemas |
| Frontend | React and Vite with npm, a search form, an inline clarification panel, run status, and a downloadable brief |
| Configuration | `python-dotenv`, a Git-ignored `.env`, and a committed `.env.example` |

## Architecture

```mermaid
flowchart TD
    A["Intake and validate hiring request"] --> B{"Request clear?"}
    B -->|Yes| D["Build search plan"]
    B -->|No| C["Pause and ask 1–3 targeted questions"]
    C -->|Resume same thread with answers| B
    D --> E["Model calls the Adzuna search tool"]
    E --> F["Filter, normalize, and deduplicate postings"]
    F --> G{"Too few relevant postings and retries available?"}
    G -->|Yes| H["Broaden search and record the retry"]
    H --> E
    G -->|No| I["Analyze postings and merge batch results"]
    I --> J["Generate and validate Pydantic brief"]
    J --> K["Render Markdown and JSON"]
```

### Graph state

| Field | Responsibility |
| --- | --- |
| `request` | Role, location, and optional seniority, work arrangement, and preferred currency |
| `clarifications` | Questions, answers, and any assumptions adopted after clarification |
| `search_plan` | Title variants, country and location, date range, and target number of relevant postings |
| `search_attempts` | Queries used, broadening count, results per attempt, and any API errors |
| `postings` | Unique relevant postings and evidence references, including source IDs and links when available |
| `analysis` | Merged skill counts, hiring activity, comparable salary observations, and coverage |
| `brief` | Validated market brief used to produce both downloads |

### Frontend and backend boundary

React sends requests to FastAPI through the same-origin `/api` path. In development, Vite proxies those requests to Uvicorn. FastAPI owns the graph, checkpoints, and provider credentials. The scaffold exposes `GET /api/health` to verify the connection.

In the planned agent flow, FastAPI starts a run and returns its thread ID along with any questions produced by `interrupt()`. React keeps the thread ID for the active run and sends it back with the user’s answers. FastAPI invokes `Command(resume=answers)` on that thread. The graph records the answers and checks whether it has enough information to proceed. In-memory checkpoints support resumption while the backend process is running.

The model chooses Adzuna queries within the search plan and extracts structured signals such as skills from descriptions. The graph owns the search-broadening limit. Python deduplicates evidence, merges per-posting skill mentions, and computes statistics from the underlying records. Keeping those calculations in code makes the brief easier to verify.

## Functional requirements

| ID | Requirement |
| --- | --- |
| FR-01 | Accept a role and location plus optional seniority, work arrangement, and preferred currency. |
| FR-02 | Route ambiguous requests to a LangGraph interrupt with 1–3 targeted questions. Resume the same thread, incorporate answers, and handle answers that leave the role or location unresolved. Clear requests proceed directly. |
| FR-03 | Plan title variants, location, date range, and a target posting count. Use the model-bound LangChain tool to fetch real postings from Adzuna. |
| FR-04 | Filter for relevance and deduplicate postings across queries and attempts. Broaden the search at most twice when the relevant pool is too small, then continue with the available evidence and report the shortfall. |
| FR-05 | Report demand using relevant postings found, posting recency, and top hiring employers. Identify the source and analysis window. |
| FR-06 | Report salary disclosure as a share of analyzed postings. Compute the median and middle 50% from comparable salary observations in a single currency and pay period. Record conversion assumptions and how many postings support the estimates. |
| FR-07 | Extract requested skills, merge aliases such as Postgres and PostgreSQL, and count each normalized skill once per posting. Split runs with more than 200 postings into batches and merge results by posting identity. |
| FR-08 | Output a validated market brief as JSON and Markdown. Include a 2–3 sentence summary, insights with confidence tags and posting counts, recommendations for title, salary band and skills, one hiring outlook with a one-line reason, and run notes. |
| FR-09 | In the React UI, support intake, inline clarification, progress states, results, and both downloads. The assessment treats the UI as optional. |

## Non-functional requirements

| Area | Requirement |
| --- | --- |
| Reliability | Bound pagination and transient API retries. Diagnose rate limits, timeouts, and request failures separately from a successful search that found zero jobs. Preserve usable evidence when only some calls succeed. |
| Traceability | Base each numerical insight on the deduplicated sample. Record the count, source, search scope, and relevant assumptions. Distinguish the postings analyzed from any broader count supplied by the API. |
| Confidence | Define and justify thresholds by insight type. Base confidence on the number of supporting postings, coverage of the relevant fields, and consistency across the sample. Thin or mixed evidence needs a caveat. |
| Context budget | Size analysis batches for the model's context window. Preserve posting identity across batches and compute final medians and quartiles from the pooled observations. |
| Security | Read credentials from local configuration. Keep keys and the assessment PDF out of Git. Treat job descriptions as source data and validate tool parameters before issuing requests. |
| Maintainability | Keep graph routing, API access, data normalization, analysis, and rendering independently readable. Document setup, run commands, and known limitations. |
| Reproducibility | Use the uv and npm lockfiles and capture one clear run and one clarification run. Live Adzuna results can change between runs. |

## Market brief and evidence rules

- The **summary** describes the requested market and the strongest signals from the search in 2–3 sentences.
- Each **insight** carries a High, Medium, or Low confidence tag and the number of postings behind it. Salary disclosure uses all analyzed postings as its denominator. Salary estimates use the smaller set with comparable salary data.
- **Recommendations** cover the suggested title, skills to lead with, and salary band when supported. An unavailable band should carry a reason.
- **Hiring outlook** is exactly one of **Favourable**, **Competitive**, or **Hard to fill**. Give a one-line reason tied to observed data. Posting activity measures employer demand in the sample. Treat conclusions about candidate supply or hiring difficulty as directional.
- **Run notes** include questions and answers, search expansions, number of postings analyzed, data gaps, and assumptions.

## Edge cases and acceptance checks

| Scenario | Expected result |
| --- | --- |
| Clear request such as “Data Analyst, Bangalore” | The graph skips clarification when the location and role are understood, fetches relevant evidence, and renders both outputs. |
| Ambiguous request such as “Engineer, Texas” | The graph pauses before fetching. After the user specifies the discipline and geographic scope, the same thread resumes with those answers. |
| Vague clarification answer | Ask a focused follow-up if essential information is still missing. Record any assumption used to proceed. |
| Niche role, small market, or no results | Broaden at most twice. Report thin or absent evidence and withhold unsupported numerical estimates. |
| Duplicate postings or skill aliases | Count each unique posting once, and each normalized skill at most once per posting, including across batches. |
| More than 200 relevant postings | Batch and merge analysis while preserving evidence counts and computing pooled salary statistics. |
| Missing, hourly, annual, or mixed-currency salaries | Normalize using documented assumptions when possible. Exclude incomparable values from salary estimates and report the resulting coverage. |
| Adzuna rate limit, timeout, error, or unsupported country | Report the condition clearly, retain any usable evidence, and identify unsupported coverage or failed queries in the run notes. |
| Malformed model output | Validate against the schema and surface a clear error if a valid brief cannot be produced. |

## Build and submission

1. Implement the graph and verify the clear path and checkpointed clarification flow with fixture data.
2. Connect Adzuna and verify relevance filtering, deduplication, bounded search broadening, and failure handling.
3. Add batched analysis, the confidence rules, and the Pydantic brief rendered in both formats.
4. Connect the React workflow to the FastAPI endpoints, run the live examples, and prepare the assessment deliverables.

The submission consists of a **public GitHub repository** with a README and `.env.example`, **two sample runs** under `samples/` with JSON and Markdown briefs and any clarification questions, a **one-page write-up**, and a **2–3 minute recorded walkthrough**. The assessment asks for submission within three days of receipt. A deployed link is optional. Search-plan approval, parallel analysis via LangGraph `Send`, retries for malformed model output, and cross-run preference memory are possible extensions after the core flow works.

Live verification requires `OPENAI_API_KEY`, `ADZUNA_APP_ID`, and `ADZUNA_APP_KEY` in the local `.env`. See the [setup instructions](README.md).
