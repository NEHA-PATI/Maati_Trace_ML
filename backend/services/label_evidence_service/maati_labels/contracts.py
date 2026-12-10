import hashlib
import json
from datetime import datetime, timezone
from typing import Literal
import h3
from pydantic import BaseModel,ConfigDict,Field,AwareDatetime,model_validator


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def utc(value):
    if isinstance(value,str):value=datetime.fromisoformat(value.replace('Z','+00:00'))
    if not isinstance(value,datetime) or value.tzinfo is None:raise ValueError('TIMEZONE_REQUIRED')
    return value.astimezone(timezone.utc)


class Strict(BaseModel):
    model_config=ConfigDict(extra='forbid',frozen=True,allow_inf_nan=False)


class Asset(Strict):
    uri:str
    sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    bytes:int=Field(gt=0,le=4*1024**3)


class Target(Strict):
    schema_version:Literal['maati-target-v1']='maati-target-v1'
    name:str=Field(pattern=r'^[a-z][a-z0-9_]{0,63}$')
    version:str=Field(min_length=1,max_length=40)
    description:str=Field(min_length=20,max_length=2000)
    measurement_key:str=Field(pattern=r'^[a-z][a-z0-9_]{0,63}$')
    kind:Literal['binary_any','numeric_latest']
    units:str
    horizon_start_hours:float=Field(default=0,ge=-24*366,le=24*366)
    horizon_end_hours:float=Field(default=168,ge=-24*366,le=24*366)
    reporting_delay_hours:float=Field(default=24,ge=0,le=24*366)
    spatial_scope:Literal['cell','observed_support']='cell'
    min_spatial_fraction:float=Field(default=.8,gt=0,le=1)
    min_review_score:float=Field(default=.8,ge=0,le=1)
    min_independent_sources:int=Field(default=1,ge=1,le=20)
    evidence_kinds:tuple[Literal['measurement','expert','field_report','proxy','weak_label'],...]=('measurement','expert')
    label_tier:Literal['supervised','proxy']='supervised'
    numeric_min:float|None=None
    numeric_max:float|None=None
    agreement_tolerance:float=Field(default=0,ge=0)
    protocol_reference:str=Field(min_length=5,max_length=300)
    minimum_valid_fraction:float=Field(default=0,ge=0,le=1)
    test_only:bool=False

    @model_validator(mode='after')
    def validate_target(self):
        if self.horizon_end_hours<=self.horizon_start_hours:raise ValueError('POSITIVE_OUTCOME_WINDOW_REQUIRED')
        if self.kind=='binary_any' and self.units!='1':raise ValueError('BINARY_TARGET_UNITS_MUST_BE_1')
        if not self.evidence_kinds or len(set(self.evidence_kinds))!=len(self.evidence_kinds):raise ValueError('UNIQUE_EVIDENCE_KINDS_REQUIRED')
        if self.label_tier=='supervised' and set(self.evidence_kinds)&{'proxy','weak_label'}:raise ValueError('PROXY_EVIDENCE_REQUIRES_PROXY_TARGET_TIER')
        if self.numeric_min is not None and self.numeric_max is not None and self.numeric_min>self.numeric_max:raise ValueError('INVALID_NUMERIC_RANGE')
        return self
    @property
    def identity(self):return digest(self.model_dump(mode='json'))


class Evidence(Strict):
    schema_version:Literal['maati-evidence-v1']='maati-evidence-v1'
    source_key:str=Field(min_length=1,max_length=80)
    external_key:str=Field(min_length=1,max_length=160)
    supersedes:str|None=None
    measurement_key:str=Field(pattern=r'^[a-z][a-z0-9_]{0,63}$')
    kind:Literal['measurement','expert','field_report','proxy','weak_label']
    assertion:Literal['event_present','absence_interval','numeric_measurement']
    value:float
    units:str
    observed_start:AwareDatetime
    observed_end:AwareDatetime
    reported_at:AwareDatetime
    source_group:str=Field(min_length=1,max_length=100)
    support_id:str=Field(min_length=1,max_length=100)
    geometry:dict
    cells:tuple[str,...]=Field(min_length=1,max_length=2500)
    method:str=Field(min_length=5,max_length=500)
    purpose_grant_reference:str=Field(min_length=5,max_length=200)
    attachments:tuple[Asset,...]=Field(default=(),max_length=10)
    test_only:bool=False

    @model_validator(mode='after')
    def validate_evidence(self):
        if self.observed_start>self.observed_end or self.reported_at<self.observed_end:raise ValueError('INVALID_EVIDENCE_TIMING')
        if self.assertion=='absence_interval' and self.observed_start==self.observed_end:raise ValueError('ABSENCE_REQUIRES_NONEMPTY_MONITORING_INTERVAL')
        if self.assertion!='numeric_measurement' and (self.units!='1' or self.value!=(1 if self.assertion=='event_present' else 0)):raise ValueError('BINARY_ASSERTION_VALUE_MISMATCH')
        if len(set(self.cells))!=len(self.cells) or any(not h3.is_valid_cell(c) or h3.get_resolution(c)!=12 for c in self.cells):raise ValueError('UNIQUE_RES12_CELLS_REQUIRED')
        if self.assertion=='absence_interval' and self.kind in ('field_report','proxy','weak_label'):raise ValueError('NEGATIVE_MONITORING_REQUIRES_MEASUREMENT_OR_EXPERT_PROTOCOL')
        return self
    @property
    def identity(self):return digest(self.model_dump(mode='json'))
    @property
    def family(self):return digest([self.source_key,self.external_key])


class Review(Strict):
    decision:Literal['approved','rejected','withdrawn']
    score:float=Field(ge=0,le=1)
    reason:str=Field(min_length=10,max_length=1000)
    expected_review_id:str|None=None
    purpose_verified:bool=False
    spatial_support_verified:bool=False
    protocol_verified:bool=False
    source_group_verified:bool=False

    @model_validator(mode='after')
    def approval(self):
        if self.decision=='approved' and not (self.purpose_verified and self.spatial_support_verified and self.protocol_verified and self.source_group_verified):raise ValueError('APPROVAL_REQUIRES_PURPOSE_SPATIAL_PROTOCOL_AND_SOURCE_GROUP_CHECKS')
        return self


class Build(Strict):
    schema_version:Literal['maati-label-build-v1']='maati-label-build-v1'
    release:str=Field(min_length=5,max_length=200)
    target_id:str=Field(pattern=r'^[0-9a-f]{64}$')
    feature_build_id:str|None=None
    fixture_anchors:Asset|None=None
    knowledge_cutoff:AwareDatetime
    test_only:bool=False
    max_anchor_rows:int=Field(default=100000,ge=1,le=100000)
    max_evidence_rows:int=Field(default=100000,ge=1,le=100000)
    allow_retrospective_features:bool=False

    @model_validator(mode='after')
    def inputs(self):
        if bool(self.feature_build_id)==bool(self.fixture_anchors):raise ValueError('EXACTLY_ONE_ANCHOR_INPUT_REQUIRED')
        if self.fixture_anchors and not self.test_only:raise ValueError('FIXTURE_REQUIRES_TEST_MODE')
        if self.release in ('development','latest'):raise ValueError('IMMUTABLE_RELEASE_REQUIRED')
        return self
    @property
    def identity(self):return digest(self.model_dump(mode='json'))


class Work(Strict):
    build:Build
    anchors:Asset
    snapshot:Asset
    @property
    def identity(self):return digest(self.model_dump(mode='json'))
    @property
    def release(self):return self.build.release


