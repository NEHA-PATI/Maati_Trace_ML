import os,uuid
import pytest
from maati_h3.catalog import Catalog

@pytest.mark.skipif(not os.environ.get('TEST_H3_DATABASE_URL'),reason='Disposable PostgreSQL integration URL not configured')
def test_postgresql_claim_cancel(fixture_data):
    # Use a disposable DB only. No production schema is dropped or truncated.
    c=Catalog(os.environ['TEST_H3_DATABASE_URL']);c.migrate()
    build='integration-'+uuid.uuid4().hex
    ident=c.submit(fixture_data['job'],build,'integration',True)
    row=c.claim(build);assert row['id']==ident and c.heartbeat(row)
    assert c.cancel(ident,'integration') and not c.heartbeat(row)


