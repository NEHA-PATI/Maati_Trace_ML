import os,uuid
import pytest
from maati_labels.catalog import Catalog,runs,events
from maati_labels.contracts import Work,Asset


@pytest.mark.skipif(not os.environ.get('TEST_LABEL_DATABASE_URL'),reason='Dedicated PostgreSQL integration database not configured')
def test_postgresql_claim_fencing(setup):
    s=setup;b=s['build']().model_copy(update={'release':'pg-test-'+uuid.uuid4().hex})
    # Queue semantics only; these fake assets are never executed or published.
    a=Asset(uri='file:///not-read',sha256='0'*64,bytes=1);w=Work(build=b,anchors=a,snapshot=a)
    c=Catalog(os.environ['TEST_LABEL_DATABASE_URL']);c.migrate();ident=c.submit(w,'test')
    try:
        row=c.claim(b.release);assert row['id']==ident and c.heartbeat(row)
        assert c.cancel(ident,'test') and not c.heartbeat(row)
    finally:
        with c.engine.begin() as conn:
            conn.execute(events.delete().where(events.c.entity_id==ident));conn.execute(runs.delete().where(runs.c.id==ident))


