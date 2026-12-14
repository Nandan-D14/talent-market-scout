from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import BaseModel

from backend.persistence import open_checkpointer
from backend.workflow import configure_checkpointer, router


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    with open_checkpointer() as checkpointer:
        configure_checkpointer(checkpointer)
        try:
            yield
        finally:
            configure_checkpointer(InMemorySaver())


app = FastAPI(title="Talent Market Scout API", lifespan=lifespan)
app.include_router(router)


class HealthStatus(BaseModel):
    status: Literal["ok"]


@app.get("/api/health")
def health() -> HealthStatus:
    return HealthStatus(status="ok")


# The container ships the Vite build. Local API-only development also works without it.
frontend_dist = Path(__file__).resolve().parents[1] / "frontend" / "dist"
if frontend_dist.is_dir():
    app.mount("/", StaticFiles(directory=frontend_dist, html=True), name="frontend")
