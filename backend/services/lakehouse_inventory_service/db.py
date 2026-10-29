from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from shared.config.settings import settings


def connect(*, row_factory=None):
    try:
        import psycopg
    except ImportError as exc:
        raise RuntimeError("Install psycopg[binary] for inventory database operations") from exc
    connection_args = {}
    if row_factory is not None:
        connection_args["row_factory"] = row_factory
    return psycopg.connect(settings.inventory_database_url, **connection_args)


def register_receipt(receipt, provenance: dict, area_links: list[dict]) -> tuple[str, bool]:
    asset_id = uuid.uuid4()
    task_id = uuid.uuid4()
    with connect() as db, db.cursor() as cur:
        cur.execute("""INSERT INTO ml_inventory.assets
          (asset_id,source_key,item_identity,asset_identity,asset_name,receipt_key,raw_key,raw_uri,bytes,sha256,media_type,state,provenance)
          VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'registered',%s::jsonb)
          ON CONFLICT (receipt_key) DO NOTHING RETURNING asset_id""",
                    (asset_id, receipt.source_key, receipt.item_identity, receipt.asset_identity,
                     receipt.asset_name, receipt.receipt_key, receipt.raw_key, receipt.raw_uri,
                     receipt.bytes, receipt.sha256, receipt.media_type, json.dumps(provenance)))
        row = cur.fetchone()
        if not row:
            cur.execute("SELECT asset_id FROM ml_inventory.assets WHERE receipt_key=%s", (receipt.receipt_key,))
            return str(cur.fetchone()[0]), False
        cur.execute("""INSERT INTO ml_inventory.tasks(task_id,asset_id,state)
                       VALUES(%s,%s,'pending') ON CONFLICT(asset_id,kind) DO NOTHING""", (task_id, asset_id))
        for link in area_links:
            cur.execute("""INSERT INTO ml_inventory.area_links(asset_id,shard_id,area_id,boundary_version,query_start,query_end,query_bbox)
                         VALUES(%s,%s,%s,%s,%s,%s,%s::jsonb) ON CONFLICT DO NOTHING""",
                        (asset_id, link.get("shard_id", "unknown"), link.get("area_id"),
                         link.get("boundary_version"), link.get("query_start"), link.get("query_end"),
                         json.dumps(link.get("query_bbox"))))
        cur.execute("INSERT INTO ml_inventory.events(asset_id,event_type,message,payload) VALUES(%s,'registered',%s,%s::jsonb)",
                    (asset_id, receipt.receipt_key, json.dumps(provenance)))
    return str(asset_id), True


def claim_task(worker_id: str, lease_minutes: int = 30, max_attempts: int = 5):
    with connect() as db, db.cursor() as cur:
        cur.execute("""SELECT task_id,asset_id,fencing_token,attempts
          FROM ml_inventory.tasks
          WHERE (state IN ('pending','retryable') AND next_attempt_at<=now())
             OR (state='running' AND lease_until<now())
          ORDER BY updated_at,task_id LIMIT 1 FOR UPDATE SKIP LOCKED""")
        row = cur.fetchone()
        if not row:
            return None
        task_id, asset_id, token, attempts = row
        if attempts >= max_attempts:
            cur.execute("UPDATE ml_inventory.tasks SET state='failed',last_error='retry limit exhausted',updated_at=now() WHERE task_id=%s", (task_id,))
            return None
        token += 1
        cur.execute("""UPDATE ml_inventory.tasks SET state='running',attempts=attempts+1,lease_owner=%s,
          lease_until=now()+(%s * interval '1 minute'),fencing_token=%s,updated_at=now()
          WHERE task_id=%s""", (worker_id, lease_minutes, token, task_id))
        cur.execute("UPDATE ml_inventory.assets SET state='validating' WHERE asset_id=%s", (asset_id,))
        cur.execute("SELECT raw_key,bytes,sha256,media_type,receipt_key FROM ml_inventory.assets WHERE asset_id=%s", (asset_id,))
        asset = cur.fetchone()
    return {"task_id": str(task_id), "asset_id": str(asset_id), "fencing_token": token,
            "raw_key": asset[0], "expected_bytes": asset[1], "expected_sha256": asset[2],
            "media_type": asset[3], "receipt_key": asset[4]}


def finish_task(claim: dict, worker_id: str, result: dict):
    with connect() as db, db.cursor() as cur:
        cur.execute("""SELECT state FROM ml_inventory.tasks WHERE task_id=%s AND lease_owner=%s
                      AND state='running' AND fencing_token=%s FOR UPDATE""",
                    (claim["task_id"], worker_id, claim["fencing_token"]))
        if not cur.fetchone():
            raise RuntimeError("Worker lease lost; refusing stale validation commit")
        validation_id = uuid.uuid4()
        outcome = result["result"]
        task_state = "succeeded" if outcome in {"verified", "blocked", "quarantined"} else "retryable"
        if result.get("permanent"):
            task_state = "failed"
        cur.execute("""INSERT INTO ml_inventory.validations
          (validation_id,asset_id,task_id,fencing_token,policy_version,result,reason,observed_bytes,observed_sha256,format,metadata)
          VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)""",
                    (validation_id, claim["asset_id"], claim["task_id"], claim["fencing_token"],
                     settings.inventory_policy_version, outcome, result.get("reason"), result.get("bytes"),
                     result.get("sha256"), result.get("format"), json.dumps(result.get("metadata", {}))))
        cur.execute("""UPDATE ml_inventory.assets SET state=%s,format=%s,metadata=%s::jsonb,
          current_validation_id=%s,validated_at=now() WHERE asset_id=%s""",
                    (outcome, result.get("format"), json.dumps(result.get("metadata", {})), validation_id, claim["asset_id"]))
        cur.execute("""UPDATE ml_inventory.tasks SET state=%s,lease_owner=NULL,lease_until=NULL,last_error=%s,updated_at=now()
                      WHERE task_id=%s""", (task_state, result.get("reason"), claim["task_id"]))
        cur.execute("INSERT INTO ml_inventory.events(asset_id,task_id,event_type,message,payload) VALUES(%s,%s,%s,%s,%s::jsonb)",
                    (claim["asset_id"], claim["task_id"], outcome, result.get("reason"), json.dumps(result)))


def list_assets(limit: int = 100, state: str | None = None):
    with connect() as db, db.cursor() as cur:
        cur.execute("""SELECT asset_id,source_key,item_identity,asset_name,state,format,bytes,sha256,metadata,provenance,registered_at,validated_at
          FROM ml_inventory.assets WHERE (%s::text IS NULL OR state=%s)
          ORDER BY registered_at DESC LIMIT %s""", (state, state, min(max(limit, 1), 500)))
        rows = cur.fetchall()
    return [{"asset_id": str(r[0]), "source_key": r[1], "item_identity": r[2], "asset_name": r[3],
             "state": r[4], "format": r[5], "bytes": r[6], "sha256": r[7], "metadata": r[8],
             "provenance": r[9], "registered_at": r[10].isoformat(),
             "validated_at": r[11].isoformat() if r[11] else None} for r in rows]


def export_manifest(limit: int = 10000):
    with connect() as db, db.cursor() as cur:
        cur.execute("""SELECT asset_id,source_key,item_identity,asset_name,raw_key,raw_uri,bytes,sha256,format,metadata,provenance
          FROM ml_inventory.assets WHERE state='verified' ORDER BY source_key,item_identity,asset_name LIMIT %s""", (limit,))
        rows = cur.fetchall()
    return [{"asset_id": str(r[0]), "source_key": r[1], "item_identity": r[2], "asset_name": r[3],
             "raw_key": r[4], "raw_uri": r[5], "bytes": r[6], "sha256": r[7], "format": r[8],
             "metadata": r[9], "provenance": r[10]} for r in rows]
