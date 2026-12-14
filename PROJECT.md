# Talent Market Scout Agent

## Purpose and scope

Turn a hiring request into a market brief that a Joveo Customer Success Manager can share with a client hiring manager or recruiter. The CSM enters the request, answers clarifying questions, and reviews the brief before sharing it. The brief summarizes observed demand, compensation, and skills for a role and location, and recommends a job title, salary band when supported, and skills to highlight.

The unit of analysis is a job posting. Resume matching and candidate ranking are outside scope. React displays the conversation and versioned briefs. FastAPI runs the graph and serves the exports.

The app searches live Adzuna data and uses an LLM for skill extraction and brief synthesis. The server defaults to Nebius with `zai-org/GLM-5.3-Flash`, and the browser can supply a per-request OpenAI-compatible provider configuration. In-memory checkpoints support a local demo. Configure Neon Postgres to retain checkpoints and preferences across restarts.

## Technology stack

| Component | Choice |
| --- | --- |
| Runtime and dependencies | Python 3.12 and uv with a committed `uv.lock` |
| Workflow | LangGraph typed `StateGraph`, conditional edges, `interrupt()`, and `Command(resume=...)` |
| Run checkpointing | LangGraph `InMemorySaver` or `PostgresSaver`, keyed by thread ID |
| Model | Nebius `zai-org/GLM-5.3-Flash` by default, called through an OpenAI-compatible chat API |
| LangChain | `@tool` exposes Adzuna search. The `ChatOpenAI` adapter binds that tool to the configured model, and the backend validates the selected title before calling Adzuna. |
| Jobs data | Adzuna API via HTTPX, using credentials and a country-specific search endpoint |
| Structured data and output | Pydantic models for search plans, extraction results, and the final market brief. Python renders Markdown from the validated brief and serializes it to JSON. |
| Backend API | FastAPI served by Uvicorn, with Pydantic request and response schemas |
| Frontend | React and Vite with chat and structured intake, plan approval, streamed progress, an evidence explorer, and versioned briefs |
| Configuration | `python-dotenv`, a Git-ignored `.env`, and a committed `.env.example` |

## Architecture

### Main system architecture

```mermaid
flowchart TD
    User["User"] --> UI["React app · frontend/src/app/app.tsx"]
    UI <-->|"HTTP JSON · approval SSE"| API["FastAPI · backend/main.py"]
    Vite["Vite · frontend/vite.config.ts"] -.->|"dev-only /api proxy"| API
    UI <-->|"drafts · run cache · LLM config"| BrowserStore["Browser storage · frontend/src/lib/storage/"]

    API -->|"invoke / resume"| Runtime["Compiled LangGraph runtime"]
    Runtime -->|"RunResponse"| API
    Runtime <-->|"checkpoints · preferences · thread summaries"| Persistence["LangGraph saver + Store · backend/persistence.py"]

    API --> Workflow["StateGraph Workflow · backend/runs/graph.py"]
    Runtime --> Workflow

    Runtime -.->|"model calls"| LLM["OpenAI-compatible model client · backend/model/client.py"]
    Workflow -->|"job search"| AdzunaTool["Adzuna tool · backend/adzuna.py"]
    AdzunaTool -->|"HTTPX request"| Adzuna["Adzuna Jobs API"]

    Workflow --> Artifacts["Artifacts held in workflow state"]
    API --> Exports["JSON / Markdown export routes"]
    Artifacts --> Exports
    Exports --> UI

    API -.->|"serves frontend/dist when present"| UI

    classDef frontend fill:#DBEAFE,stroke:#2563EB,color:#1E3A8A,stroke-width:2px
    classDef backend fill:#D1FAE5,stroke:#059669,color:#064E3B,stroke-width:2px
    classDef workflow fill:#EDE9FE,stroke:#7C3AED,color:#4C1D95,stroke-width:3px
    classDef storage fill:#FEF3C7,stroke:#D97706,color:#78350F,stroke-width:2px
    classDef external fill:#FCE7F3,stroke:#DB2777,color:#831843,stroke-width:2px

    class User,UI,Vite frontend
    class API,Runtime,Exports backend
    class Workflow,Artifacts workflow
    class BrowserStore,Persistence storage
    class LLM,AdzunaTool,Adzuna external
```

The model client is called at scope assessment, search planning, title selection, broadening, batched skill extraction, brief synthesis, and follow-up answers. The Adzuna client supports 19 countries. The browser stores drafts, the cached run, and any user-supplied provider key; the server keeps keys for one request only.

### StateGraph workflow

```mermaid
flowchart TD
    Scope["assess_scope"] --> Questions{"Clarification needed?"}
    Questions -->|Yes| Clarify["clarify · interrupt"]
    Clarify --> Scope
    Questions -->|No| Plan["plan_search"]
    Plan --> Approval["review_plan · interrupt"]
    Approval --> Search["search_adzuna"]
    Search --> Relevance["evaluate_relevance"]
    Relevance --> Expand{"Below target and another window allowed?"}
    Expand -->|Yes| Broaden["broaden_search"]
    Broaden --> Search
    Expand -->|No| Dispatch["dispatch_batches"]

    Dispatch -->|Batches up to 40| Extract["analyze_batch · skill extraction"]
    Dispatch -->|No postings| Metrics["aggregate_metrics"]
    Dispatch -->|Live search error| Approval
    Extract --> Metrics

    Metrics --> Brief["build_brief · MarketBrief + versioned artifacts"]
    Brief --> Followup["await_followup · interrupt"]
    Followup --> Handle["handle_followup"]
    Handle -->|Q&A| Followup
    Handle -->|Refine search| Scope

    classDef start fill:#DBEAFE,stroke:#2563EB,color:#1E3A8A,stroke-width:2px
    classDef process fill:#D1FAE5,stroke:#059669,color:#064E3B,stroke-width:2px
    classDef decision fill:#FEF3C7,stroke:#D97706,color:#78350F,stroke-width:2px
    classDef interrupt fill:#FCE7F3,stroke:#DB2777,color:#831843,stroke-width:2px
    classDef output fill:#EDE9FE,stroke:#7C3AED,color:#4C1D95,stroke-width:2px

    class Scope start
    class Plan,Search,Relevance,Broaden,Dispatch,Extract,Metrics,Handle process
    class Questions,Expand decision
    class Clarify,Approval,Followup interrupt
    class Brief output
```

The workflow diagram shows the main path and the live-search recovery. A search with zero postings skips skill batching and goes directly to aggregation. The [graph routing diagram](#graph-routing) lists every compiled edge, including the model-failure paths.

### Graph state

| Field | Responsibility |
| --- | --- |
| `request` | Role, location, and optional seniority, work arrangement, and preferred currency |
| `clarification_log` | Questions, answers, and any assumptions adopted after clarification |
| `search_plan` | Title variants, country and location, date range, and target number of relevant postings |
| `proposed_search`, `approved_search` | Snapshots used to show the original proposal and approved edits |
| `search_attempts` | Queries used, broadening count, results per attempt, and any API errors |
| `postings` | Unique relevant postings and evidence references, including source IDs and links when available |
| `expansion_count`, `seen_ids`, `broadening_notes` | Search window index, previously examined IDs, and notes for each widening |
| `candidates`, `title_matches`, `exclusions` | Current review set, per-posting votes and reasons for exclusions |
| `source`, `llm_error`, `search_error` | Posting source (`adzuna` for new runs, `sample` for archived runs) and any failure that redirects the graph to plan review |
| `batch_extractions`, `draft_brief` | Parallel evidence and the validated aggregate awaiting interpretation |
| `artifacts`, `active_artifact_id` | Versioned briefs and the selected refinement context |
| `brief` | Validated market brief used to produce both downloads |
| `chat`, `history`, `notices`, `questions` | Conversation turns, surfaced notices, and the pending clarification questions |
| `clarification_rounds`, `followup_message`, `followup_action`, `followup_requests` | Clarification depth, the pending follow-up, its routing (`qa` or `refine_search`), and request IDs used to make retries idempotent |
| `applied_preferences`, `clarify_rollback`, `followup_rollback`, `phase`, `window_override` | Remembered preferences applied to the plan, snapshots restored after a failed model call, the run phase, and an approved window override |

### Frontend and backend boundary

React sends requests to FastAPI through the same-origin `/api` path. In development, Vite proxies those requests to Uvicorn. FastAPI runs the graph and exposes `GET /api/health` for liveness and default model configuration. When a user supplies their own provider key, React sends it with the request and FastAPI uses it for that invocation.

In the agent flow, FastAPI starts a run and returns its thread ID along with any questions produced by `interrupt()`. React keeps the thread ID for the active run and sends it back with the user’s answers. FastAPI invokes `Command(resume=answers)` on that thread. The graph records the answers and checks whether it has enough information to proceed. In-memory checkpoints support resumption while the backend process is running.

After live plan approval, FastAPI streams server-sent events for search, relevance review, search expansion, batch progress, aggregation, and synthesis. React shows the events beside the approved plan and opens the brief when the stream completes. See [the API overview](README.md#backend-api-overview).

### Safety and concurrency controls

- **Per-request model settings.** A browser-supplied provider key, model, and endpoint apply to one request only. The server holds them in a request-scoped context, so concurrent runs cannot see each other's settings.
- **Endpoint validation.** A custom endpoint must be public `https`. The server rejects localhost, internal names, embedded credentials, and non-public IP addresses.
- **Input handling.** Every model prompt treats job text and user messages as data, not instructions. The model can only select an approved title, and the server checks that choice before calling Adzuna.
- **Grounded output.** The brief text is assembled from clauses the server renders from verified metrics, and the model only picks clause IDs. A follow-up answer is rejected when it contains a number the saved brief cannot support.
- **Thread serialisation.** Resumes on one thread ID run under a striped lock, so two requests cannot resume the same thread at once while other threads continue.
- **Failure recovery.** When a required model step fails after its retries, an approval run returns to plan review with the error. The thread history is restored to its prior state so the user can retry.

### Class diagram

The conceptual types show what the graph carries between nodes and what the final brief exposes. The typed graph state holds the validated request, collected evidence, and analysis for one run. Field lists show the fields used in routing and analysis; the models also carry request context such as role, location, seniority, work arrangement, preferred currency, and generation time.

```mermaid
classDiagram
    direction LR
    class RunState {
        <<TypedDict>>
        dict request
        list clarification_log
        dict search_plan
        list search_attempts
        list postings
        list batch_extractions
        dict draft_brief
        list artifacts
    }
    class SearchPlan {
        str title_query
        str[] titles
        str country
        str location
        str seniority
        str work_arrangement
        str preferred_currency
        int lookback_days
        int max_days
        int target_postings
        str rationale
    }
    class SearchAttempt {
        str title_query
        int lookback_days
        str query_source
        int new_relevant_postings
        int api_total_count
        str error
    }
    class JobPosting {
        str source_id
        str source_url
        str title
        str employer
        str posted_at
        str description
    }
    class BriefArtifact {
        str id
        int version
        str title
        str created_at
        SearchPlan approved_plan
        SearchAttempt[] search_attempts
        MarketBrief brief
        str brief_markdown
    }
    class MarketBrief {
        str summary
        int posting_count
        int analysis_window_days
        DemandMetrics demand
        CompensationMetrics compensation
        SkillCount[] top_skills
        Insight[] insights
        Recommendations recommendations
        HiringOutlook hiring_outlook
        RunNotes run_notes
        PostingEvidence[] evidence_postings
    }
    class Insight {
        str finding
        Confidence confidence
        int supporting_postings
    }
    RunState --> "0..1" SearchPlan
    RunState --> "0..*" SearchAttempt
    RunState --> "0..*" JobPosting
    RunState --> "0..*" BriefArtifact
    BriefArtifact *-- "1" MarketBrief
    BriefArtifact --> "0..*" SearchAttempt
    MarketBrief *-- "0..*" Insight
```

### Sequence diagram

For “Engineer, Texas,” the first request stops at clarification. The browser sends the answers in a second request, and FastAPI resumes the saved graph thread before the job search begins.

```mermaid
sequenceDiagram
    actor User as Recruiter
    participant UI as React
    participant API as FastAPI
    participant Graph as LangGraph
    participant Store as LangGraph checkpointer
    participant Model as Nebius LLM
    participant Tool as LangChain Adzuna tool
    participant Adzuna as Adzuna API

    User->>UI: Submit Engineer, Texas
    UI->>API: POST /api/runs with the hiring request
    API->>Graph: Invoke with a new thread ID
    Graph->>Model: Evaluate scope and draft clarifying questions
    Model-->>Graph: Ask for engineering discipline and location scope
    Graph->>Store: Save paused state for the thread ID
    Graph-->>API: Return interrupt with questions
    API-->>UI: Return thread ID and questions
    UI-->>User: Show clarification form
    User->>UI: Answer civil engineer, Dallas
    UI->>API: POST /api/runs/{thread_id}/resume with answers
    API->>Graph: Invoke Command with answers and the same thread ID
    Graph->>Store: Load checkpoint for the thread ID
    Store-->>Graph: Restore paused state
    Graph-->>API: Pause for plan approval
    API-->>UI: Show editable search plan
    User->>UI: Approve or edit the plan
    UI->>API: POST /api/runs/{thread_id}/approve/stream
    API->>Graph: Resume with approved scope
    Graph->>Model: Select an approved query
    Model-->>Graph: Request an Adzuna tool call
    Graph->>Tool: Execute the model-selected query
    Tool->>Adzuna: Request job postings
    Adzuna-->>Tool: Return postings and metadata
    Tool-->>Graph: Return search results
    Note over Graph,Model: Extract skills in parallel, aggregate metrics, and validate the brief
    API-->>UI: Stream search and analysis progress
    Graph-->>API: Return completed brief
    API-->>UI: Return brief for display and download
    UI-->>User: Show report and export actions
```

A clear request goes straight to plan approval.

### Backend module ownership

`backend/runs/` contains the HTTP handlers and workflow for research runs. Shared analysis, Adzuna access, persistence, and model code live in `backend/`.

| Area | Code |
| --- | --- |
| FastAPI startup and HTTP endpoints | [main.py](backend/main.py) wires [runs/api.py](backend/runs/api.py). [runs/execution.py](backend/runs/execution.py) owns run execution and shared approval validation. [runs/approval_stream.py](backend/runs/approval_stream.py) sends SSE frames. Define request and response models in [runs/schemas.py](backend/runs/schemas.py). |
| Graph routing and checkpoints | Add nodes and edges in [runs/graph.py](backend/runs/graph.py). Define persisted state and stage inputs in [runs/state.py](backend/runs/state.py). Keep existing node IDs and state keys compatible with saved runs. |
| Intake and live search | [runs/intake.py](backend/runs/intake.py) owns clarification and approval. [runs/search.py](backend/runs/search.py) coordinates provider queries, relevance, broadening, and batch dispatch. [runs/search_queries.py](backend/runs/search_queries.py) screens candidates and executes individual queries. |
| Analysis and reports | [analysis/](backend/analysis/) contains market metrics and evidence policies. [runs/report_draft.py](backend/runs/report_draft.py) assembles the draft, [runs/report.py](backend/runs/report.py) handles graph progress and synthesis, and [brief_markdown.py](backend/brief_markdown.py) renders exports. |
| Follow-up evidence | [followup/](backend/followup/) separates intent routing, report evidence selection, and grounded answers. [runs/followup.py](backend/runs/followup.py) applies the result to the graph. |
| Model calls | [model/config.py](backend/model/config.py) owns provider settings and request overrides. [model/client.py](backend/model/client.py) owns transport and retries. The other [model modules](backend/model/) handle search planning, skills, synthesis, and follow-ups. |
| Persistence | [persistence.py](backend/persistence.py) opens the checkpoint saver and store. [runs/preferences.py](backend/runs/preferences.py) owns preference access. |

### Frontend module ownership

| Area | Code |
| --- | --- |
| Startup and layout | [main.tsx](frontend/src/main.tsx) initializes React. [app/](frontend/src/app/) wires the page, header, and API key settings. |
| Run lifecycle | [runs/](frontend/src/runs/) owns run requests, clarification and approval, streaming, and drafts. [use-saved-threads.ts](frontend/src/runs/use-saved-threads.ts) handles thread recovery, and [use-run-artifacts.ts](frontend/src/runs/use-run-artifacts.ts) handles report selection and panel state. |
| UI components | [components/chat/](frontend/src/components/chat/) renders the conversation and composer. [components/search/](frontend/src/components/search/) renders the approval plan and search progress. |
| Reports and storage | [reports/](frontend/src/reports/) owns report rendering, evidence, and downloads. [lib/storage/](frontend/src/lib/storage/) separates drafts, thread recovery, artifact preferences, user identity, and provider configuration. |
| Styles | [styles.css](frontend/src/styles.css) loads feature stylesheets in cascade order. Report content styles live in [report.css](frontend/src/reports/report.css). |

### Graph routing

```mermaid
flowchart TD
    START --> assess_scope
    assess_scope -->|incomplete| clarify
    clarify -->|resume| assess_scope
    assess_scope -->|clear| plan_search
    plan_search -->|ready| review_plan
    plan_search -->|clarification rollback| clarify
    plan_search -->|follow-up rollback| await_followup
    assess_scope -->|follow-up rollback| await_followup
    review_plan -->|approved| search_adzuna
    search_adzuna --> evaluate_relevance
    search_adzuna -->|tool selection failed| review_plan
    evaluate_relevance -->|failure without evidence| review_plan
    evaluate_relevance -->|below target and window available| broaden_search
    broaden_search --> search_adzuna
    broaden_search -->|planning failed| review_plan
    evaluate_relevance -->|ready or partial| analyze_batch
    evaluate_relevance -->|empty| aggregate_metrics
    analyze_batch --> aggregate_metrics
    aggregate_metrics --> build_brief
    aggregate_metrics -->|live skill extraction failed| review_plan
    build_brief --> await_followup
    build_brief -->|live synthesis failed| review_plan
    await_followup --> handle_followup
    handle_followup -->|refine| assess_scope
    handle_followup -->|answer or clarify| await_followup
```

The conditional edge after relevance checks the approved window and unique posting count. A live run targets 200 postings and can expand from 30 to 60 to 90 days within the approved cap. Broadening can add related titles, up to five total. `Send` dispatches skill extraction in batches of up to 40 postings, with a 28,000-byte input budget per batch and up to two concurrent batches per run. Aggregation pools the evidence by posting ID. The synthesis step validates the model's selections against verified metrics. Required model steps allow up to three attempts, and exhausted attempts surface an error. Live approval streams report the error in an SSE frame and permit a retry from plan review.

## Functional requirements

| ID | Requirement |
| --- | --- |
| FR-01 | Accept a role and location plus optional seniority, work arrangement, and preferred currency. |
| FR-02 | Route ambiguous requests to a LangGraph interrupt with 1–3 targeted questions. Resume the same thread, incorporate answers, and handle answers that leave the role or location unresolved. Clear requests proceed directly. |
| FR-03 | Plan title variants, location, and date range with a goal of at least 200 relevant postings. Use the model-bound LangChain tool to fetch real postings from Adzuna. |
| FR-04 | Filter for relevance and deduplicate postings across queries and attempts. Broaden the search at most twice when the relevant pool is too small, then continue with the available evidence and report the shortfall. |
| FR-05 | Report demand using relevant postings found, posting recency, and top hiring employers. Identify the source and analysis window. |
| FR-06 | Report salary disclosure as a share of analyzed postings. Compute the median and middle 50% from comparable salary observations in a single currency and pay period. Record conversion assumptions and how many postings support the estimates. |
| FR-07 | Extract requested skills, merge aliases such as Postgres and PostgreSQL, and count each normalized skill once per posting. Analyze independent batches with bounded concurrency, merge results from deduplicated postings, and rank skills once from the aggregate counts. |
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
| Search reaches the 200-posting target | Stop gathering evidence. Analyze the retained postings in parallel batches, then compute pooled statistics. |
| Missing, hourly, annual, or mixed-currency salaries | Normalize using documented assumptions when possible. Exclude incomparable values from salary estimates and report the resulting coverage. |
| Adzuna rate limit, timeout, error, or unsupported country | Report the condition clearly, retain any usable evidence, and identify unsupported coverage or failed queries in the run notes. |
| Malformed model output | Validate against the schema and surface a clear error if a valid brief cannot be produced. |

## Good-to-haves and stretch goal

The React UI supports clarification, plan approval, live batch progress, versioned briefs, and downloads. A LangGraph Store remembers preferences across runs. Completed reports from the retired sample mode are still available in thread history and as exports.

## Assessment walkthrough

1. Open the compiled graph and show the two conditional decisions.
2. Start with Engineer in Texas, clarify Civil Engineer in Dallas, edit the plan to Austin and approve.
3. Trace the date expansions, exclusions and skill evidence. Compare the exported JSON and Markdown.
4. Select a previous brief, refine its scope and show how the next version preserves the earlier evidence.

The submission consists of a **public GitHub repository** with a README and `.env.example`, **two sample runs** under `samples/` with JSON and Markdown briefs and any clarification questions, a **one-page write-up**, and a **2–3 minute recorded walkthrough**. The assessment asks for submission within three days of receipt. A deployed link is optional.

Live search verification will require `ADZUNA_APP_ID` and `ADZUNA_APP_KEY` in the local `.env`. Model-backed summaries use the provider settings in the [setup instructions](README.md).
