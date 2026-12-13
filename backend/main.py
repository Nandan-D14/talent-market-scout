from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel

from backend.workflow import router

app = FastAPI(title="Talent Market Scout API")
app.include_router(router)


class HealthStatus(BaseModel):
    status: Literal["ok"]


@app.get("/api/health")
def health() -> HealthStatus:
    return HealthStatus(status="ok")
