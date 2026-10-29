from datetime import datetime
from typing import Literal
import hashlib
import json
import math
import h3
from pydantic import BaseModel, ConfigDict, Field, AwareDatetime, model_validator


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
        allow_nan=False, default=str).encode()).hexdigest()


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Grid(Contract):
    crs: str
    transform: tuple[float, float, float, float, float, float]
    width: int = Field(gt=0, le=4096)
    height: int = Field(gt=0, le=4096)

    @model_validator(mode="after")
    def bounded(self):
        a,b,c,d,e,f = self.transform
        if b or d or a <= 0 or e >= 0:
            raise ValueError("Only north-up regular grids supported; use a reviewed mapper")
        if self.width*self.height > 1_048_576:
            raise ValueError("Shard exceeds 1,048,576 target pixels")
        return self


class TimeSupport(Contract):
    kind: Literal["instant", "mean", "sum", "composite", "static", "forecast"]
    start: AwareDatetime | None = None
    end: AwareDatetime | None = None
    available_at: AwareDatetime | None = None
    availability_evidence: str | None = None
    issue_time: AwareDatetime | None = None

    @model_validator(mode="after")
    def consistent(self):
        if self.kind != "static":
            if self.start is None or self.end is None or self.end < self.start:
                raise ValueError("Observation interval required and must be ordered")
            if self.kind in {"sum", "mean", "composite"} and self.end == self.start:
                raise ValueError("Aggregate requires nonzero temporal support")
        if self.available_at and not self.availability_evidence:
            raise ValueError("Availability requires evidence, never guess retrieval date")
        if self.kind == "forecast":
            if not self.issue_time or not self.available_at or self.available_at < self.issue_time:
                raise ValueError("Forecast requires issue and release semantics")
        elif self.issue_time:
            raise ValueError("Issue time is only valid for forecasts")
        elif self.available_at and self.end and self.available_at < self.end:
            raise ValueError("Observation cannot be available before its support ends")
        return self


class Layer(Contract):
    asset_id: str
    reader: Literal["raster", "cf"] = "raster"
    band: int = Field(default=1, ge=1)
    subdataset: int | None = Field(default=None, ge=0)
    variable: str | None = None
    x_coord: str = "longitude"
    y_coord: str = "latitude"
    selectors: dict[str, int] = Field(default_factory=dict)
    cf_crs: str | None = None
    cf_grid_evidence: str | None = None
    scale: float
    offset: float
    scale_evidence: str = Field(min_length=5)
    nodata: list[float] = Field(default_factory=list)
    units: str
    kind: Literal["continuous", "categorical", "bitmask"] = "continuous"
    resampling: Literal["nearest", "average", "bilinear"] = "nearest"
    allow_finer_grid: bool = False
    valid_min: float | None = None
    valid_max: float | None = None
    native_resolution_m: float = Field(gt=0)

    @model_validator(mode="after")
    def valid(self):
        if self.kind != "continuous" and (self.resampling != "nearest" or self.scale != 1 or self.offset != 0):
            raise ValueError("Category and QA codes must remain unscaled nearest-neighbour integers")
        if self.valid_min is not None and self.valid_max is not None and self.valid_min > self.valid_max:
            raise ValueError("Invalid numeric range")
        if self.reader == "cf" and (not self.variable or not self.cf_crs or not self.cf_grid_evidence):
            raise ValueError("CF needs explicit variable, regular-grid CRS and coordinate evidence")
        return self


class QualityRule(Contract):
    layer: str
    mode: Literal["allow_values", "reject_bits"]
    values: list[int] = Field(default_factory=list)
    bits: list[int] = Field(default_factory=list)
    reason: str

    @model_validator(mode="after")
    def valid(self):
        if self.mode == "allow_values" and not self.values:
            raise ValueError("Empty quality allow-list")
        if self.mode == "reject_bits" and (not self.bits or any(b < 0 or b > 31 for b in self.bits)):
            raise ValueError("Quality bits must be in 0..31")
        return self


class Recipe(Contract):
    operation: Literal["identity", "normalized_difference", "ratio", "evi", "savi", "bsi", "linear_to_db"]
    inputs: list[str] = Field(min_length=1, max_length=4)
    units: str
    quality: list[QualityRule] = Field(default_factory=list)
    reducer: Literal["area_mean", "class_fractions"] = "area_mean"
    min_valid_fraction: float = Field(default=0.6, ge=0, le=1)
    valid_min: float | None = None
    valid_max: float | None = None


class Job(Contract):
    schema_version: Literal["phase3-job-v1"] = "phase3-job-v1"
    source_key: str
    product_version: str
    mapper_version: str
    mapper_review: str = Field(min_length=5)
    area_id: str
    boundary_version: str
    grid: Grid
    cells: list[str] = Field(min_length=1, max_length=50000)
    time: TimeSupport
    layers: dict[str, Layer] = Field(min_length=1, max_length=32)
    recipes: dict[str, Recipe] = Field(min_length=1, max_length=64)
    test_only: bool = False

    @model_validator(mode="after")
    def compatible(self):
        if len(self.cells)*len(self.recipes)>250000:
            raise ValueError("Output shard exceeds 250000 observation rows")
        if len(set(self.cells)) != len(self.cells):
            raise ValueError("Duplicate H3 cells in one shard")
        if any(not h3.is_valid_cell(x) or h3.get_resolution(x) != 12 for x in self.cells):
            raise ValueError("All owner cells must be valid H3 resolution 12")
        for name, recipe in self.recipes.items():
            arity={"identity":1,"normalized_difference":2,"ratio":2,"evi":3,"savi":2,"bsi":4,"linear_to_db":1}
            if len(recipe.inputs) != arity[recipe.operation]:
                raise ValueError(f"Wrong input count for {name}")
            if any(x not in self.layers for x in recipe.inputs):
                raise ValueError(f"Unknown recipe input in {name}")
            if recipe.reducer == "class_fractions" and (recipe.operation != "identity" or self.layers[recipe.inputs[0]].kind != "categorical"):
                raise ValueError("Class fractions require a categorical identity recipe")
            for q in recipe.quality:
                if q.layer not in self.layers or self.layers[q.layer].kind == "continuous":
                    raise ValueError("Quality rule must reference a QA/category layer")
        return self


