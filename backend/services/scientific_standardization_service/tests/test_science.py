import numpy as np
import pytest
from services.scientific_standardization_service.science import compute,deaccumulate
from services.scientific_standardization_service.contracts import Recipe,Layer,TimeSupport,Job

def layer():
    return Layer(asset_id="x",scale=1,offset=0,scale_evidence="Already physical",units="1",native_resolution_m=10)

def test_ratio_uses_scaled_values_and_zero_denominator():
    recipe=Recipe(operation="normalized_difference",inputs=["nir","red"],units="1")
    out,flags=compute(recipe,{"nir":np.array([[0.4,0]]),"red":np.array([[0.1,0]])},{"nir":layer(),"red":layer()})
    assert out[0,0]==pytest.approx(0.6)
    assert np.isnan(out[0,1]) and flags[0,1]==4

def test_qa_bitfields_not_decimal_thresholds():
    recipe=Recipe(operation="identity",inputs=["x"],units="1",quality=[
        {"layer":"qa","mode":"reject_bits","bits":[3,4],"reason":"cloud shadow"}])
    out,flags=compute(recipe,{"x":np.array([[1.,2.,3.]]),"qa":np.array([[0,8,16]])},{"x":layer()})
    assert out[0,0]==1
    assert np.isnan(out[0,1:]).all()
    assert (flags[0,1:]==2).all()

def test_missing_data_remains_missing_not_zero():
    recipe=Recipe(operation="identity",inputs=["x"],units="1")
    out,flags=compute(recipe,{"x":np.array([[np.nan,0.]])},{"x":layer()})
    assert flags[0,0]==1 and flags[0,1]==0 and out[0,1]==0

def test_one_accumulation_cycle():
    amount,hours=deaccumulate([1,3,6],[1,2,3])
    np.testing.assert_equal(amount,[1,2,3])
    np.testing.assert_equal(hours,[1,1,1])
    with pytest.raises(ValueError):
        deaccumulate([1,2,1],[1,2,1])

def test_time_contract_prevents_leakage():
    with pytest.raises(ValueError):
        TimeSupport(kind="instant",start="2020-01-02T00:00:00Z",end="2020-01-02T00:00:00Z",
            available_at="2020-01-01T00:00:00Z",availability_evidence="bad example")
    with pytest.raises(ValueError):
        TimeSupport(kind="forecast",start="2020-01-02T00:00:00Z",end="2020-01-03T00:00:00Z")



def test_bsi_four_band_recipe():
    recipe=Recipe(operation="bsi",inputs=["swir","red","nir","blue"],units="1")
    arrays={k:np.array([[v]]) for k,v in [("swir",0.3),("red",0.2),("nir",0.4),("blue",0.1)]}
    out,flags=compute(recipe,arrays,{k:layer() for k in arrays})
    assert out[0,0]==pytest.approx(0) and flags[0,0]==0
