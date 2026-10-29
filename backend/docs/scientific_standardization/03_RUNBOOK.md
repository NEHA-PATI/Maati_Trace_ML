# Phase 3 implementation and operating runbook

## 1. Delivery and placement
Use the independent MaatiTrace ML repository. Copy the package into a new branch or isolated working directory before integration. Do not replace the main app repo or authentication backend.

| Location | Purpose |
|---|---|
| backend/services/scientific_standardization_service | Processing, CLI, API and queue |
| backend/services/scientific_standardization_service/tests | Scientific and operational tests |
| config/product_certification_register.json | Real-source certification evidence |
| scripts/export_phase2_verified.py | Read-only Phase 2 export |
| examples/make_validation_fixture.py | Artificial mechanics test |
| docs | Specification, study book, source matrix, integration prompt |
| diagrams | Diagram source and SVGs |
| infra | IAM/container templates |

See docs/06_VALIDATION_REPORT.md for executed results. Generic kernels are not 25 certified provider adapters. Remaining integration work is explicit in the master specification.

## 2. Install in Windows VS Code
Use Python 3.12, the tested interpreter family. Open PowerShell at the extracted package root.

~~~powershell
py -3.12 -m venv .venv
& .\.venv\Scripts\python.exe -m pip install --upgrade pip
& .\.venv\Scripts\python.exe -m pip install -r requirements.lock.txt
& .\.venv\Scripts\python.exe -m pip install --no-deps -e .\backend\services\scientific_standardization_service
~~~

In VS Code, run Python: Select Interpreter and select .venv\Scripts\python.exe.

No Anaconda, Jupyter or GPU is required. These commands use the interpreter directly, so PowerShell activation policy does not interfere. Do not copy an existing virtual environment into the new repository.

The project permits Python >=3.11, but other interpreter/platform combinations need verification. The lockfile records the tested environment and includes test/document tooling; release CI may split runtime and development dependencies, then rerun acceptance.

## 3. Tests
~~~powershell
& .\.venv\Scripts\python.exe -m pytest .\backend\services\scientific_standardization_service\tests -q
~~~

The PostgreSQL integration test skips unless PHASE3_TEST_DATABASE_URL points to an isolated database. A skipped test is not a passed test. Synthetic tests establish mechanics, not provider-product certification.

## 4. End-to-end mechanics validation
Create artificial data in a new directory:

~~~powershell
& .\.venv\Scripts\python.exe .\examples\make_validation_fixture.py --output validation_fixture
$lakeRoot = (Get-Content .\validation_fixture\manifest.jsonl -TotalCount 1 | ConvertFrom-Json).storage_root
$env:MAATI_BUILD_ID = "local-validation-001"
& .\.venv\Scripts\maati-phase3.exe check-job .\validation_fixture\job.yaml
& .\.venv\Scripts\maati-phase3.exe process --job .\validation_fixture\job.yaml --manifest .\validation_fixture\manifest.jsonl --output .\validation_fixture\outputs --cache .\validation_fixture\cache --allowed-root $lakeRoot --allow-test
Get-ChildItem .\validation_fixture\outputs -Recurse
~~~

The artificial red/NIR reflectances are 0.1/0.4, so expected NDVI is 0.6. A successful run writes:
- ndvi.tif and ndvi_quality.tif.
- observations.parquet.
- lineage.json.
- commit.json, written last.

Build anchored features:

~~~powershell
$observationFile = (Get-ChildItem .\validation_fixture\outputs -Recurse -Filter observations.parquet | Select-Object -First 1).FullName
& .\.venv\Scripts\maati-phase3.exe features --observations $observationFile --definitions .\validation_fixture\features.yaml --anchors .\validation_fixture\anchors.json --output .\validation_fixture\features.parquet --allow-test
~~~

The feature file has a .commit.json sidecar containing input hashes, definition version and output digest. Never promote validation_fixture data to a real catalog. The admin queue rejects test_only jobs.

## 5. Export real Phase 2 data
Use the independent ML inventory database and a read-only identity:

~~~powershell
$env:PHASE2_DATABASE_URL = "postgresql://READ_ONLY_USER:PASSWORD@HOST:5432/ML_DATABASE?sslmode=require"
& .\.venv\Scripts\python.exe .\scripts\export_phase2_verified.py --lakehouse-id maati-primary --root "s3://YOUR_BUCKET/YOUR_LAKEHOUSE_PREFIX" --source sentinel_2_l2a --output .\phase2_verified_sentinel2.jsonl
~~~

The connection string is a placeholder format. Prefer secret/session injection; do not commit credentials or leave real passwords in shared command history.

This export includes verified containers with processor_ready=false. Scientific mapping still requires review. Only use an export after the command finishes successfully. A failed partial file is not a valid snapshot; rerun to a new filename.

For large inventories, implement source/time/area-partitioned exports. The supplied script filters root/source; its time/area planner is not implemented.

## 6. Bind a real job
Do not merely switch test_only to false in the synthetic fixture.

| Field | Required meaning |
|---|---|
| source_key | Exact Phase 2 source |
| product_version | Source/distribution revision |
| mapper_version | Immutable scientific mapper |
| mapper_review | Evidence/reviewer reference |
| area_id, boundary_version | Acquisition context |
| grid | CRS, transform, width, height |
| cells | Unique owner H3 res12 IDs |
| time | Observation support and availability evidence |
| layers | Real asset IDs, selectors, scale/offset, nodata, units |
| recipes | Operations, QA, reducers and coverage policy |
| test_only | False only for actual data |

Transform order is [a,b,c,d,e,f]. The current engine requires a>0, e<0 and b=d=0. Arbitrary rotated/curvilinear inputs need a dedicated mapper.

| Recipe | Input order |
|---|---|
| NDVI normalized_difference | nir, red |
| NDMI normalized_difference | nir, swir1 |
| MSI ratio | swir1, nir |
| EVI | nir, red, blue |
| SAVI, fixed L=0.5 | nir, red |
| Land-cover identity/class_fractions | class layer |
| linear_to_db | Confirmed positive linear power |

YAML does not evaluate arbitrary code. Additional formulas need an explicit operation and tests. Nonstatic bundles must use the same native item identity; mosaics require an explicit reviewed mapper.

## 7. H3 owner cells and halo
For a bounded polygon:

~~~powershell
& .\.venv\Scripts\maati-phase3.exe cover .\small_area.geojson --output .\owner_cells.json
~~~

Input is a Polygon/MultiPolygon geometry or one Feature, not an arbitrary FeatureCollection. Split large districts before this call.

Owner cells must have their full geometry inside the read grid. The read halo also covers neighbourhoods needed by algorithms. A district clip and a canonical full-cell observation are different products.

If the engine reports GRID_MUST_INCLUDE_FULL_OWNER_CELLS_ADD_HALO, correct the planner; do not disable the check.

## 8. Feature definition
~~~yaml
ndvi_latest:
  source_key: sentinel_2_l2a
  product_version: YOUR_VERIFIED_PRODUCT_VERSION
  mapper_version: YOUR_REVIEWED_MAPPER_VERSION
  observation_feature: ndvi
  operation: latest
  lookback_days: 30
  max_age_days: 10
  minimum_valid_fraction: 0.6
  minimum_count: 1
~~~

These numeric limits are illustrative policies, not validated agronomic thresholds. Tune them from actual coverage and model-use requirements.

Forecast selection uses operation: latest and forecast_horizon_hours. Static context uses static: true but still needs legitimate historical availability. Sum requires complete nonoverlapping amount intervals. Mean is a sample mean, not a duration-weighted integral.

## 9. Local API and worker stack
Docker Desktop must run Linux containers. At package root:

~~~powershell
Copy-Item .env.example .env
New-Item -ItemType Directory -Force manifests
New-Item -ItemType Directory -Force lakehouse
docker compose build
docker compose up -d db
docker compose run --rm migrate
docker compose up -d api worker
docker compose ps
Invoke-RestMethod http://127.0.0.1:8082/healthz
Invoke-RestMethod http://127.0.0.1:8082/readyz
docker compose logs -f --tail 100 api worker
~~~

Local PostgreSQL is localhost:5435; inside Compose it is db:5432. API is port 8082. The Compose password is a local-only example.

The manifest storage_root must match the worker's allowlist. A Windows file URI is not automatically a Linux container URI. For actual AWS data, retain its unchanged S3 root. For local mounts, provide an explicit storage-location mapping when exporting the catalog; do not change scientific bytes or checksums.

Compose mounts manifests read-only and stores outputs/cache in a named volume. AWS instances require consistent immutable manifest delivery; the ECS template does not automatically provision that mount.

To stop without deleting the database:

~~~powershell
docker compose down
~~~

Do not add -v unless intentionally deleting local volumes.

## 10. Admin API and identity
Configure JWT_ISSUER, JWT_AUDIENCE, JWKS_URL and JWT_ROLES_CLAIM. Existing login issues the token. The required role is maatitrace_ml_admin.

| Route | Behavior |
|---|---|
| POST /admin/processing/runs | Submit a complete Job plus manifest_name |
| GET /admin/processing/runs | Recent runs, optional state filter |
| GET /admin/processing/runs/{id} | Request, result and audit history |
| POST /admin/processing/runs/{id}/cancel | Invalidate active lease |
| POST /admin/processing/runs/{id}/retry | Retry terminal failed/blocked/cancelled work |
| GET /healthz | Process alive |
| GET /readyz | Database/schema ready |

Submission is a JSON object with job and manifest_name. The job must contain all validated fields. manifest_name resolves within MANIFEST_DIRECTORY, not an arbitrary URL.

Route the existing authenticated frontend through its same-origin gateway. The actual React tab is an integration requirement, not a completed modification of your main repository.

## 11. PostgreSQL integration test
Use an isolated database with Compose running:

~~~powershell
docker compose run --rm -e PHASE3_TEST_DATABASE_URL=postgresql://maati:local_only_change_me@db:5432/maati_ml api python -m pytest /workspace/service/tests/test_control.py -q
~~~

This test expires one lease, reclaims it, rejects stale completion and cleans its own rows. Production also needs concurrent cancel/retry, database outage and backup-restore exercises.

## 12. AWS deployment
1. Keep raw inputs read-only and derived outputs under a separate prefix.
2. Build an immutable image and record its digest, build ID and dependency lock.
3. Apply the new ml_processing migration using a migration identity.
4. Grant runtime identities only necessary table/sequence permissions.
5. Store DATABASE_URL in Secrets Manager; use IAM task roles for S3.
6. Add KMS permissions for the actual keys used.
7. Provision network paths, database security groups and log groups.
8. Replace IAM/ECS placeholders with actual account identifiers.
9. Provision immutable manifest delivery to every eligible worker.
10. Deploy API behind the existing TLS gateway and CPU workers independently.
11. Set MAATI_BUILD_ID to a release identity; workers claim matching-build tasks.
12. Set MAATI_INPUT_ROOTS and OUTPUT_S3_URI.
13. Run actual source, S3 version, crash, cancellation and restore acceptance.
14. Scale from measured queue age, throughput, disk, RAM and database load.

The template starts at 2 vCPU/8 GiB RAM/100 GiB temporary storage for measurement. This is not a performance guarantee. Budget the sum of all input assets in a bundle plus intermediate/output files.

The service reads your archived lakehouse, not original providers. Provider API tokens remain in acquisition.

## 13. Failure handling
| Reason | Meaning | Response |
|---|---|---|
| BUNDLE_INCOMPLETE | Asset absent from snapshot | Repair/bind bundle |
| INPUT_INTEGRITY_MISMATCH | Stored bytes changed | Investigate revision/corruption |
| UNPINNED_S3_INPUT | Missing version/validation ETag | Fix Phase 2 evidence |
| QA_MUST_BE_APPLIED_BEFORE_INTERPOLATION | Unsafe ordering | Native-mask mapper or nearest |
| NONREGULAR_CF_GRID | Geolocation not handled by generic reader | Dedicated mapper |
| GRID_MUST_INCLUDE_FULL_OWNER_CELLS_ADD_HALO | Owner cell clipped by grid | Fix halo/ownership |
| incomplete_temporal_coverage | Incomplete amount window | Keep missing; resolve intervals |
| stale | No sufficiently recent eligible value | Preserve missingness/age |
| MANIFEST_CHANGED_AFTER_SUBMISSION | Frozen request input edited | New snapshot |
| LEASE_LOST | Worker no longer owns commit | Let current owner finish |

Queue audit events are authoritative. Metrics exporters, alarms and stage-duration dashboards need operational integration.

## 14. Source acceptance
Record a real golden-file checksum, expected values, reviewer and mapper version for:
- Sentinel baselines/provider harmonization.
- Every Landsat sensor generation in the archive.
- Radar representation and orbit context.
- CF packing, coordinate order, fill values, time/depth selection.
- Weather accumulation resets and already-deaccumulated variants.
- MODIS QC, actual temporal bounds and HDF selection.
- Soil property, depth, statistic and units.
- Land-cover legends and no-data.
- Forecast issue/valid/release chronology.
- Hydrology geometry and bounded searches.

## 15. Phase completion
All required bindings have real-file evidence; the planner assigns cells deterministically; spatial/time semantics are explicit; outputs are immutable and authoritative; causal feature lineage is complete; admin recovery, AWS permissions and restore/load gates pass. A ready feature snapshot can enter Phase 4 before every historical state-wide acquisition is complete.

