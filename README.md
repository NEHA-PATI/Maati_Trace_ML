# Maati Trace ML

> A reproducible geospatial machine-learning data platform for turning earth-observation and field evidence into time-aware, H3-indexed features and auditable labels.

[![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/API-FastAPI-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Tests](https://img.shields.io/badge/tests-pytest-0A9EDC?logo=pytest&logoColor=white)](https://pytest.org/)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)

## Overview

Maati Trace ML is the ML/data-processing backend for traceable land and soil intelligence. It provides a controlled path from source acquisition to model-ready data:

```text
Provider data / field evidence
        ↓
Acquisition and immutable inventory
        ↓
Scientific standardization and quality checks
        ↓
H3 spatial observations and versioned snapshots
        ↓
Time-correct feature engineering
        ↓
Reviewed evidence, labels, and downstream ML datasets
```

The platform is designed around reproducibility: source revisions, checksums, processing IDs, availability times, spatial support, quality state, and lineage are retained instead of being hidden inside a model-training job.

Implemented capabilities include a FastAPI backend, acquisition control, lakehouse inventory, scientific/raster standardization, H3 observation snapshots, time-aware feature engineering, reviewed label workflows, JSON logging, Pydantic contracts, SQL migrations, fixtures, and tests.

Feature extraction, prediction serving, model training, and farm-level aggregation remain explicit extension points; they are not presented as implemented services.

## Repository layout

| Path | Purpose |
| --- | --- |
| `backend/app` | FastAPI composition and health endpoints |
| `backend/services/acquisition` | Source discovery, acquisition jobs, manifests, and storage |
| `backend/services/lakehouse_inventory_service` | Inventory, validation, and processing manifests |
| `backend/services/scientific_standardization_service` | Scientific/raster standardization, CLI, API, and workers |
| `backend/services/h3_observation_lakehouse_service` | H3 observations, snapshots, catalog, and query engine |
| `backend/services/feature_engineering_service` | Reproducible, time-correct feature builds |
| `backend/services/label_evidence_service` | Reviewed evidence and label-build workflows |
| `backend/shared` | Shared configuration and observability |
| `backend/migrations` | SQL schema migrations |
| `backend/data` | Small checked-in reference data, including boundaries |
| `config` | Build and land-signal templates |
| `contracts` | Versioned JSON contracts and schemas |
| `examples` | Synthetic fixture generators |
| `infra` | IAM and database permission templates |
| `backend/docs` | Phase specifications, runbooks, and design notes |

## Prerequisites

- Python 3.12 or newer
- Git
- PostgreSQL for readiness, migrations, workers, and non-test workflows
- Docker Desktop (optional, recommended for a consistent runtime)
- GDAL/PROJ/GEOS-compatible native libraries for geospatial processing outside Docker
- AWS credentials only when using S3 or AWS-backed providers

Dependencies are declared in [`backend/requirements.txt`](backend/requirements.txt). Individual services also provide `pyproject.toml` files with editable-install and test metadata.

## Local setup — Windows PowerShell

From the repository root:

```powershell
py -3.12 -m venv backend\.venv
backend\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r backend\requirements.txt

# Install service packages and expose their CLIs/imports.
python -m pip install -e backend\services\scientific_standardization_service
python -m pip install -e backend\services\h3_observation_lakehouse_service
python -m pip install -e backend\services\feature_engineering_service
python -m pip install -e backend\services\label_evidence_service
```

If PowerShell blocks activation, use `backend\.venv\Scripts\python.exe` directly instead. Create `backend\.env` for local settings; never commit it:

```dotenv
APP_ENV=development
APP_HOST=127.0.0.1
APP_PORT=8017
LOG_LEVEL=INFO
POSTGRES_HOST=localhost
POSTGRES_PORT=5432
POSTGRES_DB=maati_ml
POSTGRES_USER=postgres
POSTGRES_PASSWORD=change-me
MAATI_ACQ_STORAGE_MODE=local
MAATI_ACQ_LOCAL_ROOT=./data/raw
MAATI_ACQ_BOUNDARIES=./data/boundaries
ML_SERVICE_KEY=replace-with-a-local-random-secret
```

Additional provider, S3, scientific-processing, and service-specific variables are documented in the phase runbooks. The settings loader reads `backend/.env` and ignores unknown variables.

## Database setup

Create the development database and apply migrations in filename order:

```powershell
createdb -U postgres maati_ml
Get-ChildItem backend\migrations\*.sql | Sort-Object Name | ForEach-Object {
    psql -U postgres -d maati_ml -f $_.FullName
}
```

Apply `001_acquisition.sql`, `002_inventory.sql`, `003_scientific_processing.sql`, and `004_label_evidence.sql`. The database name and connection settings can be changed through environment variables. Unit tests use temporary fixtures where possible; PostgreSQL integration tests are skipped unless their dedicated test database variable is configured.

## Run the API

Start from `backend` so relative paths and service imports resolve correctly:

```powershell
Set-Location backend
python run.py
```

The development server is available at `http://127.0.0.1:8017` with reload enabled.

```powershell
Invoke-RestMethod http://127.0.0.1:8017/health
Invoke-RestMethod http://127.0.0.1:8017/openapi.json
Invoke-RestMethod http://127.0.0.1:8017/ready
```

`/health` is a liveness check and does not require the database. `/ready` returns HTTP 503 until the configured PostgreSQL database is reachable.

## Test and quality checks

From the repository root:

```powershell
backend\.venv\Scripts\python.exe -m pytest backend\services -q
backend\.venv\Scripts\python.exe -m ruff check backend
git diff --check
```

Run focused suites while developing:

```powershell
backend\.venv\Scripts\python.exe -m pytest backend\services\scientific_standardization_service\tests -q
backend\.venv\Scripts\python.exe -m pytest backend\services\h3_observation_lakehouse_service\tests -q
backend\.venv\Scripts\python.exe -m pytest backend\services\feature_engineering_service\tests -q
backend\.venv\Scripts\python.exe -m pytest backend\services\label_evidence_service\tests -q
```

## Synthetic fixtures and CLIs

Use synthetic data to exercise mechanics without production data:

```powershell
python examples\make_fixture.py work\fixture
python examples\make_phase4_fixture.py
python backend\scripts\make_phase5_fixture.py work\manual
```

For the Phase 5 manual workflow, prepare the current terminal and start the local identity helper in another terminal:

```powershell
Set-Location backend
. .\scripts\dev_env.ps1
python .\scripts\local_identity.py
```

Inspect the authoritative command syntax before running a worker or data operation:

```powershell
python -m services.acquisition.cli --help
python -m services.lakehouse_inventory_service.cli --help
python -m services.scientific_standardization_service.cli --help
python -m maati_h3.cli --help
python -m maati_features.cli --help
python -m maati_labels.cli --help
```

Supported operations include `migrate`, `worker`, `worker-once`, `doctor`, `check-job`, `plan`, `query`, `audit`, `validate`, and `schema`; required arguments vary by phase.

## Docker

The backend image installs the geospatial system libraries required by the scientific stack and exposes port `8017`:

```powershell
Set-Location backend
docker build -t maatitrace-ml-api .
docker run --rm -p 8017:8017 --env-file .env maatitrace-ml-api
```

The image expects runtime data, credentials, database access, and storage configuration from the deployment environment. Local `.env` files and raw archives are not baked into it.

## Configuration and security

Keep database passwords, service keys, JWT material, cloud credentials, and provider tokens out of Git. Production deployments should use injected secrets or a secret manager, least-privilege database/IAM roles, controlled migration steps, separately supervised API/worker processes, and `APP_ENV=production`. Treat `--allow-test` and synthetic fixtures as development-only controls.

See [`infra/worker_iam.template.json`](infra/worker_iam.template.json), [`infra/catalog_permissions.template.sql`](infra/catalog_permissions.template.sql), and the phase runbooks for deployment-specific permissions.

## Documentation map

- [`backend/docs/modules.md`](backend/docs/modules.md) — ownership and implementation boundaries
- [`backend/docs/phase2a.md`](backend/docs/phase2a.md) — inventory and validation
- [`backend/docs/phase2-scientific-standardization.md`](backend/docs/phase2-scientific-standardization.md) — scientific processing workflow
- [`backend/docs/scientific_standardization/03_RUNBOOK.md`](backend/docs/scientific_standardization/03_RUNBOOK.md) — detailed Phase 3 operations
- [`backend/services/acquisition/README.md`](backend/services/acquisition/README.md) — acquisition setup and commands
- [`contracts/build.schema.json`](contracts/build.schema.json) — build contract schema
- [`config/build.template.yaml`](config/build.template.yaml) — feature/build configuration template

## Development conventions

1. Keep contracts versioned and validate inputs at service boundaries.
2. Preserve lineage, checksums, processing IDs, and availability timestamps for derived data.
3. Keep production data and secrets outside the repository.
4. Add or update focused tests with every behavior change.
5. Run `pytest`, `ruff`, and `git diff --check` before submitting a change.
6. Update phase documentation when a CLI, migration, environment variable, or operational behavior changes.

## Contributing

Create a focused branch, make the smallest coherent change, add tests and documentation, and open a pull request describing the problem, affected phases/contracts/migrations/APIs, verification commands, and rollout requirements.

## License

This project is licensed under the [Apache License 2.0](LICENSE).
