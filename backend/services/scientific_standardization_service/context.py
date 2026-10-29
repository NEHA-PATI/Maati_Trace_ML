"""Reusable context kernels. The main raster job API does not dispatch vector jobs."""
import math
import numpy as np
from shapely.geometry import shape
from shapely import transform as transform_geom
from pyproj import Transformer,CRS
from .spatial import cell_polygon

def terrain_slope_aspect(elevation, pixel_width_m, pixel_height_m):
    """Caller supplies a projected-metre DEM including its derivative halo."""
    if pixel_width_m<=0 or pixel_height_m<=0:
        raise ValueError("Positive metre spacing required")
    z=np.asarray(elevation,dtype=float)
    if z.ndim!=2 or min(z.shape)<3:
        raise ValueError("DEM requires at least 3x3 including halo")
    dz_drow,dz_dx=np.gradient(z,pixel_height_m,pixel_width_m)
    dz_dnorth=-dz_drow
    slope=np.degrees(np.arctan(np.hypot(dz_dx,dz_dnorth)))
    aspect=(np.degrees(np.arctan2(-dz_dx,-dz_dnorth))+360)%360
    aspect[np.hypot(dz_dx,dz_dnorth)<1e-12]=np.nan
    slope[[0,-1],:]=np.nan;slope[:,[0,-1]]=np.nan
    aspect[[0,-1],:]=np.nan;aspect[:,[0,-1]]=np.nan
    return slope,aspect

def vector_context(cells,feature_collection,metric_crs,id_field,kind="polygon",search_radius_m=10000):
    """Bounded regional vector subset; CRS must use metre units. No district-wide file scan."""
    crs=CRS.from_user_input(metric_crs)
    if not crs.is_projected or any(abs(a.unit_conversion_factor-1)>1e-8 for a in crs.axis_info[:2]):
        raise ValueError("Projected metre CRS required")
    if len(cells)>50000 or len(feature_collection["features"])>100000:
        raise ValueError("Split vector context shard")
    project=Transformer.from_crs(4326,crs,always_xy=True).transform
    objects=[]
    for feature in feature_collection["features"]:
        geom=shape(feature["geometry"])
        if not geom.is_valid:
            raise ValueError("Invalid vector geometry; repair with a recorded version")
        objects.append((feature["properties"][id_field],transform_geom(geom,project,interleaved=False)))
    rows=[]
    for cell in cells:
        polygon=transform_geom(cell_polygon(cell),project,interleaved=False)
        if kind=="polygon":
            fractions={str(ident):polygon.intersection(geom).area/polygon.area
                for ident,geom in objects if polygon.intersects(geom)}
            rows.append({"h3_index":cell,"area_fractions":fractions})
        elif kind=="line":
            distances=[(polygon.distance(geom),str(ident)) for ident,geom in objects]
            near=min(distances,default=(math.inf,None))
            rows.append({"h3_index":cell,"nearest_id":near[1] if near[0]<=search_radius_m else None,
                "distance_m":near[0] if near[0]<=search_radius_m else None,
                "search_radius_m":search_radius_m})
        else:
            raise ValueError("Unknown vector context kind")
    return rows

