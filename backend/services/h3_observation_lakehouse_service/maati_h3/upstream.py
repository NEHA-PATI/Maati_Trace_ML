"""Production plans and submissions must refer to an authoritative Phase 2 success."""
import os
import psycopg


def require_successful_phase2(commit_uri,processing_id):
    with psycopg.connect(os.environ['PHASE2_DATABASE_URL']) as db:
        db.execute('SET TRANSACTION READ ONLY')
        row=db.execute("""SELECT id FROM ml_science.runs WHERE state='succeeded'
          AND result->>'commit_uri'=%s AND result->>'processing_id'=%s LIMIT 1""",(commit_uri,processing_id)).fetchone()
        if not row:raise ValueError('PHASE2_RESULT_NOT_AUTHORITATIVE')


