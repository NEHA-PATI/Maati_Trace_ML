import json
from datetime import datetime,timedelta,timezone
import pytest
import sqlalchemy as sa
from maati_labels.contracts import Target,Evidence,Review,Work,Build
from maati_labels.catalog import runs
from maati_labels.runtime import ingest,submit,run_one
from maati_labels.outputs import query,audit
from maati_labels.engine import execute
from maati_labels.spatial import map_support


def publish(s):
    c=s['catalog'];b=s['build']();ident=submit(c,s['store'],b,[s['root'].as_uri()],'writer',b.release)
    assert run_one(c,s['store'],[s['root'].as_uri()],b.release)
    assert c.get('build',ident)['state']=='succeeded'
    return ident


def test_complete_workflow(setup):
    s=setup;ident=publish(s);rows=query(s['catalog'],s['store'],ident).to_pylist()
    assert len(rows)==6
    states=audit(s['catalog'],s['store'],ident)['states'];assert states==s['manifest']['expected_states']
    mapping={r['h3_index']:r for r in rows}
    assert mapping[s['manifest']['cases']['positive']]['value']==1
    assert mapping[s['manifest']['cases']['negative']]['value']==0


def test_target_version_immutable_and_self_review_denied(setup):
    s=setup;t=s['target'];assert s['catalog'].register_target(t,'writer')==t.identity
    with pytest.raises(ValueError,match='IMMUTABLE'):s['catalog'].register_target(t.model_copy(update={'description':'A different meaning under the same version.'}),'writer')
    v=t.model_copy(update={'version':'new'});ident=s['catalog'].register_target(v,'writer')
    with pytest.raises(ValueError,match='INDEPENDENT'):s['catalog'].target_state(ident,'active','writer','I cannot approve my own target.')


def test_evidence_review_compare_and_swap_and_self_approval(setup):
    s=setup;eid=s['ids']['positive.json'];r=s['review'].model_copy(update={'expected_review_id':s['review_ids']['positive.json']})
    with pytest.raises(ValueError,match='INDEPENDENT'):s['catalog'].review(eid,r,'writer')
    with pytest.raises(ValueError,match='CONFLICT'):s['catalog'].review(eid,s['review'],'reviewer')


def test_withdrawal_blocks_previously_published_labels(setup):
    s=setup;ident=publish(s)
    r=Review(decision='withdrawn',score=0,reason='Purpose withdrawn for this field evidence.',expected_review_id=s['review_ids']['positive.json'])
    s['catalog'].review(s['ids']['positive.json'],r,'reviewer')
    with pytest.raises(ValueError,match='STALE_OR_WITHDRAWN'):query(s['catalog'],s['store'],ident)
    with pytest.raises(ValueError,match='STALE_OR_WITHDRAWN'):audit(s['catalog'],s['store'],ident)


def test_pending_correction_invalidates_old_family(setup):
    s=setup;ident=publish(s);raw=json.loads((s['root']/'positive.json').read_text());raw['supersedes']=s['ids']['positive.json'];raw['method']='Corrected footprint evidence pending independent review.'
    ingest(s['catalog'],raw,[s['root'].as_uri()],'writer')
    with pytest.raises(ValueError,match='STALE_OR_WITHDRAWN'):query(s['catalog'],s['store'],ident)
    with pytest.raises(ValueError,match='CURRENT_REVISION'):s['catalog'].review(s['ids']['positive.json'],s['review'],'reviewer')


def test_correction_requires_expected_parent(setup):
    s=setup;raw=json.loads((s['root']/'positive.json').read_text());raw['method']='Changed record but no explicit revision parent.'
    with pytest.raises(ValueError,match='REVISION_REQUIRED'):ingest(s['catalog'],raw,[s['root'].as_uri()],'writer')


def test_disabled_target_blocks_output(setup):
    s=setup;ident=publish(s);s['catalog'].target_state(s['target'].identity,'disabled','reviewer','Protocol needs scientific re-evaluation.')
    with pytest.raises(ValueError,match='STALE'):query(s['catalog'],s['store'],ident)


def test_cancel_retry_and_stale_lease(setup):
    s=setup;c=s['catalog'];b=s['build']();ident=submit(c,s['store'],b,[s['root'].as_uri()],'writer',b.release);row=c.claim(b.release)
    assert c.cancel(ident,'writer') and not c.heartbeat(row);assert c.retry(ident,'writer')
    first=c.claim(b.release)
    with c.engine.begin() as conn:conn.execute(runs.update().where(runs.c.id==ident).values(lease_until=0))
    second=c.claim(b.release);assert first['token']!=second['token']
    result,snapshot=execute(Work.model_validate(second['request']),s['store'])
    with pytest.raises(RuntimeError,match='LEASE_LOST'):c.finish(first,result,snapshot,s['store'])
    c.finish(second,result,snapshot,s['store'])


def test_evidence_change_between_compute_and_publish(setup):
    s=setup;c=s['catalog'];b=s['build']();ident=submit(c,s['store'],b,[s['root'].as_uri()],'writer',b.release);row=c.claim(b.release)
    result,snapshot=execute(Work.model_validate(row['request']),s['store'])
    c.review(s['ids']['positive.json'],Review(decision='withdrawn',score=0,reason='Withdraw while build is being computed.',expected_review_id=s['review_ids']['positive.json']),'reviewer')
    with pytest.raises(ValueError,match='CHANGED_DURING_BUILD'):c.finish(row,result,snapshot,s['store'])


def test_old_cutoff_does_not_include_new_review(setup):
    s=setup;b=s['build']().model_copy(update={'knowledge_cutoff':datetime.now(timezone.utc)-timedelta(days=1)})
    ident=submit(s['catalog'],s['store'],b,[s['root'].as_uri()],'writer',b.release);run_one(s['catalog'],s['store'],[],b.release)
    assert query(s['catalog'],s['store'],ident).num_rows==6
    assert all(r['value'] is None for r in query(s['catalog'],s['store'],ident).to_pylist())


def test_future_cutoff_and_production_fixture_rejected(setup,monkeypatch):
    s=setup;b=s['build']().model_copy(update={'knowledge_cutoff':datetime.now(timezone.utc)+timedelta(days=1)})
    with pytest.raises(ValueError,match='FUTURE'):submit(s['catalog'],s['store'],b,[s['root'].as_uri()],'writer',b.release)
    monkeypatch.setenv('LABEL_TEST_MODE','0')
    with pytest.raises(ValueError,match='TEST_SCOPE'):submit(s['catalog'],s['store'],s['build'](),[s['root'].as_uri()],'writer',b.release)


def test_query_budget_and_geometry_validation(setup):
    s=setup;ident=publish(s)
    with pytest.raises(ValueError,match='QUERY_LIMIT'):query(s['catalog'],s['store'],ident,limit=1)
    with pytest.raises(ValueError,match='REGIONAL'):map_support({'type':'Polygon','coordinates':[[[-170,0],[170,0],[170,1],[-170,1],[-170,0]]]},[s['manifest']['cases']['positive']])


def test_invalid_negative_protocol_and_future_record(setup):
    s=setup;raw=json.loads((s['root']/'negative.json').read_text());raw['kind']='field_report'
    with pytest.raises(ValueError,match='NEGATIVE_MONITORING'):Evidence.model_validate(raw)
    raw=json.loads((s['root']/'positive.json').read_text());raw['external_key']='future';raw['observed_start']=raw['observed_end']=raw['reported_at']=(datetime.now(timezone.utc)+timedelta(days=1)).isoformat()
    with pytest.raises(ValueError,match='FUTURE_EVIDENCE'):ingest(s['catalog'],raw,[s['root'].as_uri()],'writer')


def test_quality_gate_blocks_not_drops_missing_rows(setup):
    s=setup;t=s['target'].model_copy(update={'version':'strict','minimum_valid_fraction':1});s['catalog'].register_target(t,'writer');s['catalog'].target_state(t.identity,'active','reviewer','All labels must be complete for this test.')
    b=s['build']().model_copy(update={'target_id':t.identity});ident=submit(s['catalog'],s['store'],b,[s['root'].as_uri()],'writer',b.release);run_one(s['catalog'],s['store'],[],b.release)
    assert s['catalog'].get('build',ident)['state']=='blocked'
    with pytest.raises(ValueError,match='SUCCESSFUL'):query(s['catalog'],s['store'],ident)


