from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any


SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True)
class Receipt:
    source_key: str
    item_identity: str
    asset_identity: str
    asset_name: str
    receipt_key: str
    raw_key: str
    bytes: int
    sha256: str
    media_type: str | None
    raw_uri: str | None
    payload: dict[str, Any]

    @classmethod
    def from_payload(cls, key: str, payload: dict[str, Any]) -> "Receipt":
        parts = key.split("/")
        if len(parts) < 5 or parts[0:2] != ["catalog", "receipts"]:
            raise ValueError("Receipt key must be catalog/receipts/<source>/<item>/<asset>.json")
        source_key, item_identity = parts[2], parts[3]
        asset_identity = parts[4].removesuffix(".json")
        asset_name = str(payload.get("asset") or "").strip()
        raw_key = str(payload.get("raw_key") or "").strip()
        digest = str(payload.get("sha256") or "").lower()
        size = payload.get("bytes")
        if not asset_name or not raw_key or not SHA256_RE.fullmatch(digest):
            raise ValueError("Receipt must contain asset, raw_key and a valid sha256")
        if not isinstance(size, int) or size < 1:
            raise ValueError("Receipt bytes must be a positive integer")
        if not raw_key.startswith("raw/") or ".." in raw_key.split("/"):
            raise ValueError("Receipt raw_key is outside the trusted raw prefix")
        return cls(source_key, item_identity, asset_identity, asset_name, key, raw_key,
                   size, digest, payload.get("media_type"), payload.get("uri"), payload)


def sha256_stream(stream, chunk_size: int = 8 * 1024 * 1024) -> tuple[int, str]:
    digest = hashlib.sha256()
    size = 0
    while chunk := stream.read(chunk_size):
        digest.update(chunk)
        size += len(chunk)
    return size, digest.hexdigest()
