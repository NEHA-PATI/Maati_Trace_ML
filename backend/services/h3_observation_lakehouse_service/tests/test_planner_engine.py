import json
from pathlib import Path
import numpy as np
import pyarrow.parquet as pq
import pytest
from fastapi.testclient import TestClient
from maati_h3.contracts import Job,Asset
from maati_h3.planner import owners_for_aoi,plan
from maati_h3.store import fetch,cached_fetch,local_path
from maati_h3.engine import validate_table
from maati_h3.api import app


def test_full_owner_membership(fixture_data):
    f=fixture_data
    import h3
    assert set(f['job'].cells)==set(h3.cell_to_children(f['job'].owner_h3,12))
    membership=pq.read_table(f['base']/'plan.jsonl.membership.parquet')
    assert 1<=membership.num_rows<len(f['job'].cells)
    assert set(membership['h3_index'].to_pylist()).issubset(set(f['job'].cells))


def test_partial_owner_rejected(fixture_data):
    p=fixture_data['job'].model_dump();p['cells']=p['cells'][:-1]
    with pytest.raises(ValueError,match='ALL_RES12_CHILDREN'):Job.model_validate(p)


def test_unsafe_region_rejected():
    with pytest.raises(ValueError,match='REGIONAL'):
        owners_for_aoi({'type':'Polygon','coordinates':[[[-170,0],[170,0],[170,1],[-170,1],[-170,0]]]})


def test_assets_are_content_verified(fixture_data,tmp_path):
    a=fixture_data['job'].science.model_copy(update={'sha256':'0'*64})
    with pytest.raises(ValueError,match='CHECKSUM'):fetch(a,tmp_path,[fixture_data['raw'].as_uri()])
    with pytest.raises(ValueError,match='ALLOWED_ROOTS'):fetch(a,tmp_path,[])


def test_private_cache_revalidates_changed_file(fixture_data,tmp_path):
    f=fixture_data;a=f['job'].science
    p=cached_fetch(a,tmp_path,[f['raw'].as_uri()]);p.write_bytes(b'corrupt')
    assert cached_fetch(a,tmp_path,[f['raw'].as_uri()]).stat().st_size==a.bytes


def test_unknown_interval_blocked(fixture_data,tmp_path):
    f=fixture_data
    # Change a temporary copy of metadata, not the fixture source.
    import shutil,hashlib
    raw=tmp_path/'raw';shutil.copytree(f['raw'],raw)
    obs=json.loads((raw/'observations.json').read_text());obs['temporal_kind']='interval'
    (raw/'observations.json').write_text(json.dumps(obs))
    commit=json.loads((raw/'commit.json').read_text());commit['files']['observations.json']=hashlib.sha256((raw/'observations.json').read_bytes()).hexdigest()
    (raw/'commit.json').write_text(json.dumps(commit))
    with pytest.raises(ValueError,match='MUST_BE_DECLARED'):
        plan((raw/'commit.json').as_uri(),f['aoi'],'soil_moisture',tmp_path/'plan',[raw.as_uri()],allow_test=True)


def test_duplicate_rows_rejected(catalog,fixture_data,published):
    from maati_h3.query import query
    import pyarrow as pa
    table=query(catalog,fixture_data['store'],published)
    with pytest.raises(ValueError,match='DUPLICATE'):validate_table(pa.concat_tables([table,table.slice(0,1)]))


def test_api_requires_authentication():
    with TestClient(app) as client:
        assert client.get('/healthz').status_code==200
        assert client.get('/admin/h3/runs').status_code in (401,403)


