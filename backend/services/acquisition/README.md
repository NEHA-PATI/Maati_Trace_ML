# Acquisition service

This module owns dataset registry loading, provider discovery, cataloging, downloads, job control, and the acquisition worker logic. It is not a second web application: `api.py` exposes an `APIRouter` mounted by `app.main`.

The module uses the shared `maati_ml` PostgreSQL database and the `ml_acquisition` schema. It does not create or require a separate acquisition database. The module emits structured lifecycle logs for source listing, planning, submission, shard start/completion, lease failures, and shard errors.

## Storage selection

The archive backend is selected by environment variables; no code change is required:

```text
MAATI_ACQ_STORAGE_MODE=local
MAATI_ACQ_LOCAL_ROOT=./data/raw
```

For AWS S3 or another S3-compatible service:

```text
MAATI_ACQ_STORAGE_MODE=s3
MAATI_ACQ_S3_BUCKET=maatitrace-raw
MAATI_ACQ_S3_PREFIX=production
MAATI_ACQ_S3_REGION=ap-south-1
```

The S3 client uses the standard boto3 credential chain. On AWS use an ECS task
role; for local testing use AWS CLI credentials or environment variables.
`MAATI_ACQ_S3_ENDPOINT_URL` and `MAATI_ACQ_S3_FORCE_PATH_STYLE=true` support
MinIO, Ceph, and other S3-compatible APIs. Restart the API and workers after
changing the mode. A submitted job keeps its storage URI, so do not switch
storage in the middle of a running job.

Set `MAATI_ACQ_BOUNDARIES` to an `s3://bucket/prefix` URI to resolve and hash
boundaries from object storage as well. The local default remains
`./data/boundaries`.

Use `/v1/historical-acquisition/jobs/{job_id}/report` or
`python -m services.acquisition.cli report JOB_ID` for shard counts, bytes, and
retryable/permanent failures.

## Bulk manifest generation

Generate a candidate manifest without downloading files:

```powershell
python -m services.acquisition.cli generate-manifest `
  --sources chirps_v3_final_sat,chirps_v3_final_rnl,chirps_v3_prelim,hydrosheds_core,hydrobasins,hydrorivers `
  --start 2005-01-01 --end 2024-12-31 `
  --output .\services\acquisition\config\manifests.generated.yaml
```

Add `--verify` to perform an HTTP HEAD/range check and record response size,
content type, and verification date. Add `--hash` only when you intentionally
want to download every file and calculate SHA-256; this can consume substantial
time, bandwidth, disk, and provider quota. Add `--approve` only after reviewing
the provider licence and verification report. The command never overwrites a
manifest unless `--force` is provided.

ESA CCI records must come from an exact official portal export. Start with
`config/esa_records.example.yaml`, fill it with the selected release's exact
records, then pass `--esa-records path.yaml`. The generator rejects missing or
guessed ESA URLs.

## Native local development (no Docker)

From this `backend` directory:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Create the `ml_acquisition` schema in the existing `maati_ml` database:

```powershell
psql -h $env:POSTGRES_HOST -p $env:POSTGRES_PORT -U $env:POSTGRES_USER -d $env:POSTGRES_DB -f .\migrations\001_acquisition.sql
```

Start the API in one terminal:

```powershell
python run.py
```

Start the worker in a second terminal:

```powershell
python -m services.acquisition.cli worker
```

For production, set `APP_ENV=production` and adjust `APP_HOST`, `APP_PORT`, and `APP_WORKERS`; `python run.py` then disables reload automatically. Run the migration before deployment and run API and worker as separate managed processes. The API and every worker must use the same `.env`/secret values and the same `maati_ml` database.

Run focused tests from `backend` with:

```powershell
python -m pytest services/acquisition/tests -q
```
