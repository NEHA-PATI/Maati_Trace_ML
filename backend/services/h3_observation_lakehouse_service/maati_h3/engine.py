"""Phase 3 maps already-standardized values onto H3 support, preserving original quality flags."""
from datetime import datetime
from pathlib import Path
import json
import tempfile
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
from rasterio.transform import Affine
from .contracts import Job,digest
from ._kernel.contracts import Layer,Recipe
from ._kernel.readers import read_layer
from ._kernel.spatial import build_weights,aggregate
from .store import cached_fetch
from . import __version__

SCHEMA=pa.schema([
 ('observation_id',pa.string()),('partition_key',pa.string()),('owner_h3',pa.string()),
 ('h3_index',pa.string()),('h3_resolution',pa.int8()),('source_key',pa.string()),
 ('source_item_id',pa.string()),('product_version',pa.string()),('mapper_version',pa.string()),
 ('phase2_processing_id',pa.string()),('variable',pa.string()),('units',pa.string()),
 ('value',pa.float64()),('class_fractions',pa.string()),('valid_area_m2',pa.float64()),
 ('cell_area_m2',pa.float64()),('valid_fraction',pa.float64()),('nodata_area_m2',pa.float64()),
 ('qa_rejected_area_m2',pa.float64()),('numeric_rejected_area_m2',pa.float64()),
 ('contributing_analysis_pixels',pa.int32()),('quality_status',pa.string()),
 ('native_grid_id',pa.string()),('native_resolution_m',pa.float64()),
 ('time_kind',pa.string()),('observed_start',pa.timestamp('us',tz='UTC')),
 ('observed_end',pa.timestamp('us',tz='UTC')),('available_at',pa.timestamp('us',tz='UTC')),
 ('issue_time',pa.timestamp('us',tz='UTC')),('availability_evidence',pa.string()),('test_only',pa.bool_())])
SUPPORT_SCHEMA=pa.schema([('h3_index',pa.string()),('native_grid_id',pa.string()),('native_support_id',pa.string()),
 ('native_row',pa.int32()),('native_column',pa.int32()),('intersection_area_m2',pa.float64()),('inside_source',pa.bool_())])


def validate_table(table,job=None):
    if table.schema!=SCHEMA:raise ValueError('OBSERVATION_SCHEMA_MISMATCH')
    rows=table.to_pylist();seen=set()
    for r in rows:
        if r['observation_id'] in seen:raise ValueError('DUPLICATE_OBSERVATION_ID')
        seen.add(r['observation_id'])
        if not 0<=r['valid_fraction']<=1 or r['valid_area_m2']<0 or r['valid_area_m2']>r['cell_area_m2']+0.1:raise ValueError('INVALID_SUPPORT_AREA')
        if r['quality_status']!='valid' and (r['value'] is not None or r['class_fractions'] is not None):raise ValueError('INVALID_QUALITY_HAS_VALUE')
        if r['value'] is not None and not np.isfinite(r['value']):raise ValueError('NONFINITE_VALUE')
        if r['class_fractions']:
            fractions=json.loads(r['class_fractions'])
            if any(v<0 or v>1 for v in fractions.values()) or not np.isclose(sum(fractions.values()),1):raise ValueError('INVALID_CLASS_FRACTIONS')
    if job and (len(rows)!=len(job.cells) or {r['h3_index'] for r in rows}!=set(job.cells)):raise ValueError('OWNER_COVERAGE_MISMATCH')
    return dict(rows=len(rows),valid=sum(r['quality_status']=='valid' for r in rows),
        no_valid_support=sum(r['quality_status']=='no_valid_support' for r in rows),
        insufficient_support=sum(r['quality_status']=='insufficient_support' for r in rows),
        null_values=sum(r['value'] is None and r['class_fractions'] is None for r in rows),
        mean_valid_fraction=float(np.mean([r['valid_fraction'] for r in rows])) if rows else None)


def execute(job,store,cache,allowed_roots,build,check=lambda:None):
    job=Job.model_validate(job);check()
    with tempfile.TemporaryDirectory(prefix='maati-h3-') as tmp:
        directory=Path(tmp)
        science=cached_fetch(job.science,Path(cache)/'inputs',allowed_roots);check()
        quality=cached_fetch(job.quality,Path(cache)/'inputs',allowed_roots);check()
        # Identity only. The standardized COG is already in physical units.
        common=dict(scale=1,offset=0,scale_evidence='Phase 2 standardized physical values',
                    resampling='nearest',native_resolution_m=job.native_resolution_m)
        layer=Layer(asset_id=job.science.sha256,units=job.units,kind='categorical' if job.reducer=='class_fractions' else 'continuous',**common)
        qlayer=Layer(asset_id=job.quality.sha256,units='flags',kind='bitmask',**common)
        values=read_layer(science,layer,job.grid);check()
        q=read_layer(quality,qlayer,job.grid);check()
        qvalid=np.isfinite(q)&(q==np.floor(q))&(q>=0)&(q<=7)
        flags=np.where(qvalid,q,1).astype('uint8')
        # A QA-rejected Phase 2 value is NaN but must retain QA, not be relabelled raw-nodata.
        flags[(~np.isfinite(values))&(flags==0)]|=1
        values[flags!=0]=np.nan
        if job.reducer=='class_fractions' and np.any(np.isfinite(values)&(values!=np.floor(values))):raise ValueError('NONINTEGER_CATEGORY')
        weights=build_weights(job.grid,job.cells,cache);check()
        recipe=Recipe(operation='identity',inputs=['science'],units=job.units,reducer=job.reducer,min_valid_fraction=job.min_valid_fraction)
        native_grid_id=digest({k:v for k,v in job.native_grid.items() if k!='science_asset_sha256'})
        rows=[]
        for row in aggregate(values,flags,recipe,job.cells,weights):
            row.update(observation_id=digest([job.source_key,job.source_item_id,job.phase2_processing_id,job.variable,row['h3_index'],__version__,job.min_valid_fraction]),
                partition_key=job.partition_key,owner_h3=job.owner_h3,source_key=job.source_key,
                source_item_id=job.source_item_id,product_version=job.product_version,mapper_version=job.mapper_version,
                phase2_processing_id=job.phase2_processing_id,variable=job.variable,units=job.units,native_grid_id=native_grid_id,
                native_resolution_m=job.native_resolution_m,time_kind=job.time.kind,observed_start=job.time.start,
                observed_end=job.time.end,available_at=job.time.available_at,issue_time=job.time.issue_time,
                availability_evidence=job.time.availability_evidence,test_only=job.test_only)
            row['class_fractions']=json.dumps(row['class_fractions'],sort_keys=True) if row['class_fractions'] is not None else None
            rows.append(row)
        table=pa.Table.from_pylist(rows,schema=SCHEMA).sort_by([('h3_index','ascending')])
        report=validate_table(table,job)
        pq.write_table(table,directory/'observations.parquet',compression='zstd',row_group_size=64000)
        # Crosswalk preserves native pixel support. Analysis grid is aligned to the same CRS/pixel lattice.
        target=Affine(*job.grid.transform);native=Affine(*job.native_grid['transform'])
        support=[]
        for ci,pi,area in zip(weights['cell_index'],weights['pixel_index'],weights['area_m2']):
            ar,ac=divmod(int(pi),job.grid.width)
            x,y=target * (ac+.5,ar+.5);nc,nr=(~native) * (x,y)
            nr,nc=int(np.floor(nr)),int(np.floor(nc))
            inside=0<=nr<job.native_grid['height'] and 0<=nc<job.native_grid['width']
            support.append(dict(h3_index=job.cells[int(ci)],native_grid_id=native_grid_id,
                native_support_id=digest([native_grid_id,nr,nc]),native_row=nr,native_column=nc,
                intersection_area_m2=float(area),inside_source=inside))
        pq.write_table(pa.Table.from_pylist(support,schema=SUPPORT_SCHEMA),directory/'support.parquet',compression='zstd')
        lineage=dict(schema_version='h3-lineage-v1',engine_version=__version__,build=build,
            job=job.model_dump(mode='json'),quality=report,
            spatial_method='densified-equal-area-EPSG6933; no new measurement resolution',
            quality_flags={'missing':1,'qa_rejected':2,'range_rejected':4})
        (directory/'lineage.json').write_text(json.dumps(lineage,sort_keys=True,indent=2))
        check()
        obs=store.put(directory/'observations.parquet');crosswalk=store.put(directory/'support.parquet');trace=store.put(directory/'lineage.json')
        return dict(job_hash=digest(job.model_dump(mode='json')),objects=[obs,crosswalk,trace],observations=obs['id'],support=crosswalk['id'],lineage=trace['id'],quality=report)


