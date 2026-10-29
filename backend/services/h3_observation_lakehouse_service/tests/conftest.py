import json
from pathlib import Path
import sys
import pytest

SERVICE_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVICE_ROOT))

from maati_h3.planner import plan
from maati_h3.contracts import Job,digest
from maati_h3.catalog import Catalog
from maati_h3.store import Store
from maati_h3.engine import execute

EXAMPLES=Path(__file__).resolve().parents[4]/'examples'
sys.path.insert(0,str(EXAMPLES))
from make_fixture import make_fixture

@pytest.fixture(scope='session')
def fixture_data(tmp_path_factory):
    base=tmp_path_factory.mktemp('phase3')
    raw,aoi=make_fixture(base/'raw')
    output=base/'plan.jsonl'
    receipt=plan((raw/'commit.json').as_uri(),aoi,'soil_moisture',output,[raw.as_uri()],allow_test=True)
    assert receipt['jobs']>=1
    job=Job.model_validate_json(output.read_text().splitlines()[0])
    store=Store((base/'objects').as_uri())
    cache=base/'cache'
    product=execute(job,store,cache,[raw.as_uri()],'test-build')
    return dict(base=base,raw=raw,aoi=aoi,job=job,store=store,product=product,cache=cache)

@pytest.fixture
def catalog(tmp_path):
    c=Catalog('sqlite:///'+str(tmp_path/'catalog.sqlite'));c.migrate();return c

@pytest.fixture
def published(catalog,fixture_data):
    f=fixture_data
    ident=catalog.submit(f['job'],'test-build','test',allow_test=True)
    row=catalog.claim('test-build')
    result=catalog.publish(row,f['product'],f['store'])
    return result['snapshot_id']


