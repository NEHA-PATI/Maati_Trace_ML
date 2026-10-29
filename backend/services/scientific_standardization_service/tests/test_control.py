"""Database test is explicitly skipped unless an isolated PostgreSQL DSN is supplied."""
import os
import uuid
import pytest

@pytest.mark.skipif(not os.getenv("PHASE3_TEST_DATABASE_URL"),reason="PostgreSQL integration DSN required")
def test_worker_lease_fencing(monkeypatch):
    from services.scientific_standardization_service import control
    from psycopg.types.json import Jsonb
    monkeypatch.setenv("DATABASE_URL",os.environ["PHASE3_TEST_DATABASE_URL"])
    build="integration-"+str(uuid.uuid4())
    monkeypatch.setenv("MAATI_BUILD_ID",build)
    control.migrate()
    ident=uuid.uuid4()
    try:
        with control.connect() as db:
            db.execute("INSERT INTO ml_processing.runs(id,fingerprint,request,actor) VALUES(%s,%s,%s,'test')",
                (ident,str(ident),Jsonb({"build":build})))
        old=control.claim()
        assert old["id"]==ident
        assert control.claim() is None
        with control.connect() as db:
            db.execute("UPDATE ml_processing.runs SET lease_until=now()-interval '1 minute' WHERE id=%s",(ident,))
        new=control.claim()
        assert new["lease_token"]!=old["lease_token"]
        with pytest.raises(RuntimeError,match="LEASE_LOST"):
            control.finish(old,{"test":True})
        control.finish(new,{"test":True})
    finally:
        with control.connect() as db:
            db.execute("DELETE FROM ml_processing.events WHERE run_id=%s",(ident,))
            db.execute("DELETE FROM ml_processing.runs WHERE id=%s",(ident,))

