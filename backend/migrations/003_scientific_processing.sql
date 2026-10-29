-- Original-plan Phase 2B/2C scientific standardization queue.
-- Apply to DB 2 (maatitrace_ml). Inventory tables remain read-only inputs.
CREATE SCHEMA IF NOT EXISTS ml_processing;

CREATE TABLE IF NOT EXISTS ml_processing.runs (
  id uuid PRIMARY KEY,
  fingerprint text NOT NULL,
  request jsonb NOT NULL,
  actor text NOT NULL,
  state text NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','running','retryable','succeeded','blocked','failed','cancelled')),
  attempts integer NOT NULL DEFAULT 0,
  available_at timestamptz NOT NULL DEFAULT now(),
  lease_token uuid,
  lease_until timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  finished_at timestamptz,
  result jsonb,
  error_code text
);

CREATE UNIQUE INDEX IF NOT EXISTS processing_active_request ON ml_processing.runs(fingerprint)
 WHERE state IN ('pending','running','retryable','succeeded');
CREATE INDEX IF NOT EXISTS processing_claim ON ml_processing.runs(state,available_at,created_at);

CREATE TABLE IF NOT EXISTS ml_processing.events (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 run_id uuid NOT NULL REFERENCES ml_processing.runs(id),
 event text NOT NULL,
 details jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS processing_event_run ON ml_processing.events(run_id,id);
