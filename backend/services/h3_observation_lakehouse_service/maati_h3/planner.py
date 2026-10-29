"""Bounded parent-first planning. Source observations never acquire district-dependent identities."""
import math
import json
import tempfile
from pathlib import Path
import numpy as np
import h3
from shapely.geometry import shape,mapping,box
from pyproj import Transformer,Geod
from rasterio.transform import Affine
from .contracts import Job,Asset,digest
from ._kernel.spatial import cell_polygon,project
from .store import read_json,fetch,sha256
import rasterio

def _coarse_candidates(part, resolution):
    shape_value=h3.geo_to_h3shape(mapping(part))
    experimental=getattr(h3,'h3shape_to_cells_experimental',None)
    if experimental is not None:
        return experimental(shape_value,resolution,contain='overlap')
    # H3 4.1 has no overlap-containment API. Seed from the polygon centroid and
    # include its ring; exact resolution-12 child intersection below remains the
    # authoritative ownership test.
    centroid=part.representative_point()
    return h3.grid_disk(h3.latlng_to_cell(centroid.y,centroid.x,resolution),1)


def owners_for_aoi(geojson,max_owners=10000):
    geom=shape(geojson)
    if geom.geom_type not in ('Polygon','MultiPolygon') or geom.is_empty or not geom.is_valid:
        raise ValueError('VALID_WGS84_POLYGON_REQUIRED')
    w,s,e,n=geom.bounds
    if not(-180<w<e<180 and -70<s<n<70) or e-w>10 or n-s>10:
        raise ValueError('REGIONAL_NONPOLAR_AOI_REQUIRED')
    # Enumerate small geographic tiles; never allocate the statewide res12 set.
    owners=set()
    for x in np.arange(w,e,0.1):
        for y in np.arange(s,n,0.1):
            clipped=geom.intersection(box(x,y,min(e,x+.1),min(n,y+.1)))
            if clipped.is_empty or clipped.area==0:continue
            if clipped.geom_type=='GeometryCollection':
                pieces=[g for g in clipped.geoms if g.geom_type in ('Polygon','MultiPolygon')]
            else:pieces=[clipped]
            for part in pieces:
                coarse=_coarse_candidates(part,8)
                # H3 logical hierarchy is not exact geometric containment. Include neighboring
                # candidates and perform an exact child-polygon test before selecting an owner.
                for parent in coarse:
                    owners.update(h3.grid_disk(parent,1))
                    if len(owners)>max_owners*8:raise ValueError('REGION_TOO_LARGE_SPLIT_DISTRICT_OR_BLOCK')
    accepted=[]
    for parent in sorted(owners):
        if any(cell_polygon(c).intersects(geom) for c in h3.cell_to_children(parent,12)):
            accepted.append(parent)
            if len(accepted)>max_owners:raise ValueError('TOO_MANY_OWNER_PARTITIONS')
    return accepted


def grid_for_cells(cells,crs,native_transform):
    transform=Affine(*native_transform)
    if transform.b or transform.d or transform.a==0 or transform.e==0:raise ValueError('ROTATED_GRID_REQUIRES_REVIEWED_PLANNER')
    tr=Transformer.from_crs(4326,crs,always_xy=True).transform
    bounds=[project(tr,cell_polygon(c).segmentize(.0001)).bounds for c in cells]
    left=min(b[0] for b in bounds);bottom=min(b[1] for b in bounds)
    right=max(b[2] for b in bounds);top=max(b[3] for b in bounds)
    dx,dy=abs(transform.a),abs(transform.e)
    col=math.floor((left-transform.c)/dx)-1
    row=math.floor((transform.f-top)/dy)-1
    x=transform.c+col*dx;y=transform.f-row*dy
    width=math.ceil((right-x)/dx)+1;height=math.ceil((y-bottom)/dy)+1
    return dict(crs=crs,transform=(dx,0,x,0,-dy,y),width=width,height=height)


def plan(commit_uri,aoi,variable,output,roots,time_kind=None,min_valid_fraction=.6,allow_test=False,area_id='requested-area',boundary_version='1',replaces_processing_id=None):
    commit=read_json(commit_uri,roots)
    if commit.get('schema_version')!='phase2.commit.v1':raise ValueError('PHASE2_COMMIT_REQUIRED')
    if commit.get('test_only') and not allow_test:raise ValueError('TEST_COMMIT_REQUIRES_TEST_MODE')
    if not commit.get('test_only'):
        from .upstream import require_successful_phase2
        require_successful_phase2(commit_uri,commit['processing_id'])
    root=commit_uri.rsplit('/',1)[0]
    obs=read_json(root+'/observations.json',roots,commit['files']['observations.json'])
    candidates=[x for x in obs['observations'] if x['name']==variable]
    if len(candidates)!=1:raise ValueError('VARIABLE_NOT_FOUND_OR_AMBIGUOUS')
    v=candidates[0]
    if v.get('native_width',v.get('width'))!=v.get('width') or v.get('native_height',v.get('height'))!=v.get('height'):
        raise ValueError('PARTIAL_NATIVE_TILES_REQUIRE_MOSAIC_BEFORE_H3_AGGREGATION')
    if v['format']!='COG':raise ValueError('POINT_SUPPORT_REQUIRES_NATIVE_SUPPORT_ADAPTER')
    if v['role'] not in ('measurement','category'):raise ValueError('QUALITY_OR_UNCERTAINTY_IS_NOT_AN_AREA_MEAN_TARGET')
    # Phase 2 already decoded units and QA. No physical conversion occurs here.
    def asset(name):
        uri=root+'/'+name
        from urllib.parse import urlsplit
        from .store import local_path
        u=urlsplit(uri)
        if u.scheme=='file':size=local_path(uri).stat().st_size
        else:
            import boto3
            size=boto3.client('s3').head_object(Bucket=u.netloc,Key=u.path.lstrip('/'))['ContentLength']
        return Asset(uri=uri,sha256=commit['files'][name],bytes=size)
    science,quality=asset(v['file']),asset(v['quality_file'])
    with tempfile.TemporaryDirectory() as tmp:
        path=fetch(science,tmp,roots)
        with rasterio.open(path) as src:
            crs=src.crs.to_string();transform=tuple(src.transform)[:6]
            if crs!=v['crs'] or list(transform)!=v['transform'] or (src.width,src.height)!=(v['width'],v['height']):raise ValueError('PHASE2_GRID_METADATA_MISMATCH')
            native_grid=dict(crs=crs,transform=transform,width=src.width,height=src.height,science_asset_sha256=science.sha256)
            tr=Transformer.from_crs(src.crs,4326,always_xy=True)
            x,y=src.transform * (src.width/2,src.height/2)
            p=tr.transform(x,y);px=tr.transform(x+src.transform.a,y);py=tr.transform(x,y+src.transform.e)
            geod=Geod(ellps='WGS84');resolution=min(abs(geod.inv(*p,*px)[2]),abs(geod.inv(*p,*py)[2]))
    kind=obs['temporal_kind']
    if kind=='interval':
        if time_kind not in ('sum','mean','composite'):raise ValueError('INTERVAL_MEAN_SUM_OR_COMPOSITE_MUST_BE_DECLARED')
        kind=time_kind
    elif time_kind and time_kind!=kind:raise ValueError('TIME_KIND_MISMATCH')
    time=dict(kind=kind,start=obs['observed_start'],end=obs['observed_end'],available_at=obs['available_at'],
        issue_time=obs['issue_time'],availability_evidence=obs['availability_evidence'])
    parents=owners_for_aoi(aoi)
    out=Path(output);out.parent.mkdir(parents=True,exist_ok=True)
    if out.exists():raise ValueError('PLAN_EXISTS')
    count=0
    policy=digest(dict(engine='3.1.0',min_valid_fraction=min_valid_fraction,reducer='class_fractions' if v['role']=='category' else 'area_mean'))[:16]
    family=digest([obs['source_key'],obs['product_version'],obs['mapper_version'],variable,policy])[:24]
    month=(obs['observed_start'] or 'static')[:7]
    import pyarrow as pa
    import pyarrow.parquet as pq
    membership_path=out.with_suffix(out.suffix+'.membership.parquet')
    schema=pa.schema([('area_id',pa.string()),('boundary_version',pa.string()),('owner_h3',pa.string()),('h3_index',pa.string()),('intersection_area_m2',pa.float64())])
    to_area=Transformer.from_crs(4326,6933,always_xy=True).transform
    aoi_area=project(to_area,shape(aoi).segmentize(.0001))
    with out.open('x',encoding='utf-8') as stream, pq.ParquetWriter(membership_path,schema,compression='zstd') as membership:
        for parent in parents:
            cells=sorted(h3.cell_to_children(parent,12))
            membership_rows=[]
            for cell in cells:
                overlap=project(to_area,cell_polygon(cell).segmentize(.0001)).intersection(aoi_area).area
                if overlap>1e-8:
                    membership_rows.append(dict(area_id=area_id,boundary_version=boundary_version,owner_h3=parent,h3_index=cell,intersection_area_m2=overlap))
            if membership_rows:membership.write_table(pa.Table.from_pylist(membership_rows,schema=schema))
            dataset=('test/' if obs['test_only'] else '')+family+'/'+month+'/'+h3.cell_to_parent(parent,6)
            job=Job(dataset_key=dataset,partition_key=digest([obs['item_identity'],parent,variable]),
                phase2_commit_uri=commit_uri,phase2_processing_id=obs['processing_id'],source_key=obs['source_key'],source_item_id=obs['item_identity'],replaces_processing_id=replaces_processing_id,
                product_version=obs['product_version'],mapper_version=obs['mapper_version'],variable=variable,units=v['units'],
                reducer='class_fractions' if v['role']=='category' else 'area_mean',owner_h3=parent,cells=cells,
                grid=grid_for_cells(cells,crs,transform),native_resolution_m=resolution,native_grid=native_grid,
                time=time,science=science,quality=quality,min_valid_fraction=min_valid_fraction,test_only=obs['test_only'])
            stream.write(job.model_dump_json()+'\n');count+=1
    receipt=dict(plan_sha256=sha256(out),jobs=count,owner_resolution=8,output_resolution=12,
        aoi_sha256=digest(aoi),area_id=area_id,boundary_version=boundary_version,
        membership_file=membership_path.name,membership_sha256=sha256(membership_path),phase2_commit_uri=commit_uri,complete=True)
    out.with_suffix(out.suffix+'.receipt.json').write_text(json.dumps(receipt,indent=2))
    return receipt


