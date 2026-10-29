"""Read pinned Phase 3 snapshots, or explicitly synthetic fixture assets. Stage on disk."""
import json
import sqlite3
from pathlib import Path
import pyarrow.parquet as pq
from .contracts import Asset, digest
from .storage import fetch
from .temporal import normalize

REQUIRED={'observation_id','h3_index','source_key','source_item_id','phase2_processing_id','variable','units','value',
          'class_fractions','valid_fraction','quality_status','native_grid_id','native_resolution_m',
          'time_kind','observed_start','observed_end','available_at','issue_time','availability_evidence','test_only'}


def phase3_catalog():
    import os
    try:
        from maati_h3.catalog import Catalog
    except ImportError:
        try:
            from services.h3_observation_lakehouse_service.maati_h3.catalog import Catalog
        except ImportError:
            raise RuntimeError('INSTALL_DELIVERED_PHASE3_PACKAGE_FOR_SNAPSHOT_INPUTS') from None
    return Catalog(os.environ['H3_DATABASE_URL'])


def pin_inputs(build):
    if not build.snapshots:return
    catalog=phase3_catalog()
    # Durable ownership is established before work enters the Phase 4 queue.
    # Partial failure retains conservative pins; reconcile rather than deleting blindly.
    for ref in build.snapshots:
        catalog.pin(ref.snapshot,'phase4:'+build.identity)
        info,_,_=catalog.resolve(ref.snapshot)
        if info['dataset']!=ref.dataset:raise ValueError('SNAPSHOT_DATASET_MISMATCH')


def release_inputs(build):
    if not build.snapshots:return
    catalog=phase3_catalog()
    for ref in build.snapshots:catalog.unpin(ref.snapshot,'phase4:'+build.identity)


def batches(build, directory, roots, check=lambda:None):
    if build.fixture_assets:
        for asset in build.fixture_assets:
            path=fetch(asset,directory,roots)
            try:
                for batch in pq.ParquetFile(path).iter_batches(batch_size=32000):
                    check()
                    for row in batch.to_pylist():
                        if not row.get('test_only'):raise ValueError('FIXTURE_ROWS_MUST_BE_SYNTHETIC')
                        yield dict(row,_snapshot='fixture:'+asset.sha256,_support_uri=None,_lineage_uri=None)
            finally:path.unlink(missing_ok=True)
    else:
        catalog=phase3_catalog()
        for ref in build.snapshots:
            info,entries,objects=catalog.resolve(ref.snapshot)
            if info['dataset']!=ref.dataset:raise ValueError('SNAPSHOT_DATASET_MISMATCH')
            owner=__import__('h3').cell_to_parent(build.cells[0],8)
            entries=[e for e in entries if e['owner_h3']==owner]
            by_partition={e['partition_key']:e for e in entries}
            for ident in sorted({e['object_id'] for e in entries}):
                obj=objects[ident]
                path=fetch(Asset(uri=obj['uri'],sha256=obj['sha256'],bytes=obj['bytes']),directory,roots)
                active={e['partition_key'] for e in entries if e['object_id']==ident}
                try:
                    for batch in pq.ParquetFile(path).iter_batches(batch_size=32000):
                        check()
                        for row in batch.to_pylist():
                            if row['partition_key'] not in active:continue
                            if row['test_only'] and not build.test_only:raise ValueError('TEST_ROW_IN_PRODUCTION')
                            e=by_partition[row['partition_key']]
                            yield dict(row,_snapshot=ref.snapshot,_support_uri=objects[e['support_id']]['uri'],_lineage_uri=objects[e['lineage_id']]['uri'])
                finally:path.unlink(missing_ok=True)


def stage(build,directory,roots,check=lambda:None):
    path=Path(directory)/'observations.sqlite'
    db=sqlite3.connect(path)
    db.execute('CREATE TABLE observations (id TEXT PRIMARY KEY, cell TEXT, payload TEXT, fingerprint TEXT)')
    db.execute('CREATE INDEX cell_index ON observations(cell)')
    db.execute('CREATE TABLE identities(natural_key TEXT PRIMARY KEY, id TEXT)')
    cells=set(build.cells);pairs={(s.source_key,s.variable) for s in build.spec.sources}
    count=0
    try:
        for row in batches(build,directory,roots,check):
            if not REQUIRED.issubset(row):raise ValueError('PHASE3_OBSERVATION_SCHEMA_MISSING_FIELDS')
            if row['h3_index'] not in cells or (row['source_key'],row['variable']) not in pairs:continue
            n=normalize(row)
            if not __import__('math').isfinite(n['native_resolution_m']) or n['native_resolution_m']<=0:raise ValueError('INVALID_NATIVE_RESOLUTION')
            encoded=json.dumps(n,default=lambda x:x.isoformat(),sort_keys=True,allow_nan=False)
            # Snapshot references can differ for the exact same observation: retain first stable binding.
            science={k:v for k,v in json.loads(encoded).items() if not k.startswith('_')}
            fingerprint=digest(science)
            old=db.execute('SELECT fingerprint FROM observations WHERE id=?',(n['observation_id'],)).fetchone()
            if old:
                if old[0]!=fingerprint:raise ValueError('CONFLICTING_OBSERVATION_ID')
                continue
            natural=digest([n['source_key'],n['source_item_id'],n['variable'],n['h3_index']])
            prior=db.execute('SELECT id FROM identities WHERE natural_key=?',(natural,)).fetchone()
            if prior and prior[0]!=n['observation_id']:raise ValueError('MULTIPLE_VERSIONS_OF_SOURCE_ITEM_SELECT_ONE_SNAPSHOT_HISTORY')
            db.execute('INSERT OR IGNORE INTO identities VALUES(?,?)',(natural,n['observation_id']))
            count+=1
            if count>build.max_input_rows:raise ValueError('INPUT_BUDGET_EXCEEDED_SPLIT_BATCH')
            db.execute('INSERT INTO observations VALUES(?,?,?,?)',(n['observation_id'],n['h3_index'],encoded,fingerprint))
        db.commit()
    except Exception:
        db.close();raise
    return db, count


def cell_rows(db,cell):
    # A bounded owner batch is staged on disk; one cell history is loaded at a time.
    count=db.execute('SELECT count(*) FROM observations WHERE cell=?',(cell,)).fetchone()[0]
    if count>100000:raise ValueError('PER_CELL_HISTORY_BUDGET_EXCEEDED')
    return [normalize(json.loads(r[0])) for r in db.execute('SELECT payload FROM observations WHERE cell=? ORDER BY id',(cell,))]


