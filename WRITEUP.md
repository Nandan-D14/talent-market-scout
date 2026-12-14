# Talent Market Scout — Engineering Write-Up

## Architecture

A Customer Success Manager enters one role and location in React through chat or the structured form. FastAPI invokes a 13-node LangGraph workflow. Its typed state tracks the request, clarification answers, proposed and approved plan, search attempts, deduplicated postings, and versioned briefs. The live approval endpoint streams search and analysis progress to React.

Nebius `zai-org/GLM-5.3-Flash` is the default model. It interprets the request, proposes title variants, and selects the opening Adzuna query for a search window through a LangChain `@tool` bound with the `ChatOpenAI` adapter. The backend validates the tool arguments before execution. It filters scope conflicts and sends up to 30 ambiguous listings per window for model review. Below 200 unique matches, the graph can widen the search twice within the approved cap and add related titles up to five total.

LangGraph `Send` schedules skill extraction in batches of up to 40 postings within a 28,000-byte input budget, with two concurrent batches per run. Python pools the results by posting ID and computes demand, employer counts, salary statistics, and confidence. The model synthesizes the report from verified facts, and the validated `MarketBrief` supplies both exports. [Architecture diagrams](PROJECT.md#architecture)

## Human-in-the-loop

Three `interrupt()` checkpoints pause execution and resume on the same `thread_id` via `Command(resume=...)` backed by `InMemorySaver` or Neon `PostgresSaver` (paired with a LangGraph `Store` for cross-run defaults like `preferred_currency` and `max_days`):

1. **Clarification (`clarify`):** On both chat and structured live runs, `assess_scope` validates real-world location/role clarity and pauses with 1–3 targeted questions plus clickable `choices` when inputs are generic (*"Engineer in Texas"*), non-existent (*"Wakanda"*), or mismatched; clear requests skip straight to planning. After 3 unresolved rounds, concrete examples are supplied.
2. **Search-plan approval (`review_plan`):** Before calling Adzuna, the CSM reviews and can edit titles, location, country, lookback cap, and optional preferences.
3. **Post-brief loop (`await_followup`):** Questions use the saved brief and evidence without additional Adzuna searches. A refinement starts from the selected brief and returns to plan approval for a new live search.

## Failure modes

- **Adzuna ambiguity and short descriptions:** Broad search terms return noisy titles, forcing strict relevance rules (`outside semantic review limit` cap of 30/window) that favor precision over recall, while short descriptions depress extracted skill coverage.
- **Model failures** — Required model steps allow up to three attempts. The app validates structured outputs against source evidence and verified metrics. Missing credentials or exhausted attempts surface a retryable LLM error at the applicable checkpoint.
- **Low salary disclosure & no FX guessing:** Sparse employer-disclosed salaries and mixed currencies trigger Low confidence or withheld bands when `< 3` comparable observations exist, and outlook labels remain directional demand signals without candidate-supply data.

## What's next

Evaluate relevance classification and skill extraction against recruiter-labeled benchmark sets, add per-posting partial acceptance on skill retries instead of whole-batch rejection, and support multi-board job sources alongside scheduled Neon trend snapshots.
