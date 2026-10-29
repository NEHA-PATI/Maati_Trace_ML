import numpy as np
import rasterio
from rasterio.transform import Affine, from_origin
from rasterio.warp import reproject, transform_bounds, Resampling
from rasterio.windows import from_bounds, Window
import xarray as xr


def _unpack(raw, layer):
    arr=np.asarray(raw,dtype=np.float64)
    valid=np.isfinite(arr)
    for x in layer.nodata:
        valid &= arr!=x
    out=arr*layer.scale+layer.offset
    out[~valid]=np.nan
    return out


def _align(values, transform, crs, grid, layer):
    target=Affine(*grid.transform)
    # Compare source-pixel and target-pixel physical support in metres near shard centre.
    from pyproj import Transformer, Geod
    geod=Geod(ellps="WGS84")
    to_geo=Transformer.from_crs(grid.crs,"EPSG:4326",always_xy=True)
    x,y=target * (grid.width/2,grid.height/2)
    p=to_geo.transform(x,y)
    px=to_geo.transform(x+target.a,y)
    py=to_geo.transform(x,y+target.e)
    target_m=min(abs(geod.inv(*p,*px)[2]),abs(geod.inv(*p,*py)[2]))
    if target_m < layer.native_resolution_m*0.8 and not layer.allow_finer_grid:
        raise ValueError("FINER_GRID_REQUIRES_EXPLICIT_SAMPLING_POLICY")
    out=np.full((grid.height,grid.width),np.nan,dtype="float64")
    reproject(values,out,src_transform=transform,src_crs=crs,src_nodata=np.nan,
        dst_transform=target,dst_crs=grid.crs,dst_nodata=np.nan,
        resampling=getattr(Resampling,layer.resampling),num_threads=1)
    return out


def read_layer(path, layer, grid):
    if layer.reader=="cf":
        return read_cf(path,layer,grid)
    with rasterio.open(path) as parent:
        if parent.driver=="VRT":
            raise ValueError("EXTERNAL_REFERENCE_INPUT_BLOCKED")
        if layer.subdataset is not None:
            if layer.subdataset>=len(parent.subdatasets):
                raise ValueError("SUBDATASET_NOT_FOUND")
            dataset=parent.subdatasets[layer.subdataset]
        else:
            dataset=path
    with rasterio.open(dataset) as src:
        if not src.crs or src.transform.b or src.transform.d:
            raise ValueError("SOURCE_GRID_REQUIRES_REVIEWED_MAPPER")
        gt=Affine(*grid.transform)
        bounds=(gt.c,gt.f+gt.e*grid.height,gt.c+gt.a*grid.width,gt.f)
        b=transform_bounds(grid.crs,src.crs,*bounds,densify_pts=21)
        corners=[(~src.transform) * (x,y) for x in (b[0],b[2]) for y in (b[1],b[3])]
        c0=max(0,int(np.floor(min(p[0] for p in corners)))-2)
        r0=max(0,int(np.floor(min(p[1] for p in corners)))-2)
        c1=min(src.width,int(np.ceil(max(p[0] for p in corners)))+2)
        r1=min(src.height,int(np.ceil(max(p[1] for p in corners)))+2)
        if c1<=c0 or r1<=r0:
            return np.full((grid.height,grid.width),np.nan)
        if (c1-c0)*(r1-r0)>4_194_304:
            raise ValueError("SOURCE_WINDOW_TOO_LARGE_SPLIT_SHARD")
        win=Window(c0,r0,c1-c0,r1-r0)
        raw=src.read(layer.band,window=win,masked=True)
        arr=_unpack(raw.filled(np.nan).astype(float) if raw.dtype.kind=="f" else raw.astype(float).filled(np.nan),layer)
        return _align(arr,src.window_transform(win),src.crs,grid,layer)


def read_cf(path, layer, grid):
    # Packing is disabled so the reviewed job applies scale/offset exactly once.
    with open(path,"rb") as check:
        engine="scipy" if check.read(3)==b"CDF" else "h5netcdf"
    with xr.open_dataset(path,engine=engine,decode_cf=False,mask_and_scale=False) as ds:
        variable=ds[layer.variable].isel(layer.selectors)
        x=np.asarray(ds[layer.x_coord].values,dtype=float)
        y=np.asarray(ds[layer.y_coord].values,dtype=float)
        if x.ndim!=1 or y.ndim!=1 or len(x)<2 or len(y)<2:
            raise ValueError("CURVILINEAR_OR_SINGLE_COORDINATE_GRID_REQUIRES_MAPPER")
        if set(variable.dims)!={layer.x_coord,layer.y_coord}:
            raise ValueError("SELECT_EXACT_TIME_AND_DEPTH_BEFORE_READING")
        if not np.allclose(np.diff(x),np.diff(x)[0]) or not np.allclose(np.diff(y),np.diff(y)[0]):
            raise ValueError("NONREGULAR_CF_GRID")
        if abs(x[-1]-x[0])>360 or ("4326" in layer.cf_crs and x.max()>180):
            raise ValueError("LONGITUDE_WRAP_REQUIRES_EXPLICIT_NORMALIZATION")
        gt=Affine(*grid.transform)
        bounds=transform_bounds(grid.crs,layer.cf_crs,gt.c,gt.f+gt.e*grid.height,gt.c+gt.a*grid.width,gt.f,densify_pts=21)
        xi=np.flatnonzero((x>=bounds[0]-abs(x[1]-x[0])*2)&(x<=bounds[2]+abs(x[1]-x[0])*2))
        yi=np.flatnonzero((y>=bounds[1]-abs(y[1]-y[0])*2)&(y<=bounds[3]+abs(y[1]-y[0])*2))
        if not len(xi) or not len(yi):
            return np.full((grid.height,grid.width),np.nan)
        if len(xi)*len(yi)>4_194_304:
            raise ValueError("SOURCE_WINDOW_TOO_LARGE_SPLIT_SHARD")
        raw=variable.isel({layer.x_coord:slice(xi[0],xi[-1]+1),layer.y_coord:slice(yi[0],yi[-1]+1)}).transpose(layer.y_coord,layer.x_coord).values
        dx=float(x[1]-x[0]);dy=float(y[1]-y[0])
        x=x[xi];y=y[yi]
        nodata=list(layer.nodata)
        for key in ["_FillValue","missing_value"]:
            if key in variable.attrs:
                nodata.extend(np.asarray(variable.attrs[key]).reshape(-1).tolist())
        values=_unpack(raw,layer.model_copy(update={"nodata":nodata}))
        if dx<0:
            x=x[::-1];values=values[:,::-1]
        if dy>0:
            y=y[::-1];values=values[::-1,:]
        transform=from_origin(x[0]-abs(dx)/2,y[0]+abs(dy)/2,abs(dx),abs(dy))
        return _align(values,transform,layer.cf_crs,grid,layer)


