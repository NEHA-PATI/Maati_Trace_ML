# Primary references
Checked during this task on 14 October 2026. These sources document scientific/technical mechanisms; they do not certify the delivered application.

| ID | Source | Used for |
|---|---|---|
| S01 | H3 region functions: https://h3geo.org/docs/api/regions/ ; cell statistics: https://h3geo.org/docs/core-library/restable/ | Centre versus overlap containment; spatial support |
| S02 | Copernicus Sentinel 2 products: https://sentiwiki.copernicus.eu/web/s2-products | L2A variables, baseline and physical decoding |
| S03 | USGS scaling: https://www.usgs.gov/faqs/how-do-i-use-a-scale-factor-landsat-level-2-science-products ; QA: https://www.usgs.gov/landsat-missions/landsat-collection-2-quality-assessment-bands | Landsat scale and sensor-specific QA |
| S04 | ERA5 Land hourly time-series PUG: https://confluence.ecmwf.int/pages/viewpage.action?pageId=699689224 ; original documentation: https://confluence.ecmwf.int/pages/viewpage.action?pageId=505384848 | Distribution-dependent temporal accumulation |
| S05 | NASA MOD16A2.061: https://www.earthdata.nasa.gov/data/catalog/lpcloud-mod16a2-061 | ET product identity and support |
| S06 | NASA MOD16A2GF.061: https://www.earthdata.nasa.gov/data/catalog/lpcloud-mod16a2gf-061 | Distinct year-end gap-filled stream |
| S07 | ISRIC SoilGrids layers: https://docs.isric.org/globaldata/soilgrids/SoilGrids_faqs_01.html | Property, depth, units and quantiles |
| S08 | CF conventions: https://cfconventions.org/conventions.html ; cell methods: https://cfconventions.org/Data/cf-conventions/cf-conventions-1.7/build/ch07s03.html | Interval support and packing conventions |
| S09 | GDAL COG: https://gdal.org/en/stable/drivers/raster/cog.html | Cloud-oriented raster representation |
| S10 | UCSB CHIRPS v3: https://chc.ucsb.edu/data/chirps3 ; FAQ: https://wiki.chc.ucsb.edu/CHIRPS3_FAQ | Rainfall stream/revision/disaggregation identity |
| S11 | HydroSHEDS products: https://www.hydrosheds.org/products ; HydroBASINS: https://www.hydrosheds.org/products/hydrobasins | Hydrology product families and hierarchy |
| S12 | NASA/NSIDC SMAP L4 v8: https://doi.org/10.5067/T5RUATAQREF8 | EASE-grid soil-moisture time/support identity |
| S13 | PostgreSQL SELECT: https://www.postgresql.org/docs/current/sql-select.html | Durable concurrent queue with SKIP LOCKED |
| S14 | Amazon S3 GetObject: https://docs.aws.amazon.com/AmazonS3/latest/API/API_GetObject.html | Pinned/conditional archived reads |

The job-specific mapper must additionally cite the exact provider collection/version documentation and real asset metadata. General product pages are not enough to guess field names, scale/offset, QA bits or historical availability.

