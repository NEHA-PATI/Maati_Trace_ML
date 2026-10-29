import os
import json
import threading
import time
from .catalog import Catalog
from .store import Store
from .engine import execute
from .contracts import Job


def settings():
    build=os.environ.get('MAATI_BUILD_ID','')
    if not build or build=='development':raise ValueError('IMMUTABLE_BUILD_REQUIRED')
    return (Catalog(os.environ['H3_DATABASE_URL']),Store(os.environ['H3_STORE_URI']),
        json.loads(os.environ['H3_INPUT_ROOTS']),os.environ.get('H3_CACHE_DIRECTORY','work/crosswalk_cache'),build)


def run_one(catalog,store,roots,cache,build):
    row=catalog.claim(build)
    if row is None:return False
    stop,lost=threading.Event(),threading.Event()
    def heartbeat():
        while not stop.wait(20):
            try:
                if not catalog.heartbeat(row):lost.set();return
            except Exception:lost.set();return
    def check():
        if lost.is_set():raise RuntimeError('LEASE_LOST')
    thread=threading.Thread(target=heartbeat,daemon=True);thread.start()
    try:
        product=execute(Job.model_validate(row['request']),store,cache,roots,build,check)
        check();result=catalog.publish(row,product,store)
        print(json.dumps(dict(event='h3_succeeded',run_id=row['id'],**result)),flush=True)
    except Exception as exc:
        if not lost.is_set():
            try:catalog.fail(row,str(exc)[:200] if isinstance(exc,ValueError) else type(exc).__name__,retry=not isinstance(exc,ValueError))
            except RuntimeError:pass
        print(json.dumps(dict(event='h3_failed',run_id=row['id'],error_type=type(exc).__name__)),flush=True)
    finally:stop.set();thread.join(timeout=2)
    return True


def worker(once=False):
    args=settings()
    while True:
        worked=run_one(*args)
        if once:return worked
        if not worked:time.sleep(3)


