# Original Phase 2 scientific standardization

The supplied `MaatiTrace_Phase3_Code_and_Docs.zip` is integrated here under
`services/scientific_standardization_service`. Its scientific standardization,
certification and durable-processing portions are original-plan Phase 2B/2C.
The H3 observation, temporal anchoring and feature portions remain available as
later-stage code and are not mixed into the Phase 2 queue contract.

## Migrations

Apply the migrations to DB 2 (`maatitrace_ml`):

```powershell
psql -h localhost -p 5432 -U postgres -d maatitrace_ml -f migrations/002_inventory.sql
psql -h localhost -p 5432 -U postgres -d maatitrace_ml -f migrations/003_scientific_processing.sql
```

`ml_inventory` remains the Phase 2A compatibility schema in this repository.
The exporter also reads the guide's `ml_lakehouse.assets` schema when it is
present. It never renames or mutates inventory tables.

## Install and inspect drivers

```powershell
python -m pip install -r requirements.txt
python -m pip install -e services/scientific_standardization_service
python -m services.scientific_standardization_service.cli doctor
```

The doctor command reports registry coverage and the installed GDAL drivers.
HDF4 is intentionally not approved merely because HDF5 is available. A
MODIS/HDF4 source remains blocked until the runtime reports an HDF4 driver and
its actual distribution is certified.

## Export the verified Phase 2 handoff

```powershell
python -m scripts.export_phase2_verified `
  --output data/processed/manifests/snapshot-001.jsonl `
  --include-static
```

The snapshot is repeatable-read, integrity-checked and immutable by filename.
It is the only input accepted by the scientific processing engine.

## Local scientific processing

Validate a job:

```powershell
python -m services.scientific_standardization_service.cli check-job path\to\job.yaml
```

Process a certified job using the local archive root:

```powershell
python -m services.scientific_standardization_service.cli process `
  --job path\to\job.yaml `
  --manifest data\processed\manifests\snapshot-001.jsonl `
  --output data\processed\scientific `
  --cache data\processed\cache `
  --allowed-root file:///D:/Maati%20Trace%20ML/Maati%20ML/backend/data/raw
```

Outputs are committed last and include native science/quality outputs,
observations, lineage and `commit.json`.

## Queue and worker

```powershell
python -m services.scientific_standardization_service.cli migrate
python -m services.scientific_standardization_service.cli worker
```

The worker uses PostgreSQL leases, retries, heartbeats, fencing and
cancellation-safe commits.

## Certification status

All 25 acquisition registry keys have entries in
`config/product_certification_register.json`. They are intentionally
`requires_real_asset_binding` until real archived files, product documentation
and independent golden values are supplied. The system must not submit them to
the production queue as certified merely because they appear in the registry.
