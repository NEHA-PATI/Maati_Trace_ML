import json
import os
from pathlib import Path
import shutil
import tempfile
import uuid
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import rasterio
from rasterio.transform import Affine
from rasterio.shutil import copy as raster_copy
from . import __version__
from .contracts import Job,digest
from .storage import load_manifest,materialize,file_hash
from .readers import read_layer
from .science import compute
from .spatial import build_weights,aggregate


OBSERVATION_SCHEMA=pa.schema([
    ("observation_id",pa.string()),("run_id",pa.string()),("h3_index",pa.string()),("h3_resolution",pa.int8()),
    ("source_key",pa.string()),("product_version",pa.string()),("mapper_version",pa.string()),
    ("area_id",pa.string()),("boundary_version",pa.string()),("feature",pa.string()),("units",pa.string()),
    ("value",pa.float64()),("class_fractions",pa.string()),("valid_area_m2",pa.float64()),
    ("cell_area_m2",pa.float64()),("valid_fraction",pa.float64()),("nodata_area_m2",pa.float64()),
    ("qa_rejected_area_m2",pa.float64()),("numeric_rejected_area_m2",pa.float64()),
    ("contributing_analysis_pixels",pa.int32()),("quality_status",pa.string()),
    ("native_resolution_m",pa.float64()),("time_kind",pa.string()),
    ("observed_start",pa.timestamp("us",tz="UTC")),("observed_end",pa.timestamp("us",tz="UTC")),
    ("available_at",pa.timestamp("us",tz="UTC")),("issue_time",pa.timestamp("us",tz="UTC")),
    ("availability_evidence",pa.string()),("lineage_ids",pa.list_(pa.string())),("test_only",pa.bool_())
])


def write_cog(path,array,grid,categorical=False):
    scratch=path.with_suffix(".working.tif")
    dtype="uint8" if array.dtype==np.uint8 else "float32"
    nodata=255 if dtype=="uint8" else np.nan
    with rasterio.open(scratch,"w",driver="GTiff",width=grid.width,height=grid.height,
        count=1,dtype=dtype,crs=grid.crs,transform=Affine(*grid.transform),nodata=nodata) as ds:
        ds.write(array.astype(dtype),1)
    raster_copy(scratch,path,driver="COG",compress="DEFLATE",blocksize=256,
        overview_resampling="NEAREST" if categorical else "AVERAGE")
    scratch.unlink()


def execute(job:Job, manifest_path, output_dir, cache_dir, allowed_roots, allow_test=False):
    if job.test_only and not allow_test:
        raise ValueError("TEST_INPUT_REQUIRES_EXPLICIT_TEST_MODE")
    records=load_manifest(manifest_path)
    used={x.asset_id for x in job.layers.values()}
    if not used.issubset(records):
        raise ValueError("BUNDLE_INCOMPLETE")
    if not job.test_only and any(not records[x].get("item_identity") for x in used):
        raise ValueError("NATIVE_ITEM_IDENTITY_REQUIRED")
    if job.time.kind!="static" and len({records[x].get("item_identity") for x in used})>1:
        raise ValueError("MULTIPLE_OBSERVATION_ITEMS_REQUIRE_EXPLICIT_MOSAIC_MAPPER")
    for ident in used:
        if records[ident]["source_key"] != job.source_key:
            raise ValueError("CROSS_SOURCE_BUNDLE_NOT_ALLOWED")
    for recipe in job.recipes.values():
        if recipe.quality and any(job.layers[x].resampling!="nearest" for x in recipe.inputs):
            raise ValueError("QA_MUST_BE_APPLIED_BEFORE_INTERPOLATION_USE_NEAREST_OR_NATIVE_MAPPER")
    fingerprint={"job":job.model_dump(mode="json"),"inputs":{x:records[x] for x in sorted(used)},
        "engine":__version__,"build":os.environ.get("MAATI_BUILD_ID","development")}
    run_id=digest(fingerprint)
    root=Path(output_dir);root.mkdir(parents=True,exist_ok=True)
    final=root/run_id
    if (final/"commit.json").exists():
        existing=json.loads((final/"commit.json").read_text())
        for obj in existing["objects"]:
            if file_hash(final/obj["path"])!=obj["sha256"]:
                raise ValueError("PUBLISHED_OUTPUT_INTEGRITY_FAILURE")
        return final
    staging=root/(".attempt-"+str(uuid.uuid4()));staging.mkdir()
    try:
        with tempfile.TemporaryDirectory(prefix="maati-source-") as temporary:
            # Bound work to one bundle/shard. Source cache is temporary; crosswalk cache is reusable.
            paths={x:materialize(records[x],temporary,allowed_roots) for x in used}
            arrays={name:read_layer(paths[layer.asset_id],layer,job.grid) for name,layer in job.layers.items()}
            weights=build_weights(job.grid,job.cells,cache_dir)
            rows=[]
            for name,recipe in job.recipes.items():
                if not name.replace("_","").isalnum():
                    raise ValueError("FEATURE_NAME_MUST_BE_ALPHANUMERIC_UNDERSCORE")
                values,flags=compute(recipe,arrays,job.layers)
                write_cog(staging/(name+".tif"),values,job.grid,recipe.reducer=="class_fractions")
                write_cog(staging/(name+"_quality.tif"),flags,job.grid,True)
                for row in aggregate(values,flags,recipe,job.cells,weights):
                    row.update(observation_id=digest([run_id,name,row["h3_index"]]),run_id=run_id,
                        source_key=job.source_key,product_version=job.product_version,mapper_version=job.mapper_version,
                        area_id=job.area_id,boundary_version=job.boundary_version,feature=name,units=recipe.units,
                        native_resolution_m=max(job.layers[x].native_resolution_m for x in recipe.inputs),
                        time_kind=job.time.kind,observed_start=job.time.start,observed_end=job.time.end,
                        available_at=job.time.available_at,issue_time=job.time.issue_time,
                        availability_evidence=job.time.availability_evidence,lineage_ids=sorted(used),test_only=job.test_only)
                    row["class_fractions"]=json.dumps(row["class_fractions"],sort_keys=True) if row["class_fractions"] is not None else None
                    rows.append(row)
            table=pa.Table.from_pylist(rows,schema=OBSERVATION_SCHEMA)
            pq.write_table(table,staging/"observations.parquet",compression="zstd",row_group_size=64000)
        (staging/"lineage.json").write_text(json.dumps(fingerprint,indent=2),encoding="utf-8")
        objects=[{"path":p.name,"bytes":p.stat().st_size,"sha256":file_hash(p)} for p in sorted(staging.iterdir())]
        commit={"schema_version":"phase3-commit-v1","run_id":run_id,"rows":len(rows),"objects":objects,
            "test_only":job.test_only,"engine_version":__version__,"spatial_method":"equal-area-6933-densified-v1"}
        (staging/"commit.json").write_text(json.dumps(commit,indent=2,sort_keys=True),encoding="utf-8")
        try:
            staging.rename(final)
        except OSError:
            if not (final/"commit.json").exists(): raise
            other=json.loads((final/"commit.json").read_text())
            if other!=commit: raise ValueError("NONDETERMINISTIC_OUTPUT_CONFLICT")
            shutil.rmtree(staging)
        return final
    except Exception:
        shutil.rmtree(staging,ignore_errors=True)
        raise
