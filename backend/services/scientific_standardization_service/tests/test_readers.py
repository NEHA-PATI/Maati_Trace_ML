import numpy as np
import pytest
import xarray as xr
from services.scientific_standardization_service.contracts import Layer
from services.scientific_standardization_service.readers import read_layer

def test_cf_packing_is_applied_once(bundle,tmp_path):
    job,_,_=bundle;g=job.grid;a,b,c,d,e,f=g.transform
    x=c+a*(np.arange(g.width)+0.5)
    y=f+e*(np.arange(g.height)+0.5)
    data=xr.Dataset({"temperature":(("time","y","x"),np.full((1,16,16),100,dtype=np.int16),
        {"scale_factor":0.1,"add_offset":270.,"_FillValue":-999})},
        coords={"x":x,"y":y,"time":[0]})
    path=tmp_path/"a.nc";data.to_netcdf(path,engine="h5netcdf")
    layer=Layer(asset_id="a",reader="cf",variable="temperature",x_coord="x",y_coord="y",
        selectors={"time":0},cf_crs="EPSG:32645",cf_grid_evidence="synthetic regular projected coordinates",
        scale=0.1,offset=270,scale_evidence="test CF packing",native_resolution_m=10,units="K")
    out=read_layer(path,layer,g)
    np.testing.assert_allclose(out,280)

def test_category_interpolation_rejected():
    with pytest.raises(ValueError):
        Layer(asset_id="x",scale=1,offset=0,scale_evidence="test data",units="class",
            kind="categorical",resampling="bilinear",native_resolution_m=10)

