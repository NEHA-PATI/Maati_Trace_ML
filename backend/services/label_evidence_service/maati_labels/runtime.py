import json,os,threading,time,tempfile
from .catalog import Catalog
from .contracts import Build,Evidence,Work
from .storage import Store,fetch
from .spatial import map_support
from .bridge import prepare
from .engine import execute


def settings():
    release=os.environ.get('LABEL_RELEASE','')
    if len(release)<5 or release in ('development','latest'):raise ValueError('IMMUTABLE_RELEASE_REQUIRED')
    return Catalog(os.environ['LABEL_DATABASE_URL']),Store(os.environ['LABEL_STORE_URI']),json.loads(os.environ['LABEL_INPUT_ROOTS']),release


def test_scope(test_only):
    enabled=os.environ.get('LABEL_TEST_MODE','0')=='1'
    if enabled!=test_only:raise ValueError('TEST_SCOPE_MISMATCH_USE_SEPARATE_TEST_ENVIRONMENT')


def ingest(catalog,item,roots,actor):
    item=Evidence.model_validate(item);test_scope(item.test_only)
    support=map_support(item.geometry,item.cells)
    with tempfile.TemporaryDirectory() as tmp:
        for asset in item.attachments:fetch(asset,tmp,roots)
    return catalog.ingest(item,support,actor)


def submit(catalog,store,build,roots,actor,release):
    build=Build.model_validate(build);test_scope(build.test_only)
    if build.release!=release:raise ValueError('RELEASE_MISMATCH')
    work=prepare(catalog,store,build,roots)
    return catalog.submit(work,actor)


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
        work=Work.model_validate(row['request']);test_scope(work.build.test_only)
        result,snapshot=execute(work,store,check);check();catalog.finish(row,result,snapshot,store)
        print(json.dumps({'event':'label_build_finished','build_id':row['id'],'passed':result['passed'],'states':result['quality']['states']}),flush=True)
    except Exception as exc:
        if not lost.is_set():
            try:catalog.fail(row,str(exc)[:180] if isinstance(exc,ValueError) else type(exc).__name__,retry=not isinstance(exc,ValueError))
            except RuntimeError:pass
        print(json.dumps({'event':'label_build_failed','build_id':row['id'],'error_type':type(exc).__name__}),flush=True)
    finally:stop.set();thread.join(timeout=2)
    return True


def worker(once=False):
    args=settings()
    while True:
        done=run_one(*args)
        if once:return done
        if not done:time.sleep(3)


