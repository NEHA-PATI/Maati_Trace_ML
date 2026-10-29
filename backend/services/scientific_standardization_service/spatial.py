from pathlib import Path
import numpy as np
import h3
from shapely.geometry import Polygon, mapping, shape
from shapely import transform as _transform

def project(function,geometry):
    return _transform(geometry,function,interleaved=False)

from pyproj import Transformer
from rasterio.transform import Affine
from .contracts import digest


def cover(geojson, max_cells=50000):
    geom=shape(geojson)
    if geom.geom_type not in {"Polygon","MultiPolygon"} or not geom.is_valid or geom.is_empty:
        raise ValueError("VALID_POLYGON_REQUIRED")
    w,s,e,n=geom.bounds
    if e-w>2 or n-s>2 or s < -80 or n>80:
        raise ValueError("SPLIT_LARGE_OR_POLAR_OR_ANTIMERIDIAN_AOI")
    # Area estimate guards the experimental fill from statewide allocations.
    tr=Transformer.from_crs(4326,6933,always_xy=True).transform
    estimate=project(tr,geom).area / h3.average_hexagon_area(12,unit="m^2")
    if estimate>max_cells*0.75:
        raise ValueError("AOI_TOO_LARGE_SPLIT_BEFORE_H3_FILL")
    h3_shape = h3.geo_to_h3shape(mapping(geom))
    if hasattr(h3, "h3shape_to_cells_experimental"):
        cells=h3.h3shape_to_cells_experimental(h3_shape,12,contain="overlap")
    else:
        # h3-py 4.1 exposes only containment. Preserve the overlap contract
        # for small/edge AOIs by adding cells containing the geometry centroid
        # and boundary sample points; newer h3-py uses the exact experimental
        # overlap API above.
        cells=set(h3.h3shape_to_cells(h3_shape,12))
        points=[geom.representative_point()]
        points.extend(geom.boundary.interpolate(i / 16, normalized=True) for i in range(16))
        for point in points:
            cells.add(h3.latlng_to_cell(point.y, point.x, 12))
    if len(cells)>max_cells:
        raise ValueError("TOO_MANY_H3_CELLS")
    return sorted(cells)


def cell_polygon(cell):
    return Polygon([(lon,lat) for lat,lon in h3.cell_to_boundary(cell)])


def build_weights(grid,cells,cache_dir):
    """Planar equal-area intersections, with densified transformed edges."""
    key=digest({"grid":grid.model_dump(),"cells":cells,"method":"equal-area-6933-densified-v1"})
    path=Path(cache_dir)/(key+".npz")
    if path.exists():
        with np.load(path,allow_pickle=False) as d:
            return {k:d[k] for k in d.files}
    affine=Affine(*grid.transform)
    to_area=Transformer.from_crs(grid.crs,6933,always_xy=True).transform
    geo_area=Transformer.from_crs(4326,6933,always_xy=True).transform
    geo_grid=Transformer.from_crs(4326,grid.crs,always_xy=True).transform
    spacing=min(abs(affine.a),abs(affine.e))/4
    outer=Polygon([affine*(0,0),affine*(grid.width,0),affine*(grid.width,grid.height),affine*(0,grid.height)])
    footprint=project(to_area,outer.segmentize(spacing))
    ci=[];pi=[];weights=[];areas=[]
    for index,cell in enumerate(cells):
        polygon=cell_polygon(cell).segmentize(0.0001)
        cell_area=project(geo_area,polygon)
        areas.append(cell_area.area)
        if cell_area.difference(footprint).area > max(0.05,cell_area.area*1e-5):
            raise ValueError("GRID_MUST_INCLUDE_FULL_OWNER_CELLS_ADD_HALO")
        local=project(geo_grid,polygon)
        left,bottom,right,top=local.bounds
        x0,y0=~affine*(left,top);x1,y1=~affine*(right,bottom)
        for row in range(max(0,int(np.floor(y0))-1),min(grid.height,int(np.ceil(y1))+1)):
            for col in range(max(0,int(np.floor(x0))-1),min(grid.width,int(np.ceil(x1))+1)):
                pixel=Polygon([affine*(col,row),affine*(col+1,row),affine*(col+1,row+1),affine*(col,row+1)])
                area=cell_area.intersection(project(to_area,pixel.segmentize(spacing))).area
                if area>1e-8:
                    ci.append(index);pi.append(row*grid.width+col);weights.append(area)
                    if len(weights)>5_000_000:
                        raise ValueError("CROSSWALK_TOO_LARGE_SPLIT_SHARD")
    result={"cell_index":np.asarray(ci,dtype="int32"),"pixel_index":np.asarray(pi,dtype="int32"),
        "area_m2":np.asarray(weights,dtype="float64"),"cell_area_m2":np.asarray(areas,dtype="float64")}
    # Check no coverage is silently lost or counted twice in the numerical projection.
    observed=np.bincount(result["cell_index"],weights=result["area_m2"],minlength=len(cells))
    if not np.allclose(observed,result["cell_area_m2"],rtol=2e-4,atol=0.1):
        raise ValueError("CROSSWALK_AREA_CONSERVATION_FAILURE")
    path.parent.mkdir(parents=True,exist_ok=True)
    import uuid,os
    temporary=path.with_suffix("."+str(uuid.uuid4())+".npz")
    np.savez_compressed(temporary,**result)
    os.replace(temporary,path)
    return result


def aggregate(values,flags,recipe,cells,weights):
    flat=values.ravel();quality=flags.ravel()
    ci=weights["cell_index"];pi=weights["pixel_index"];area=weights["area_m2"]
    valid=np.isfinite(flat[pi]) & (quality[pi]==0)
    count=len(cells)
    valid_area=np.bincount(ci[valid],weights=area[valid],minlength=count)
    sums=np.bincount(ci[valid],weights=area[valid]*flat[pi[valid]],minlength=count)
    invalid_areas={bit:np.bincount(ci[(quality[pi]&bit)>0],weights=area[(quality[pi]&bit)>0],minlength=count) for bit in [1,2,4]}
    pixel_counts=np.bincount(ci[valid],minlength=count)
    for index,cell in enumerate(cells):
        cell_area=float(weights["cell_area_m2"][index])
        fraction=float(np.clip(valid_area[index]/cell_area,0,1))
        good=valid_area[index]>0 and fraction+1e-10>=recipe.min_valid_fraction
        classes=None;value=None
        if recipe.reducer=="area_mean" and good:
            value=float(sums[index]/valid_area[index])
        elif recipe.reducer=="class_fractions" and good:
            sel=(ci==index)&valid
            categories=flat[pi[sel]]
            classes={str(int(k)):float(area[sel][categories==k].sum()/valid_area[index]) for k in np.unique(categories)}
        yield {"h3_index":cell,"h3_resolution":12,"value":value,"class_fractions":classes,
            "valid_area_m2":float(valid_area[index]),"cell_area_m2":cell_area,
            "valid_fraction":fraction,"nodata_area_m2":float(invalid_areas[1][index]),
            "qa_rejected_area_m2":float(invalid_areas[2][index]),
            "numeric_rejected_area_m2":float(invalid_areas[4][index]),
            "contributing_analysis_pixels":int(pixel_counts[index]),
            "quality_status":"valid" if good else ("no_valid_support" if valid_area[index]==0 else "insufficient_support")}
