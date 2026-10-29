"""Contract integration against the delivered Phase 3 catalog, without satellite downloads."""
import json
import pytest
import pyarrow as pa
import pyarrow.parquet as pq
from maati_features.contracts import Build
from maati_features.storage import Store
from maati_features.runtime import submit,run_one,retire
from maati_features.outputs import query


def test_real_phase3_catalog_snapshot_and_pin(fixture,catalog,tmp_path,monkeypatch):
    h3catalog=pytest.importorskip('maati_h3.catalog',reason='Install delivered Phase 3 for bridge test')
    b,root,store=fixture
    p3=h3catalog.Catalog('sqlite:///'+str(tmp_path/'p3.db'));p3.migrate()
    monkeypatch.setenv('H3_DATABASE_URL','sqlite:///'+str(tmp_path/'p3.db'))
    raw=pq.read_table(root/'observations.parquet').to_pylist()
    # An inactive row remains in a physically compacted object. It must never reappear.
    old=dict(raw[0],observation_id='obsolete',partition_key='obsolete-partition',value=99)
    path=tmp_path/'compacted.parquet';pq.write_table(pa.Table.from_pylist(raw+[old]),path)
    obj=store.put(path)
    trace=tmp_path/'trace.json';trace.write_text('{}');support=store.put(trace)
    owner=raw[0]['owner_h3'];dataset='test/bridge'
    with p3.transaction() as c:
        for item in (obj,support):p3.insert_once(c,h3catalog.objects,dict(id=item['id'],info=item,created=p3.now(c)))
        entries=[dict(partition_key=k,owner_h3=owner,object_id=obj['id'],support_id=support['id'],lineage_id=support['id'],source_revision='v1') for k in sorted({r['partition_key'] for r in raw})]
        snap=p3._snapshot(c,dataset,entries,'test-fixture')
    v=b.model_dump(mode='json');v['fixture_assets']=[];v['snapshots']=[{'dataset':dataset,'snapshot':snap}]
    b=Build.model_validate(v);ident=submit(catalog,b,'bridge-test',True)
    with p3.engine.connect() as c:assert c.execute(h3catalog.pins.select()).first()
    assert run_one(catalog,store,[store.root],b.release)
    assert catalog.get(ident)['state']=='succeeded'
    assert max(r['value'] for r in query(catalog,store,ident).to_pylist() if r['value'] is not None)<1
    result=catalog.get(ident)['result']
    assert result['quality']['input_observations']==36
    retire(catalog,ident,'test')
    with p3.engine.connect() as c:assert c.execute(h3catalog.pins.select()).first() is None


