from __future__ import annotations

import logging
import hmac
from collections import Counter

from fastapi import APIRouter, Depends, Header, HTTPException, Request

from .boundaries import list_boundaries, normalize_request, resolve_boundary
from .cli import _boundary_path, _manifest, _registry_path, validate_manifests
from .contracts import Job, iter_plan, load_registry
from .control import cancel, list_jobs, list_shards, report, retry_failed, status, submit
from shared.config.settings import settings

LOG = logging.getLogger(__name__)
router = APIRouter(prefix="/v1/historical-acquisition", tags=["historical-acquisition"])


def service_auth(
    service_key: str | None = Header(default=None, alias="X-ML-Service-Key"),
    actor_id: str | None = Header(default=None, alias="X-ML-Actor-ID"),
    actor_role: str | None = Header(default=None, alias="X-ML-Actor-Role"),
) -> str:
    """Authenticate only the Backend 1 service and preserve its admin context."""
    configured = [
        value
        for value in (
            settings.ml_service_key,
            settings.ml_service_key_current,
            settings.ml_service_key_previous,
        )
        if value
    ]
    if not configured:
        raise HTTPException(503, "ML service authentication is not configured")
    if not service_key or not any(hmac.compare_digest(service_key, value) for value in configured):
        raise HTTPException(401, "Invalid ML service credentials")
    if actor_role != "admin" or not actor_id:
        raise HTTPException(403, "An authorized admin actor is required")
    return actor_id


@router.get("/sources")
def sources(actor: str = Depends(service_auth)):
    LOG.info("acquisition_sources_list actor=%s", actor)
    registry = load_registry(_registry_path())
    return {"sources": [{"key": key, "adapter": value["adapter"],
                         "earliest": value.get("earliest"), "latest": value.get("latest"),
                         "static": value.get("static", False),
                         "requires_manifest": value.get("mode") == "manifest_required"}
                        for key, value in registry["sources"].items()]}


@router.get("/configuration")
def configuration(actor: str = Depends(service_auth)):
    """Expose safe operational configuration for the admin console, never secrets."""
    registry = load_registry(_registry_path())
    manifests = _manifest()
    return {
        "storage_mode": settings.maati_acq_storage_mode,
        "storage_uri": settings.acquisition_storage_uri,
        "boundaries_source": settings.maati_acq_boundaries,
        "registry_path": settings.maati_acq_registry,
        "manifest_configured": bool(settings.maati_acq_manifest),
        "manifests": {
            key: {"required": value.get("mode") == "manifest_required",
                  "records": len(manifests.get(key) or [])}
            for key, value in registry["sources"].items()
            if value.get("mode") == "manifest_required"
        },
    }


@router.get("/boundaries")
def boundaries(actor: str = Depends(service_auth)):
    return {"boundaries": list_boundaries(_boundary_path())}


@router.get("/boundaries/{district}")
def boundary(district: str, actor: str = Depends(service_auth)):
    try:
        return resolve_boundary(district, _boundary_path())
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/plan")
async def preview(request: Request, actor: str = Depends(service_auth)):
    try:
        job = Job.from_dict(normalize_request(await request.json(), _boundary_path()))
        registry = load_registry(_registry_path())
        counts = Counter(s["source"] for s in iter_plan(job, registry))
        return {"shards": sum(counts.values()), "by_source": dict(counts),
                "request": job.asdict(), "bytes_estimate": None,
                "note": "Bytes require catalog metadata and HEAD/manifest validation"}
    except (ValueError, KeyError) as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/jobs", status_code=202)
async def create_job(request: Request, actor: str = Depends(service_auth)):
    try:
        job = Job.from_dict(normalize_request(await request.json(), _boundary_path()))
        registry = load_registry(_registry_path())
        validate_manifests(job, registry)
        id_, created, count = submit(job, registry, actor)
        return {"job_id": id_, "created": created, "shards": count}
    except (ValueError, KeyError) as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/jobs/{job_id}")
def get_job(job_id: str, actor: str = Depends(service_auth)):
    try:
        return status(job_id)
    except (KeyError, ValueError) as exc:
        raise HTTPException(404, "Job not found") from exc


@router.get("/jobs")
def get_jobs(limit: int = 50, offset: int = 0, actor: str = Depends(service_auth)):
    return {"jobs": list_jobs(limit, offset)}


@router.get("/jobs/{job_id}/shards")
def get_shards(job_id: str, limit: int = 100, offset: int = 0, state: str | None = None,
               actor: str = Depends(service_auth)):
    try:
        return {"shards": list_shards(job_id, limit, offset, state)}
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/jobs/{job_id}/report")
def get_report(job_id: str, failures_only: bool = False, actor: str = Depends(service_auth)):
    try:
        return report(job_id, failures_only)
    except (KeyError, ValueError) as exc:
        raise HTTPException(404, "Job not found") from exc


@router.post("/jobs/{job_id}/retry")
def retry_job(job_id: str, actor: str = Depends(service_auth)):
    try:
        return {"requeued_shards": retry_failed(job_id, actor)}
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/jobs/{job_id}/cancel")
def cancel_job(job_id: str, actor: str = Depends(service_auth)):
    try:
        cancel(job_id, actor)
        return {"status": "cancelled"}
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
