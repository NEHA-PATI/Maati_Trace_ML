"""Synthetic Phase 2-compatible handoff, for installation/integration validation only."""
from pathlib import Path
import hashlib,json,sys
import numpy as np
import rasterio
from rasterio.transform import from_origin
import h3
from pyproj import Transformer


def make_fixture(directory):
    root=Path(directory).resolve();root.mkdir(parents=True,exist_ok=True)
    parent=h3.latlng_to_cell(21.5,84.0,8)
    lat,lon=h3.cell_to_latlng(parent)
    x,y=Transformer.from_crs(4326,32645,always_xy=True).transform(lon,lat)
    transform=from_origin(x-2000,y+2000,100,100)
    for name,data,dtype,nodata in [('soil_moisture.tif',np.full((40,40),.25),'float64',np.nan),('soil_moisture.quality.tif',np.zeros((40,40)),'uint8',None)]:
        with rasterio.open(root/name,'w',driver='GTiff',height=40,width=40,count=1,dtype=dtype,crs='EPSG:32645',transform=transform,nodata=nodata) as ds:ds.write(data.astype(dtype),1)
    variable=dict(name='soil_moisture',units='m3 m-3',role='measurement',format='COG',file='soil_moisture.tif',quality_file='soil_moisture.quality.tif',crs='EPSG:32645',transform=list(transform)[:6],width=40,height=40,native_width=40,native_height=40)
    obs=dict(schema_version='phase2.standardized.v1',processing_id='synthetic-phase2-001',source_key='synthetic',item_identity='scene-001',product_version='test',mapper_version='1',test_only=True,temporal_kind='instant',observed_start='2020-01-01T00:00:00Z',observed_end='2020-01-01T00:00:00Z',available_at='2020-01-02T00:00:00Z',issue_time=None,availability_evidence='synthetic-test-only',observations=[variable])
    (root/'observations.json').write_text(json.dumps(obs,indent=2))
    files={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in root.iterdir() if p.is_file() and p.name in ['soil_moisture.tif','soil_moisture.quality.tif','observations.json']}
    (root/'commit.json').write_text(json.dumps(dict(schema_version='phase2.commit.v1',processing_id=obs['processing_id'],test_only=True,files=files),indent=2))
    aoi={'type':'Polygon','coordinates':[[[lon-.00003,lat-.00003],[lon+.00003,lat-.00003],[lon+.00003,lat+.00003],[lon-.00003,lat+.00003],[lon-.00003,lat-.00003]]]}
    (root/'aoi.geojson').write_text(json.dumps(aoi))
    return root,aoi


if __name__=='__main__':
    root,aoi=make_fixture(sys.argv[1] if len(sys.argv)>1 else 'work/fixture')
    print(json.dumps({'input_root':root.as_uri(),'commit_uri':(root/'commit.json').as_uri(),'aoi':str(root/'aoi.geojson')}))


