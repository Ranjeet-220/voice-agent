"""Public liveness check for the local web application."""

from typing import Literal

from fastapi import FastAPI, Response
from pydantic import BaseModel

app = FastAPI(title="Voice Agent")


class Health(BaseModel):
    status: Literal["ok"] = "ok"


@app.get("/health")
def health(response: Response) -> Health:
    response.headers["Cache-Control"] = "no-store"
    return Health()
