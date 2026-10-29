from __future__ import annotations

from .contracts import Receipt
from .db import register_receipt


def discover_receipts(store, limit: int | None = None) -> dict:
    keys = store.receipt_keys()
    if limit:
        keys = keys[:limit]
    shard_prefix = "catalog/shards/"
    shards = []
    for shard_key in store.list_keys(shard_prefix):
        try:
            shards.append((shard_key, store.read_json(shard_key)))
        except Exception:
            continue
    registered = 0
    duplicates = 0
    rejected = []
    for key in keys:
        try:
            receipt = Receipt.from_payload(key, store.read_json(key))
            provenance = {"receipt_key": key, "discovery": "reconciliation"}
            links = []
            for shard_key, shard in shards:
                if shard.get("item_identity") == receipt.item_identity and shard.get("item_key", "").endswith(f"/{receipt.item_identity}.json"):
                    links.append({**shard, "shard_id": shard_key.split("/")[2] if len(shard_key.split("/")) > 2 else shard_key})
            _, created = register_receipt(receipt, provenance, links)
            registered += int(created)
            duplicates += int(not created)
        except Exception as exc:
            rejected.append({"receipt_key": key, "reason": str(exc)})
    return {"scanned": len(keys), "registered": registered, "duplicates": duplicates, "rejected": rejected}
