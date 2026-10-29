# Source binding and scientific processing register
This register covers the 25 logical streams used in the Phase 2 package. A logical stream is not necessarily a separate satellite mission. Product/distribution versions must be bound from your actual acquisition metadata.

**Status for all provider-specific bindings: certification required.** The generic raster/CF kernels are tested on synthetic files. No NASA, Copernicus, ISRIC or other real archive file was available for this task. The register is a complete work specification, not a claim of 25 validated live adapters.

| Stream | Required processing inputs | Standardized outputs and rules |
|---|---|---|
| sentinel_2_l2a | Reflectance bands B01-B09/B8A/B11/B12 as present; SCL; scale/offset metadata; optional AOT, WVP and probabilities | Named physical reflectance, vegetation/moisture/bare-soil indices, quality support. B10 is not a routine L2A surface-reflectance band. Match product baseline/provider harmonization. |
| sentinel_1_rtc | Available polarization assets, calibration representation, nodata, orbit/pass, RTC metadata; geometry/masks where supplied | Calibrated VV/VH or applicable polarization values, explicitly linear or dB. Never assume all polarizations exist or apply dB twice. Preserve orbit context. |
| landsat_c2_l2 | Sensor-specific surface reflectance, QA_PIXEL, QA_RADSAT, thermal/thermal QA if supplied | Physical bands and indices; distinguish TM/ETM+/OLI spectral mappings. Surface reflectance scaling differs from temperature scaling. |
| gpm_imerg_early | Precipitation variable, actual time bounds, rate/amount units, fill and quality | Separate early-stream rain rate and interval amount; integrate only over documented support. |
| gpm_imerg_late | Same with late revision identity | Same units but separate revision and availability; do not duplicate early and late in rain totals. |
| gpm_imerg_final | Same with final revision and release evidence | Retrospective final rainfall; do not make it historically available before actual release. |
| era5_land | Variable names, coordinates, time/step/cycle, units, packing and bounds | Temperature/dewpoint, soil water/temperature by layer, precipitation, evap/runoff, radiation/fluxes, pressure, wind and other selected fields. Determine whether each distribution is accumulated or already deaccumulated. |
| smap_l4 | Exact product/version, soil-moisture variables, EASE-grid definition, time bounds, QA/diagnostics | Surface/root-zone volumetric water content with coarse support. Do not assign EPSG:4326 merely because arrays include latitude and longitude. |
| modis_et_forward | ET/PET/LE/PLE, ET_QC, HDF subdatasets, MODIS grid, bounds | ET/PET interval totals; flux variables use their own units/scales. Final yearly interval can be shorter than eight days. |
| modis_et_gapfilled | Gap-filled product version plus all above | Separate year-end retrospective series and release semantics. Never use as a historical near-real-time input without availability evidence. |
| modis_lai_fpar | Exact MOD/MCD product ID; LAI/FPAR, main/extra QC and uncertainty layers | Dimensionless LAI and FPAR; preserve product cadence, retrieval quality and uncertainties. Do not infer cadence solely from “MODIS LAI”. |
| chirps_v3_prelim | Daily/pentadal identity, rain, nodata, bounds, publication evidence | Preliminary precipitation amount; retain provisional status. |
| chirps_v3_final_rnl | Reanalysis-based daily distribution identity and final revision | Rain amount with disaggregation lineage; keep separate from SAT variant. |
| chirps_v3_final_sat | Satellite-based daily distribution identity and final revision | Same physical quantity, different disaggregation lineage. Do not sum RNL and SAT together. |
| modis_lst | Exact daily/eight-day product, day/night LST, QC, view time/angle, emissivity as supplied | Kelvin/Celsius explicitly named; separate day and night. Surface temperature is not 2 m air temperature. |
| esa_worldcover | Class raster, legend, reference year, confidence/quality where supplied | Class fractions per H3; fixed published reference periods, no invented annual sequence. |
| esa_cci_landcover | Annual class raster, legend/version, quality/change metadata | Annual class fractions with available-at dates. Avoid treating full-year maps as known on January 1. |
| mcd12q1_landcover | Selected legend layers, QC, assessment and land/water flags | Keep IGBP and other legends distinct; annual reference and release time. |
| cop_dem_glo30 | DEM, vertical reference, fill/edit/water masks where supplied | Elevation, reviewed slope/aspect, terrain context. A surface model is not automatically bare-earth elevation. |
| soilgrids_v2 | Property, depth interval, mean/quantile, units, mask, version | pH, SOC, texture, total N and other mapped soil properties. Keep six standard depth layers and quantile identity; no plant-available N/P/K claim. |
| jrc_surface_water | Exact summary/monthly/yearly product and reference interval | Occurrence/seasonality/context or dated water classifications. Static summary and monthly observations need separate keys if both are used. |
| hydrosheds_core | Hydroconditioned elevation, flow direction, accumulation, units and grid | Drainage context; flow-direction codes are categorical, accumulation units vary by product. Do not average directions. |
| hydrobasins | Basin polygons, stable IDs, hierarchy, upstream/downstream attributes | H3-to-basin fractions and basin identity; hierarchical levels are separate. |
| hydrorivers | River geometry/IDs and available network attributes | Distance/search-radius evidence and reach context. No mapped river nearby is not proof that a small farm drain does not exist. |
| open_meteo_issued_forecast | Issued run/model, retrieval time, valid times, units, grid/support and requested variables | Forecast features selected by issue and availability. Live forecast responses cannot recreate missing historical forecasts. |

## Mandatory layer binding fields
For each requested variable, record:
1. Source key, provider collection, product version, processing baseline and distribution.
2. Phase 2 asset ID, checksum, native asset name and optional subdataset index.
3. Variable path, dimensions, exact time/depth selectors and coordinate interpretation.
4. Raw dtype, fill/nodata and raw valid range.
5. Decode mode, scale, offset, physical units and evidence reference.
6. Semantic type: continuous, categorical or bitmask.
7. Native support resolution and analysis grid.
8. Resampling and mask-before-warp policy.
9. QA rules and optional uncertainty assets.
10. Observation support, source availability, forecast issue/valid time when applicable.
11. Mapper version, reviewer and golden-file test evidence.
12. Compatibility across historical versions.

The supplied Job/Layer schemas contain the core runtime fields. Provider collection and evidence metadata can be retained in the native manifest and mapper_review; a dedicated signed approval registry is an implementation requirement, not already enforced by those strings.

## Source-specific checks that must not be skipped
### Sentinel 2
Read the provider's physical-value convention. For original products the documented L2A conversion includes BOA offset and quantification value; some distributions are already harmonized. Do not use “divide by 10,000” for every file blindly. Match SCL policy to the recipe: clear water can be valid for a water index but excluded from a vegetation-only summary. [S02]

### Landsat
Collection 2 surface reflectance commonly uses DN × 0.0000275 - 0.2. That formula is not the surface-temperature formula. QA_PIXEL and QA_RADSAT have different responsibilities. Cirrus bits and band mapping must be checked by sensor generation. [S03]

### MODIS ET
MOD16A2.061 is an eight-day product; MOD16A2GF.061 is a distinct year-end gap-filled stream. Read the actual interval, QC and variable attributes. A physical ET amount over a short final-year interval must not be divided by eight merely because most intervals have eight days. [S05, S06]

### ERA5 Land
The hourly distribution and time-series distribution can use different accumulation conventions. Bind the distribution before deciding to difference consecutive steps. Use deaccumulate only within one known cycle; never difference across reset boundaries. Do not deaccumulate a series already converted to increments. [S04]

### SoilGrids
Property, depth and statistic are part of the variable identity. Examples from mapped to conventional units: pH divided by 10; SOC divided by 10 to g/kg; total nitrogen divided by 100 to g/kg; clay/sand/silt divided by 10 to percent. Keep mean, median and 5th/95th quantiles separate. Total soil nitrogen is not nitrogen adequacy or fertilizer requirement. [S07]

### CHIRPS
V3 preliminary and final products differ in availability. RNL and SAT daily variants distribute rainfall using different supporting data. Select one intended rainfall source per feature definition; never count the variants as additional rain. [S10]

### Hydrology naming
The earlier phrase “Celesti Drainage” does not identify a verified product in this package. HydroSHEDS/HydroBASINS/HydroRIVERS are explicit registered products. Do not silently treat an unresolved name as an alias; bind the actual catalog identity before implementation. [S11]

## Agronomic outputs unlocked after Phase 3
| Farmer-facing concept | Phase 3 feature evidence | What still requires Phase 4 or field evidence |
|---|---|---|
| Canopy moisture signal | NDMI/MSI, valid support, recency | Calibrated interpretation and thresholds |
| Vegetation change | NDVI/EVI history and causal deltas | Attribution to drought, pests, harvest or crop stage |
| Heat exposure | Air temperature, surface temperature, duration | Crop-specific damage thresholds |
| Waterlogging risk | Rain, terrain, water history, moisture | Labels, drainage/soil/context and calibrated risk model |
| Water-stress risk | Moisture, weather, ET, vegetation context | Defensible target, validation and uncertainty |
| Soil condition | Mapped pH, SOC, texture, depth | Local soil samples and management interpretation |
| N/P/K adequacy | No universal EO-only adequacy feature | Crop stage, lab/field evidence, application history and labels |

