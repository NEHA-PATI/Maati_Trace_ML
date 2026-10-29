"""Immutable, versioned feature definitions. No executable expressions in configuration."""
import hashlib
import json
import re
from datetime import date, datetime, time, timedelta, timezone
from typing import Literal
from zoneinfo import ZoneInfo
import h3
from pydantic import BaseModel, ConfigDict, Field, model_validator, field_validator


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def utc(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError('TIMEZONE_REQUIRED')
    return value.astimezone(timezone.utc)


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True, allow_inf_nan=False)


class Asset(Strict):
    uri: str
    sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    bytes: int = Field(gt=0)


class Calendar(Strict):
    start: date
    end: date
    timezone: str = 'Asia/Kolkata'
    hour: int = Field(default=6, ge=0, le=23)
    minute: int = Field(default=0, ge=0, le=59)
    publication_lag_hours: float = Field(default=0, ge=0, le=168)

    @model_validator(mode='after')
    def validate_calendar(self):
        ZoneInfo(self.timezone)
        if not 0 <= (self.end-self.start).days <= 30:
            raise ValueError('BATCH_REQUIRES_1_TO_31_DAYS')
        # Anchors must map to exactly one real UTC instant, including DST regions.
        self.anchors()
        return self

    def anchors(self):
        result = []
        d = self.start
        zone = ZoneInfo(self.timezone)
        while d <= self.end:
            naive = datetime.combine(d, time(self.hour, self.minute))
            a, b = naive.replace(tzinfo=zone, fold=0), naive.replace(tzinfo=zone, fold=1)
            if a.utcoffset() != b.utcoffset() or a.astimezone(timezone.utc).astimezone(zone).replace(tzinfo=None) != naive:
                raise ValueError('AMBIGUOUS_OR_NONEXISTENT_ANCHOR_TIME')
            anchor = a.astimezone(timezone.utc)
            result.append((anchor, anchor-timedelta(hours=self.publication_lag_hours)))
            d += timedelta(days=1)
        return result


class Source(Strict):
    alias: str = Field(pattern=r'^[a-z][a-z0-9_]{0,63}$')
    source_key: str
    variable: str
    units: str
    time_kind: Literal['instant', 'mean', 'sum', 'composite', 'static', 'forecast']
    min_valid_fraction: float = Field(default=.6, ge=0, le=1)
    max_age_hours: float = Field(default=240, gt=0, le=24*366*30)
    forecast_value_kind: Literal['mean', 'total'] | None = None
    class_code: str | None = None
    value_min: float | None = None
    value_max: float | None = None

    @model_validator(mode='after')
    def bounds(self):
        if self.value_min is not None and self.value_max is not None and self.value_min > self.value_max:
            raise ValueError('INVALID_VALUE_BOUNDS')
        if (self.time_kind == 'forecast') != (self.forecast_value_kind is not None):
            raise ValueError('FORECAST_VALUE_KIND_REQUIRED_ONLY_FOR_FORECAST')
        if self.class_code is not None and self.units != '1':
            raise ValueError('CLASS_FRACTIONS_ARE_DIMENSIONLESS')
        return self


class Feature(Strict):
    name: str = Field(pattern=r'^[a-z][a-z0-9_]{0,63}$')
    op: Literal['latest', 'rolling_mean', 'rolling_sum', 'rolling_min', 'rolling_max',
                'rolling_std', 'slope', 'delta', 'anomaly_zscore', 'forecast_mean',
                'forecast_sum', 'difference', 'ratio', 'normalized_difference', 'multiply']
    inputs: tuple[str, ...]
    units: str
    window_hours: float = Field(default=168, gt=0, le=24*366*10)
    min_samples: int = Field(default=1, ge=1, le=100000)
    min_coverage: float = Field(default=0, ge=0, le=1)
    expected_step_hours: float | None = Field(default=None, gt=0)
    horizon_start_hours: float = Field(default=0, ge=0, le=24*30)
    horizon_end_hours: float = Field(default=168, gt=0, le=24*30)
    epsilon: float = Field(default=1e-9, gt=0)
    required: bool = False
    minimum_present_fraction: float = Field(default=0, ge=0, le=1)
    alignment: Literal['same_item', 'allow_mixed'] = 'same_item'
    max_input_skew_hours: float | None = Field(default=None, ge=0)
    description: str


class Spec(Strict):
    schema_version: Literal['maati-feature-spec-v1'] = 'maati-feature-spec-v1'
    name: str = Field(pattern=r'^[a-z][a-z0-9_]{0,63}$')
    version: str
    mode: Literal['operational', 'retrospective'] = 'operational'
    sources: tuple[Source, ...] = Field(min_length=1, max_length=128)
    features: tuple[Feature, ...] = Field(min_length=1, max_length=256)

    @model_validator(mode='after')
    def graph(self):
        aliases = {s.alias:s for s in self.sources}
        if len(aliases) != len(self.sources):
            raise ValueError('DUPLICATE_SOURCE_ALIAS')
        made = {}
        binary = {'difference', 'ratio', 'normalized_difference', 'multiply'}
        for f in self.features:
            if '__' in f.name or f.name in {'build_id','h3_index','anchor_time','cutoff_time'}:
                raise ValueError('RESERVED_FEATURE_NAME')
            if f.name in made or f.name in aliases:
                raise ValueError('DUPLICATE_FEATURE_OR_ALIAS')
            if f.op in binary:
                if len(f.inputs) != 2 or any(x not in made for x in f.inputs):
                    raise ValueError('DERIVED_FEATURES_REQUIRE_TWO_EARLIER_FEATURES')
                a, b = (made[x] for x in f.inputs)
                if f.op in ('difference', 'normalized_difference') and a.units != b.units:
                    raise ValueError('INCOMPATIBLE_UNITS')
                expected = a.units if f.op == 'difference' else ('1' if f.op == 'normalized_difference' or (f.op == 'ratio' and a.units == b.units) else (f'({a.units})/({b.units})' if f.op == 'ratio' else f'({a.units})*({b.units})'))
            else:
                if len(f.inputs) != 1 or f.inputs[0] not in aliases:
                    raise ValueError('TEMPORAL_FEATURE_REQUIRES_SOURCE_ALIAS')
                s = aliases[f.inputs[0]]
                if s.time_kind == 'forecast' and f.op not in ('forecast_mean', 'forecast_sum'):
                    raise ValueError('FORECAST_REQUIRES_FORECAST_OPERATOR')
                if f.op.startswith('forecast_') and s.time_kind != 'forecast':
                    raise ValueError('FORECAST_SOURCE_REQUIRED')
                if s.time_kind == 'static' and f.op != 'latest':
                    raise ValueError('STATIC_ONLY_LATEST')
                if f.op.startswith('forecast_') and s.forecast_value_kind != ('total' if f.op == 'forecast_sum' else 'mean'):
                    raise ValueError('FORECAST_VALUE_SEMANTICS_MISMATCH')
                if f.op == 'rolling_sum' and s.time_kind != 'sum':
                    raise ValueError('SUM_REQUIRES_INTERVAL_TOTALS')
                if s.time_kind == 'sum' and f.op != 'rolling_sum':
                    raise ValueError('INTERVAL_TOTALS_REQUIRE_ROLLING_SUM')
                if f.op == 'anomaly_zscore' and f.min_samples < 3:
                    raise ValueError('ANOMALY_REQUIRES_AT_LEAST_THREE_PRIOR_SAMPLES')
                if f.op == 'slope' and f.min_samples < 2:
                    raise ValueError('SLOPE_REQUIRES_TWO_SAMPLES')
                if f.min_coverage and s.time_kind in ('instant','composite') and not f.expected_step_hours:
                    raise ValueError('INSTANT_COVERAGE_REQUIRES_EXPECTED_CADENCE')
                if f.horizon_end_hours <= f.horizon_start_hours:
                    raise ValueError('INVALID_FORECAST_HORIZON')
                expected = '1' if f.op == 'anomaly_zscore' else (s.units+'/day' if f.op == 'slope' else s.units)
            if f.units != expected:
                raise ValueError(f'OUTPUT_UNITS_MISMATCH:{f.name}:expected={expected}')
            made[f.name] = f
        return self


class Snapshot(Strict):
    dataset: str
    snapshot: str = Field(min_length=1)


class Build(Strict):
    schema_version: Literal['maati-feature-build-v1'] = 'maati-feature-build-v1'
    release: str = Field(min_length=5)
    spec: Spec
    calendar: Calendar
    cells: tuple[str, ...] = Field(min_length=1, max_length=2401)
    snapshots: tuple[Snapshot, ...] = ()
    fixture_assets: tuple[Asset, ...] = ()
    test_only: bool = False
    max_input_rows: int = Field(default=1000000, gt=0, le=2000000)
    max_output_rows: int = Field(default=2000000, gt=0, le=2000000)
    membership_version: str | None = None

    @model_validator(mode='after')
    def validate_build(self):
        if len(set(self.cells)) != len(self.cells) or any(not h3.is_valid_cell(c) or h3.get_resolution(c)!=12 for c in self.cells):
            raise ValueError('UNIQUE_RES12_CELLS_REQUIRED')
        if len({h3.cell_to_parent(c,8) for c in self.cells}) != 1:
            raise ValueError('ONE_OWNER_PER_BATCH')
        if self.release in ('development','latest'):
            raise ValueError('IMMUTABLE_RELEASE_REQUIRED')
        if bool(self.snapshots) == bool(self.fixture_assets):
            raise ValueError('EXACTLY_ONE_INPUT_MODE_REQUIRED')
        if self.fixture_assets and not self.test_only:
            raise ValueError('FIXTURE_ONLY_TEST_MODE')
        if len({s.dataset for s in self.snapshots}) != len(self.snapshots):
            raise ValueError('ONE_SNAPSHOT_PER_DATASET_REQUIRED')
        n=len(self.cells)*len(self.calendar.anchors())*len(self.spec.features)
        if n>self.max_output_rows:
            raise ValueError('OUTPUT_BUDGET_EXCEEDED_SPLIT_BATCH')
        return self

    @property
    def identity(self):
        return digest(self.model_dump(mode='json'))


