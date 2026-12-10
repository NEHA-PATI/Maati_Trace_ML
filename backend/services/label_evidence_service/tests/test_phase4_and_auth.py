from datetime import datetime,timezone
from pathlib import Path
import importlib.util
import pytest
from maati_labels.contracts import Build
from maati_labels.runtime import submit,run_one
from maati_labels.outputs import query


def test_actual_phase4_catalog_bridge(setup,tmp_path,monkeypatch):
    catalogmod=pytest.importorskip('maati_features.catalog',reason='Install delivered Phase 4 for this bridge test')
    from maati_features.contracts import Build as FeatureBuild
    from maati_features.engine import execute
    from maati_features.storage import Store as FeatureStore
    package=Path(catalogmod.__file__).resolve().parents[4]
    path=package/'examples/make_phase4_fixture.py'
    if not path.exists():pytest.skip('Phase 4 source examples required for bridge fixture')
    spec=importlib.util.spec_from_file_location('p4fixture',path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    b,raw=module.make(tmp_path/'phase4_raw');b=FeatureBuild.model_validate(b)
    url='sqlite:///'+str(tmp_path/'p4.db');c=catalogmod.Catalog(url);c.migrate();fid=c.submit(b,'test');row=c.claim(b.release)
    store=FeatureStore((tmp_path/'p4_objects').as_uri());result=execute(b,store,[raw.as_uri()]);c.finish(row,result,store)
    monkeypatch.setenv('FEATURE_DATABASE_URL',url)
    s=setup;build=Build(release='phase5-bridge',target_id=s['target'].identity,feature_build_id=fid,knowledge_cutoff=datetime.now(timezone.utc),test_only=True)
    ident=submit(s['catalog'],s['store'],build,[store.root],'test',build.release)
    run_one(s['catalog'],s['store'],[],build.release)
    table=query(s['catalog'],s['store'],ident)
    assert table.num_rows==3
    assert set(table['feature_build_id'].to_pylist())=={fid}


def test_api_denies_unauthenticated_access():
    from fastapi.testclient import TestClient
    from maati_labels.api import app
    with TestClient(app) as client:
        assert client.get('/healthz').status_code==200
        assert client.get('/admin/labels/records/target').status_code in (401,403)


def test_nonlocal_http_jwks_blocked(monkeypatch):
    from maati_labels.api import jwks
    from fastapi import HTTPException
    jwks.cache_clear();monkeypatch.setenv('LABEL_TEST_MODE','1');monkeypatch.setenv('JWKS_URL','http://example.com/jwks')
    with pytest.raises(HTTPException):jwks()
    jwks.cache_clear()


