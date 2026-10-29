import json
import os
import threading
import time
from .catalog import Catalog
from .contracts import Build
from .engine import execute
from .inputs import pin_inputs,release_inputs
from .storage import Store


def settings():
    release=os.environ.get('FEATURE_RELEASE','')
    if len(release)<5 or release in ('latest','development'):raise ValueError('IMMUTABLE_RELEASE_REQUIRED')
    return Catalog(os.environ['FEATURE_DATABASE_URL']),Store(os.environ['FEATURE_STORE_URI']),json.loads(os.environ['FEATURE_INPUT_ROOTS']),release


def submit(catalog,build,actor,allow_test=False):
    build=Build.model_validate(build)
    if build.test_only and not allow_test:raise ValueError('TEST_BUILD_NOT_ALLOWED')
    pin_inputs(build)
    return catalog.submit(build,actor)


def retire(catalog,ident,actor):
    build=catalog.retire(ident,actor)
    release_inputs(build)
    catalog.mark_unpinned(ident)


def run_one(catalog,store,roots,release):
    row=catalog.claim(release)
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
        build=Build.model_validate(row['request']);pin_inputs(build)
        result=execute(build,store,roots,check);check();catalog.finish(row,result,store)
        print(json.dumps({'event':'feature_build_finished','build_id':row['id'],'passed':result['passed'],'rows':result['quality']['rows']}),flush=True)
    except Exception as exc:
        if not lost.is_set():
            try:catalog.fail(row,str(exc)[:180] if isinstance(exc,ValueError) else type(exc).__name__,retry=not isinstance(exc,ValueError))
            except RuntimeError:pass
        print(json.dumps({'event':'feature_build_failed','build_id':row['id'],'error_type':type(exc).__name__}),flush=True)
    finally:stop.set();thread.join(timeout=2)
    return True


def worker(once=False):
    args=settings()
    while True:
        done=run_one(*args)
        if once:return done
        if not done:time.sleep(3)


