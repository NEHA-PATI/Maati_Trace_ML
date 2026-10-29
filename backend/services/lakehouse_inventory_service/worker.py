from __future__ import annotations

import tempfile
import uuid
from pathlib import Path

from shared.config.settings import settings

from .contracts import sha256_stream
from .db import claim_task, finish_task
from .formats import FormatInspectionError, inspect_path
from .store import LakehouseStore


def validate_claim(claim: dict, store: LakehouseStore) -> dict:
    with tempfile.TemporaryDirectory(prefix="maati-validate-") as tmp:
        suffix = Path(claim["raw_key"]).suffix.lower()
        path = Path(tmp) / f"asset{suffix}"
        store.materialize(claim["raw_key"], path)
        with path.open("rb") as stream:
            actual_bytes, actual_sha256 = sha256_stream(stream)
        if actual_bytes != claim["expected_bytes"] or actual_sha256 != claim["expected_sha256"]:
            return {"result": "quarantined", "reason": "receipt_checksum_or_size_mismatch",
                    "bytes": actual_bytes, "sha256": actual_sha256, "permanent": True}
        try:
            file_format, metadata = inspect_path(path, claim.get("media_type"))
        except FormatInspectionError as exc:
            return {"result": "blocked", "reason": str(exc), "bytes": actual_bytes,
                    "sha256": actual_sha256, "permanent": True}
        if metadata.get("inspection") in {"driver_unavailable", "extension_only"}:
            return {"result": "blocked", "reason": "unsupported_format_inspection",
                    "bytes": actual_bytes, "sha256": actual_sha256, "format": file_format,
                    "metadata": metadata, "permanent": True}
        return {"result": "verified", "reason": None, "bytes": actual_bytes,
                "sha256": actual_sha256, "format": file_format, "metadata": metadata}


def run_once(worker_id: str | None = None) -> dict | None:
    worker_id = worker_id or f"inventory-{uuid.uuid4()}"
    claim = claim_task(worker_id)
    if not claim:
        return None
    try:
        result = validate_claim(claim, LakehouseStore(settings.inventory_storage_uri))
    except Exception as exc:
        result = {"result": "failed", "reason": str(exc)[:2000], "permanent": False}
    finish_task(claim, worker_id, result)
    return {"task_id": claim["task_id"], **result}
