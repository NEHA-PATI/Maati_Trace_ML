"""One shared feature evaluator for historical builds and future inference consumers."""
from collections import Counter
from datetime import timezone
from pathlib import Path
import json
import tempfile
import pyarrow as pa
import pyarrow.parquet as pq
from .contracts import Build,digest
from .inputs import stage,cell_rows
from .temporal import temporal,derived

TS=pa.timestamp('us',tz='UTC')
FEATURE_SCHEMA=pa.schema([
 ('build_id',pa.string()),('h3_index',pa.string()),('anchor_time',TS),('cutoff_time',TS),
 ('feature',pa.string()),('value',pa.float64()),('units',pa.string()),('status',pa.string()),
 ('observation_count',pa.int32()),('coverage_fraction',pa.float64()),('age_hours',pa.float64()),
 ('min_valid_fraction',pa.float64()),('max_native_resolution_m',pa.float64()),
 ('unknown_availability_count',pa.int32()),('late_availability_count',pa.int32()),
 ('mode',pa.string()),('spec_hash',pa.string()),('test_only',pa.bool_())])
EVIDENCE_SCHEMA=pa.schema([
 ('build_id',pa.string()),('h3_index',pa.string()),('anchor_time',TS),('feature',pa.string()),
 ('observation_id',pa.string()),('snapshot',pa.string()),('source_key',pa.string()),
 ('source_item_id',pa.string()),('native_grid_id',pa.string()),('support_uri',pa.string()),
 ('lineage_uri',pa.string()),('observed_start',TS),('observed_end',TS),
 ('available_at',TS),('issue_time',TS)])


class BufferedParquet:
    def __init__(self,path,schema):
        self.writer=pq.ParquetWriter(path,schema,compression='zstd');self.schema=schema;self.buffer=[];self.count=0
    def add(self,row):
        self.buffer.append(row);self.count+=1
        if len(self.buffer)>=16000:self.flush()
    def flush(self):
        if self.buffer:self.writer.write_table(pa.Table.from_pylist(self.buffer,schema=self.schema));self.buffer=[]
    def close(self):self.flush();self.writer.close()


def execute(build,store,roots,check=lambda:None):
    build=Build.model_validate(build)
    build_id=build.identity
    spec_hash=digest(build.spec.model_dump(mode='json'))
    source={s.alias:s for s in build.spec.sources};counts={f.name:Counter() for f in build.spec.features}
    with tempfile.TemporaryDirectory(prefix='maati-features-') as tmp:
        root=Path(tmp);db,input_count=stage(build,root,roots,check)
        output=BufferedParquet(root/'features.parquet',FEATURE_SCHEMA)
        evidence=BufferedParquet(root/'evidence.parquet',EVIDENCE_SCHEMA)
        try:
            for cell in sorted(build.cells):
                rows=cell_rows(db,cell)
                for anchor,cutoff in build.calendar.anchors():
                    check();values={}
                    for f in build.spec.features:
                        if f.inputs[0] in source:
                            value=temporal(f,source[f.inputs[0]],rows,anchor,cutoff,build.spec.mode)
                        else:value=derived(f,values)
                        values[f.name]=value;counts[f.name][value.status]+=1
                        used=list(value.rows.values())
                        ends=[r['observed_end'] for r in used if r['observed_end'] is not None]
                        age=None if not ends else max(0.,(anchor-max(ends)).total_seconds()/3600)
                        output.add(dict(build_id=build_id,h3_index=cell,anchor_time=anchor,cutoff_time=cutoff,
                            feature=f.name,value=value.value,units=f.units,status=value.status,observation_count=len(used),
                            coverage_fraction=value.coverage,age_hours=age,
                            min_valid_fraction=min((r['valid_fraction'] for r in used),default=None),
                            max_native_resolution_m=max((r['native_resolution_m'] for r in used),default=None),
                            unknown_availability_count=sum(r['available_at'] is None for r in used),
                            late_availability_count=sum(r['available_at'] is not None and r['available_at']>cutoff for r in used),
                            mode=build.spec.mode,spec_hash=spec_hash,test_only=build.test_only))
                        for r in sorted(used,key=lambda x:x['observation_id']):
                            if evidence.count>=5000000:raise ValueError('EVIDENCE_BUDGET_EXCEEDED_SPLIT_BATCH')
                            evidence.add(dict(build_id=build_id,h3_index=cell,anchor_time=anchor,feature=f.name,
                                observation_id=r['observation_id'],snapshot=r['_snapshot'],source_key=r['source_key'],source_item_id=r['source_item_id'],
                                native_grid_id=r['native_grid_id'],support_uri=r.get('_support_uri'),lineage_uri=r.get('_lineage_uri'),
                                observed_start=r['observed_start'],observed_end=r['observed_end'],available_at=r['available_at'],issue_time=r['issue_time']))
        finally:db.close();output.close();evidence.close()
        failures=[];total=len(build.cells)*len(build.calendar.anchors())
        for f in build.spec.features:
            fraction=counts[f.name]['valid']/total
            threshold=max(f.minimum_present_fraction,1.0 if f.required else 0.)
            if fraction+1e-12<threshold:failures.append({'feature':f.name,'present_fraction':fraction,'minimum':threshold})
        report=dict(passed=not failures,build_id=build_id,input_observations=input_count,rows=output.count,
                    evidence_rows=evidence.count,states={k:dict(v) for k,v in counts.items()},failures=failures)
        (root/'quality.json').write_text(json.dumps(report,indent=2,sort_keys=True))
        (root/'manifest.json').write_text(json.dumps(dict(schema_version='maati-feature-manifest-v1',build_id=build_id,
            spec_hash=spec_hash,request=build.model_dump(mode='json'),quality=report,
            scientific_limits=['H3 does not increase native measurement resolution','cell-mean spectral ratios differ from mean pixel indices',
                               'retrospective outputs cannot certify operational backtests']),indent=2,sort_keys=True))
        check()
        artifacts={name:store.put(root/name) for name in ('features.parquet','evidence.parquet','quality.json','manifest.json')}
        return dict(build_id=build_id,passed=not failures,artifacts=artifacts,quality=report)


