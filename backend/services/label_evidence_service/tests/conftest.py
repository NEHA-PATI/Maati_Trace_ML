from datetime import datetime,timezone
from pathlib import Path
import importlib.util,json
import pytest
from maati_labels.catalog import Catalog
from maati_labels.storage import Store
from maati_labels.contracts import Target,Review,Build
from maati_labels.runtime import ingest


@pytest.fixture
def setup(tmp_path,monkeypatch):
    monkeypatch.setenv('LABEL_TEST_MODE','1')
    path=Path(__file__).resolve().parents[3]/'scripts/make_phase5_fixture.py'
    spec=importlib.util.spec_from_file_location('maker',path);module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    root,manifest=module.make(tmp_path/'fixture')
    c=Catalog('sqlite:///'+str(tmp_path/'labels.db'));c.migrate();store=Store((tmp_path/'store').as_uri())
    target=Target.model_validate_json((root/'target.json').read_text());tid=c.register_target(target,'writer');c.target_state(tid,'active','reviewer','Independent synthetic target review.')
    ids={};rids={};review=Review.model_validate_json((root/'approve.json').read_text())
    for file in manifest['evidence_files']:
        ident=ingest(c,json.loads((root/file).read_text()),[root.as_uri()],'writer');ids[file]=ident;rids[file]=c.review(ident,review,'reviewer')
    def build(**kw):
        return Build(release=manifest['release'],target_id=tid,fixture_anchors=manifest['anchor_asset'],knowledge_cutoff=datetime.now(timezone.utc),test_only=True,**kw)
    return dict(catalog=c,store=store,root=root,manifest=manifest,target=target,ids=ids,review_ids=rids,build=build,review=review)


