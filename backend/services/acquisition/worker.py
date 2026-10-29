from __future__ import annotations

import hashlib
import json
import logging
import tempfile
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from .adapters import discover
from .contracts import fingerprint
from .storage import Store, materialize_asset

LOG = logging.getLogger(__name__)


def sanitize(value):
    """Remove bearer/signed query material recursively, retaining useful provider metadata."""
    if isinstance(value, dict):
        return {k: ("[REDACTED]" if k.lower() in {"token", "authorization", "password", "api_key"}
                    else sanitize(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [sanitize(v) for v in value]
    if isinstance(value, str) and value.startswith("https://"):
        parts = urlsplit(value)
        return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
    return value


def _asset_allowed(name: str, asset: dict, policy: dict) -> bool:
    roles = set(asset.get("roles") or [])
    if roles & {"thumbnail", "overview", "visual", "documentation"}:
        return False
    if name.lower() in {v.lower() for v in policy.get("include", [])}:
        return True
    return bool(policy.get("allow_additional_science")) and (not roles or bool(roles & {"data", "quality", "metadata"}))


def execute_shard(shard: dict, registry: dict, store: Store, manifests: dict | None = None,
                  archive: bool = True) -> dict:
    LOG.info("acquisition_shard_started shard_id=%s source=%s archive=%s", shard.get("shard_id"), shard.get("source"), archive)
    context: dict[str, str] = {}
    try:
        return _execute_shard(shard, registry, store, context, manifests, archive)
    except Exception as exc:
        detail = " ".join(f"{key}={value}" for key, value in context.items())
        raise RuntimeError(f"source={shard['source']} shard={shard['shard_id']} {detail}: {exc}") from exc


def _execute_shard(shard: dict, registry: dict, store: Store, context: dict,
                   manifests: dict | None, archive: bool) -> dict:
    source = shard.get("source_config", registry["sources"][shard["source"]])
    registry = {**registry, "sources": {**registry["sources"], shard["source"]: source}}
    stats = {"shard_id": shard["shard_id"], "source": shard["source"], "items": 0,
             "new_items": 0, "assets": 0, "bytes": 0, "status": "running"}
    seen: set[str] = set()
    for item in discover(shard, registry, manifests):
        context["item"] = str(item.get("id", "missing"))
        identity = fingerprint([shard["source"], item.get("collection"), item.get("id"),
                                item.get("properties", {}).get("version"),
                                item.get("properties", {}).get("s2:processing_baseline")])
        if not item.get("id") or identity in seen:
            continue
        seen.add(identity)
        stats["items"] += 1
        item_key = f'catalog/items/{shard["source"]}/{identity}.json'
        raw_item = {**sanitize(item), "maati:source": shard["source"]}
        if not store.exists(item_key):
            store.put_json_once(item_key, raw_item)
            stats["new_items"] += 1
        # Link the item to the shard even when already discovered by another area or month.
        store.put_json_once(f'catalog/shards/{shard["shard_id"]}/{identity}.json',
                            {"item_key": item_key, "item_identity": identity,
                             "area_id": shard["area_id"], "boundary_version": shard["boundary_version"],
                             "query_bbox": shard["bbox"], "query_start": shard["start"],
                             "query_end": shard["end"]})
        if not archive:
            continue
        for name, asset in item.get("assets", {}).items():
            if not _asset_allowed(name, asset, source.get("policy", {"allow_additional_science": True})):
                continue
            context["asset"] = name
            stable_href = sanitize(asset.get("href", ""))
            asset_identity = fingerprint([identity, name, stable_href, asset.get("retrieve")])
            suffix = Path(urlsplit(asset.get("href", "")).path).suffix[:10] or ".bin"
            receipt_key = f'catalog/receipts/{shard["source"]}/{identity}/{asset_identity}.json'
            if store.exists(receipt_key):
                receipt = store.read_json(receipt_key)
                if not store.exists(receipt["raw_key"]):
                    raise RuntimeError("Committed receipt without raw asset")
            else:
                with tempfile.TemporaryDirectory(prefix="maati-acq-") as tmp:
                    local = Path(tmp) / "asset"
                    digest, length = materialize_asset(asset, local, source.get("auth"))
                    expected = asset.get("_manifest", {})
                    if expected.get("sha256") and expected["sha256"].lower() != digest.lower():
                        raise RuntimeError(f"checksum_mismatch expected={expected['sha256']} actual={digest}")
                    if expected.get("size_bytes") is not None and int(expected["size_bytes"]) != length:
                        raise RuntimeError(f"size_mismatch expected={expected['size_bytes']} actual={length}")
                    raw_key = f'raw/{shard["source"]}/{identity}/{digest}{suffix}'
                    uri = store.write_once(raw_key, local, digest, asset.get("type") or "application/octet-stream")
                receipt = {"asset": name, "uri": uri, "raw_key": raw_key, "bytes": length,
                           "sha256": digest, "media_type": asset.get("type"),
                           "roles": asset.get("roles"), "source_item": identity,
                           "verified_size": asset.get("_manifest", {}).get("size_bytes"),
                           "verified_sha256": asset.get("_manifest", {}).get("sha256")}
                store.put_json_once(receipt_key, receipt)
                stats["bytes"] += length
                stats["assets"] += 1
        LOG.info("item_complete source=%s item=%s", shard["source"], identity)
        context.clear()
    stats["status"] = "succeeded"
    LOG.info("acquisition_shard_completed shard_id=%s source=%s items=%d assets=%d bytes=%d", shard["shard_id"], shard["source"], stats["items"], stats["assets"], stats["bytes"])
    return stats
