import json
import os
import threading
import time
import uuid
from pathlib import Path
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from .contracts import Job,digest
from .pipeline import execute
from .storage import file_hash,publish_s3
from shared.config.settings import settings

def connect():
    return psycopg.connect(os.environ.get("DATABASE_URL", settings.inventory_database_url), row_factory=dict_row)

def migrate():
    with connect() as db:
        db.execute(Path(__file__).with_name("control.sql").read_text(),prepare=False)

def event(db,ident,name,details):
    db.execute("INSERT INTO ml_processing.events(run_id,event,details) VALUES(%s,%s,%s)",
        (ident,name,Jsonb(details)))

def manifest_path(name):
    root=Path(os.environ.get("MANIFEST_DIRECTORY", settings.science_manifest_directory)).resolve()
    target=(root/name).resolve()
    if not target.is_relative_to(root) or not target.is_file():
        raise ValueError("MANIFEST_NOT_FOUND")
    return target

def submit(job,manifest_name,actor):
    job=Job.model_validate(job)
    if job.test_only:
        raise ValueError("TEST_JOBS_NOT_ALLOWED_IN_ADMIN_QUEUE")
    path=manifest_path(manifest_name)
    request={"job":job.model_dump(mode="json"),"manifest_name":manifest_name,
        "manifest_sha256":file_hash(path),"build":os.environ.get("MAATI_BUILD_ID", settings.science_build_id)}
    fingerprint=digest(request)
    ident=uuid.uuid4()
    with connect() as db:
        row=db.execute("""INSERT INTO ml_processing.runs(id,fingerprint,request,actor)
          VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id""",
          (ident,fingerprint,Jsonb(request),actor)).fetchone()
        if row:
            event(db,ident,"submitted",{"actor":actor})
        else:
            row=db.execute("""SELECT id FROM ml_processing.runs WHERE fingerprint=%s
              AND state IN ('pending','running','retryable','succeeded')""",(fingerprint,)).fetchone()
        return row["id"]

def claim():
    token=uuid.uuid4()
    with connect() as db:
        expired=db.execute("""UPDATE ml_processing.runs SET state='failed',error_code='LEASE_EXHAUSTED',
          lease_token=NULL,lease_until=NULL,finished_at=now()
          WHERE state='running' AND lease_until<now() AND attempts>=5 RETURNING id""").fetchall()
        for row in expired:
            event(db,row["id"],"failed",{"reason":"LEASE_EXHAUSTED"})
        row=db.execute("""SELECT * FROM ml_processing.runs WHERE attempts<5
          AND request->>'build'=%s AND ((state IN ('pending','retryable') AND available_at<=now())
          OR (state='running' AND lease_until<now()))
          ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED""",
          (os.environ.get("MAATI_BUILD_ID", settings.science_build_id),)).fetchone()
        if not row:
            return None
        row=db.execute("""UPDATE ml_processing.runs SET state='running',attempts=attempts+1,
          lease_token=%s,lease_until=now()+interval '10 minutes' WHERE id=%s RETURNING *""",
          (token,row["id"])).fetchone()
        event(db,row["id"],"claimed",{"attempt":row["attempts"]})
        return row

def heartbeat(row):
    with connect() as db:
        return db.execute("""UPDATE ml_processing.runs SET lease_until=now()+interval '10 minutes'
          WHERE id=%s AND lease_token=%s AND state='running' AND lease_until>=now()""",
          (row["id"],row["lease_token"])).rowcount==1

def finish(row,result=None,error=None,retry=False):
    with connect() as db:
        current=db.execute("""SELECT * FROM ml_processing.runs WHERE id=%s AND lease_token=%s
          AND state='running' AND lease_until>=now() FOR UPDATE""",
          (row["id"],row["lease_token"])).fetchone()
        if not current:
            raise RuntimeError("LEASE_LOST")
        state="succeeded" if error is None else (
            "retryable" if retry and current["attempts"]<5 else ("failed" if retry else "blocked"))
        db.execute("""UPDATE ml_processing.runs SET state=%s,result=%s,error_code=%s,
          lease_token=NULL,lease_until=NULL,available_at=now()+(%s * interval '1 second'),
          finished_at=CASE WHEN %s='retryable' THEN NULL ELSE now() END WHERE id=%s""",
          (state,Jsonb(result) if result is not None else None,error,
           min(300,10*2**current["attempts"]),state,row["id"]))
        event(db,row["id"],state,{"error_code":error,"result":result})

def cancel(ident,actor):
    with connect() as db:
        changed=db.execute("""UPDATE ml_processing.runs SET state='cancelled',lease_token=NULL,
          lease_until=NULL,finished_at=now() WHERE id=%s
          AND state IN ('pending','running','retryable')""",(ident,)).rowcount
        if changed:
            event(db,ident,"cancelled",{"actor":actor})
    return bool(changed)

def worker():
    roots=json.loads(os.environ.get("MAATI_INPUT_ROOTS", settings.science_input_roots_json))
    output=Path(os.environ.get("OUTPUT_DIRECTORY", settings.science_output_directory))
    while True:
        row=claim()
        if row is None:
            time.sleep(3)
            continue
        stop=threading.Event()
        lost=threading.Event()
        def renew():
            while not stop.wait(30):
                try:
                    if not heartbeat(row):
                        lost.set()
                        return
                except Exception:
                    lost.set()
                    return
        thread=threading.Thread(target=renew,daemon=True)
        thread.start()
        try:
            request=row["request"]
            path=manifest_path(request["manifest_name"])
            if file_hash(path)!=request["manifest_sha256"]:
                raise ValueError("MANIFEST_CHANGED_AFTER_SUBMISSION")
            result=execute(Job.model_validate(request["job"]),path,
                output/str(row["id"])/str(row["lease_token"]),
                os.environ.get("CACHE_DIRECTORY", settings.science_cache_directory),roots)
            if lost.is_set():
                raise RuntimeError("LEASE_LOST")
            uri=str(result/"commit.json")
            if os.environ.get("OUTPUT_S3_URI", settings.science_output_s3_uri):
                uri=publish_s3(result,os.environ.get("OUTPUT_S3_URI", settings.science_output_s3_uri),
                    f"{row['id']}/{row['lease_token']}/{result.name}")
            finish(row,{"commit_uri":uri,"run_fingerprint":result.name})
        except Exception as exc:
            if not lost.is_set():
                try:
                    finish(row,error=str(exc)[:200] if isinstance(exc,ValueError) else type(exc).__name__,
                        retry=not isinstance(exc,ValueError))
                except Exception:
                    pass
            print(json.dumps({"event":"processing_failure","run_id":str(row["id"]),
                "error_type":type(exc).__name__}),flush=True)
        finally:
            stop.set()
            thread.join(timeout=2)

