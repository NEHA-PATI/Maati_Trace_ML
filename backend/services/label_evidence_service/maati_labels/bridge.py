"""Freeze distinct Phase 4 anchors without copying feature values into target logic."""
from pathlib import Path
import json,tempfile
import pyarrow as pa
import pyarrow.parquet as pq
from .contracts import Asset,utc,Work,Target
from .storage import fetch

ANCHOR_SCHEMA=pa.schema([('feature_build_id',pa.string()),('h3_index',pa.string()),('anchor_time',pa.timestamp('us',tz='UTC')),('feature_mode',pa.string()),('test_only',pa.bool_())])


def anchor_table(build,roots,directory):
    feature_reference=None
    if build.fixture_anchors:
        asset=build.fixture_anchors
    else:
        import os
        try:from maati_features.catalog import Catalog
        except ImportError:
            try:from services.feature_engineering_service.maati_features.catalog import Catalog
            except ImportError:raise RuntimeError('INSTALL_DELIVERED_PHASE4_PACKAGE') from None
        catalog=Catalog(os.environ['FEATURE_DATABASE_URL']);record=catalog.get(build.feature_build_id)
        if record['state']!='succeeded' or not record['result'] or not record['result']['passed']:raise ValueError('SUCCESSFUL_PHASE4_BUILD_REQUIRED')
        obj=record['result']['artifacts']['features.parquet'];asset=Asset(uri=obj['uri'],sha256=obj['sha256'],bytes=obj['bytes'])
        feature_reference={'build_id':build.feature_build_id,'request':record['request'],'artifacts':record['result']['artifacts']}
    path=fetch(asset,directory,roots);rows={}
    for batch in pq.ParquetFile(path).iter_batches(batch_size=32000):
        for row in batch.to_pylist():
            test=row.get('test_only',False)
            if test!=build.test_only:raise ValueError('ANCHOR_TEST_SCOPE_MISMATCH')
            mode=row.get('feature_mode',row.get('mode'))
            if mode not in ('operational','retrospective'):raise ValueError('FEATURE_MODE_REQUIRED')
            if mode=='retrospective' and not build.allow_retrospective_features:raise ValueError('RETROSPECTIVE_FEATURES_REQUIRE_EXPLICIT_OPT_IN')
            cell=row['h3_index']
            import h3
            if not h3.is_valid_cell(cell) or h3.get_resolution(cell)!=12:raise ValueError('RES12_ANCHOR_REQUIRED')
            anchor=utc(row['anchor_time']);fid=row.get('feature_build_id',row.get('build_id'))
            if not fid or (build.feature_build_id and fid!=build.feature_build_id):raise ValueError('FEATURE_BUILD_ID_MISMATCH')
            value=dict(feature_build_id=fid,h3_index=cell,anchor_time=anchor,feature_mode=mode,test_only=test)
            key=(cell,anchor)
            if key in rows and rows[key]!=value:raise ValueError('CONFLICTING_ANCHOR_METADATA')
            rows[key]=value
            if len(rows)>build.max_anchor_rows:raise ValueError('ANCHOR_BUDGET_EXCEEDED')
    if not rows:raise ValueError('NONEMPTY_ANCHORS_REQUIRED')
    table=pa.Table.from_pylist([rows[k] for k in sorted(rows)],schema=ANCHOR_SCHEMA)
    return table,feature_reference


def prepare(catalog,store,build,roots):
    from datetime import timedelta
    with tempfile.TemporaryDirectory(prefix='maati-label-prepare-') as tmp:
        table,reference=anchor_table(build,roots,tmp)
        target=Target.model_validate(catalog.get('target',build.target_id)['body'])
        anchors=table['anchor_time'].to_pylist()
        start=(min(anchors)+timedelta(hours=target.horizon_start_hours)).timestamp()
        end=(max(anchors)+timedelta(hours=target.horizon_end_hours)).timestamp()
        snapshot=catalog.freeze(build,table['h3_index'].to_pylist(),start,end)
        snapshot['feature_reference']=reference
        body=json.dumps(snapshot,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
        if len(body)>64*1024**2:raise ValueError('SNAPSHOT_BYTE_BUDGET_EXCEEDED')
        root=Path(tmp);(root/'snapshot.json').write_bytes(body);pq.write_table(table,root/'anchors.parquet',compression='zstd')
        def asset(obj):return Asset(uri=obj['uri'],sha256=obj['sha256'],bytes=obj['bytes'])
        return Work(build=build,anchors=asset(store.put(root/'anchors.parquet')),snapshot=asset(store.put(root/'snapshot.json')))


