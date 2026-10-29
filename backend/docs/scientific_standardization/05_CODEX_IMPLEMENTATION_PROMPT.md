# Implementation instructions for the repository coding agent
Read docs/01_MASTER_PHASE3_SPECIFICATION.md, docs/03_RUNBOOK.md, docs/04_SOURCE_BINDING_MATRIX.md and docs/06_VALIDATION_REPORT.md first.

Work in the independent ML repository. Preserve Phase 1 acquisition and the main application's authentication ownership. Do not claim prior services are complete merely from README descriptions.

1. Inspect actual Phase 1/2 schemas and assets, then implement a small compatibility adapter if needed. Preserve original bytes and receipts.
2. Integrate the supplied processing package under backend/services/scientific_standardization_service. Do not copy a Python environment.
3. Confirm the existing ML PostgreSQL database and isolation strategy. Apply the new ml_processing schema using the migration identity, then runtime privileges.
4. Implement an admin-controlled bulk shard planner: bounded source items × time/depth slices × owner H3 cells, full-cell read halos, deterministic ownership and work estimates. No statewide res12 expansion in one process.
5. Add reviewed per-distribution mapper profiles from actual source metadata. Validate every QA definition, scale/offset, nodata, calendar, issue time and temporal support. Do not guess unknown asset names.
6. Implement required archive, curvilinear/EASE-grid and vector dispatch adapters which the delivered core explicitly lacks. Reuse the safe kernels and common contracts.
7. Wire source-specific masks before interpolation, required cloud buffers, sensor harmonization and categorical rules. Preserve uncertainty semantics.
8. Add authoritative dataset/partition catalog, expected-versus-produced completeness ledger, safe compaction and orphan collection. The core commit protocol is not a lakehouse table engine.
9. Extend feature definitions with reviewed weather/soil/drought variables, causal smoothers and reference climatologies fit only on allowed training periods.
10. Mount the admin processing tab in the existing frontend. Use the original auth backend/JWKS and same-origin gateway. Show status, failure reasons, retries, bytes, dates, mapper versions and published snapshots.
11. Provision the account-specific AWS environment using existing network/storage decisions. Keep input S3 read-only and derived output permissions separate. No GPU is required for these tasks.
12. Run unit, real-product, PostgreSQL concurrency, S3 versioning, crash/retry/cancel, load and restore tests. Do not disable assertions or hide failures.
13. Record each implemented capability and remaining blocker in a reviewable report. Provide exact commands, migrations, changed paths and test evidence.
14. Stop only for missing source evidence, unavailable credentials or an explicitly blocked action. Complete reversible work first. Do not silently replace the selected H3 resolution or source archive.

Never promote synthetic fixtures into real outputs; never manufacture labels; never use future observations in historical features; never report mapped soil nitrogen as plant-available nutrient adequacy. Preserve original schemas unless a versioned migration is supplied.

