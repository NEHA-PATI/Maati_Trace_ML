-- Phase 2A: lakehouse inventory and validation (DB 2).
-- Run against the ML database, never against Backend 1's database.
CREATE SCHEMA IF NOT EXISTS ml_inventory;

CREATE TABLE IF NOT EXISTS ml_inventory.assets (
  asset_id uuid PRIMARY KEY,
  source_key text NOT NULL,
  item_identity text NOT NULL,
  asset_identity text NOT NULL,
  asset_name text NOT NULL,
  receipt_key text NOT NULL,
  raw_key text NOT NULL,
  raw_uri text,
  bytes bigint NOT NULL,
  sha256 char(64) NOT NULL,
  media_type text,
  state text NOT NULL CHECK (state IN ('registered','validating','verified','blocked','quarantined','failed','cancelled')),
  format text,
  metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
  provenance jsonb NOT NULL DEFAULT '{}'::jsonb,
  current_validation_id uuid,
  registered_at timestamptz NOT NULL DEFAULT now(),
  validated_at timestamptz,
  UNIQUE(source_key, asset_identity),
  UNIQUE(receipt_key)
);

CREATE INDEX IF NOT EXISTS inventory_assets_state_idx ON ml_inventory.assets(state, registered_at DESC);
CREATE INDEX IF NOT EXISTS inventory_assets_source_idx ON ml_inventory.assets(source_key, item_identity);

CREATE TABLE IF NOT EXISTS ml_inventory.area_links (
  asset_id uuid NOT NULL REFERENCES ml_inventory.assets(asset_id) ON DELETE CASCADE,
  shard_id text NOT NULL,
  area_id text,
  boundary_version text,
  query_start timestamptz,
  query_end timestamptz,
  query_bbox jsonb,
  PRIMARY KEY(asset_id, shard_id)
);

CREATE TABLE IF NOT EXISTS ml_inventory.tasks (
  task_id uuid PRIMARY KEY,
  asset_id uuid NOT NULL REFERENCES ml_inventory.assets(asset_id) ON DELETE CASCADE,
  kind text NOT NULL DEFAULT 'validate',
  state text NOT NULL CHECK (state IN ('pending','running','succeeded','retryable','failed','cancelled')),
  attempts integer NOT NULL DEFAULT 0,
  lease_owner text,
  lease_until timestamptz,
  fencing_token bigint NOT NULL DEFAULT 0,
  next_attempt_at timestamptz NOT NULL DEFAULT now(),
  last_error text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(asset_id, kind)
);

CREATE INDEX IF NOT EXISTS inventory_tasks_claim_idx
  ON ml_inventory.tasks(state, next_attempt_at, lease_until, updated_at);

CREATE TABLE IF NOT EXISTS ml_inventory.validations (
  validation_id uuid PRIMARY KEY,
  asset_id uuid NOT NULL REFERENCES ml_inventory.assets(asset_id) ON DELETE CASCADE,
  task_id uuid REFERENCES ml_inventory.tasks(task_id),
  fencing_token bigint NOT NULL,
  policy_version text NOT NULL,
  result text NOT NULL CHECK (result IN ('verified','blocked','quarantined','failed')),
  reason text,
  observed_bytes bigint,
  observed_sha256 char(64),
  format text,
  metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
  started_at timestamptz NOT NULL DEFAULT now(),
  completed_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS inventory_validations_asset_idx
  ON ml_inventory.validations(asset_id, completed_at DESC);

CREATE TABLE IF NOT EXISTS ml_inventory.events (
  event_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  asset_id uuid REFERENCES ml_inventory.assets(asset_id) ON DELETE CASCADE,
  task_id uuid REFERENCES ml_inventory.tasks(task_id) ON DELETE SET NULL,
  event_type text NOT NULL,
  message text,
  payload jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS inventory_events_asset_idx
  ON ml_inventory.events(asset_id, created_at DESC);
