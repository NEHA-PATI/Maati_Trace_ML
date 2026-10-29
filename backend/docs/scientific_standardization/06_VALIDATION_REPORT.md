# Validation report
Date: 14 October 2026.
Environment: Linux, Python 3.12.14, isolated virtual environment.
Status: local scientific/core validation completed; production integrations not certified.

## Executed results
- 30 tests passed.
- 1 PostgreSQL integration test skipped because no test database was configured.
- 1 dependency deprecation warning: the installed Starlette test client advises migration from httpx to httpx2. It did not fail the tests. Review the test-client dependency choice in release CI.
- Package installed successfully as an editable Python package.
- Job and feature JSON schemas generated from the actual Pydantic models.
- CLI fixture generation, job processing and feature generation executed successfully.
- Synthetic NDVI observation: 0.6000000000000002.
- Synthetic anchored NDVI feature: 0.6000000000000002.
- Tests verify idempotent local re-execution and recipe-dependent output identity.

## Tested properties
Physical packing exactly once; missing values versus zero; QA bit decoding; zero-denominator rejection; four-band BSI; one-cycle accumulation; time contract validation; equal-area conservation; partial support; categorical fractions; overlap cell cover; byte corruption rejection; storage-root allowlist; test-data gating; causal observations; unknown availability exclusion; staleness; incomplete windows; product-version isolation; forecast issue selection; interval-sum completeness; terrain plane/flat cases; vector polygon membership; anonymous admin rejection; liveness endpoint.

## Not executed or not implemented
| Item | Actual status |
|---|---|
| Real provider files and all 25 product bindings | Not available; certification required |
| PostgreSQL concurrency/recovery test | Supplied but skipped |
| Docker image build/Compose startup | Docker unavailable in this environment |
| Live S3 input/output and IAM behavior | Code supplied; not exercised against an AWS account |
| Existing auth provider and frontend gateway | Not integrated |
| Statewide throughput, memory and cost benchmark | Not measured |
| Bulk job planner and ownership catalog | Specified, not implemented |
| Archive and special geolocation adapters | Specified, not implemented |
| Compaction, dataset catalog promotion and orphan cleanup | Specified, not implemented |
| Full admin frontend and scientific dashboard | Specified, not implemented |

## Release gate
Do not describe this artifact as a deployed or fully certified production subsystem. The package provides a tested core plus the complete remaining engineering specification. Production readiness requires real-source, PostgreSQL, cloud, recovery and scale evidence.

The artificial fixture is deliberately marked test_only and the admin queue rejects it. No real agricultural prediction, label or farmer outcome was produced.

Raw test output is retained in docs/test_results.txt. CLI evidence is retained in docs/cli_validation.txt.

