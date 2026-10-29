# Phase 3 master specification
## Decision and phase alignment
Phase 3 is **Scientific Standardization, H3 Observations and Feature Engineering**. It extends the exact Phase 2 runbook handoff rather than rebuilding acquisition.

The seven master phases remain: (1) acquisition control plane; (2) inventory and integrity; (3) standardization and features; (4) model training/evaluation; (5) inference; (6) farm aggregation and farmer outputs; (7) ML administration and ongoing operations. Admin controls, security and monitoring are implemented within each phase; Phase 7 consolidates them. Phase 3 contains subphases 3A-3L, not twelve new top-level services.

**Delivery truth:** the scientific processing core and local tests are implemented. The complete phase specification includes additional operational and source-specific work which is explicitly marked. Actual provider asset bindings, AWS deployment, PostgreSQL concurrency integration and the existing frontend have not been validated here. A mapper_review string is evidence metadata, not an authorization or scientific approval system.

## Phase 3A - Handoff and immutable input snapshot
- Read a repeatable Phase 2 snapshot of verified assets. Do not restrict it to processor_ready=true: containers requiring mapping are legitimate Phase 3 inputs.
- Preserve asset ID, source/product identity, storage root, raw key, object version, checksum, bytes, native metadata, QA roles and observation support.
- The supplied scripts/export_phase2_verified.py reads the independent ML database using PHASE2_DATABASE_URL. Use a read-only credential.
- A bundle groups all bands and QA assets for the same scientific observation. Product version and acquisition identity must agree.
- Missing required assets block the bundle. Optional uncertainty data yields an explicit absence flag, not a fabricated uncertainty.
- Hash the input snapshot and request. Never edit a manifest after job submission.

## Phase 3B - Product mapper registry
A mapper is a versioned scientific translation, not a download adapter. It binds provider asset names and dimensions to stable variables with units, physical scales, nodata, quality rules, time semantics, spatial support and provenance.
- Use one mapper per product/distribution/version family when semantics differ.
- Treat Sentinel optical, Landsat TM/ETM+/OLI, radar RTC, CF weather, EASE-grid moisture, MODIS HDF, static maps, hydrology vectors and forecast JSON as different families.
- Configurable recipes do not remove the need to verify exact provider keys and QA definitions.
- Do not accept arbitrary Python expressions in YAML. Recipes use a finite list of reviewed operations.
- The source matrix defines all streams and the remaining binding evidence. No unverified mapper is advertised as scientifically complete.

## Phase 3C - Work planning and ownership
- A work unit is product bundle × observation/time/depth slice × bounded spatial shard × mapper version.
- The supplied executor accepts explicit owner H3 cells and a regular target grid. It requires the full cell footprints within the read grid.
- A production planner must enumerate bounded source tiles and H3 owner cells, attach a halo, estimate memory/output rows, and submit jobs.
- Split large areas before H3 fill. Do not materialize the state's entire res12 cell set in one process.
- Use a deterministic ownership function, such as a canonical cell-to-owner table keyed by processing grid and version.
- District/block membership is a separate relation. A cross-boundary cell is not duplicated merely because two administrative requests include it.
- The generic bulk planner is specified here, not implemented in the code package. Initial jobs are explicit JSON/YAML requests.

## Phase 3D - Native decoding and physical values
- Verify pinned raw bytes against Phase 2 checksums before scientific processing.
- Select exact raster band, GDAL subdataset or regular CF variable/time/depth slice.
- Preserve original source grid, native resolution and reader/distribution version.
- Apply source nodata before scale and offset. Apply physical-range checks after conversion.
- Never apply scale twice because a provider or library already decoded it.
- Raster windows and CF slices are bounded. Curvilinear grids, longitude wrap, rotated grids and unbound archives are blocked for a dedicated mapper.
- Current raster and regular CF readers are implemented. General archive extraction, arbitrary HDF geolocation arrays and unstructured meshes are not implemented.

## Phase 3E - Quality and uncertainty
- QA is recipe-specific. A water-sensitive observation must not inherit a vegetation-only water mask.
- Decode category codes or documented bit fields; do not compare a bitmask to a decimal threshold.
- Keep nodata, quality rejection and numeric rejection separate.
- Current quality COG bits: 1 = missing required input; 2 = QA/input-range rejection; 4 = numeric/derived-range rejection. Zero is valid. These are MaatiTrace flags, not provider QA bits.
- Preserve original QA and uncertainty assets through lineage. The reference row schema does not yet publish separate cloud/shadow/snow fractions or uncertainty bounds.
- Require a versioned scientific policy before combining uncertainty. Quantiles of different cells cannot simply be averaged and relabelled as the aggregate's confidence interval.

## Phase 3F - Grid alignment and local derivations
- Choose analysis grids by product family. Do not force all products into a 10 m raster.
- Optical bands used in one ratio need a documented common grid. Categorical/QA layers use nearest-neighbour.
- The reference engine blocks QA-bearing recipes with interpolated continuous inputs because QA must be applied before interpolation. Nearest-neighbour is supported; a dedicated native-mask-then-warp mapper is required for other policies.
- Derive indices on the chosen pixel grid, then spatially aggregate. Mean pixel NDVI and NDVI computed from mean bands are different variables.
- Implemented operations: identity, normalized difference, ratio, EVI, SAVI with L=0.5, linear-power-to-dB.
- Terrain slope/aspect and bounded vector context are implemented helper functions; they are not wired into the main raster job API.
- Cloud buffering, speckle filtering, hydrological conditioning and sensor harmonization require separate reviewed processors; they are specified, not automatically applied.

## Phase 3G - H3 observation materialization
- H3 resolution 12 is mandatory in the supplied job contract.
- Build and cache a grid-to-H3 intersection crosswalk. Cache identity includes grid, ordered cells and area algorithm version.
- Intersect densified polygons in equal-area EPSG:6933; this is a documented numerical approximation, not an assertion of exact ellipsoidal area.
- Validate coverage conservation. Fail if the target grid lacks full owner-cell support.
- For continuous intensive values: sum(value × valid intersection area) / sum(valid intersection area).
- For categories: class area fractions over valid area. Never average class codes.
- Expose full cell area, valid area, missing/QA/numeric rejected area, valid fraction and contributing analysis pixels.
- Contributing analysis pixels do not equal independent native observations after resampling.
- Preserve original native resolution. H3 indexing is not downscaling.

## Phase 3H - Immutable publication and lineage
- Write output COGs, quality COGs, typed Parquet and lineage into a unique staging directory.
- Calculate object checksums. Write commit.json last.
- Local publication uses rename; S3 publication uses immutable attempt prefixes and conditional object creation.
- In queued operation, only a lease-fenced successful database row makes an attempt authoritative. Readers must not glob every commit.json in S3.
- A stale worker can leave orphan attempt files but cannot update the authoritative success pointer. Garbage collection is a separate age-and-reference-aware operation.
- The output format is a Parquet/COG manifest protocol, not a full Iceberg/Delta implementation.
- Compaction, snapshot catalog promotion and garbage collection are specified operational additions, not implemented commands.

## Phase 3I - Temporal anchoring
- Define prediction cutoff separately from observation time.
- For observations, require observed_end <= cutoff and available_at <= cutoff.
- For forecasts, require issue_time <= cutoff and available_at <= cutoff; valid time may be later.
- Unknown availability excludes a row from causal feature selection. Retrospective descriptive maps can still display the observation separately.
- Choose an anchor schedule per use case. Preserve acquisition timestamps even if downstream anchors are daily or weekly.
- No nearest-future observation matching for operational or historical predictive evaluation.
- No backfilling final rainfall or year-end gap-filled products into a historical “known then” snapshot without provenance of actual release availability.

## Phase 3J - Feature tables
- Implemented bounded feature builder: latest, sample mean, complete-interval sum, first-to-last delta and forecast issue selection.
- Feature definition pins source, product version, mapper version, variable, lookback, staleness, coverage and sample requirements.
- Fixed-window sums require nonoverlapping interval amounts covering the full requested duration.
- Means are means of selected observations; they are not automatically duration-weighted integrals.
- The builder retains missingness reasons, counts, age and chosen observation IDs.
- The builder chooses the greatest valid fraction for duplicate same-time observations, then observation ID as deterministic tie-break. This is best-scene selection, not a pixel mosaic.
- Climate-normal anomalies, causal smoothers, rolling regressions, full sensor harmonization and distributed feature partition planning are specified additions.
- Statistical preprocessing which learns from data belongs inside Phase 4 training folds. Do not fit imputers or normalization statistics on future test years.

## Phase 3K - Admin and operations
- Implemented API: submit, list, detail/history, cancel, retry, liveness, database readiness.
- Implemented PostgreSQL state machine: pending, running, retryable, succeeded, blocked, failed, cancelled.
- Retain actor, attempts, lease and failure code. Queue deduplication uses request/input/build fingerprint.
- Integrate authentication with the existing main repository; do not create a second farmer login system.
- Required admin UX: source, dates, area, mapper, estimated work, parent run, progress, rejection distribution, stale age, manifests and feature version.
- The React frontend tab, bulk planner, progress metrics/exporter and completeness dashboard are specifications, not delivered frontend changes.
- PostgreSQL queue code is supplied; its database integration test is skipped unless an isolated DSN is available.

## Phase 3L - Phase 4 handoff and approval
Produce an immutable feature snapshot plus:
- Input manifest hash and selected processing commits.
- Product, mapper, quality, spatial and feature versions.
- Anchor semantics and availability policy.
- Coverage/missingness report per source/time/area.
- Feature dictionary and units.
- Duplicate/overlap selection policy.
- Data usage restrictions and provenance.
- Dataset readiness report.
- Explicit target/label requirements for Phase 4.

No models, farmer medical/agronomic diagnoses, nitrogen adequacy claims or “water stress probability” are trained in this phase.

## Required capabilities and supplied status
| Capability | Delivery status |
|---|---|
| Raster and regular CF scientific processing | Implemented; local synthetic tests |
| Physical scaling, QA masks and safe recipes | Implemented; tested |
| H3 full-cell weights and valid-area aggregation | Implemented; tested regionally |
| Typed Parquet, COG, lineage and local repeatability | Implemented; tested |
| Causal observation and issued-forecast selection | Implemented; tested |
| Terrain and vector context kernels | Implemented helpers; tested |
| Raw S3 reads and immutable S3 publication | Implemented; not live AWS-tested |
| PostgreSQL queue and admin API | Implemented; DB concurrency test supplied but not run here |
| Actual provider asset/QA bindings | Source contracts supplied; require real-file certification |
| Statewide shard planner and dataset completeness | Detailed specification; not implemented |
| Archive/HDF geolocation special mappers | Detailed specification; not implemented |
| Existing admin frontend and gateway integration | Contract supplied; not implemented in the actual app |
| Compaction, metrics alarms and AWS IaC environment | Operational specification/templates; not provisioned |
| Model training, labels and inference | Phase 4 onward |

## Non-negotiable phase completion gates
All required source/distribution bindings are certified with real assets; no unexplained units or time support remain; full-cell coverage and mass/area conservation pass; duplication/revision policies are recorded; causal features reject future information; worker cancellation/crash fencing is demonstrated; AWS auth and database recovery pass; planned scale has measured resource bounds; every input slice has an accountable output or failure. “Code exists” is not this gate.

