# MaatiTrace Phase 3 Study Book
## From verified files to reproducible H3 features
Edition: 14 October 2026. Designed for the independent MaatiTrace ML repository, Python, VS Code, AWS storage and H3 resolution 12.

**Read this distinction first:** the full Phase 3 scope is specified in this book and the master specification. The delivered code implements and tests the core processing path. It does not pretend that every provider mapping, statewide planner, AWS resource or existing frontend integration has been completed. The validation report identifies exactly what ran.

# 1. Where Phase 3 belongs
Phase 1 answers: “Can we acquire and archive the requested data?” Phase 2 answers: “What arrived, and do the stored files match their receipts?” Phase 3 answers: “What do the numbers mean, where and when are they valid, and which trustworthy features can we construct?”

Phase 4 will ask whether those features predict a carefully defined target. These are different questions. A large volume of downloaded data is not itself a training dataset.

{{diagram:master}}

| Master phase | Main output | Boundary |
|---|---|---|
| 1 - Acquisition | Original files and receipts | Provider access and batching |
| 2 - Inventory | Verified assets and failure history | Integrity and structural inspection |
| 3 - Standardization/features | H3 observations and versioned feature snapshots | This book |
| 4 - Training/evaluation | Evaluated registered models | Labels, splits, experiments |
| 5 - Inference | Predictions with model versions | Batch/event-driven serving |
| 6 - Farm outputs | Farm summaries and explanations | Polygon aggregation and farmer UX |
| 7 - Operations | Consolidated monitoring and lifecycle controls | Admin work also exists in each earlier phase |

The independent ML repository remains separate from the existing app repository. The original authentication backend stays the identity authority. The ML database is separate from the application database, while its Phase 2 and Phase 3 schemas can coexist in the same ML database. A new physical database server is not required just because a new phase exists.

# 2. Three products inside this phase
The code should not produce a giant final table directly from downloaded files. Keep three reusable products.

| Product | What it contains | Why it is separate |
|---|---|---|
| Standardized spatial data | Physical variables or indices, their grid and quality | Reusable after acquisition |
| H3 observations | Cell, variable, value, time support, coverage and lineage | Stable spatial identity |
| Anchored feature snapshots | Values selected/aggregated as known at a prediction cutoff | Reproducible model input |

A new index formula can reuse archived bands. A new H3 aggregation policy can reuse standardized rasters when compatible. A new lookback window can reuse H3 observations. None of these changes should call the satellite provider again unless a genuinely missing raw asset is required.

The reference implementation publishes derived COGs and H3 observations together for one job. It does not yet persist every decoded input band as its own independently reusable Silver asset. The larger architecture supports that additional cache; it must be versioned and measured before adding storage duplication.

# 3. The complete architecture
A control plane decides what work should run. A data plane performs the heavy file and array work. They are logical responsibilities, not a requirement to create a separate repository for every function.

{{diagram:architecture}}

The control plane includes an admin/API interface, source mapper registry, planner, durable tasks, output catalog and audit records. The data plane includes workers, readers, quality masks, grid conversion, H3 aggregation and feature builders.

Only the API deals with interactive HTTP requests. Workers execute long-running jobs independently. The browser must never stay connected while a satellite file is being processed.

Your existing main backend can forward an authorized admin request to the ML API. A submitted run returns an ID. The frontend polls status or later subscribes to events. Farmer requests do not get arbitrary access to raw source paths or SQL tables.

# 4. Follow one observation from beginning to end
Consider a Sentinel 2 scene with red, near-infrared and scene-classification assets. This is an example of the actual type of flow; the package's fixture uses artificial values solely to test its mechanics.

1. Phase 2 verifies each archived asset.
2. The Phase 3 planner binds those assets to a single observation bundle.
3. A reviewed mapper declares which asset is red, which is NIR and how physical reflectance is decoded.
4. A worker verifies the referenced bytes and reads a bounded window.
5. QA identifies which pixels meet the selected recipe's validity policy.
6. Red and NIR are placed on the documented analysis grid.
7. Pixel NDVI is calculated only where its required inputs are valid.
8. The H3 crosswalk supplies the intersection area of each analysis pixel with each owner cell.
9. Valid pixel NDVI values are area-weighted into a cell observation.
10. The output records observation support, release availability, native resolution and input identities.
11. A later anchor selects it only when the observation was already available.
12. The feature snapshot preserves the IDs of the observations actually used.

{{diagram:bundle}}

Each arrow is a contract. If a required band is missing, a file fails its hash, or the time interpretation is unknown, the system records that fact instead of inventing a usable value.

# 5. The Phase 2 bridge
Phase 2's processor_candidates view excludes containers needing a mapper. That view alone is insufficient for Phase 3: HDF and netCDF are often precisely the files this phase needs to interpret.

The supplied export script reads all integrity-verified assets, including those with processor_ready=false. The Phase 3 mapper then decides whether their scientific structure can be decoded. “Verified bytes” and “approved scientific mapper” are independent requirements.

Required manifest evidence includes the asset ID, source, object root/key, byte count, expected checksum, validated checksum, object version or ETag, native metadata and validation policy.

A manifest is a frozen list of exact input versions. A job submitted against its checksum must not silently start using an edited manifest. Re-export into a new filename when new data or a revision needs processing.

The current export script writes a JSONL file. Only publish that file after the export process succeeds; a partial export is not a valid snapshot. The worker additionally fingerprints it at submission and verifies it again before execution.

# 6. What a scientific mapper does
A download adapter understands provider APIs. A mapper understands scientific meaning. They should not become one giant class.

| Mapper question | Example |
|---|---|
| Which variable is this? | NIR reflectance, not a preview image |
| Which dimension slice? | One time and one soil depth |
| What units? | Kelvin, millimetres, volumetric fraction |
| How is it packed? | Stored integer × scale + offset |
| Which values are missing? | Fill code, nodata mask or missing variable |
| Which quality is usable? | Explicit classes or bit fields |
| What period is represented? | Instant, mean, total or composite |
| What is its spatial support? | Native pixel grid and footprint |
| Which historical versions differ? | Sensor baseline or reprocessing revision |

The runtime Job model validates the shape and consistency of this declaration. It does not prove the declaration is scientifically correct. Provider documentation plus representative golden files are required for certification.

Keep variable identities precise. “Soil moisture” without depth, product and units is insufficient. “Rain” without rate/amount and interval is insufficient. “Land cover” without legend and reference year is insufficient.

# 7. Decode numbers before doing mathematics
Many products store compact integers. A stored value of 4,000 need not mean a physical value of 4,000.

General linear packing is:
physical_value = stored_value × scale + offset.

Apply nodata rules before that conversion. Otherwise an integer fill code can become a plausible-looking physical value.

For Sentinel 2, inspect the distribution's offset and harmonization convention rather than universally dividing by 10,000. For Landsat Collection 2 surface reflectance, the documented scale and offset differ from surface temperature. The two products must not share a generic “satellite scaling factor.” [S02, S03]

The CF reader deliberately disables automatic packing transformations, then applies the reviewed Layer scale and offset once. This prevents library decoding and application decoding from both occurring. The supplied test writes a packed temperature variable and verifies the resulting physical value.

Retain units in every observation and feature definition. An output column called temperature is unsafe if one job writes Kelvin and another writes Celsius. Prefer explicit definitions and canonical units; conversion formulas must be versioned.

# 8. Quality masks are part of the feature definition
Clouds and shadows can resemble changes in crop condition. Data quality is not an optional cleanup after the model is trained.

{{diagram:quality}}

The same source pixel can be useful for one feature and unsuitable for another. Open water may be meaningful for a water signal and inappropriate for a vegetation-only canopy summary. A single global “all valid pixels” mask hides that distinction.

The delivered core supports categorical allow-lists and rejection of documented QA bits. It also distinguishes missing inputs, QA/range rejection and invalid numerical operations. It writes a separate quality raster.

A quality bitmask is a packed set of Boolean flags. If bit 3 represents a condition, inspect that bit with bitwise operations; do not interpret the whole integer as a severity score.

Missing is not zero. Zero rainfall may be a valid dry day; missing rainfall means no trustworthy observation. Zero reflectance or an empty valid area must be handled according to the source definition.

# 9. Alignment without inventing resolution
CRS describes how coordinates map to the Earth. The affine transform describes how a raster row and column map to coordinates. Resolution describes the spacing/support of the source.

Two arrays with the same shape are not necessarily spatially aligned. They can have different origins, projections or half-pixel offsets.

Choose analysis grids by product family. Optical indices need compatible bands. Coarse climate products should retain their coarse support. Categorical maps need their own aggregation policy. Avoid one compulsory 10 m grid for every source.

Resampling changes how values are represented on another grid:
- Nearest-neighbour chooses an existing value and preserves category codes.
- Bilinear interpolation blends nearby continuous values.
- Area averaging combines support when reducing resolution.
- Conservative remapping is needed when preserving an extensive quantity over a spatial domain.

The generic engine supports reviewed nearest/average/bilinear choices, but blocks interpolation in QA-bearing recipes unless a dedicated native-mask-first mapper exists. This prevents cloudy pixels from being mixed into apparently clear output before QA is applied.

# 10. Why H3 is an index, not a new sensor
You have chosen H3 resolution 12 as the stable spatial key. The system keeps that decision. H3 cells are not all exactly the same area; use the actual geometry or a documented area calculation. [S01]

For geographic APIs, remember coordinate order:
- GeoJSON: longitude, latitude.
- H3 latitude/longitude functions: latitude, longitude.

The default H3 polygon fill is based on cell centres. A tiny farm or a boundary strip can intersect a cell whose centre lies outside the polygon. For intersection-based membership, the supplied cover helper uses overlap containment and then exact geometry checks where needed. It bounds the area before attempting a high-resolution fill. [S01]

Do not infer high spatial detail from a dense cell index. Thousands of res12 cells can share one coarse soil-moisture input. Their values are correlated, and they must not be treated as thousands of independent ground measurements in Phase 4.

# 11. Area-weighted H3 aggregation
Let A_i be the area of the intersection between cell H and analysis pixel i. Let m_i be 1 when the recipe considers that pixel valid, otherwise 0.

valid_area = sum(A_i × m_i).
cell_value = sum(value_i × A_i × m_i) / valid_area.
valid_fraction = valid_area / full_cell_area.

{{diagram:h3}}

A simple numerical example: two valid pieces cover 30 m² at value 0.2 and 70 m² at value 0.8. The area-weighted result is (30 × 0.2 + 70 × 0.8) / 100 = 0.62.

If another 50 m² of the cell is unobserved, the value remains 0.62 over valid support, but valid_fraction is 100/150. It must not be presented as a fully observed cell. A minimum-valid-fraction policy can suppress it while retaining the coverage information.

The implementation uses densified polygon intersections in EPSG:6933. It checks area conservation and requires full owner-cell geometry inside the read grid. Numerical tolerances and projection method are explicit; the result is not advertised as an exact ellipsoidal integral.

# 12. Categories, totals and nonlinear calculations
Not every quantity should use the same reducer.

| Quantity | Appropriate summary | Wrong shortcut |
|---|---|---|
| Reflectance or temperature | Valid-area mean where scientifically appropriate | Unweighted average of unequal pieces |
| Land-cover class | Area share by class, possibly dominant class | Mean of numeric class codes |
| Rainfall depth | Area mean depth; time sum of complete amounts | Adding rates without duration |
| Water volume | Depth × area with consistent units | Calling mean depth a total volume |
| Flow direction | Direction/network-aware rules | Mean of category codes |
| NDVI | Mean of pixel ratios, if that is the defined feature | Assuming ratio of mean bands is identical |
| Uncertainty quantiles | Distribution-aware propagation | Averaging quantiles and naming a confidence interval |

Choose the variable definition before implementation. The code includes continuous means and class fractions. More specialized reducers must have their own tests and schema semantics.

A spectral index is a calculated observation, not a learned agronomic diagnosis. NDMI can be a canopy-moisture-related signal, but its value alone does not prove a nutrient deficiency, identify a pest or prescribe irrigation volume.

# 13. Time support and causal availability
A dataset can have many relevant dates. Collapsing them into one snapshot_date loses essential meaning.

| Field | Meaning |
|---|---|
| observed_start/end | Time period represented |
| available_at | Earliest legitimate access time under your policy |
| availability_evidence | Why that time is justified |
| issue_time | Forecast run issuance |
| valid time | Future period a forecast refers to |
| acquisition time | When your downloader fetched it |
| processing time | When your code transformed it |
| prediction cutoff | When a model is allowed to know information |

CF conventions distinguish values at a point from means or accumulations over intervals; interval bounds and cell methods carry this meaning. [S08]

An eight-day observation published after the eighth day cannot legitimately appear in a model snapshot from day three. The time join must check both the observation end and availability.

If historic availability is unknown, preserve the observation but exclude it from strictly causal features. You may create a separate retrospective research dataset with clearly weaker availability assumptions. Do not silently label that dataset operationally realistic.

# 14. Anchoring is a policy, not a satellite pass calendar
There is no universal date on which every sensor supplies an observation. Your anchor is the question time, such as 00:00 UTC each day, not a requirement that all datasets were acquired simultaneously.

{{diagram:temporal}}

At each cutoff:
1. Identify the H3 cell and requested feature.
2. Select the exact source/product/mapper version.
3. Reject observations not yet completed or available.
4. Apply quality and valid-support requirements.
5. Apply the lookback and maximum-age limits.
6. Resolve duplicate same-time observations deterministically.
7. Compute the feature or return null with a reason.
8. Preserve the selected observation IDs and age.

An old but valid optical observation can accompany recent weather data, provided its age is explicit. Do not pretend it is a new image on the anchor date.

Nearest-future matching may be useful for a retrospective descriptive chart. It is not allowed in a historical prediction evaluation pretending to use only information known then.

# 15. Forecasts and accumulations
Forecasts are legitimate future inputs only when their issued run was known at the cutoff. Select the latest eligible issue, then its value for the requested forecast horizon.

The implementation supports forecast selection through forecast_horizon_hours. It checks issue and availability timestamps while allowing the valid interval to lie in the future. A future observation masquerading as a forecast is not accepted.

For accumulated variables, determine the provider distribution first. ERA5-Land variants can differ in whether values are cumulative steps or already deaccumulated increments. The supplied helper only differences one explicitly ordered cycle; it does not discover cycle boundaries for you. [S04]

A rate and an amount are different variables. A rate in mm/hour over half an hour corresponds to rate × 0.5 hours only when the product's temporal interpretation supports that integration. Never sum half-hourly rates and call the result millimetres.

Rolling sums in the feature builder require interval amounts, no overlapping intervals and full requested temporal coverage. Incomplete support returns a missing result with a reason.

# 16. Feature definitions and missingness
A feature definition is a versioned recipe for constructing one model input. It specifies source, variable, product/mapper versions, operation, lookback, staleness and quality requirements.

Examples:
- ndvi_latest: latest eligible NDVI within a documented maximum age.
- ndvi_change_30d: change between selected eligible observations within a lookback.
- rainfall_7d: sum of complete nonoverlapping rainfall amounts over seven days.
- temperature_observation_mean: sample mean of selected observations.
- forecast_rain_at_24h: eligible forecast value valid at a 24-hour horizon.

The delivered operations are latest, sample mean, sum and first-to-last delta. Delta is not automatically a regression slope. Sample mean is not automatically a duration-weighted mean. Use precise feature names.

The output also records why a feature is missing: no eligible observation, stale, incomplete window, overlapping intervals or incomplete temporal coverage. Missingness itself may later be informative, but learned imputation must be fitted only within the training split.

Do not fill every null with zero to make the model accept a rectangular table.

# 17. Smoothing, anomalies and reference baselines
The complete phase design includes quality-aware time-series features, but the delivered core does not implement every possible smoother or climatology.

For an operational smoother, use only past eligible observations at the cutoff. A centred smoother uses future samples and is inappropriate for a causal prediction feature unless explicitly limited to retrospective analysis.

For a seasonal anomaly, define a reference climatology: which years, which geographic support, which calendar alignment, which data revisions, and which minimum sample count. Estimate it only from allowed reference/training data. A statewide 2006-2026 normal used to evaluate a 2015 operational prediction can leak later information.

Keep raw observed values, filled values and fill confidence distinct. Gap-filled data are not new measurements. MOD16A2GF is a separate retrospective product, not a reason to overwrite the forward stream. [S06]

A growth anomaly can result from crop calendars, harvest, clouds, management, sensor changes or actual stress. Phase 3 creates the evidence; Phase 4 and agronomic validation determine interpretation.

# 18. Storage, commits and revisions
The proposed layers are:
- Raw/Bronze: original source bytes and receipts.
- Silver: scientifically standardized rasters/context and H3 observations.
- Gold: immutable, date-anchored feature snapshots.

{{diagram:publication}}

COG supports window-oriented raster access; Parquet supports column-oriented table reads. Neither alone supplies a transactional multi-file dataset catalog. [S09]

The code writes a complete local attempt, creates checksums and writes commit.json last. S3 publication uses immutable object names and conditional writes. In queued processing, the authoritative database success pointer is the release boundary.

A folder may contain files from a crashed attempt. Their presence is not publication. Consumers must follow approved manifests, not glob all files under a prefix.

A new source revision or mapper version creates a new output lineage. Reprocess only affected partitions. Keep old outputs while a model or feature snapshot still references them. Garbage collection requires reference tracking and an age policy.

# 19. Idempotency, leases and recovery
Idempotency means repeating a request does not create contradictory logical outcomes. It does not mean every byte was transferred exactly once.

{{diagram:recovery}}

A worker claims a task and receives a lease token. Heartbeats extend the lease. If it dies, another worker can reclaim the task after expiry. Completion checks the current token and expiry, preventing the first worker from later publishing over its replacement.

The queue retries temporary failures with backoff. Scientific contract failures become blocked rather than being retried forever. Admin cancellation invalidates the lease; an in-progress operation may finish computation, but it cannot become authoritative afterward.

Queued attempts use separate output prefixes. This deliberately permits harmless orphan files rather than risking a stale worker overwriting valid output. The future garbage collector removes unreferenced attempts after a safe retention period.

The supplied PostgreSQL integration test exercises fencing when a test database is provided. It was not executed in the current environment because PostgreSQL was unavailable.

# 20. Scaling H3 resolution 12 responsibly
The answer to large data is partitioning and reuse, not removing your chosen resolution.

Plan work by bounded source/time/spatial slices. Keep owner-cell assignment independent of district overlap. Read with halos, but publish each cell once per logical observation.

Cache the grid-to-H3 crosswalk because the geometry often remains stable across many dates. Reuse it only when the source/analysis grid and area method are identical.

Preserve coarse native grids and spatial-support mappings. Materializing the same coarse value for every res12 cell and every timestamp is sometimes required for a particular feature export, but should not be the only internal storage representation.

The reference executor enforces limits on target pixels, source read windows, cell count, crosswalk pairs and output rows. The bounded feature builder is not a distributed statewide join engine. Production requires a partition planner and compacted analytical dataset layout.

Small, meaningful tests are not an MVP product scope. They are how a full implementation proves edge cases before expensive statewide execution.

# 21. AWS responsibilities and resource choices
Phase 3 is primarily CPU, RAM, network and temporary-disk work. A GPU is not required for the provided raster/feature processing code.

{{diagram:deployment}}

| Component | Responsibility |
|---|---|
| Existing S3 lakehouse | Raw read-only inputs and separate derived prefixes |
| Independent ML PostgreSQL | Tasks, audit, authoritative output pointers |
| CPU workers | Scientific processing and H3 aggregation |
| API service | Authorized admin requests and status |
| Queue/planner | Bounded durable work, not browser execution |
| Container registry | Immutable build image |
| Secret store and IAM | Credentials and least-privilege access |
| Logs/metrics/alarms | Failures, queue age, throughput and capacity |

The provided task template is not a full AWS environment. It requires real networking, roles, secrets, database and manifest delivery. For multiple worker instances, manifests must be immutable and accessible consistently, such as via a controlled shared mount or a reviewed S3-manifest resolver.

Measure source bytes, peak memory, temporary disk, cell count, valid fraction, duration and output size. A faster CPU cannot fix a source read bottleneck or a database saturated with too many tiny commits.

# 22. Admin functionality and a usable workflow
The existing admin should have a “Processing and Features” section, linked to acquisition and inventory but not coupled to their execution.

Required screens:
1. Planning: source, product version, area, dates, mapper and estimated work.
2. Runs: state, attempts, ownership, elapsed time and failure category.
3. Scientific quality: missing assets, invalid coverage, unit/time conflicts.
4. Outputs: approved processing commits and checksums.
5. Feature snapshots: version, anchor policy, completeness and lineage.
6. Recovery: retry, cancel and targeted reprocessing.
7. Mapper registry: certification evidence and compatibility by source version.

The supplied API handles runs and audit actions. It does not yet implement this complete frontend, bulk planner or scientific-quality dashboard. Their functional contracts are part of the master specification.

Keep operator error messages concrete: “SCL asset missing,” “unknown availability time,” or “grid does not cover full cell.” “Something went wrong” is insufficient for diagnosing hundreds of source batches.

# 23. Tests that protect the science
Unit tests should prove properties, not merely repeat implementation details.

| Test | Why it matters |
|---|---|
| Known constant field keeps its value after aggregation | Detects weight/normalization errors |
| Crosswalk area sums to cell area | Detects holes and double counting |
| Partial cloud coverage reduces valid fraction | Prevents false full confidence |
| Category fractions sum to one | Prevents averaging category codes |
| Packed CF variable scales exactly once | Detects double conversion |
| Changed raw checksum blocks output | Protects provenance |
| Future availability is excluded | Prevents temporal leakage |
| Forecast issue selection is causal | Permits real forecasts without hindsight |
| Incomplete rain interval rejects sum | Prevents understated “complete” totals |
| Changed recipe changes run identity | Preserves versioned reproducibility |
| Killed worker cannot stale-commit | Protects authoritative publication |

Synthetic tests prove the algorithms on controlled inputs. Real golden files prove provider-specific interpretation. Cloud/database integration tests prove operational behavior. Load tests prove throughput at the required scale. All four are needed.

# 24. What the farmer can eventually receive
This phase prepares evidence for the later models. It does not by itself validate farmer-facing predictions.

| Prepared evidence | Later possible output |
|---|---|
| Moisture, rain, ET and terrain context | Calibrated water-stress or waterlogging risk |
| Optical indices and their age/quality | Vegetation change or canopy-moisture signal |
| Weather and thermal history | Heat exposure with crop-specific interpretation |
| Soil property/depth maps | Mapped soil context and suitability screening |
| Actual field observations and lab results | Stronger diagnosis and agronomic calibration |

SoilGrids total nitrogen is a mapped soil property. It is not plant-available nitrogen adequacy. Phosphorus/potassium adequacy, fertilizer dose and pest diagnosis require additional evidence and appropriate labels. [S07]

Farm aggregation comes later and uses actual farm-cell intersections. A farm average must carry valid supported area and data age. A 10 m display grid is a visualization choice; retain the original information resolution.

# 25. Your next working sequence
1. Read the master specification and capability status table.
2. Run the local synthetic validation command and tests.
3. Export a real verified Phase 2 snapshot using the read-only bridge.
4. Bind each required product family using actual metadata and golden files.
5. Complete the bounded bulk planner and deterministic cell ownership.
6. Connect the queue, admin gateway and AWS storage.
7. Execute a real production slice for every supported family and record acceptance.
8. Scale the historical backfill in measured batches.
9. Publish immutable feature snapshots with coverage reports.
10. Begin Phase 4 with explicit targets, labels and spatial-temporal validation splits.

Do not wait for every historical year of the state to finish before proving the full processing path on production slices. Do not call the whole phase production-ready until its real-source, recovery and scale gates pass.

