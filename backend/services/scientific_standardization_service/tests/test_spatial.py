import numpy as np
import pytest
from shapely.geometry import mapping
from services.scientific_standardization_service.spatial import build_weights,aggregate,cell_polygon,cover
from services.scientific_standardization_service.contracts import Recipe

def test_weights_conserve_area_and_constant_field(bundle,tmp_path):
    job,_,_=bundle
    weights=build_weights(job.grid,job.cells,tmp_path/"cache")
    assert weights["area_m2"].sum()==pytest.approx(weights["cell_area_m2"][0],rel=2e-4)
    arr=np.full((16,16),7.)
    rows=list(aggregate(arr,np.zeros_like(arr,dtype=np.uint8),Recipe(operation="identity",inputs=["x"],units="1"),job.cells,weights))
    assert rows[0]["value"]==pytest.approx(7)
    assert rows[0]["valid_fraction"]==pytest.approx(1,rel=2e-4)

def test_partial_coverage_does_not_count_as_full(bundle,tmp_path):
    job,_,_=bundle;weights=build_weights(job.grid,job.cells,tmp_path/"cache")
    arr=np.full((16,16),1.);flags=np.zeros((16,16),dtype=np.uint8)
    flags[:,:8]=2;arr[:,:8]=np.nan
    row=list(aggregate(arr,flags,Recipe(operation="identity",inputs=["x"],units="1",min_valid_fraction=0.99),job.cells,weights))[0]
    assert 0<row["valid_fraction"]<1
    assert row["value"] is None
    assert row["quality_status"]=="insufficient_support"

def test_category_shares_sum_to_one(bundle,tmp_path):
    job,_,_=bundle;weights=build_weights(job.grid,job.cells,tmp_path/"cache")
    arr=np.full((16,16),10.);arr[:,:8]=20
    row=list(aggregate(arr,np.zeros((16,16),dtype=np.uint8),
        Recipe(operation="identity",inputs=["x"],units="class",reducer="class_fractions"),job.cells,weights))[0]
    assert sum(row["class_fractions"].values())==pytest.approx(1)
    assert row["value"] is None

def test_overlap_cover_finds_tiny_boundary_polygon(bundle):
    job,_,_=bundle
    polygon=cell_polygon(job.cells[0])
    tiny=polygon.buffer(-0.00001)
    assert job.cells[0] in cover(mapping(tiny))

