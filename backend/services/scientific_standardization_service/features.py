from datetime import datetime,timedelta,timezone
from typing import Literal
import json
import math
from pathlib import Path
import pyarrow as pa
import pyarrow.parquet as pq
from pydantic import Field,model_validator
from .contracts import Contract,digest
from .storage import file_hash


class Feature(Contract):
    source_key:str
    product_version:str
    mapper_version:str
    observation_feature:str
    operation:Literal["latest","mean","sum","delta"]="latest"
    lookback_days:float=Field(default=30,gt=0)
    max_age_days:float=Field(default=10,gt=0)
    minimum_valid_fraction:float=Field(default=0.6,ge=0,le=1)
    expected_count:int|None=Field(default=None,gt=0)
    minimum_count:int=Field(default=1,gt=0)
    static:bool=False
    forecast_horizon_hours:float|None=Field(default=None,ge=0)

    @model_validator(mode="after")
    def valid(self):
        if self.forecast_horizon_hours is not None and (self.static or self.operation!="latest"):
            raise ValueError("Forecast selector must use latest and cannot be static")
        return self


def utc(value):
    if value is None:return None
    out=value if isinstance(value,datetime) else datetime.fromisoformat(value.replace("Z","+00:00"))
    if out.tzinfo is None:raise ValueError("TIMEZONE_REQUIRED")
    return out.astimezone(timezone.utc)


def resolve(rows,definition:Feature,cutoff):
    cutoff=utc(cutoff);earliest=cutoff-timedelta(days=definition.lookback_days)
    selected=[]
    for row in rows:
        if row.get("test_only") and not row.get("allow_test_features",False):continue
        if any(row.get(key)!=getattr(definition,key) for key in ["source_key","product_version","mapper_version"]):continue
        if row["feature"]!=definition.observation_feature or row["value"] is None:continue
        if not math.isfinite(row["value"]) or row["valid_fraction"]<definition.minimum_valid_fraction:continue
        if row.get("quality_status")!="valid":continue
        available=utc(row.get("available_at"))
        if available is None or available>cutoff:continue
        end=utc(row.get("observed_end"));start=utc(row.get("observed_start"))
        if definition.forecast_horizon_hours is not None:
            target=cutoff+timedelta(hours=definition.forecast_horizon_hours)
            issue=utc(row.get("issue_time"))
            if row["time_kind"]!="forecast" or issue is None or issue>cutoff or start is None or end is None:continue
            if not (start<=target<end or start==end==target):continue
        elif row["time_kind"]=="forecast":continue
        elif definition.static:
            if row["time_kind"]!="static":continue
        elif start is None or end is None or end>cutoff or end<earliest or row["time_kind"]=="static":continue
        selected.append({**row,"_end":end,"_start":start,"_available":available})
    if not selected:return {"value":None,"reason":"no_eligible_observation","count":0,"observation_ids":[]}
    # For overlapping scenes at the same support, choose the better valid area.
    # Do not average duplicate acquisitions or versions together.
    chosen={}
    for row in selected:
        key=(row["_start"],row["_end"],row.get("issue_time") if definition.forecast_horizon_hours is not None else None)
        rank=(row["valid_fraction"],row["observation_id"])
        if key not in chosen or rank>(chosen[key]["valid_fraction"],chosen[key]["observation_id"]):chosen[key]=row
    chosen=sorted(chosen.values(),key=lambda r:(r["_end"] or r["_available"],r["observation_id"]))
    if definition.forecast_horizon_hours is not None:
        chosen.sort(key=lambda r:(utc(r["issue_time"]),r["valid_fraction"],r["observation_id"]))
    latest=chosen[-1]
    age=None if definition.static else (cutoff-(utc(latest["issue_time"]) if definition.forecast_horizon_hours is not None else latest["_end"])).total_seconds()/86400
    if age is not None and age>definition.max_age_days:
        return {"value":None,"reason":"stale","age_days":age,"count":len(chosen),"observation_ids":[]}
    if definition.operation=="latest": chosen=[latest]
    if definition.operation=="sum":
        if any(x["time_kind"]!="sum" or x["_start"]<earliest for x in chosen):
            return {"value":None,"reason":"sum_requires_complete_interval_amounts","count":len(chosen),"observation_ids":[]}
        ordered=sorted(chosen,key=lambda r:r["_start"])
        if any(b["_start"]<a["_end"] for a,b in zip(ordered,ordered[1:])):
            return {"value":None,"reason":"overlapping_intervals","count":len(chosen),"observation_ids":[]}
        covered=sum((r["_end"]-r["_start"]).total_seconds() for r in chosen)
        if abs(covered-definition.lookback_days*86400)>1:
            return {"value":None,"reason":"incomplete_temporal_coverage","count":len(chosen),"observation_ids":[]}
    required=max(definition.minimum_count,2 if definition.operation=="delta" else 1)
    if len(chosen)<required or (definition.expected_count is not None and len(chosen)!=definition.expected_count):
        return {"value":None,"reason":"incomplete_window","count":len(chosen),"observation_ids":[]}
    values=[x["value"] for x in chosen]
    if definition.operation=="latest":value=values[-1]
    elif definition.operation=="sum":value=sum(values)
    elif definition.operation=="mean":value=sum(values)/len(values)
    else:value=values[-1]-values[0]
    return {"value":value,"reason":"valid","age_days":age,"count":len(chosen),
        "observation_ids":[x["observation_id"] for x in chosen]}


def build_table(observation_files,definitions,anchors,output,allow_test=False,max_rows=500000):
    if any(not k.replace("_","").isalnum() or k in {"h3_index","cutoff","feature_version","test_only","quality_and_lineage"} for k in definitions):
        raise ValueError("INVALID_FEATURE_COLUMN_NAME")
    definitions={k:Feature.model_validate(v) for k,v in definitions.items()}
    rows=[];seen={}
    for filename in observation_files:
        pf=pq.ParquetFile(filename)
        for batch in pf.iter_batches(batch_size=64000):
            for row in batch.to_pylist():
                ident=row["observation_id"]
                if ident in seen:
                    if seen[ident]!=row:raise ValueError("CONFLICTING_OBSERVATION_ID")
                    continue
                seen[ident]=row
                rows.append({**row,"allow_test_features":allow_test})
                if len(rows)>max_rows:raise ValueError("FEATURE_PARTITION_TOO_LARGE")
    bycell={}
    for row in rows:bycell.setdefault(row["h3_index"],[]).append(row)
    version=digest({k:v.model_dump() for k,v in definitions.items()})
    output_rows=[]
    for anchor in anchors:
        cell=anchor["h3_index"];cutoff=utc(anchor["cutoff"])
        results={k:resolve(bycell.get(cell,[]),v,cutoff) for k,v in definitions.items()}
        row={"h3_index":cell,"cutoff":cutoff,"feature_version":version,"test_only":allow_test,
            **{k:v["value"] for k,v in results.items()},"quality_and_lineage":json.dumps(results,sort_keys=True)}
        output_rows.append(row)
        if len(output_rows)>max_rows:raise ValueError("ANCHOR_PARTITION_TOO_LARGE")
    schema=pa.schema([("h3_index",pa.string()),("cutoff",pa.timestamp("us",tz="UTC")),
        ("feature_version",pa.string()),("test_only",pa.bool_()),
        *[(k,pa.float64()) for k in definitions],("quality_and_lineage",pa.string())])
    output=Path(output)
    if output.exists():raise FileExistsError(output)
    output.parent.mkdir(parents=True,exist_ok=True)
    import uuid,os
    temporary=output.with_suffix("."+str(uuid.uuid4())+".tmp")
    pq.write_table(pa.Table.from_pylist(output_rows,schema=schema),temporary,compression="zstd")
    # Exclusive hard-link creates a new output, never replacing a concurrent writer.
    try:os.link(temporary,output)
    finally:temporary.unlink(missing_ok=True)
    commit={"schema_version":"phase3-feature-commit-v1","feature_version":version,
        "definitions":{k:v.model_dump() for k,v in definitions.items()},
        "anchors_hash":digest(anchors),"rows":len(output_rows),"test_only":allow_test,
        "output":{"path":output.name,"sha256":file_hash(output)},
        "inputs":[{"path":str(path),"sha256":file_hash(path)} for path in observation_files]}
    with output.with_suffix(".commit.json").open("x",encoding="utf-8") as stream:
        json.dump(commit,stream,indent=2,sort_keys=True)
    return output
