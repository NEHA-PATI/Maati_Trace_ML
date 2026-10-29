import importlib.util
from pathlib import Path
import sys
import pytest

SERVICE_ROOT = Path(__file__).resolve().parents[1]
PHASE3_ROOT = Path(__file__).resolve().parents[2] / 'h3_observation_lakehouse_service'
sys.path.insert(0, str(SERVICE_ROOT))
sys.path.insert(0, str(PHASE3_ROOT))

from maati_features.contracts import Build
from maati_features.catalog import Catalog
from maati_features.storage import Store


@pytest.fixture
def fixture(tmp_path):
    path=Path(__file__).resolve().parents[4]/'examples/make_phase4_fixture.py'
    spec=importlib.util.spec_from_file_location('fixture_maker',path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    build,root=module.make(tmp_path/'raw')
    return Build.model_validate(build),root,Store((tmp_path/'store').as_uri())


@pytest.fixture
def catalog(tmp_path):
    c=Catalog('sqlite:///'+str(tmp_path/'catalog.db'));c.migrate();return c


