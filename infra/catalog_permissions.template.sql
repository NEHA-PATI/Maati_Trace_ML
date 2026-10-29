-- Run with a database administrator after migrations. Replace FEATURE_USER.
-- The H3 catalog must already exist in this database/schema.
GRANT SELECT, INSERT, UPDATE, DELETE ON
  maati_feature_runs, maati_feature_events TO FEATURE_USER;
-- Phase 4 only reads H3 catalog state and manages its own durable pins.
GRANT SELECT ON maati_h3_datasets, maati_h3_snapshots,
  maati_h3_entries, maati_h3_objects TO FEATURE_USER;
-- Phase 3's pin transaction uses SELECT FOR UPDATE on this singleton.
GRANT SELECT, UPDATE ON maati_h3_catalog_lock TO FEATURE_USER;
GRANT SELECT, INSERT, DELETE ON maati_h3_pins TO FEATURE_USER;
-- Database/schema CONNECT and USAGE, TLS and secret distribution are deployment concerns.
-- Use a distinct migration role with schema CREATE. Do not grant runtime schema ownership.
-- If H3_DATABASE_URL uses a different role, grant the H3 permissions to that role instead.


