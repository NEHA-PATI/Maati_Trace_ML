"""Regional WGS84 evidence footprint to explicit H3 cells. No whole-farm label broadcast."""
import h3
from shapely.geometry import shape,Polygon
from shapely import transform
from pyproj import Transformer


def map_support(geometry,cells):
    g=shape(geometry)
    if g.is_empty or not g.is_valid or g.geom_type not in ('Point','Polygon','MultiPolygon'):raise ValueError('VALID_POINT_OR_POLYGON_REQUIRED')
    x0,y0,x1,y1=g.bounds
    if not(-180<=x0<=x1<=180 and -70<=y0<=y1<=70) or x1-x0>5 or y1-y0>5:raise ValueError('REGIONAL_NONPOLAR_NONANTIMERIDIAN_GEOMETRY_REQUIRED')
    if len(str(geometry))>2000000:raise ValueError('GEOMETRY_VERTEX_BUDGET')
    if g.geom_type=='Point':
        cell=h3.latlng_to_cell(g.y,g.x,12)
        if cell not in cells:raise ValueError('POINT_NOT_IN_DECLARED_CELLS')
        return [{'h3_index':cell,'coverage_fraction':0.,'intersection_area_m2':0.,'support_kind':'point'}]
    project=Transformer.from_crs(4326,6933,always_xy=True).transform
    projected=transform(g.segmentize(.001),project,interleaved=False)
    output=[]
    for cell in sorted(cells):
        poly=Polygon([(lon,lat) for lat,lon in h3.cell_to_boundary(cell)])
        cp=transform(poly.segmentize(.001),project,interleaved=False)
        area=projected.intersection(cp).area
        if area>1e-8:output.append({'h3_index':cell,'coverage_fraction':min(1.,area/cp.area),'intersection_area_m2':area,'support_kind':'polygon'})
    if not output:raise ValueError('NO_EVIDENCE_CELL_INTERSECTION')
    return output


