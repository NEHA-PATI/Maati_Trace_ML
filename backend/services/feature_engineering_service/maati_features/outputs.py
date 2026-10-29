from pathlib import Path
import math
import sqlite3
import tempfile
import pyarrow as pa
import pyarrow.parquet as pq
from .contracts import Asset
from .storage import fetch
from .engine import FEATURE_SCHEMA,EVIDENCE_SCHEMA


def result_for(catalog,ident):
    row=catalog.get(ident)
    if row['state']!='succeeded' or not row.get('result') or not row['result']['passed']:raise ValueError('SUCCESSFUL_BUILD_REQUIRED')
    return row['result']


def query(catalog,store,ident,cell=None,feature=None,limit=10000):
    if not 1<=limit<=100000:raise ValueError('QUERY_LIMIT_1_TO_100000')
    result=result_for(catalog,ident);obj=result['artifacts']['features.parquet']
    with tempfile.TemporaryDirectory() as tmp:
        path=fetch(Asset(uri=obj['uri'],sha256=obj['sha256'],bytes=obj['bytes']),tmp,[store.root])
        rows=[]
        for batch in pq.ParquetFile(path).iter_batches(batch_size=16000):
            for r in batch.to_pylist():
                if cell and r['h3_index']!=cell:continue
                if feature and r['feature']!=feature:continue
                rows.append(r)
                if len(rows)>limit:raise ValueError('QUERY_LIMIT_EXCEEDED_NARROW_FILTER')
        return pa.Table.from_pylist(rows,schema=FEATURE_SCHEMA)


def wide(table):
    grouped={}
    for r in table.to_pylist():
        key=(r['build_id'],r['h3_index'],r['anchor_time'])
        row=grouped.setdefault(key,{'build_id':r['build_id'],'h3_index':r['h3_index'],'anchor_time':r['anchor_time'],'cutoff_time':r['cutoff_time']})
        name=r['feature']
        if name in row:raise ValueError('DUPLICATE_FEATURE_KEY')
        row[name]=r['value'];row[name+'__status']=r['status'];row[name+'__age_hours']=r['age_hours']
    names=sorted({r['feature'] for r in table.to_pylist()})
    schema=pa.schema([('build_id',pa.string()),('h3_index',pa.string()),('anchor_time',pa.timestamp('us',tz='UTC')),('cutoff_time',pa.timestamp('us',tz='UTC'))]+[(n,t) for f in names for n,t in ((f,pa.float64()),(f+'__status',pa.string()),(f+'__age_hours',pa.float64()))])
    return pa.Table.from_pylist(list(grouped.values()),schema=schema)


def audit(catalog,store,ident):
    result=result_for(catalog,ident)
    with tempfile.TemporaryDirectory() as tmp:
        for obj in result['artifacts'].values():store.verify(obj)
        obj=result['artifacts']['features.parquet']
        path=fetch(Asset(uri=obj['uri'],sha256=obj['sha256'],bytes=obj['bytes']),tmp,[store.root])
        db=sqlite3.connect(str(Path(tmp)/'audit.sqlite'));db.execute('CREATE TABLE seen(cell TEXT, anchor TEXT, feature TEXT, cutoff TEXT, mode TEXT, PRIMARY KEY(cell,anchor,feature))')
        count=0
        try:
            for batch in pq.ParquetFile(path).iter_batches(batch_size=16000):
                if batch.schema!=FEATURE_SCHEMA:raise ValueError('FEATURE_SCHEMA_MISMATCH')
                for r in batch.to_pylist():
                    if r['build_id']!=ident:raise ValueError('BUILD_ID_MISMATCH')
                    if (r['value'] is None)!=(r['status']!='valid'):raise ValueError('STATUS_VALUE_MISMATCH')
                    if r['value'] is not None and not math.isfinite(r['value']):raise ValueError('NONFINITE_FEATURE')
                    if r['mode']=='operational' and (r['unknown_availability_count'] or r['late_availability_count']):raise ValueError('POINT_IN_TIME_VIOLATION')
                    try:db.execute('INSERT INTO seen VALUES(?,?,?,?,?)',(r['h3_index'],r['anchor_time'].isoformat(),r['feature'],r['cutoff_time'].isoformat(),r['mode']))
                    except sqlite3.IntegrityError:raise ValueError('DUPLICATE_FEATURE_KEY') from None
                    count+=1
            if count!=result['quality']['rows']:raise ValueError('ROW_COUNT_MISMATCH')
            obj=result['artifacts']['evidence.parquet']
            evidence_path=fetch(Asset(uri=obj['uri'],sha256=obj['sha256'],bytes=obj['bytes']),tmp,[store.root])
            evidence_count=0
            from .contracts import utc
            for batch in pq.ParquetFile(evidence_path).iter_batches(batch_size=16000):
                if batch.schema!=EVIDENCE_SCHEMA:raise ValueError('EVIDENCE_SCHEMA_MISMATCH')
                for r in batch.to_pylist():
                    reference=db.execute('SELECT cutoff,mode FROM seen WHERE cell=? AND anchor=? AND feature=?',
                        (r['h3_index'],r['anchor_time'].isoformat(),r['feature'])).fetchone()
                    if r['build_id']!=ident or reference is None:raise ValueError('ORPHAN_EVIDENCE')
                    cutoff=utc(reference[0])
                    if reference[1]=='operational' and (r['available_at'] is None or r['available_at']>cutoff):raise ValueError('EVIDENCE_AVAILABILITY_VIOLATION')
                    if r['issue_time'] is not None and r['issue_time']>cutoff:raise ValueError('FUTURE_FORECAST_ISSUE')
                    if r['issue_time'] is None and r['observed_end'] is not None and r['observed_end']>r['anchor_time']:raise ValueError('FUTURE_MEASUREMENT')
                    evidence_count+=1
            if evidence_count!=result['quality']['evidence_rows']:raise ValueError('EVIDENCE_COUNT_MISMATCH')
        finally:db.close()
    return {'passed':True,'build_id':ident,'rows':count,'objects':len(result['artifacts'])}


