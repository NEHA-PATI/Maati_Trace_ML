from __future__ import annotations

import hmac
import json
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, ConfigDict

from shared.config.settings import settings

from .contracts import Job
from .control import cancel, connect, event, submit


router = APIRouter(prefix="/v1/scientific-standardization", tags=["scientific-standardization"])


def service_auth(
    service_key: str | None = Header(default=None, alias="X-ML-Service-Key"),
    actor_id: str | None = Header(default=None, alias="X-ML-Actor-ID"),
    actor_role: str | None = Header(default=None, alias="X-ML-Actor-Role"),
) -> str:
    configured = [x for x in (settings.ml_service_key, settings.ml_service_key_current,
                              settings.ml_service_key_previous) if x]
    if not configured or not service_key or not any(hmac.compare_digest(service_key, x) for x in configured):
        raise HTTPException(401, "Invalid ML service credentials")
    if not actor_id or actor_role != "admin":
        raise HTTPException(403, "An authorized admin actor is required")
    return actor_id


class Submission(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job: Job
    manifest_name: str


@router.get("/health")
def health():
    return {"status": "ok", "service": "scientific_standardization"}


@router.post("/processing/runs", status_code=202)
def create(body: Submission, actor: str = Depends(service_auth)):
    try:
        return {"run_id": str(submit(body.job, body.manifest_name, actor))}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/processing/runs")
def runs(limit: int = Query(50, ge=1, le=200), state: str | None = None,
         actor: str = Depends(service_auth)):
    with connect() as db:
        rows = db.execute("""SELECT id,state,attempts,actor,created_at,finished_at,error_code,result
          FROM ml_processing.runs WHERE (%s::text IS NULL OR state=%s)
          ORDER BY created_at DESC LIMIT %s""", (state, state, limit)).fetchall()
    return {"runs": rows}


@router.get("/processing/runs/{ident}")
def detail(ident: UUID, actor: str = Depends(service_auth)):
    with connect() as db:
        row = db.execute("SELECT * FROM ml_processing.runs WHERE id=%s", (ident,)).fetchone()
        if not row:
            raise HTTPException(404, "Run not found")
        history = db.execute("SELECT * FROM ml_processing.events WHERE run_id=%s ORDER BY id DESC LIMIT 200",
                            (ident,)).fetchall()
    return {"run": row, "events": history}


@router.post("/processing/runs/{ident}/cancel")
def stop(ident: UUID, actor: str = Depends(service_auth)):
    if not cancel(ident, actor):
        raise HTTPException(409, "Run is not cancellable")
    return {"state": "cancelled"}


@router.post("/processing/runs/{ident}/retry", status_code=202)
def retry(ident: UUID, actor: str = Depends(service_auth)):
    with connect() as db:
        row = db.execute("SELECT * FROM ml_processing.runs WHERE id=%s", (ident,)).fetchone()
    if not row or row["state"] not in {"blocked", "failed", "cancelled"}:
        raise HTTPException(409, "Terminal failed run required")
    try:
        new = submit(row["request"]["job"], row["request"]["manifest_name"], actor)
        with connect() as db:
            event(db, new, "retried", {"previous_run": str(ident), "actor": actor})
        return {"run_id": str(new)}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
