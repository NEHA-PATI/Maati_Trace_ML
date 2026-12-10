-- Phase 5: target definitions, reviewed field evidence and label-build control tables.
-- Apply to the ML database after 003_scientific_processing.sql.
-- The application never creates these tables at startup.

CREATE TABLE IF NOT EXISTS maati_label_lock (
  id integer PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS maati_label_targets (
  id varchar(64) PRIMARY KEY,
  name varchar(64) NOT NULL,
  version varchar(40) NOT NULL,
  body jsonb NOT NULL,
  actor varchar(200) NOT NULL,
  state varchar(20) NOT NULL CHECK (state IN ('draft', 'active', 'disabled')),
  state_version varchar(64) NOT NULL,
  created double precision NOT NULL,
  UNIQUE (name, version)
);

CREATE TABLE IF NOT EXISTS maati_evidence_families (
  id varchar(64) PRIMARY KEY,
  head varchar(64) NOT NULL
);

CREATE TABLE IF NOT EXISTS maati_field_evidence (
  id varchar(64) PRIMARY KEY,
  family varchar(64) NOT NULL,
  revision integer NOT NULL,
  measurement_key varchar(64) NOT NULL,
  start double precision NOT NULL,
  "end" double precision NOT NULL,
  created double precision NOT NULL,
  actor varchar(200) NOT NULL,
  body jsonb NOT NULL,
  support jsonb NOT NULL
);
CREATE INDEX IF NOT EXISTS maati_field_evidence_family_idx
  ON maati_field_evidence (family);
CREATE INDEX IF NOT EXISTS maati_field_evidence_measurement_idx
  ON maati_field_evidence (measurement_key);

CREATE TABLE IF NOT EXISTS maati_evidence_reviews (
  id varchar(64) PRIMARY KEY,
  evidence_id varchar(64) NOT NULL,
  sequence integer NOT NULL,
  created double precision NOT NULL,
  actor varchar(200) NOT NULL,
  body jsonb NOT NULL
);
CREATE INDEX IF NOT EXISTS maati_evidence_reviews_evidence_idx
  ON maati_evidence_reviews (evidence_id);

CREATE TABLE IF NOT EXISTS maati_label_runs (
  id varchar(64) PRIMARY KEY,
  request jsonb NOT NULL,
  release varchar(200) NOT NULL,
  state varchar(20) NOT NULL CHECK (state IN ('pending', 'running', 'retryable', 'succeeded', 'blocked', 'failed', 'cancelled')),
  created double precision NOT NULL,
  ready_at double precision NOT NULL,
  attempts integer NOT NULL,
  token varchar(64),
  lease_until double precision,
  result jsonb,
  error varchar(500)
);
CREATE INDEX IF NOT EXISTS maati_label_runs_state_idx
  ON maati_label_runs (state);

CREATE TABLE IF NOT EXISTS maati_label_events (
  id varchar(64) PRIMARY KEY,
  entity_id varchar(64) NOT NULL,
  created double precision NOT NULL,
  kind varchar(80) NOT NULL,
  actor varchar(200) NOT NULL,
  details jsonb NOT NULL
);
CREATE INDEX IF NOT EXISTS maati_label_events_entity_idx
  ON maati_label_events (entity_id);

INSERT INTO maati_label_lock (id) VALUES (1)
ON CONFLICT (id) DO NOTHING;
