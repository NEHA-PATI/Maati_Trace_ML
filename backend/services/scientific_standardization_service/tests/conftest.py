import hashlib
import json
from pathlib import Path
import h3
import numpy as np
import pytest
import rasterio
from pyproj import Transformer
from rasterio.transform import from_origin
from services.scientific_standardization_service.contracts import Job

def make_fixture(root):
    root=Path(root);lake=root/"lake";lake.mkdir(parents=True,exist_ok=True)
    cell=h3.latlng_to_cell(20.3,85.8,12)
    lat,lon=h3.cell_to_latlng(cell)
    x,y=Transformer.from_crs(4326,32645,always_xy=True).transform(lon,lat)
    transform=from_origin(x-80,y+80,10,10)
    records=[];layers={}
    for name,value,kind,scale in [("red",1000,"continuous",0.0001),("nir",4000,"continuous",0.0001),("scl",4,"categorical",1)]:
        path=lake/"raw"/"test"/(name+".tif");path.parent.mkdir(parents=True,exist_ok=True)
        with rasterio.open(path,"w",driver="GTiff",height=16,width=16,count=1,dtype="uint16",
            crs="EPSG:32645",transform=transform,nodata=0) as ds:
            ds.write(np.full((16,16),value,dtype="uint16"),1)
        sha=hashlib.sha256(path.read_bytes()).hexdigest()
        records.append({"id":name,"source_key":"sentinel_2_l2a","storage_root":lake.as_uri(),
            "raw_key":path.relative_to(lake).as_posix(),"expected_sha256":sha,
            "expected_bytes":path.stat().st_size,"state":"verified",
            "result":{"state":"verified","actual_sha256":sha,"actual_bytes":path.stat().st_size}})
        layers[name]={"asset_id":name,"scale":scale,"offset":0,"scale_evidence":"Synthetic fixture metadata",
            "units":"1","kind":kind,"native_resolution_m":10,"nodata":[0]}
    job=Job.model_validate({"source_key":"sentinel_2_l2a","product_version":"synthetic-v1",
        "mapper_version":"test-v1","mapper_review":"synthetic test fixture only","test_only":True,
        "area_id":"test-area","boundary_version":"test-v1",
        "grid":{"crs":"EPSG:32645","transform":list(transform)[:6],"width":16,"height":16},
        "cells":[cell],"time":{"kind":"instant","start":"2020-01-01T10:00:00Z","end":"2020-01-01T10:00:00Z",
            "available_at":"2020-01-02T10:00:00Z","availability_evidence":"synthetic fixed clock"},
        "layers":layers,"recipes":{"ndvi":{"operation":"normalized_difference","inputs":["nir","red"],"units":"1",
            "quality":[{"layer":"scl","mode":"allow_values","values":[4,5,6],"reason":"synthetic clear classes"}],
            "valid_min":-1,"valid_max":1}}})
    manifest=root/"manifest.jsonl"
    manifest.write_text("\n".join(json.dumps(r) for r in records)+"\n")
    return job,manifest,lake

@pytest.fixture
def bundle(tmp_path):
    return make_fixture(tmp_path)

