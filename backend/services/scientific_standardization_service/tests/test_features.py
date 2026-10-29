from services.scientific_standardization_service.features import Feature,resolve
import pytest

def row(ident="a",end="2020-01-02T00:00:00Z",available="2020-01-03T00:00:00Z",value=0.5):
    return {"observation_id":ident,"source_key":"s","product_version":"v1","mapper_version":"m1",
        "feature":"ndvi","value":value,"valid_fraction":0.9,"quality_status":"valid",
        "observed_start":end,"observed_end":end,"available_at":available,"time_kind":"instant","test_only":False}

def definition(**kwargs):
    return Feature(source_key="s",product_version="v1",mapper_version="m1",observation_feature="ndvi",**kwargs)

def test_later_publication_excluded_even_if_observation_is_old():
    result=resolve([row()],definition(),"2020-01-02T12:00:00Z")
    assert result["value"] is None

def test_future_observation_excluded():
    result=resolve([row(end="2020-01-05T00:00:00Z")],definition(),"2020-01-04T00:00:00Z")
    assert result["value"] is None

def test_missing_availability_excluded():
    result=resolve([row(available=None)],definition(),"2020-01-04T00:00:00Z")
    assert result["value"] is None

def test_staleness_and_missing_window():
    assert resolve([row()],definition(max_age_days=1),"2020-01-10T00:00:00Z")["reason"]=="stale"
    assert resolve([row()],definition(operation="mean",minimum_count=2),"2020-01-04T00:00:00Z")["reason"]=="incomplete_window"

def test_scene_tie_not_double_counted():
    rows=[row(),row("b",value=0.7)]
    rows[1]["valid_fraction"]=0.95
    result=resolve(rows,definition(),"2020-01-04T00:00:00Z")
    assert result["value"]==0.7 and result["count"]==1

def test_product_versions_do_not_mix():
    r=row();r["product_version"]="v2"
    assert resolve([r],definition(),"2020-01-04T00:00:00Z")["value"] is None


def test_forecast_selects_only_issue_known_at_cutoff():
    forecast=row(end="2020-01-05T00:00:00Z",available="2020-01-03T00:00:00Z",value=8)
    forecast.update(time_kind="forecast",observed_start="2020-01-04T00:00:00Z",issue_time="2020-01-03T00:00:00Z")
    future={**forecast,"observation_id":"future","issue_time":"2020-01-04T00:00:00Z","available_at":"2020-01-04T00:00:00Z","value":99}
    result=resolve([forecast,future],definition(forecast_horizon_hours=24),"2020-01-03T00:00:00Z")
    assert result["value"]==8

def test_sum_rejects_incomplete_temporal_coverage():
    r=row(end="2020-01-02T00:00:00Z",available="2020-01-02T00:00:00Z",value=10)
    r.update(time_kind="sum",observed_start="2020-01-01T00:00:00Z")
    result=resolve([r],definition(operation="sum",lookback_days=2),"2020-01-02T00:00:00Z")
    assert result["reason"]=="incomplete_temporal_coverage"

def test_sum_accepts_complete_interval_amount():
    r=row(end="2020-01-02T00:00:00Z",available="2020-01-02T00:00:00Z",value=10)
    r.update(time_kind="sum",observed_start="2020-01-01T00:00:00Z")
    assert resolve([r],definition(operation="sum",lookback_days=1),"2020-01-02T00:00:00Z")["value"]==10
