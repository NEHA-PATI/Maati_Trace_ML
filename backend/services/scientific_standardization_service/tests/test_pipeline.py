import json
from pathlib import Path
import pytest
import pyarrow.parquet as pq
from services.scientific_standardization_service.pipeline import execute
from services.scientific_standardization_service.storage import load_manifest
from services.scientific_standardization_service.contracts import Job
from services.scientific_standardization_service.features import build_table

def test_end_to_end_and_idempotent_repeat(bundle,tmp_path):
    job,manifest,lake=bundle
    first=execute(job,manifest,tmp_path/"outputs",tmp_path/"cache",[lake.as_uri()],True)
    second=execute(job,manifest,tmp_path/"outputs",tmp_path/"cache",[lake.as_uri()],True)
    assert first==second
    row=pq.read_table(first/"observations.parquet").to_pylist()[0]
    assert row["value"]==pytest.approx(0.6,abs=1e-6)
    assert row["test_only"] is True
    assert (first/"ndvi.tif").exists()
    assert json.loads((first/"commit.json").read_text())["rows"]==1
    defs={"ndvi_latest":{"source_key":"sentinel_2_l2a","product_version":"synthetic-v1",
        "mapper_version":"test-v1","observation_feature":"ndvi"}}
    out=build_table([first/"observations.parquet"],defs,[{"h3_index":job.cells[0],"cutoff":"2020-01-03T00:00:00Z"}],
        tmp_path/"features.parquet",allow_test=True)
    assert pq.read_table(out).to_pylist()[0]["ndvi_latest"]==pytest.approx(0.6)

def test_test_data_requires_opt_in(bundle,tmp_path):
    job,manifest,lake=bundle
    with pytest.raises(ValueError,match="TEST_INPUT"):
        execute(job,manifest,tmp_path/"o",tmp_path/"c",[lake.as_uri()])

def test_modified_raw_object_rejected(bundle,tmp_path):
    job,manifest,lake=bundle
    path=lake/"raw/test/red.tif"
    path.write_bytes(path.read_bytes()+b"corruption")
    with pytest.raises(ValueError,match="SIZE|INTEGRITY"):
        execute(job,manifest,tmp_path/"o",tmp_path/"c",[lake.as_uri()],True)
    assert not list((tmp_path/"o").glob("*/commit.json"))

def test_changed_recipe_changes_identity(bundle,tmp_path):
    job,manifest,lake=bundle
    first=execute(job,manifest,tmp_path/"o",tmp_path/"c",[lake.as_uri()],True)
    value=job.model_dump(mode="json");value["recipes"]["ndvi"]["min_valid_fraction"]=0.9
    second=execute(Job.model_validate(value),manifest,tmp_path/"o",tmp_path/"c",[lake.as_uri()],True)
    assert first!=second

def test_nonallowlisted_root_is_rejected(bundle,tmp_path):
    job,manifest,lake=bundle
    with pytest.raises(ValueError,match="ALLOWLISTED"):
        execute(job,manifest,tmp_path/"o",tmp_path/"c",["file:///elsewhere"],True)

