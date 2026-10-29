"""Export a repeatable-read Phase 2 handoff manifest.

The bridge supports both the supplied ml_lakehouse schema and the current
repository's ml_inventory schema. It is read-only and emits the contract used
by scientific_standardization_service.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from psycopg.rows import dict_row

from shared.config.settings import settings
from services.lakehouse_inventory_service.db import connect


def _table_exists(db, schema: str, table: str) -> bool:
    row = db.execute("""SELECT 1 FROM information_schema.tables
        WHERE table_schema=%s AND table_name=%s""", (schema, table)).fetchone()
    return bool(row)


def _current_inventory(db, root: str, source: str | None):
    rows = db.execute("""SELECT asset_id,source_key,item_identity,asset_name,raw_key,bytes,sha256,
        media_type,metadata,provenance,state FROM ml_inventory.assets
        WHERE state='verified' AND (%s::text IS NULL OR source_key=%s)
        ORDER BY source_key,item_identity,asset_name""", (source, source)).fetchall()
    for row in rows:
        yield {
            "id": str(row["asset_id"]), "source_key": row["source_key"],
            "item_identity": row["item_identity"], "asset_name": row["asset_name"],
            "storage_root": root, "raw_key": row["raw_key"],
            "expected_sha256": row["sha256"], "expected_bytes": row["bytes"],
            "state": "verified", "processor_ready": True,
            "native_metadata": row["metadata"] or {}, "provenance": row["provenance"] or {},
            "result": {"state": "verified", "actual_sha256": row["sha256"],
                       "actual_bytes": row["bytes"]},
        }


def _lakehouse_inventory(db, root: str, source: str | None, lakehouse_id: str | None,
                         include_static: bool):
    # These names are the actual package contract. The query is intentionally
    # separate from the compatibility path so schema drift fails loudly.
    rows = db.execute("""SELECT id,lakehouse_id,storage_root,source_key,item_identity,
        asset_name,raw_key,expected_sha256,expected_bytes,state,processor_ready,
        observed_start,observed_end,temporal_state,publication_at,publication_verified,
        policy_version,result,native_metadata,receipt
        FROM ml_lakehouse.assets
        WHERE state='verified' AND storage_root=%s
          AND (%s::text IS NULL OR source_key=%s)
          AND (%s::text IS NULL OR lakehouse_id=%s)
        ORDER BY id""", (root.rstrip("/"), source, source, lakehouse_id, lakehouse_id)).fetchall()
    for row in rows:
        if not include_static and row["observed_start"] is None and row["observed_end"] is None:
            continue
        result = row["result"] or {}
        result.setdefault("state", "verified")
        result.setdefault("actual_sha256", row["expected_sha256"])
        result.setdefault("actual_bytes", row["expected_bytes"])
        yield {**row, "id": str(row["id"]), "state": "verified", "result": result,
               "native_metadata": row["native_metadata"] or {}}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    parser.add_argument("--source")
    parser.add_argument("--lakehouse-id")
    parser.add_argument("--root", default=settings.inventory_storage_uri)
    parser.add_argument("--include-static", action="store_true")
    args = parser.parse_args()
    output = Path(args.output)
    if output.exists():
        raise SystemExit("Output already exists; choose a new snapshot filename")
    # The exporter uses named columns; the operational DB helpers retain their
    # tuple-row default for backwards compatibility.
    with connect(row_factory=dict_row) as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        if _table_exists(db, "ml_lakehouse", "assets"):
            rows = _lakehouse_inventory(db, args.root, args.source, args.lakehouse_id, args.include_static)
        elif _table_exists(db, "ml_inventory", "assets"):
            rows = _current_inventory(db, args.root, args.source)
        else:
            raise RuntimeError("No supported Phase 2 inventory schema found")
        output.parent.mkdir(parents=True, exist_ok=True)
        with output.open("x", encoding="utf-8") as stream:
            count = 0
            for row in rows:
                stream.write(json.dumps(row, default=str, sort_keys=True) + "\n")
                count += 1
    print(json.dumps({"output": str(output.resolve()), "records": count}))


if __name__ == "__main__":
    main()
