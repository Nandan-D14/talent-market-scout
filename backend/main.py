from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI(title="Talent Market Scout API")


class HealthStatus(BaseModel):
    status: Literal["ok"]


@app.get("/api/health")
def health() -> HealthStatus:
    return HealthStatus(status="ok")
