import pytest
import sqlalchemy as sa
from maati_h3.catalog import runs,objects,snapshots
from maati_h3.contracts import digest
from maati_h3.query import query,compact,audit
from maati_h3.engine import execute


def test_snapshot_query_and_support(catalog,fixture_data,published):
    f=fixture_data;table=query(catalog,f['store'],published)
    assert table.num_rows==len(f['job'].cells)
    assert all(abs(v-.25)<1e-12 for v in table['value'].to_pylist())
    assert audit(catalog,f['store'],published)['passed']
    assert len(catalog.resolve(published)[2])==3


def test_request_idempotency(catalog,fixture_data):
    job=fixture_data['job']
    first=catalog.submit(job,'test-build','test',True)
    assert first==catalog.submit(job,'test-build','test',True)
    assert catalog.claim('different-build') is None
    assert catalog.claim('test-build')['id']==first
    assert catalog.claim('test-build') is None


def test_fencing_after_lease_expiry(catalog,fixture_data):
    f=fixture_data;catalog.submit(f['job'],'test-build','test',True)
    old=catalog.claim('test-build')
    with catalog.transaction() as c:c.execute(runs.update().where(runs.c.id==old['id']).values(lease_until=0))
    new=catalog.claim('test-build');assert old['token']!=new['token']
    with pytest.raises(RuntimeError,match='LEASE_LOST'):catalog.publish(old,f['product'],f['store'])
    assert catalog.heartbeat(new)


def test_cancel_and_retry(catalog,fixture_data):
    ident=catalog.submit(fixture_data['job'],'test-build','test',True)
    row=catalog.claim('test-build');assert catalog.cancel(ident,'admin')
    assert not catalog.heartbeat(row)
    assert catalog.retry(ident,'admin')
    assert catalog.claim('test-build')['id']==ident


def test_head_and_pin_protect_snapshot(catalog,fixture_data,published):
    with pytest.raises(ValueError,match='HEAD_OR_PINNED'):catalog.expire(published)
    # Publish identical logical data under a new build, retaining the former snapshot.
    ident=catalog.submit(fixture_data['job'],'test-build-2','test',True)
    row=catalog.claim('test-build-2');result=catalog.publish(row,fixture_data['product'],fixture_data['store'])
    catalog.pin(published,'phase4-dataset-001')
    with pytest.raises(ValueError,match='HEAD_OR_PINNED'):catalog.expire(published)
    checkpoint=catalog.checkpoint(fixture_data['job'].dataset_key)
    catalog.expire(result['snapshot_id'])
    catalog.unpin(published,'phase4-dataset-001');catalog.expire(published)
    with pytest.raises(ValueError,match='NOT_AVAILABLE'):catalog.resolve(published)
    assert catalog.head(fixture_data['job'].dataset_key)==checkpoint


def test_explicit_revision_required(catalog,fixture_data,published):
    f=fixture_data;job=f['job'].model_copy(deep=True);job.phase2_processing_id='new-revision'
    catalog.submit(job,'test-build','test',True);row=catalog.claim('test-build')
    with pytest.raises(ValueError,match='EXPLICIT_REVISION'):catalog.publish(row,f['product'],f['store'])


def test_bounded_query(catalog,fixture_data,published):
    with pytest.raises(ValueError,match='QUERY_LIMIT'):query(catalog,fixture_data['store'],published,limit=1)
    one=query(catalog,fixture_data['store'],published,h3_indexes=[fixture_data['job'].cells[0]],limit=1)
    assert one.num_rows==1


def test_compaction_preserves_rows(catalog,fixture_data,published):
    f=fixture_data;job=f['job'].model_copy(deep=True)
    job.source_item_id='scene-002';job.partition_key=digest(['scene-002',job.owner_h3,job.variable])
    product=execute(job,f['store'],f['cache'],[f['raw'].as_uri()],'test-build')
    catalog.submit(job,'test-build','test',True);row=catalog.claim('test-build');r=catalog.publish(row,product,f['store'])
    before=query(catalog,f['store'],r['snapshot_id']).sort_by([('observation_id','ascending')])
    result=compact(catalog,f['store'],job.dataset_key)
    assert result['changed']
    after=query(catalog,f['store'],result['snapshot']).sort_by([('observation_id','ascending')])
    assert before.equals(after)
    # The old snapshot still reads the exact previous rows.
    assert query(catalog,f['store'],published).num_rows==len(job.cells)


def test_compaction_conflict(catalog,fixture_data,published):
    f=fixture_data;obj=f['product']['objects'][0]
    with pytest.raises(RuntimeError,match='HEAD_CHANGED'):
        catalog.compact_publish(f['job'].dataset_key,'not-the-head',set(),obj,f['store'])


def test_gc_never_deletes_referenced_objects(catalog,fixture_data,published):
    with catalog.transaction() as c:c.execute(objects.update().values(created=0))
    assert catalog.garbage(3600)==[]


def test_synthetic_submission_refused(catalog,fixture_data):
    with pytest.raises(ValueError,match='TEST_JOB'):catalog.submit(fixture_data['job'],'test-build','test')


def test_replacement_after_compaction_excludes_obsolete_rows(catalog,fixture_data,published):
    f=fixture_data
    second=f['job'].model_copy(deep=True);second.source_item_id='second-scene';second.partition_key=digest(['second',second.owner_h3])
    product=execute(second,f['store'],f['cache'],[f['raw'].as_uri()],'test-build')
    catalog.submit(second,'test-build','test',True);catalog.publish(catalog.claim('test-build'),product,f['store'])
    compact(catalog,f['store'],second.dataset_key)
    updated=f['job'].model_copy(deep=True);updated.replaces_processing_id=updated.phase2_processing_id;updated.phase2_processing_id='revision-2'
    product=execute(updated,f['store'],f['cache'],[f['raw'].as_uri()],'test-build')
    catalog.submit(updated,'test-build','test',True);r=catalog.publish(catalog.claim('test-build'),product,f['store'])
    result=query(catalog,f['store'],r['snapshot_id'])
    assert result.num_rows==2*len(updated.cells)
    assert set(result.filter(__import__('pyarrow').compute.equal(result['source_item_id'],updated.source_item_id))['phase2_processing_id'].to_pylist())=={'revision-2'}
    assert audit(catalog,f['store'],r['snapshot_id'])['passed']


def test_registered_garbage_collection(catalog,fixture_data,tmp_path):
    f=fixture_data;p=tmp_path/'unused.json';p.write_text('{"unreferenced":true}')
    obj=f['store'].put(p)
    with catalog.transaction() as c:c.execute(objects.insert().values(id=obj['id'],info=obj,created=0))
    assert catalog.garbage(3600)==[obj]
    catalog.garbage(3600,apply=True,store=f['store'])
    from maati_h3.store import local_path
    assert not local_path(obj['uri']).exists()


