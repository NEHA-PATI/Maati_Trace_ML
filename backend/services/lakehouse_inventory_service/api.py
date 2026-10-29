from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Header, HTTPException

from shared.config.settings import settings

from .db import export_manifest, list_assets
from .discovery import discover_receipts
from .store import LakehouseStore
from .worker import run_once

router = APIRouter(prefix="/v1/lakehouse-inventory", tags=["lakehouse-inventory"])


def service_auth(service_key: str | None = Header(default=None, alias="X-ML-Service-Key"),
                 actor_id: str | None = Header(default=None, alias="X-ML-Actor-ID"),
                 actor_role: str | None = Header(default=None, alias="X-ML-Actor-Role")) -> str:
    import hmac
    configured = [x for x in (settings.ml_service_key, settings.ml_service_key_current, settings.ml_service_key_previous) if x]
    if not configured or not service_key or not any(hmac.compare_digest(service_key, x) for x in configured):
        raise HTTPException(401, "Invalid ML service credentials")
    if not actor_id or actor_role != "admin":
        raise HTTPException(403, "An authorized admin actor is required")
    return actor_id


@router.get("/assets")
def assets(state: str | None = None, limit: int = 100, actor: str = Depends(service_auth)):
    return {"assets": list_assets(limit, state)}


@router.post("/reconcile")
def reconcile(limit: int | None = None, actor: str = Depends(service_auth)):
    return discover_receipts(LakehouseStore(settings.inventory_storage_uri), limit)


@router.post("/validate/once")
def validate_once(actor: str = Depends(service_auth)):
    result = run_once()
    return result or {"status": "idle"}


@router.get("/manifest")
def manifest(limit: int = 10000, actor: str = Depends(service_auth)):
    return {"assets": export_manifest(limit)}
