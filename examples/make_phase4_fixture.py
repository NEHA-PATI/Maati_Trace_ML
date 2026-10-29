"""Deterministic synthetic observations in the Phase 3 column contract; never real farmer data."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
import hashlib,json,sys
import h3
import pyarrow as pa
import pyarrow.parquet as pq


def make(directory):
    root=Path(directory).resolve();root.mkdir(parents=True,exist_ok=True)
    cell=h3.latlng_to_cell(21.5,84,12);rows=[]
    for day in range(1,13):
        t=datetime(2026,1,day,tzinfo=timezone.utc)
        for variable,value,units in [('nir',.4+day*.01,'1'),('red',.2,'1'),('soil_moisture',.35-day*.005,'m3 m-3')]:
            rows.append(dict(observation_id=f'{variable}-{day}',partition_key=f'scene-{day}/{variable}',owner_h3=h3.cell_to_parent(cell,8),
                h3_index=cell,h3_resolution=12,source_key='synthetic',source_item_id=f'scene-{day}',phase2_processing_id=f'processed-{day}',
                variable=variable,units=units,value=value,class_fractions=None,valid_fraction=.95,quality_status='valid',
                native_grid_id='synthetic-native-grid',native_resolution_m=1000.,time_kind='instant',observed_start=t,observed_end=t,
                available_at=t+timedelta(hours=4),issue_time=None,availability_evidence='synthetic-latency',test_only=True))
    path=root/'observations.parquet';pq.write_table(pa.Table.from_pylist(rows),path)
    sources=[dict(alias=v,source_key='synthetic',variable=v,units=u,time_kind='instant',max_age_hours=48) for v,u in [('nir','1'),('red','1'),('soil_moisture','m3 m-3')]]
    features=[dict(name='nir_latest',op='latest',inputs=['nir'],units='1',description='Most recent eligible NIR.'),
              dict(name='red_latest',op='latest',inputs=['red'],units='1',description='Most recent eligible red.'),
              dict(name='ndvi_of_cell_means',op='normalized_difference',inputs=['nir_latest','red_latest'],units='1',description='NDVI from co-registered H3 band means, not mean native-pixel NDVI.'),
              dict(name='moisture_latest',op='latest',inputs=['soil_moisture'],units='m3 m-3',description='Latest eligible moisture measurement.'),
              dict(name='moisture_mean_7d',op='rolling_mean',inputs=['soil_moisture'],units='m3 m-3',window_hours=168,min_samples=3,expected_step_hours=24,min_coverage=.4,description='Seven-day sample mean.'),
              dict(name='moisture_slope_7d',op='slope',inputs=['soil_moisture'],units='m3 m-3/day',window_hours=168,min_samples=3,description='Linear daily moisture trend; not a stress diagnosis.')]
    build=dict(release='phase4-4.0.0-fixture',spec=dict(name='land_signals',version='1',mode='operational',sources=sources,features=features),
               calendar=dict(start='2026-01-08',end='2026-01-10',timezone='Asia/Kolkata',hour=6),cells=[cell],test_only=True,
               fixture_assets=[dict(uri=path.as_uri(),sha256=hashlib.sha256(path.read_bytes()).hexdigest(),bytes=path.stat().st_size)])
    (root/'build.json').write_text(json.dumps(build,indent=2));(root/'cells.json').write_text(json.dumps([cell]))
    (root/'spec.json').write_text(json.dumps(build['spec'],indent=2))
    return build,root


if __name__=='__main__':
    build,root=make(sys.argv[1] if len(sys.argv)>1 else 'work/fixture')
    print(json.dumps({'build':str(root/'build.json'),'input_root':root.as_uri(),'h3_index':build['cells'][0]}))


