# Phase 2A: lakehouse inventory and validation

Phase 1 owns provider search, acquisition, raw objects, catalog items and receipts. Phase 2A reads those immutable outputs and writes operational inventory to DB 2 (`maatitrace_ml`). It never connects to Backend 1's database and never downloads provider data again.

## Local setup

1. Create PostgreSQL database `maatitrace_ml`.
2. Apply `migrations/001_acquisition.sql` and `migrations/002_inventory.sql`.
3. Set `POSTGRES_PASSWORD`, `INVENTORY_POSTGRES_DB` and `INVENTORY_STORAGE_URI` in `.env`.
4. Set `ML_SERVICE_KEY` to a generated random value.
5. Start the API with `python run.py`.

The Phase 1 local lakehouse can be reused by setting `INVENTORY_STORAGE_URI` to the same `file://` URI. In AWS, use the same S3 bucket/prefix with read-only permissions for inventory workers.

## Operations

The authenticated internal routes are:

- `POST /v1/lakehouse-inventory/reconcile`
- `POST /v1/lakehouse-inventory/validate/once`
- `GET /v1/lakehouse-inventory/assets`
- `GET /v1/lakehouse-inventory/manifest`

Reconciliation is idempotent. Validation recalculates the full SHA256 and byte count before inspecting structure. A mismatch is quarantined; a structurally unsupported file is blocked; verified files appear in the processing manifest.

The `validate/once` endpoint is a development/operator control. Production should run the same worker function from a separately supervised process so the API cannot be overloaded by validation work.

Run the separate worker from `backend` with `python -m services.lakehouse_inventory_service.cli run`. Run a reconciliation pass with `python -m services.lakehouse_inventory_service.cli reconcile`.

## Phase 2A boundary

This phase does not decode scientific variables, apply scale/offset, create H3 observations, construct features or train models. Those are later phases.
