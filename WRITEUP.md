# Talent Market Scout — Engineering Write-Up

## Architecture

I structured the backend as a 13-node LangGraph `StateGraph` behind FastAPI and a React UI, with one typed `RunState` holding the request, clarification log, proposed/approved plans, search attempts, deduplicated postings, batch extractions, and versioned briefs. Keeping everything in typed state makes every run checkpointable, resumable, and auditable end to end. Live approval streams progress over SSE.

The core design split is **LLM for language, Python for math**. The default model (Nebius `zai-org/GLM-5.3-Flash`, with per-request BYOK override) handles intent parsing, title planning, opening Adzuna query selection via a LangChain `@tool` bound through `ChatOpenAI`, ambiguous-title review (capped at 30/window), and skill extraction. The backend validates tool arguments before calling Adzuna, filters scope conflicts, deduplicates postings, and widens the window up to twice (30 → 60 → 90 days, up to 5 titles) if unique matches stay below 200.

For scale and reliability, LangGraph `Send` fans out skill extraction in batches of up to 40 postings within a 28,000-byte budget (max 2 concurrent batches) so large runs stay inside the context window. Python pools results by posting ID and computes all demand, employer, salary, and confidence metrics deterministically. To prevent hallucinated numbers, the server pre-renders verified factual clauses and the model only picks clause IDs to assemble the validated `MarketBrief` (which drives both JSON and Markdown exports); follow-up answers are similarly checked against saved figures. [Architecture diagrams](PROJECT.md#architecture)

## Human-in-the-loop

Three `interrupt()` checkpoints pause the graph and resume on the same `thread_id` via `Command(resume=...)`, backed by `InMemorySaver` or Neon `PostgresSaver` plus a LangGraph `Store` for cross-run defaults (`preferred_currency`, `work_arrangement`, `max_days`):

1. **Clarification (`clarify`):** `assess_scope` validates role/location clarity and pauses with 1–3 targeted questions and clickable `choices` for generic (*"Engineer in Texas"*), invalid (*"Wakanda"*), or mismatched inputs; clear requests skip straight to planning. After 3 unresolved rounds, concrete examples are shown.
2. **Search-plan approval (`review_plan`):** Pauses before hitting Adzuna so the CSM can edit titles, location, country, lookback cap, or preferences instead of burning API calls on a bad scope.
3. **Post-brief loop (`await_followup`):** Q&A answers from saved brief evidence with zero extra Adzuna calls; refinements branch from the selected brief version back into `assess_scope` for a new live run. Failed model calls roll back thread history so the user can retry cleanly from the same checkpoint.

## Failure modes

- **Precision over recall on noisy Adzuna titles:** Broad queries return unrelated listings. Capping semantic review at 30 ambiguous postings per window keeps latency and token cost bounded, but drops valid matches in noisy markets (`outside semantic review limit`), and short Adzuna descriptions depress observed skill coverage.
- **Whole-batch retries and conservative dedup:** Every extracted skill must appear verbatim in a quoted excerpt. One bad item triggers a retry of the whole 40-posting batch (3 attempts max, surfacing a retryable `502` if exhausted). Cross-ID deduplication is intentionally conservative, so heavily rewritten agency reposts can still be double-counted.
- **Sparse pay and demand-only outlook:** Low employer salary disclosure and mixed currencies lead to Low confidence or withheld bands (`< 3` comparable observations) because I avoid guessing FX rates. Posting counts measure employer demand, not candidate supply, so hiring outlook stays directional.

## What's next

With more time, I would benchmark relevance and skill extraction against a recruiter-labeled evaluation set, switch skill retries to per-posting partial acceptance instead of whole-batch rejection, and add multi-board job sources plus scheduled Neon snapshots to track market trends over time.
