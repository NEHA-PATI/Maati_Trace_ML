import json
from pathlib import Path
import sqlalchemy as sa
import pyarrow.parquet as pq
import pytest
from maati_features.contracts import Build
from maati_features.engine import execute
from maati_features.runtime import submit,run_one,retire
from maati_features.catalog import runs
from maati_features.outputs import query,audit,wide
from maati_features.storage import local_path
from maati_features.planner import plan,impact


def test_end_to_end_values_and_lineage(fixture,catalog):
    b,root,store=fixture
    ident=submit(catalog,b,'tester',True)
    assert run_one(catalog,store,[root.as_uri()],b.release)
    result=catalog.get(ident)
    assert result['state']=='succeeded'
    table=query(catalog,store,ident)
    assert table.num_rows==18
    assert audit(catalog,store,ident)['passed']
    data=wide(table).to_pylist();assert len(data)==3
    assert data[0]['moisture_slope_7d']==pytest.approx(-.005)
    assert data[0]['moisture_latest']==pytest.approx(.315)
    assert data[0]['ndvi_of_cell_means']==pytest.approx((.47-.2)/(.47+.2))
    evidence=pq.read_table(local_path(result['result']['artifacts']['evidence.parquet']['uri'])).to_pylist()
    assert evidence and all(r['available_at']<=r['anchor_time'] for r in evidence)


def test_idempotent_submit_and_release_filter(fixture,catalog):
    b,_,_=fixture
    assert submit(catalog,b,'a',True)==submit(catalog,b,'b',True)
    assert len(catalog.list()['items'])==1
    assert catalog.claim('wrong-release') is None


def test_stale_worker_cannot_publish(fixture,catalog):
    b,root,store=fixture;ident=submit(catalog,b,'a',True);old=catalog.claim(b.release)
    with catalog.engine.begin() as c:c.execute(runs.update().where(runs.c.id==ident).values(lease_until=0))
    current=catalog.claim(b.release)
    assert current['token']!=old['token'] and not catalog.heartbeat(old)
    result=execute(b,store,[root.as_uri()])
    with pytest.raises(RuntimeError,match='LEASE_LOST'):catalog.finish(old,result,store)
    catalog.finish(current,result,store)


def test_cancel_retry_and_retire(fixture,catalog):
    b,root,store=fixture;ident=submit(catalog,b,'a',True);row=catalog.claim(b.release)
    assert catalog.cancel(ident,'operator')
    assert not catalog.heartbeat(row)
    assert catalog.retry(ident,'operator')
    assert run_one(catalog,store,[root.as_uri()],b.release)
    retire(catalog,ident,'operator')
    assert catalog.get(ident)['pins_released']==1
    assert not catalog.retry(ident,'operator')
    with pytest.raises(ValueError,match='SUCCESSFUL'):query(catalog,store,ident)


def test_quality_failure_is_not_publishable(fixture,catalog):
    b,root,store=fixture;v=b.model_dump(mode='json')
    v['spec']['sources'][0]['source_key']='missing-source'
    v['spec']['features'][0]['required']=True
    b=Build.model_validate(v);ident=submit(catalog,b,'a',True)
    run_one(catalog,store,[root.as_uri()],b.release)
    assert catalog.get(ident)['state']=='blocked'
    with pytest.raises(ValueError,match='SUCCESSFUL'):query(catalog,store,ident)


def test_changed_input_detected(fixture):
    b,root,store=fixture
    (root/'observations.parquet').write_bytes(b'changed')
    with pytest.raises(ValueError,match='INPUT_'):execute(b,store,[root.as_uri()])


def test_explicit_test_boundary(fixture,catalog):
    b,root,store=fixture
    with pytest.raises(ValueError,match='TEST_BUILD'):submit(catalog,b,'a')
    v=b.model_dump(mode='json');v['test_only']=False
    with pytest.raises(ValueError,match='FIXTURE_ONLY'):Build.model_validate(v)


def test_query_limits_and_output_budget(fixture,catalog):
    b,root,store=fixture;ident=submit(catalog,b,'a',True);run_one(catalog,store,[root.as_uri()],b.release)
    with pytest.raises(ValueError,match='QUERY_LIMIT'):query(catalog,store,ident,limit=2)
    v=b.model_dump(mode='json');v['max_output_rows']=1
    with pytest.raises(ValueError,match='OUTPUT_BUDGET'):Build.model_validate(v)


def test_bounded_month_planner_and_impact(fixture,tmp_path):
    b,_,_=fixture;out=tmp_path/'plan.jsonl'
    receipt=plan(b.model_dump(mode='json'),list(b.cells),'2026-01-30','2026-02-02',out)
    assert receipt['builds']==2 and receipt['complete']
    items=[Build.model_validate_json(x) for x in out.read_text().splitlines()]
    assert len(items[0].calendar.anchors())==2 and len(items[1].calendar.anchors())==2
    assert impact(b.spec,'2026-01-01T00:00:00Z','2026-01-02T00:00:00Z')['candidate_anchor_end']


def test_api_requires_existing_admin_auth():
    from fastapi.testclient import TestClient
    from maati_features.api import app
    with TestClient(app) as client:
        assert client.get('/healthz').status_code==200
        assert client.get('/admin/features/builds').status_code in (401,403)


def test_conflicting_source_versions_block(fixture):
    import pyarrow as pa,hashlib
    b,root,store=fixture;path=root/'observations.parquet';rows=pq.read_table(path).to_pylist()
    rows.append(dict(rows[0],observation_id='new-version',phase2_processing_id='corrected',value=.99))
    pq.write_table(pa.Table.from_pylist(rows),path)
    data=b.model_dump(mode='json');data['fixture_assets'][0].update(sha256=hashlib.sha256(path.read_bytes()).hexdigest(),bytes=path.stat().st_size)
    with pytest.raises(ValueError,match='MULTIPLE_VERSIONS'):execute(Build.model_validate(data),store,[root.as_uri()])


