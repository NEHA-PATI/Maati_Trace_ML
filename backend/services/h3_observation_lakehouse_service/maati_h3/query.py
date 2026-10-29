"""Snapshot-pinned queries, audit and semantics-preserving compaction."""
import tempfile
from pathlib import Path
import json
import pyarrow as pa
import pyarrow.parquet as pq
from .contracts import Asset
from .store import fetch
from .engine import SCHEMA,validate_table


def query(catalog,store,snapshot,h3_indexes=None,owners=None,limit=100000):
    if limit<1 or limit>500000:raise ValueError('BOUNDED_QUERY_REQUIRED')
    if h3_indexes==[] or owners==[]:return pa.Table.from_pylist([],schema=SCHEMA)
    with catalog.pinned(snapshot):
        info,entries,objects=catalog.resolve(snapshot)
        if owners:entries=[e for e in entries if e['owner_h3'] in owners]
        ids={e['object_id'] for e in entries};parts={e['partition_key'] for e in entries}
        tables=[];count=0
        with tempfile.TemporaryDirectory() as tmp:
            for ident in sorted(ids):
                obj=objects[ident]
                path=fetch(Asset(uri=obj['uri'],sha256=obj['sha256'],bytes=obj['bytes']),tmp,[store.root])
                filters=[('partition_key','in',[e['partition_key'] for e in entries if e['object_id']==ident])]
                if h3_indexes:filters.append(('h3_index','in',h3_indexes))
                table=pq.read_table(path,filters=filters)
                count+=table.num_rows
                if count>limit:raise ValueError('QUERY_LIMIT_EXCEEDED_NARROW_OWNER_OR_H3_FILTER')
                tables.append(table)
        return pa.concat_tables(tables) if tables else pa.Table.from_pylist([],schema=SCHEMA)


def audit(catalog,store,snapshot):
    import sqlite3
    import pyarrow.compute as pc
    with catalog.pinned(snapshot), tempfile.TemporaryDirectory() as tmp:
        info,es,objects=catalog.resolve(snapshot)
        failures=[]
        for ident,obj in objects.items():
            try:store.verify(obj)
            except Exception as exc:failures.append({'object':ident,'error':type(exc).__name__})
        if failures:return {'passed':False,'failures':failures}
        # Out-of-core duplicate detection: no statewide Python set of observation IDs.
        seen=sqlite3.connect(str(Path(tmp)/'audit.sqlite'))
        seen.execute('CREATE TABLE seen(id TEXT PRIMARY KEY)')
        totals={'rows':0,'valid':0,'no_valid_support':0,'insufficient_support':0,'null_values':0}
        fraction_sum=0.0
        try:
            for ident in sorted({e['object_id'] for e in es}):
                obj=objects[ident]
                path=fetch(Asset(uri=obj['uri'],sha256=obj['sha256'],bytes=obj['bytes']),tmp,[store.root])
                keys=[e['partition_key'] for e in es if e['object_id']==ident]
                for batch in pq.ParquetFile(path).iter_batches(batch_size=64000):
                    table=pa.Table.from_batches([batch])
                    table=table.filter(pc.is_in(table['partition_key'],value_set=pa.array(keys,type=pa.string())))
                    report=validate_table(table)
                    try:seen.executemany('INSERT INTO seen VALUES(?)',[(x,) for x in table['observation_id'].to_pylist()])
                    except sqlite3.IntegrityError:raise ValueError('DUPLICATE_OBSERVATION_ID_ACROSS_FILES') from None
                    for key in totals:totals[key]+=report[key]
                    fraction_sum+=(report['mean_valid_fraction'] or 0)*report['rows']
                path.unlink()
            seen.commit()
        finally:seen.close()
        totals['mean_valid_fraction']=fraction_sum/totals['rows'] if totals['rows'] else None
        return {'passed':True,'snapshot':snapshot,'partitions':len(es),'objects':len(objects),'quality':totals}


def compact(catalog,store,dataset,max_files=16):
    if not 2<=max_files<=64:raise ValueError('COMPACTION_FILE_LIMIT')
    snapshot=catalog.head(dataset)
    if not snapshot:raise ValueError('DATASET_NOT_FOUND')
    with catalog.pinned(snapshot):
        info,es,objects=catalog.resolve(snapshot)
        chosen=set(sorted({e['object_id'] for e in es})[:max_files])
        if len(chosen)<2:return {'changed':False,'snapshot':snapshot}
        selected=[e for e in es if e['object_id'] in chosen]
        keys={e['partition_key'] for e in selected}
        tables=[];rows=0
        with tempfile.TemporaryDirectory() as tmp:
            for ident in sorted(chosen):
                obj=objects[ident]
                path=fetch(Asset(uri=obj['uri'],sha256=obj['sha256'],bytes=obj['bytes']),tmp,[store.root])
                table=pq.read_table(path,filters=[('partition_key','in',[e['partition_key'] for e in selected if e['object_id']==ident])])
                rows+=table.num_rows
                if rows>500000:raise ValueError('COMPACTION_ROW_LIMIT_USE_FEWER_FILES')
                tables.append(table)
            merged=pa.concat_tables(tables).sort_by([('partition_key','ascending'),('h3_index','ascending')])
            validate_table(merged)
            output=Path(tmp)/'compacted.parquet'
            pq.write_table(merged,output,compression='zstd',row_group_size=64000)
            after=pq.read_table(output)
            if not merged.equals(after):raise ValueError('COMPACTION_CHANGED_VALUES')
            obj=store.put(output)
            next_snapshot=catalog.compact_publish(dataset,snapshot,keys,obj,store)
        return {'changed':True,'snapshot':next_snapshot,'rows':rows,'files_before':len(chosen),'files_after':1}


