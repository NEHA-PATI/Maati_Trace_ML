# Acquisition service: AWS production migration

This runbook covers the repository-side contract for moving Phase 1 acquisition
from local storage to AWS. It assumes the ML API and worker run as separate
containers, PostgreSQL is an RDS PostgreSQL instance, and native files are
stored in a private S3 bucket.

## Target topology

```text
Frontend -> Backend 1 -> ML API (ECS service, port 8017)
                         |
                         +-> RDS PostgreSQL (maati_ml)
                         +-> private S3 lakehouse bucket
                         +-> provider HTTPS/STAC/CMR/CDS/WCS endpoints

ECS worker service ------^ (same image, worker command)
CloudWatch <- API and worker stdout/stderr
Secrets Manager -> database/provider/service secrets
```

The API and worker must use the same database, registry version, approved
manifest, storage bucket/prefix, and service-key set. The API is not a worker.
Run them as separate ECS services so archive downloads cannot consume API
capacity.

## AWS resources required

1. Private S3 bucket for the lakehouse, with Block Public Access, versioning,
   default SSE-S3 or SSE-KMS encryption, and a lifecycle policy appropriate for
   the archive. Do not enable public website hosting.
2. RDS PostgreSQL for `maati_ml`, reachable only from the ECS security group.
3. ECS/Fargate cluster with an API service and a worker service.
4. Application Load Balancer forwarding to API port 8017. Expose `/health` as
   liveness and `/ready` as the readiness target.
5. Secrets Manager entries for `POSTGRES_PASSWORD`, `ML_SERVICE_KEY`, provider
   credentials, and any CDS/Earthdata tokens. Do not put these in an image or
   Git repository.
6. CloudWatch log groups for API and worker, with retention and alarms for
   repeated shard failures, stopped tasks, database errors, and high storage.
7. NAT egress or equivalent outbound connectivity for provider downloads. S3
   access should use an S3 VPC endpoint where practical.

## Required container commands

API task:

```text
python run.py
```

Worker task:

```text
python -m services.acquisition.cli worker
```

Set `APP_ENV=production`. The API launcher then disables reload. Keep one API
process per task unless the service has been load-tested with more workers.
Scale workers independently according to provider quotas and the registry's
`max_concurrent_per_source` setting.

## Required environment

```text
APP_ENV=production
APP_HOST=0.0.0.0
APP_PORT=8017
APP_WORKERS=1
LOG_LEVEL=INFO

POSTGRES_HOST=<rds-endpoint>
POSTGRES_PORT=5432
POSTGRES_DB=maati_ml
POSTGRES_USER=<secret>
POSTGRES_PASSWORD=<Secrets Manager reference>

MAATI_ACQ_REGISTRY=./services/acquisition/config/sources.yaml
MAATI_ACQ_MANIFEST=./services/acquisition/config/manifests.yaml
MAATI_ACQ_BOUNDARIES=s3://<bucket>/<prefix>/boundaries
MAATI_ACQ_STORAGE_MODE=s3
MAATI_ACQ_S3_BUCKET=<bucket>
MAATI_ACQ_S3_PREFIX=<prefix>
MAATI_ACQ_S3_REGION=ap-south-1

ML_SERVICE_KEY=<same value configured in Backend 1>
INVENTORY_STORAGE_URI=s3://<bucket>/<prefix>
INVENTORY_POSTGRES_DB=maatitrace_ml
```

Use the ECS task role for S3. Do not set long-lived AWS access keys in the
task definition. Grant the API read/list access and submit/control access only
as needed; grant workers read/write access to the configured prefix.

## Database deployment

Run migrations once from a controlled migration task or a bastion with network
access to RDS:

```powershell
psql "$env:ACQUISITION_DATABASE_URL" -f migrations/001_acquisition.sql
psql "$env:INVENTORY_DATABASE_URL" -f migrations/002_inventory.sql
```

Do not run schema migrations on every API or worker container startup.

## S3 layout

```text
<prefix>/
  raw/<source>/<item-identity>/<sha256>.<extension>
  catalog/items/<source>/<item-identity>.json
  catalog/shards/<shard-id>/<item-identity>.json
  catalog/receipts/<source>/<item-identity>/<asset-identity>.json
  reports/acquisition/<job-id>/summary-<fingerprint>.json
  boundaries/<district>_boundary.geojson
```

S3 is the immutable lakehouse object store. PostgreSQL is the operational
control plane and inventory index; it is not the native-file store.

## Deployment verification

1. Build and scan the image.
2. Apply database migrations.
3. Upload boundaries and the reviewed private manifest to the configured S3
   prefix.
4. Start the API and confirm `/health` and `/ready`.
5. Confirm Backend 1 can authenticate with `X-ML-Service-Key` and an admin
   actor context.
6. Run one catalog-only Sentinel-2 job for one district and one day.
7. Run one archive job using the restricted pilot asset policy.
8. Confirm S3 raw objects, catalog objects, receipts, SHA-256 values, job
   events, and the acquisition evidence report.
9. Run lakehouse reconciliation and validation against the same S3 URI.
10. Repeat the archive request and confirm no duplicate objects or receipts.

## Scaling rules

Scale by adding worker tasks only after measuring provider rate limits. The
database claim transaction and per-source concurrency cap protect against
duplicate shard ownership, but provider quotas still apply. Increase date
windows only after the one-day and one-month pilots have successful receipts,
reconciliation, retries, and recovery evidence.
