import numpy as np
import pytest
from shapely.geometry import mapping
from services.scientific_standardization_service.context import terrain_slope_aspect,vector_context
from services.scientific_standardization_service.spatial import cell_polygon

def test_dem_plane_and_flat_aspect():
    z=np.tile(np.arange(5)*10.,(5,1))
    slope,aspect=terrain_slope_aspect(z,10,10)
    assert slope[2,2]==pytest.approx(45)
    assert aspect[2,2]==pytest.approx(270)
    _,flat=terrain_slope_aspect(np.zeros((5,5)),10,10)
    assert np.isnan(flat).all()

def test_polygon_membership(bundle):
    job,_,_=bundle;cell=job.cells[0]
    fc={"type":"FeatureCollection","features":[{"type":"Feature","properties":{"id":"basin1"},
        "geometry":mapping(cell_polygon(cell))}]}
    rows=vector_context([cell],fc,"EPSG:32645","id")
    assert rows[0]["area_fractions"]["basin1"]==pytest.approx(1)

