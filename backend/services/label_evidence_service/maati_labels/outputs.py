import json,math,tempfile
from pathlib import Path
import pyarrow as pa
import pyarrow.parquet as pq
from .contracts import Asset,Work
from .engine import LABEL_SCHEMA,LINEAGE_SCHEMA,read_snapshot
from .storage import fetch


def load_current(catalog,store,ident,tmp):
    row=catalog.get('build',ident)
    if row['state']!='succeeded' or not row.get('result') or not row['result']['passed']:raise ValueError('SUCCESSFUL_LABEL_BUILD_REQUIRED')
    work=Work.model_validate(row['request']);snapshot=read_snapshot(work,store,tmp)
    if not catalog.current(snapshot):raise ValueError('STALE_OR_WITHDRAWN_EVIDENCE_REBUILD_REQUIRED')
    return row,work,snapshot


def query(catalog,store,ident,cell=None,status=None,limit=10000):
    if not 1<=limit<=100000:raise ValueError('QUERY_LIMIT_1_TO_100000')
    with tempfile.TemporaryDirectory() as tmp:
        row,work,snapshot=load_current(catalog,store,ident,tmp)
        obj=row['result']['artifacts']['labels.parquet'];path=fetch(Asset(uri=obj['uri'],sha256=obj['sha256'],bytes=obj['bytes']),tmp,[store.root])
        rows=[]
        for batch in pq.ParquetFile(path).iter_batches(batch_size=10000):
            for r in batch.to_pylist():
                if cell and r['h3_index']!=cell:continue
                if status and r['status']!=status:continue
                rows.append(r)
                if len(rows)>limit:raise ValueError('QUERY_LIMIT_EXCEEDED')
        if not catalog.current(snapshot):raise ValueError('EVIDENCE_CHANGED_DURING_READ')
        return pa.Table.from_pylist(rows,schema=LABEL_SCHEMA)


def audit(catalog,store,ident):
    with tempfile.TemporaryDirectory() as tmp:
        row,work,snapshot=load_current(catalog,store,ident,tmp)
        result=row['result'];seen={};evidence={e['id']:e for e in snapshot['evidence']}
        for obj in result['artifacts'].values():store.verify(obj)
        obj=result['artifacts']['labels.parquet'];path=fetch(Asset(uri=obj['uri'],sha256=obj['sha256'],bytes=obj['bytes']),tmp,[store.root])
        for batch in pq.ParquetFile(path).iter_batches(batch_size=10000):
            if batch.schema!=LABEL_SCHEMA:raise ValueError('LABEL_SCHEMA_MISMATCH')
            for r in batch.to_pylist():
                if r['label_id'] in seen:raise ValueError('DUPLICATE_LABEL')
                if r['build_id']!=ident or r['target_id']!=work.build.target_id:raise ValueError('LABEL_IDENTITY_MISMATCH')
                if (r['value'] is None)!=(r['status']!='valid'):raise ValueError('LABEL_STATUS_VALUE_MISMATCH')
                if r['value'] is not None and not math.isfinite(r['value']):raise ValueError('NONFINITE_LABEL')
                if r['status']=='valid' and snapshot['target']['kind']=='binary_any' and r['value'] not in (0.,1.):raise ValueError('BINARY_LABEL_OUT_OF_RANGE')
                seen[r['label_id']]=r
        obj=result['artifacts']['lineage.parquet'];path=fetch(Asset(uri=obj['uri'],sha256=obj['sha256'],bytes=obj['bytes']),tmp,[store.root]);n=0
        for batch in pq.ParquetFile(path).iter_batches(batch_size=10000):
            if batch.schema!=LINEAGE_SCHEMA:raise ValueError('LINEAGE_SCHEMA_MISMATCH')
            for r in batch.to_pylist():
                if r['label_id'] not in seen or r['evidence_id'] not in evidence:raise ValueError('ORPHAN_LABEL_LINEAGE')
                if evidence[r['evidence_id']]['review_id']!=r['review_id']:raise ValueError('REVIEW_PROVENANCE_MISMATCH')
                n+=1
        if len(seen)!=result['quality']['rows'] or n!=result['quality']['lineage_rows']:raise ValueError('OUTPUT_COUNT_MISMATCH')
        if not catalog.current(snapshot):raise ValueError('EVIDENCE_CHANGED_DURING_AUDIT')
        return {'passed':True,'build_id':ident,'rows':len(seen),'lineage_rows':n,'states':result['quality']['states']}


