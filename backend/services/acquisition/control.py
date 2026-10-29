from __future__ import annotations

import json
import uuid

from shared.config.settings import settings

from .contracts import Job, fingerprint, iter_plan


def _connect():
    try:
        import psycopg
    except ImportError as exc:
        raise RuntimeError("Install package dependencies for PostgreSQL control plane") from exc
    return psycopg.connect(settings.acquisition_database_url)


def submit(job: Job, registry: dict, actor: str):
    request = job.asdict()
    count = sum(1 for _ in iter_plan(job, registry))
    if not count:
        raise ValueError("No source coverage in this window; no job created")
    job_hash = fingerprint([request, fingerprint(registry)])
    job_id = uuid.uuid4()
    with _connect() as db:
        with db.cursor() as cur:
            cur.execute("""INSERT INTO ml_acquisition.jobs(job_id, request_hash, request, created_by, total_shards)
                           VALUES(%s,%s,%s::jsonb,%s,%s)
                           ON CONFLICT(request_hash) DO NOTHING RETURNING job_id""",
                        (job_id, job_hash, json.dumps(request), actor, count))
            row = cur.fetchone()
            if not row:
                cur.execute("SELECT job_id FROM ml_acquisition.jobs WHERE request_hash=%s", (job_hash,))
                return str(cur.fetchone()[0]), False, count
            # Namespace logical shard IDs by request so overlapping jobs share raw data but not control rows.
            batch = []
            for shard in iter_plan(job, registry):
                shard["shard_id"] = fingerprint([job_hash, shard["shard_id"]])[:32]
                batch.append((shard["shard_id"], job_id, json.dumps(shard)))
                if len(batch) >= 500:
                    cur.executemany("""INSERT INTO ml_acquisition.shards(shard_id,job_id,spec)
                                       VALUES(%s,%s,%s::jsonb)""", batch)
                    batch.clear()
            if batch:
                cur.executemany("""INSERT INTO ml_acquisition.shards(shard_id,job_id,spec)
                                   VALUES(%s,%s,%s::jsonb)""", batch)
            cur.execute("INSERT INTO ml_acquisition.events(job_id,event_type,message) VALUES(%s,'submitted',%s)",
                        (job_id, f"{count} shards"))
    return str(job_id), True, count


def claim(worker_id: str, lease_minutes: int = 90, source_limit: int = 2):
    with _connect() as db:
        with db.cursor() as cur:
            # Serialize the short claim transaction so aggregate per-source caps are exact.
            cur.execute("SELECT pg_advisory_xact_lock(721177)")
            cur.execute("""SELECT s.shard_id,s.job_id,s.spec,j.request
                           FROM ml_acquisition.shards s JOIN ml_acquisition.jobs j USING(job_id)
                           WHERE j.status NOT IN ('cancelled','failed','succeeded')
                             AND (s.state IN ('planned','retryable')
                                  OR (s.state='running' AND s.lease_until < now()))
                             AND s.attempts < 5
                             AND (SELECT count(*) FROM ml_acquisition.shards active
                                  WHERE active.spec->>'source'=s.spec->>'source'
                                    AND active.state='running' AND active.lease_until>=now()) < %s
                           ORDER BY s.updated_at,s.shard_id LIMIT 1 FOR UPDATE OF s SKIP LOCKED""",
                        (source_limit,))
            row = cur.fetchone()
            if not row:
                return None
            shard_id, job_id, spec, request = row
            cur.execute("""UPDATE ml_acquisition.shards SET state='running', attempts=attempts+1,
                           lease_owner=%s, lease_until=now()+(%s * interval '1 minute'),
                           updated_at=now() WHERE shard_id=%s""", (worker_id, lease_minutes, shard_id))
            cur.execute("UPDATE ml_acquisition.jobs SET status='running',updated_at=now() WHERE job_id=%s", (job_id,))
            return {"shard_id": shard_id, "job_id": str(job_id), "spec": spec, "request": request}


def finish(claimed: dict, worker_id: str, result: dict | None = None, error: Exception | None = None):
    with _connect() as db:
        with db.cursor() as cur:
            cur.execute("SELECT attempts FROM ml_acquisition.shards WHERE shard_id=%s AND lease_owner=%s AND state='running' FOR UPDATE",
                        (claimed["shard_id"], worker_id))
            row = cur.fetchone()
            if not row:
                raise RuntimeError("Worker lost shard lease; refusing stale commit")
            state = "succeeded" if not error else ("retryable" if row[0] < 5 else "failed")
            cur.execute("""UPDATE ml_acquisition.shards SET state=%s, lease_owner=NULL,lease_until=NULL,
                           item_count=%s,asset_count=%s,byte_count=%s,error_class=%s,error_message=%s,
                           updated_at=now() WHERE shard_id=%s""",
                        (state, (result or {}).get("items", 0), (result or {}).get("assets", 0),
                         (result or {}).get("bytes", 0), type(error).__name__ if error else None,
                         str(error)[:2000] if error else None, claimed["shard_id"]))
            cur.execute("""INSERT INTO ml_acquisition.events(job_id,shard_id,event_type,message,payload)
                           VALUES(%s,%s,%s,%s,%s::jsonb)""",
                        (claimed["job_id"], claimed["shard_id"], state,
                         str(error)[:1000] if error else "completed", json.dumps(result or {})))
            cur.execute("""UPDATE ml_acquisition.jobs j SET
                           actual_bytes=(SELECT coalesce(sum(byte_count),0) FROM ml_acquisition.shards WHERE job_id=j.job_id),
                           status=CASE
                             WHEN j.status='cancelled' THEN 'cancelled'
                             WHEN EXISTS(SELECT 1 FROM ml_acquisition.shards WHERE job_id=j.job_id AND state IN ('planned','running','retryable')) THEN 'running'
                             WHEN EXISTS(SELECT 1 FROM ml_acquisition.shards WHERE job_id=j.job_id AND state='failed') THEN 'partial'
                           ELSE 'succeeded' END, updated_at=now() WHERE job_id=%s""", (claimed["job_id"],))


def heartbeat(shard_id: str, worker_id: str, lease_minutes: int = 90):
    with _connect() as db:
        with db.cursor() as cur:
            cur.execute("""UPDATE ml_acquisition.shards SET lease_until=now()+(%s * interval '1 minute')
                           WHERE shard_id=%s AND lease_owner=%s AND state='running' RETURNING shard_id""",
                        (lease_minutes, shard_id, worker_id))
            if not cur.fetchone():
                raise RuntimeError("Worker lease lost")


def status(job_id: str, event_limit: int = 100):
    import uuid as _uuid
    ident = _uuid.UUID(job_id)
    with _connect() as db:
        with db.cursor() as cur:
            cur.execute("SELECT status,total_shards,actual_bytes,created_at,updated_at,request FROM ml_acquisition.jobs WHERE job_id=%s", (ident,))
            row = cur.fetchone()
            if not row:
                raise KeyError(job_id)
            cur.execute("SELECT state,count(*),sum(byte_count) FROM ml_acquisition.shards WHERE job_id=%s GROUP BY state", (ident,))
            states = {r[0]: {"count": r[1], "bytes": int(r[2] or 0)} for r in cur.fetchall()}
            cur.execute("""SELECT event_type,shard_id,message,created_at FROM ml_acquisition.events
                           WHERE job_id=%s ORDER BY event_id DESC LIMIT %s""", (ident, event_limit))
            events = [{"type": a, "shard_id": b, "message": c, "at": d.isoformat()}
                      for a,b,c,d in cur.fetchall()]
    return {"job_id": job_id, "status": row[0], "total_shards": row[1],
            "actual_bytes": int(row[2] or 0), "created_at": row[3].isoformat(),
            "updated_at": row[4].isoformat(), "request": row[5], "states": states, "events": events}


def report(job_id: str, failures_only: bool = False):
    """Return an operationally useful, serializable job evidence report."""
    ident = uuid.UUID(job_id)
    with _connect() as db:
        with db.cursor() as cur:
            cur.execute("""SELECT status,total_shards,actual_bytes,created_at,updated_at,request
                           FROM ml_acquisition.jobs WHERE job_id=%s""", (ident,))
            job = cur.fetchone()
            if not job:
                raise KeyError(job_id)
            cur.execute("""SELECT state,count(*),coalesce(sum(item_count),0),coalesce(sum(asset_count),0),
                                  coalesce(sum(byte_count),0)
                           FROM ml_acquisition.shards WHERE job_id=%s GROUP BY state ORDER BY state""", (ident,))
            states = {row[0]: {"shards": row[1], "items": int(row[2] or 0), "assets": int(row[3] or 0), "bytes": int(row[4] or 0)}
                      for row in cur.fetchall()}
            cur.execute("""SELECT shard_id,state,attempts,error_class,error_message,updated_at,spec
                           FROM ml_acquisition.shards WHERE job_id=%s
                             AND (%s=false OR state IN ('failed','retryable'))
                           ORDER BY updated_at DESC, shard_id""", (ident, failures_only))
            failures = [{"shard_id": row[0], "state": row[1], "attempts": row[2],
                         "error_class": row[3], "error_message": row[4],
                         "updated_at": row[5].isoformat(), "spec": row[6]}
                        for row in cur.fetchall()]
    total_shards = int(job[1] or 0)
    succeeded = int(states.get("succeeded", {}).get("shards", 0))
    failed = int(states.get("failed", {}).get("shards", 0))
    retryable = int(states.get("retryable", {}).get("shards", 0))
    cancelled = int(states.get("cancelled", {}).get("shards", 0))
    completed_shards = succeeded + failed + cancelled
    progress_percent = round((completed_shards / total_shards) * 100, 1) if total_shards else 0.0
    return {"job_id": job_id, "status": job[0], "total_shards": total_shards,
            "actual_bytes": int(job[2] or 0), "created_at": job[3].isoformat(),
            "updated_at": job[4].isoformat(), "request": job[5],
            "states": states, "failures": failures,
            "progress": {"percent": progress_percent, "completed_shards": completed_shards,
                         "succeeded_shards": succeeded, "running_shards": int(states.get("running", {}).get("shards", 0)),
                         "planned_shards": int(states.get("planned", {}).get("shards", 0)),
                         "retryable_shards": retryable, "failed_shards": failed,
                         "cancelled_shards": cancelled}}


def persist_final_report(job_id: str, storage_uri: str):
    """Write an immutable evidence snapshot after a terminal job state."""
    evidence = report(job_id)
    if evidence["status"] not in {"succeeded", "partial", "failed", "cancelled"}:
        return None
    from .storage import Store
    key = f"reports/acquisition/{job_id}/summary-{fingerprint(evidence)[:16]}.json"
    return Store(storage_uri).put_json_once(key, evidence)


def list_jobs(limit: int = 50, offset: int = 0):
    with _connect() as db:
        with db.cursor() as cur:
            cur.execute("""SELECT job_id,status,total_shards,actual_bytes,created_at,updated_at,request
                           FROM ml_acquisition.jobs ORDER BY created_at DESC,job_id DESC LIMIT %s OFFSET %s""",
                        (min(max(limit, 1), 200), max(offset, 0)))
            rows = cur.fetchall()
    return [{"job_id": str(r[0]), "status": r[1], "total_shards": r[2], "actual_bytes": int(r[3] or 0),
             "created_at": r[4].isoformat(), "updated_at": r[5].isoformat(), "request": r[6]}
            for r in rows]


def list_shards(job_id: str, limit: int = 100, offset: int = 0, state: str | None = None):
    if state is not None and state not in {"planned", "running", "retryable", "failed", "succeeded", "cancelled"}:
        raise ValueError("Unknown shard state")
    with _connect() as db:
        with db.cursor() as cur:
            cur.execute("""SELECT shard_id,state,attempts,item_count,asset_count,byte_count,
                                  error_class,error_message,updated_at,spec
                           FROM ml_acquisition.shards WHERE job_id=%s
                             AND (%s::text IS NULL OR state=%s)
                           ORDER BY updated_at DESC,shard_id LIMIT %s OFFSET %s""",
                        (uuid.UUID(job_id), state, state, min(max(limit, 1), 500), max(offset, 0)))
            rows = cur.fetchall()
    return [{"shard_id": r[0], "state": r[1], "attempts": r[2], "items": r[3],
             "assets": r[4], "bytes": r[5], "error_class": r[6], "error_message": r[7],
             "updated_at": r[8].isoformat(), "spec": r[9]} for r in rows]


def retry_failed(job_id: str, actor: str):
    ident = uuid.UUID(job_id)
    with _connect() as db:
        with db.cursor() as cur:
            cur.execute("SELECT status FROM ml_acquisition.jobs WHERE job_id=%s FOR UPDATE", (ident,))
            row = cur.fetchone()
            if not row or row[0] not in ("partial", "failed"):
                raise ValueError("Only partial or failed jobs can be retried")
            cur.execute("""UPDATE ml_acquisition.shards SET state='planned',attempts=0,
                           error_class=NULL,error_message=NULL,updated_at=now()
                           WHERE job_id=%s AND state='failed' RETURNING shard_id""", (ident,))
            count = len(cur.fetchall())
            if not count:
                raise ValueError("No failed shards")
            cur.execute("UPDATE ml_acquisition.jobs SET status='planned',updated_at=now() WHERE job_id=%s", (ident,))
            cur.execute("INSERT INTO ml_acquisition.events(job_id,event_type,message) VALUES(%s,'retry_requested',%s)",
                        (ident, f"{actor}: {count} shards"))
    return count


def cancel(job_id: str, actor: str):
    with _connect() as db:
        with db.cursor() as cur:
            cur.execute("UPDATE ml_acquisition.jobs SET status='cancelled',updated_at=now() WHERE job_id=%s AND status IN ('planned','running','partial') RETURNING job_id", (uuid.UUID(job_id),))
            if not cur.fetchone():
                raise ValueError("Job is not cancellable")
            cur.execute("""UPDATE ml_acquisition.shards
                           SET state='cancelled', lease_owner=NULL, lease_until=NULL, updated_at=now()
                           WHERE job_id=%s AND state IN ('planned','retryable','running')""",
                        (uuid.UUID(job_id),))
            cur.execute("INSERT INTO ml_acquisition.events(job_id,event_type,message) VALUES(%s,'cancelled',%s)", (uuid.UUID(job_id), actor))
