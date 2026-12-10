from collections import Counter
from pathlib import Path
import json,tempfile
import pyarrow as pa
import pyarrow.parquet as pq
from .contracts import Target,utc
from .storage import fetch
from .resolve import resolve

TS=pa.timestamp('us',tz='UTC')
LABEL_SCHEMA=pa.schema([('label_id',pa.string()),('build_id',pa.string()),('feature_build_id',pa.string()),('target_id',pa.string()),('h3_index',pa.string()),('anchor_time',TS),('window_start',TS),('window_end',TS),('knowledge_cutoff',TS),('value',pa.float64()),('units',pa.string()),('status',pa.string()),('label_tier',pa.string()),('spatial_scope',pa.string()),('support_ids',pa.list_(pa.string())),('independent_sources',pa.int32()),('review_score_min',pa.float64()),('coverage_fraction_min',pa.float64()),('test_only',pa.bool_())])
LINEAGE_SCHEMA=pa.schema([('label_id',pa.string()),('evidence_id',pa.string()),('review_id',pa.string()),('source_group',pa.string()),('support_id',pa.string()),('evidence_kind',pa.string()),('coverage_fraction',pa.float64()),('observed_start',TS),('observed_end',TS),('role',pa.string())])


class Writer:
    def __init__(self,path,schema):self.writer=pq.ParquetWriter(path,schema,compression='zstd');self.schema=schema;self.rows=[];self.count=0
    def add(self,row):
        self.rows.append(row);self.count+=1
        if len(self.rows)>=10000:self.flush()
    def flush(self):
        if self.rows:self.writer.write_table(pa.Table.from_pylist(self.rows,schema=self.schema));self.rows=[]
    def close(self):self.flush();self.writer.close()


def read_snapshot(work,store,directory):
    path=fetch(work.snapshot,directory,[store.root]);return json.loads(path.read_text())


def execute(work,store,check=lambda:None):
    from .contracts import digest
    with tempfile.TemporaryDirectory(prefix='maati-label-engine-') as tmp:
        root=Path(tmp);snapshot=read_snapshot(work,store,root);target=Target.model_validate(snapshot['target'])
        path=fetch(work.anchors,root,[store.root]);anchors=pq.read_table(path).to_pylist()
        by_cell={}
        for e in snapshot['evidence']:
            for support in e['support']:by_cell.setdefault(support['h3_index'],[]).append(e)
        labels=Writer(root/'labels.parquet',LABEL_SCHEMA);lineage=Writer(root/'lineage.parquet',LINEAGE_SCHEMA);states=Counter();bid=work.identity
        try:
            for a in anchors:
                check();r=resolve(target,a['anchor_time'],a['h3_index'],by_cell.get(a['h3_index'],[]),work.build.knowledge_cutoff)
                lid=digest([bid,a['h3_index'],a['anchor_time'].isoformat()]);states[r['status']]+=1
                labels.add(dict(label_id=lid,build_id=bid,feature_build_id=a['feature_build_id'],target_id=target.identity,h3_index=a['h3_index'],anchor_time=a['anchor_time'],window_start=r['window_start'],window_end=r['window_end'],knowledge_cutoff=work.build.knowledge_cutoff,value=r['value'],units=target.units,status=r['status'],label_tier=target.label_tier,spatial_scope=target.spatial_scope,support_ids=r['support_ids'],independent_sources=r['independent_sources'],review_score_min=r['review_score_min'],coverage_fraction_min=r['coverage_fraction_min'],test_only=work.build.test_only))
                for e in r['evidence']:
                    if lineage.count>=2000000:raise ValueError('LINEAGE_BUDGET_EXCEEDED_SPLIT_BUILD')
                    lineage.add(dict(label_id=lid,evidence_id=e['id'],review_id=e['review_id'],source_group=e['data']['source_group'],support_id=e['data']['support_id'],evidence_kind=e['data']['kind'],coverage_fraction=e['cell_support']['coverage_fraction'],observed_start=e['start'],observed_end=e['end'],role='considered'))
        finally:labels.close();lineage.close()
        valid_fraction=states['valid']/len(anchors)
        report=dict(passed=valid_fraction>=target.minimum_valid_fraction,rows=labels.count,lineage_rows=lineage.count,states=dict(states),valid_fraction=valid_fraction,minimum_valid_fraction=target.minimum_valid_fraction)
        (root/'quality.json').write_text(json.dumps(report,indent=2,sort_keys=True))
        (root/'manifest.json').write_text(json.dumps({'schema_version':'maati-label-manifest-v1','build_id':bid,'work':work.model_dump(mode='json'),'target':target.model_dump(mode='json'),'quality':report,'scientific_note':'Reviewed evidence labels; review score is not a calibrated probability.'},indent=2,sort_keys=True))
        check();artifacts={name:store.put(root/name) for name in ('labels.parquet','lineage.parquet','quality.json','manifest.json')}
        return {'build_id':bid,'passed':report['passed'],'quality':report,'artifacts':artifacts},snapshot


