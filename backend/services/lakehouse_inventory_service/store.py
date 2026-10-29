from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path
from urllib.parse import unquote, urlparse

from services.acquisition.storage import s3_client


def safe_key(key: str) -> str:
    if not key or key.startswith("/") or ".." in Path(key).parts:
        raise ValueError("Unsafe lakehouse key")
    return key


class LakehouseStore:
    def __init__(self, uri: str):
        parsed = urlparse(uri)
        self.scheme = parsed.scheme
        if self.scheme == "file":
            path = unquote(parsed.path)
            if os.name == "nt" and len(path) > 2 and path[0] == "/" and path[2] == ":":
                path = path[1:]
            elif os.name == "nt" and (path.startswith("/./") or path.startswith("/../")):
                path = str(Path.cwd() / path.lstrip("/"))
            self.root = Path(path).resolve()
        elif self.scheme == "s3":
            self.bucket = parsed.netloc
            self.prefix = parsed.path.strip("/")
            self.s3 = s3_client()
        else:
            raise ValueError("Lakehouse URI must use file:// or s3://")

    def _location(self, key: str):
        key = safe_key(key)
        if self.scheme == "file":
            return self.root / key
        return "/".join(filter(None, [self.prefix, key]))

    def list_keys(self, prefix: str) -> list[str]:
        safe_key(prefix)
        if self.scheme == "file":
            base = self.root / prefix
            if not base.exists():
                return []
            return [p.relative_to(self.root).as_posix() for p in base.rglob("*") if p.is_file()]
        paginator = self.s3.get_paginator("list_objects_v2")
        full = "/".join(filter(None, [self.prefix, prefix]))
        keys = []
        for page in paginator.paginate(Bucket=self.bucket, Prefix=full):
            keys.extend(obj["Key"][len(self.prefix) + 1:] if self.prefix else obj["Key"]
                        for obj in page.get("Contents", []))
        return keys

    def read_json(self, key: str) -> dict:
        location = self._location(key)
        if self.scheme == "file":
            return json.loads(location.read_text(encoding="utf-8"))
        body = self.s3.get_object(Bucket=self.bucket, Key=location)["Body"].read()
        return json.loads(body)

    def materialize(self, key: str, destination: Path) -> None:
        location = self._location(key)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if self.scheme == "file":
            resolved = location.resolve()
            if self.root.resolve() not in resolved.parents:
                raise ValueError("Raw key escapes the configured lakehouse root")
            shutil.copyfile(resolved, destination)
            return
        response = self.s3.get_object(Bucket=self.bucket, Key=location)
        with destination.open("wb") as handle:
            while chunk := response["Body"].read(8 * 1024 * 1024):
                handle.write(chunk)

    def receipt_keys(self) -> list[str]:
        return [key for key in self.list_keys("catalog/receipts") if key.endswith(".json")]
