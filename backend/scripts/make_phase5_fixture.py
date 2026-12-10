"""Synthetic Phase 5 acceptance data; never real field evidence."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
import hashlib,json,sys,uuid
import h3
import pyarrow as pa
import pyarrow.parquet as pq


def make(directory):
    root=Path(directory).resolve();root.mkdir(parents=True,exist_ok=True)
    now=datetime.now(timezone.utc);anchor=(now-timedelta(days=10)).replace(hour=0,minute=0,second=0,microsecond=0)
    cells=sorted(h3.cell_to_children(h3.latlng_to_cell(21.5,84,8),12))[:6]
    names=['positive','negative','unknown','right_censored','conflict','point_only'];run=uuid.uuid4().hex[:10]
    target=dict(name='waterlogging_next_7d',version='manual-'+run,description='Test protocol: reviewed standing-water occurrence during the next seven days, with complete monitoring required for absence.',measurement_key='waterlogging_observed',kind='binary_any',units='1',horizon_start_hours=0,horizon_end_hours=168,reporting_delay_hours=24,spatial_scope='cell',min_spatial_fraction=.8,min_review_score=.8,min_independent_sources=1,evidence_kinds=['measurement','expert'],label_tier='supervised',protocol_reference='SYNTHETIC-manual-protocol-v1',minimum_valid_fraction=0,test_only=True)
    (root/'target.json').write_text(json.dumps(target,indent=2))
    rows=[]
    for i,name in enumerate(names):
        at=now-timedelta(days=1) if name=='right_censored' else anchor
        rows.append(dict(feature_build_id='synthetic-feature-'+run,h3_index=cells[i],anchor_time=at,feature_mode='operational',test_only=True))
    path=root/'anchors.parquet';pq.write_table(pa.Table.from_pylist(rows),path)
    items=[]
    def add(name,index,negative=False,point=False):
        cell=cells[index];coords=[[lon,lat] for lat,lon in h3.cell_to_boundary(cell)];coords.append(coords[0]);lat,lon=h3.cell_to_latlng(cell)
        geometry={'type':'Point','coordinates':[lon,lat]} if point else {'type':'Polygon','coordinates':[coords]}
        start=anchor if negative else anchor+timedelta(days=2);end=anchor+timedelta(days=7) if negative else start
        item=dict(source_key='synthetic-field-campaign',external_key=run+'-'+name,measurement_key='waterlogging_observed',kind='measurement',assertion='absence_interval' if negative else 'event_present',value=0 if negative else 1,units='1',observed_start=start.isoformat(),observed_end=end.isoformat(),reported_at=(end+timedelta(hours=1)).isoformat(),source_group='monitoring-team-'+name,support_id='footprint-'+cell,geometry=geometry,cells=[cell],method='Synthetic continuous monitoring interval' if negative else 'Synthetic reviewed footprint observation',purpose_grant_reference='synthetic-test-purpose-only',test_only=True)
        (root/(name+'.json')).write_text(json.dumps(item,indent=2));items.append((name,item))
    add('positive',0);add('negative',1,True);add('conflict_positive',4);add('conflict_negative',4,True);add('point_only',5,point=True)
    approval=dict(decision='approved',score=.95,reason='Synthetic protocol, purpose and footprint independently checked.',purpose_verified=True,spatial_support_verified=True,protocol_verified=True,source_group_verified=True)
    (root/'approve.json').write_text(json.dumps(approval,indent=2));(root/'evidence.jsonl').write_text(''.join(json.dumps(item)+'\n' for _,item in items))
    manifest={'cases':dict(zip(names,cells)),'evidence_files':[name+'.json' for name,_ in items],'anchor_asset':dict(uri=path.as_uri(),sha256=hashlib.sha256(path.read_bytes()).hexdigest(),bytes=path.stat().st_size),'release':'phase5-5.0.0-manual','expected_states':{'valid':2,'unknown':1,'right_censored':1,'conflict':1,'insufficient_spatial_support':1}}
    (root/'fixture.json').write_text(json.dumps(manifest,indent=2));return root,manifest


if __name__=='__main__':
    root,manifest=make(sys.argv[1] if len(sys.argv)>1 else 'work/manual')
    print(json.dumps({'directory':str(root),'input_root':root.as_uri(),'cases':manifest['cases']},indent=2))
