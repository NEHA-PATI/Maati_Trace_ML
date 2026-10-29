"""Opt-in integration; use an empty disposable test database. Tests only their own rows."""
import os
import pytest
from maati_features.catalog import Catalog,runs,events


@pytest.mark.skipif(not os.environ.get('TEST_FEATURE_DATABASE_URL'),reason='No dedicated PostgreSQL integration database configured')
def test_postgresql_claim_and_fence(fixture):
    import uuid
    b,_,_=fixture;b=b.model_copy(update={'release':'integration-'+uuid.uuid4().hex})
    c=Catalog(os.environ['TEST_FEATURE_DATABASE_URL']);c.migrate();ident=c.submit(b,'integration-test')
    try:
        row=c.claim(b.release)
        assert row['id']==ident and c.heartbeat(row)
        assert c.cancel(ident,'integration-test')
        assert not c.heartbeat(row)
    finally:
        with c.engine.begin() as conn:
            conn.execute(events.delete().where(events.c.run_id==ident))
            conn.execute(runs.delete().where(runs.c.id==ident))


