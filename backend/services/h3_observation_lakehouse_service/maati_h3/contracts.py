from typing import Literal
from pydantic import BaseModel,ConfigDict,Field,model_validator
import h3
from ._kernel.contracts import Grid,TimeSupport,digest


class Strict(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)


class Asset(Strict):
    uri:str
    sha256:str=Field(pattern=r'^[0-9a-f]{64}$')
    bytes:int=Field(gt=0,le=4*1024**3)


class Job(Strict):
    schema_version:Literal['h3-job-v1']='h3-job-v1'
    dataset_key:str
    partition_key:str
    phase2_commit_uri:str
    phase2_processing_id:str
    source_key:str
    source_item_id:str
    replaces_processing_id:str | None = None
    product_version:str
    mapper_version:str
    variable:str=Field(pattern=r'^[a-z][a-z0-9_]{0,79}$')
    units:str
    reducer:Literal['area_mean','class_fractions']='area_mean'
    owner_h3:str
    cells:list[str]=Field(min_length=1,max_length=2500)
    grid:Grid
    native_resolution_m:float=Field(gt=0)
    native_grid:dict
    time:TimeSupport
    science:Asset
    quality:Asset
    min_valid_fraction:float=Field(default=0.6,ge=0,le=1)
    test_only:bool=False
    @model_validator(mode='after')
    def validate_job(self):
        if not h3.is_valid_cell(self.owner_h3) or h3.get_resolution(self.owner_h3)!=8:
            raise ValueError('OWNER_MUST_BE_H3_RESOLUTION_8')
        expected=set(h3.cell_to_children(self.owner_h3,12))
        if len(self.cells)!=len(set(self.cells)) or set(self.cells)!=expected:
            raise ValueError('JOB_MUST_OWN_ALL_RES12_CHILDREN_EXACTLY_ONCE')
        if self.test_only and not self.dataset_key.startswith('test/'):
            raise ValueError('TEST_DATASET_NAMESPACE_REQUIRED')
        return self


