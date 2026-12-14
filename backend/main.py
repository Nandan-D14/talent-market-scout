from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore
import psycopg
from psycopg_pool import PoolTimeout
from pydantic import BaseModel

from backend.model.config import server_llm_info
from backend.persistence import open_persistence
from backend.runs.api import preferences_router, router
from backend.runs.graph import configure_persistence


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    with open_persistence() as (checkpointer, store):
        configure_persistence(checkpointer, store)
        try:
            yield
        finally:
            configure_persistence(InMemorySaver(), InMemoryStore())


app = FastAPI(title="Talent Market Scout API", lifespan=lifespan)
app.include_router(router)
app.include_router(preferences_router)


@app.exception_handler(PoolTimeout)
@app.exception_handler(psycopg.OperationalError)
def handle_database_timeout(_request: Request, _exc: Exception) -> JSONResponse:
    return JSONResponse(
        status_code=503,
        content={"detail": "Database connection timed out. Please retry."},
    )


class HealthStatus(BaseModel):
    status: Literal["ok"]
    llm_configured: bool
    default_model: str
    default_base_url: str


@app.get("/api/health")
def health() -> HealthStatus:
    return HealthStatus(status="ok", **server_llm_info())


@app.api_route(
    "/api/{path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    include_in_schema=False,
)
def unknown_api_route(path: str) -> None:
    raise HTTPException(404, "API route not found")


# The container ships the Vite build. Local API-only development also works without it.
frontend_dist = Path(__file__).resolve().parents[1] / "frontend" / "dist"
if frontend_dist.is_dir():
    app.mount("/", StaticFiles(directory=frontend_dist, html=True), name="frontend")
