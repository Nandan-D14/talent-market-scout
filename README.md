# Talent Market Scout

A React and Vite frontend with a FastAPI backend for a hiring-market agent. The planned workflow uses LangGraph for clarification, LangChain for Adzuna tool calls, and Pydantic for the market brief. See [PROJECT.md](PROJECT.md) for the architecture and requirements.

## Setup

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and Node.js 20.19+ on the 20.x line or 22.12+. From the project root, start the backend.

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

Open `http://localhost:3000`. Vite proxies `/api` calls to FastAPI on port 8010. FastAPI serves interactive API docs at `http://localhost:8010/docs`.

The current scaffold checks the frontend-to-backend connection through `GET /api/health`. The agent workflow, Adzuna calls, and market brief UI are pending implementation. For future live calls, copy `.env.example` to `.env` in the project root and fill in `OPENAI_API_KEY`, `ADZUNA_APP_ID`, and `ADZUNA_APP_KEY`. Git ignores the local `.env` file.
