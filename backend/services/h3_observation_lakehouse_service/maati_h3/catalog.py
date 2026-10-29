"""Transactional metadata catalog; immutable Parquet objects are the data plane.
SQLite is local validation only. PostgreSQL is the multi-worker deployment target.
"""
from contextlib import contextmanager
import json
import time
import uuid
import sqlalchemy as sa
from sqlalchemy import Table,Column,String,Integer,Float,JSON,MetaData,select,and_,or_
from .contracts import Job,digest

meta=MetaData()
lock=Table('maati_h3_catalog_lock',meta,Column('id',Integer,primary_key=True))
datasets=Table('maati_h3_datasets',meta,Column('key',String,primary_key=True),Column('head',String))
snapshots=Table('maati_h3_snapshots',meta,Column('id',String,primary_key=True),Column('dataset',String,index=True),Column('parent',String),Column('created',Float),Column('operation',String),Column('checkpoint',Integer,default=1),Column('depth',Integer,default=0),Column('expired',Integer,default=0))
objects=Table('maati_h3_objects',meta,Column('id',String,primary_key=True),Column('info',JSON),Column('created',Float))
entries=Table('maati_h3_entries',meta,Column('snapshot',String,primary_key=True),Column('partition_key',String,primary_key=True),Column('owner_h3',String,index=True),Column('object_id',String),Column('support_id',String),Column('lineage_id',String),Column('source_revision',String))
pins=Table('maati_h3_pins',meta,Column('snapshot',String,primary_key=True),Column('consumer',String,primary_key=True))
runs=Table('maati_h3_runs',meta,Column('id',String,primary_key=True),Column('request',JSON),Column('build',String),Column('state',String,index=True),Column('attempts',Integer,default=0),Column('created',Float),Column('ready_at',Float),Column('token',String),Column('lease_until',Float),Column('result',JSON),Column('error',String))
events=Table('maati_h3_events',meta,Column('id',String,primary_key=True),Column('run_id',String,index=True),Column('created',Float),Column('event',String),Column('details',JSON))


class Catalog:
    def __init__(self,url):
        if not (url.startswith('sqlite:///') or url.startswith('postgresql+psycopg://')):raise ValueError('SUPPORTED_DATABASE_URL_REQUIRED')
        self.engine=sa.create_engine(url,pool_pre_ping=True)
        if self.engine.dialect.name=='sqlite':
            @sa.event.listens_for(self.engine,'connect')
            def config(db,record):
                db.isolation_level=None
                db.execute('PRAGMA busy_timeout=30000')
            @sa.event.listens_for(self.engine,'begin')
            def begin(conn):conn.exec_driver_sql('BEGIN IMMEDIATE')
    def insert_once(self,conn,table,values):
        if self.engine.dialect.name=='postgresql':from sqlalchemy.dialects.postgresql import insert
        else:from sqlalchemy.dialects.sqlite import insert
        return conn.execute(insert(table).values(**values).on_conflict_do_nothing())
    def migrate(self):
        meta.create_all(self.engine)
        with self.engine.begin() as c:self.insert_once(c,lock,{'id':1})
    @contextmanager
    def transaction(self):
        with self.engine.begin() as c:
            if c.execute(select(lock.c.id).where(lock.c.id==1).with_for_update()).first() is None:raise ValueError('CATALOG_NOT_MIGRATED')
            yield c
    def now(self,c):
        if self.engine.dialect.name=='postgresql':return float(c.execute(select(sa.extract('epoch',sa.func.clock_timestamp()))).scalar_one())
        return float(c.exec_driver_sql("SELECT strftime('%s','now')").scalar_one())
    def event(self,c,run_id,event,details=None):
        c.execute(events.insert().values(id=uuid.uuid4().hex,run_id=run_id,created=self.now(c),event=event,details=details or {}))
    def submit(self,job,build,actor,allow_test=False):
        job=Job.model_validate(job)
        if job.test_only and not allow_test:raise ValueError('TEST_JOB_NOT_ALLOWED')
        if not job.test_only:
            from .upstream import require_successful_phase2
            require_successful_phase2(job.phase2_commit_uri,job.phase2_processing_id)
        if not build or build=='development':raise ValueError('IMMUTABLE_BUILD_REQUIRED')
        request=job.model_dump(mode='json');ident=digest({'job':request,'build':build})
        with self.transaction() as c:
            now=self.now(c)
            added=self.insert_once(c,runs,dict(id=ident,request=request,build=build,state='pending',attempts=0,created=now,ready_at=now))
            if added.rowcount:self.event(c,ident,'submitted',{'actor':actor})
        return ident
    def claim(self,build):
        with self.transaction() as c:
            now=self.now(c)
            exhausted=c.execute(select(runs.c.id).where(runs.c.state=='running',runs.c.lease_until<now,runs.c.attempts>=5)).scalars().all()
            for ident in exhausted:
                c.execute(runs.update().where(runs.c.id==ident).values(state='failed',error='LEASE_EXHAUSTED',token=None,lease_until=None));self.event(c,ident,'failed')
            condition=or_(and_(runs.c.state.in_(['pending','retryable']),runs.c.ready_at<=now),and_(runs.c.state=='running',runs.c.lease_until<now))
            row=c.execute(select(runs).where(condition,runs.c.build==build,runs.c.attempts<5).order_by(runs.c.created).limit(1).with_for_update(skip_locked=True)).mappings().first()
            if row is None:return None
            token=uuid.uuid4().hex
            c.execute(runs.update().where(runs.c.id==row['id']).values(state='running',attempts=row['attempts']+1,token=token,lease_until=now+180))
            self.event(c,row['id'],'claimed',{'attempt':row['attempts']+1})
            return dict(row,token=token,attempts=row['attempts']+1,lease_until=now+180,state='running')
    def heartbeat(self,row):
        with self.transaction() as c:
            now=self.now(c)
            return c.execute(runs.update().where(runs.c.id==row['id'],runs.c.token==row['token'],runs.c.state=='running',runs.c.lease_until>=now).values(lease_until=now+180)).rowcount==1
    def fence(self,c,row):
        current=c.execute(select(runs).where(runs.c.id==row['id'],runs.c.token==row['token'],runs.c.state=='running',runs.c.lease_until>=self.now(c))).mappings().first()
        if current is None:raise RuntimeError('LEASE_LOST')
        return current
    def fail(self,row,error,retry=False):
        with self.transaction() as c:
            r=self.fence(c,row)
            state='retryable' if retry and r['attempts']<5 else ('failed' if retry else 'blocked')
            c.execute(runs.update().where(runs.c.id==row['id']).values(state=state,error=error,token=None,lease_until=None,ready_at=self.now(c)+min(300,10*2**r['attempts'])))
            self.event(c,row['id'],state,{'error':error})
    def cancel(self,ident,actor):
        with self.transaction() as c:
            changed=c.execute(runs.update().where(runs.c.id==ident,runs.c.state.in_(['pending','running','retryable'])).values(state='cancelled',token=None,lease_until=None)).rowcount
            if changed:self.event(c,ident,'cancelled',{'actor':actor})
            return bool(changed)
    def retry(self,ident,actor):
        with self.transaction() as c:
            changed=c.execute(runs.update().where(runs.c.id==ident,runs.c.state.in_(['failed','blocked','cancelled'])).values(state='pending',attempts=0,error=None,ready_at=self.now(c))).rowcount
            if changed:self.event(c,ident,'retried',{'actor':actor})
            return bool(changed)
    def _resolved(self,c,snapshot):
        if not snapshot:return {}
        chain=select(snapshots.c.id,snapshots.c.parent,snapshots.c.checkpoint,sa.literal(0).label('distance')).where(snapshots.c.id==snapshot).cte('chain',recursive=True)
        chain=chain.union_all(select(snapshots.c.id,snapshots.c.parent,snapshots.c.checkpoint,(chain.c.distance+1).label('distance')).join(chain,snapshots.c.id==chain.c.parent).where(chain.c.checkpoint==0,chain.c.distance<32))
        result={}
        for row in c.execute(select(entries,chain.c.distance).join(chain,entries.c.snapshot==chain.c.id).order_by(chain.c.distance)).mappings():
            result.setdefault(row['partition_key'],{k:row[k] for k in entries.c.keys()})
        return result
    def _snapshot(self,c,dataset,changes,operation,expected_head=None,strict=False,force_checkpoint=False):
        self.insert_once(c,datasets,{'key':dataset,'head':None})
        head=c.execute(select(datasets.c.head).where(datasets.c.key==dataset)).scalar_one()
        if strict and head!=expected_head:raise RuntimeError('SNAPSHOT_HEAD_CHANGED')
        existing=self._resolved(c,head)
        for change in changes:existing[change['partition_key']]=change
        if len(existing)>10000:raise ValueError('DATASET_PARTITION_LIMIT_SPLIT_DATASET_NAMESPACE')
        depth=c.execute(select(snapshots.c.depth).where(snapshots.c.id==head)).scalar_one() if head else -1
        checkpoint=force_checkpoint or not head or depth>=31
        written=existing if checkpoint else {e['partition_key']:e for e in changes}
        ident=uuid.uuid4().hex
        c.execute(snapshots.insert().values(id=ident,dataset=dataset,parent=head,created=self.now(c),operation=operation,checkpoint=int(checkpoint),depth=0 if checkpoint else depth+1,expired=0))
        if written:
            c.execute(entries.insert(),[dict(snapshot=ident,partition_key=k,owner_h3=v['owner_h3'],object_id=v['object_id'],support_id=v['support_id'],lineage_id=v['lineage_id'],source_revision=v['source_revision']) for k,v in written.items()])
        c.execute(datasets.update().where(datasets.c.key==dataset).values(head=ident))
        return ident
    def publish(self,row,product,store):
        job=Job.model_validate(row['request'])
        with self.transaction() as c:
            self.fence(c,row)
            head=c.execute(select(datasets.c.head).where(datasets.c.key==job.dataset_key)).scalar_one_or_none()
            old=self._resolved(c,head).get(job.partition_key,{}).get('source_revision')
            if old and old!=job.phase2_processing_id and job.replaces_processing_id!=old:
                raise ValueError('EXPLICIT_REVISION_REPLACEMENT_REQUIRED')
            if job.replaces_processing_id and old!=job.replaces_processing_id:
                raise ValueError('EXPECTED_SOURCE_REVISION_CHANGED')
            if product.get('job_hash')!=digest(job.model_dump(mode='json')):raise ValueError('RESULT_JOB_MISMATCH')
            now=self.now(c)
            for obj in product['objects']:
                store.verify(obj)
                self.insert_once(c,objects,dict(id=obj['id'],info=obj,created=now))
            entry=dict(partition_key=job.partition_key,owner_h3=job.owner_h3,object_id=product['observations'],support_id=product['support'],lineage_id=product['lineage'],source_revision=job.phase2_processing_id)
            self.fence(c,row)
            snapshot=self._snapshot(c,job.dataset_key,[entry],'ingest')
            result=dict(snapshot_id=snapshot,dataset=job.dataset_key,quality=product['quality'])
            c.execute(runs.update().where(runs.c.id==row['id']).values(state='succeeded',token=None,lease_until=None,result=result))
            self.event(c,row['id'],'succeeded',result)
            return result
    def head(self,dataset):
        with self.engine.connect() as c:return c.execute(select(datasets.c.head).where(datasets.c.key==dataset)).scalar_one_or_none()
    def resolve(self,snapshot):
        with self.engine.connect() as c:
            record=c.execute(select(snapshots).where(snapshots.c.id==snapshot,snapshots.c.expired==0)).mappings().first()
            if not record:raise ValueError('SNAPSHOT_NOT_AVAILABLE')
            es=list(self._resolved(c,snapshot).values())
            ids={e[k] for e in es for k in ('object_id','support_id','lineage_id')}
            obs={r['id']:r['info'] for r in c.execute(select(objects).where(objects.c.id.in_(ids))).mappings()} if ids else {}
            return dict(record),es,obs
    @contextmanager
    def pinned(self,snapshot,consumer=None):
        consumer=consumer or 'read-'+uuid.uuid4().hex
        self.pin(snapshot,consumer)
        try:yield
        finally:self.unpin(snapshot,consumer)
    def pin(self,snapshot,consumer):
        with self.transaction() as c:
            if not c.execute(select(snapshots.c.id).where(snapshots.c.id==snapshot,snapshots.c.expired==0)).first():raise ValueError('SNAPSHOT_NOT_AVAILABLE')
            self.insert_once(c,pins,dict(snapshot=snapshot,consumer=consumer))
    def unpin(self,snapshot,consumer):
        with self.transaction() as c:c.execute(pins.delete().where(pins.c.snapshot==snapshot,pins.c.consumer==consumer))
    def expire(self,snapshot):
        with self.transaction() as c:
            if c.execute(select(datasets.c.key).where(datasets.c.head==snapshot)).first() or c.execute(select(pins.c.consumer).where(pins.c.snapshot==snapshot)).first():raise ValueError('HEAD_OR_PINNED_SNAPSHOT_CANNOT_EXPIRE')
            if c.execute(select(snapshots.c.id).where(snapshots.c.parent==snapshot,snapshots.c.expired==0,snapshots.c.checkpoint==0)).first():raise ValueError('LIVE_DELTA_CHILD_REQUIRES_ANCESTOR')
            changed=c.execute(snapshots.update().where(snapshots.c.id==snapshot,snapshots.c.expired==0).values(expired=1)).rowcount
            if not changed:raise ValueError('SNAPSHOT_NOT_AVAILABLE')
            c.execute(entries.delete().where(entries.c.snapshot==snapshot))
    def compact_publish(self,dataset,expected_head,keys,obj,store):
        with self.transaction() as c:
            store.verify(obj)
            self.insert_once(c,objects,dict(id=obj['id'],info=obj,created=self.now(c)))
            es=[e for k,e in self._resolved(c,expected_head).items() if k in keys]
            if len(es)!=len(keys):raise ValueError('COMPACTION_PARTITIONS_CHANGED')
            changes=[dict(e,object_id=obj['id']) for e in es]
            return self._snapshot(c,dataset,changes,'compact',expected_head,strict=True)
    def checkpoint(self,dataset):
        with self.transaction() as c:
            if c.execute(select(datasets.c.head).where(datasets.c.key==dataset)).scalar_one_or_none() is None:raise ValueError('DATASET_NOT_FOUND')
            return self._snapshot(c,dataset,[],'checkpoint',force_checkpoint=True)
    def garbage(self,min_age_seconds=172800,apply=False,store=None):
        if min_age_seconds<3600:raise ValueError('GC_MINIMUM_GRACE_ONE_HOUR')
        with self.transaction() as c:
            referenced=set()
            for key in ('object_id','support_id','lineage_id'):referenced.update(c.execute(select(getattr(entries.c,key))).scalars())
            candidates=[r['info'] for r in c.execute(select(objects).where(objects.c.created<self.now(c)-min_age_seconds)).mappings() if r['id'] not in referenced]
            if apply:
                if store is None:raise ValueError('STORE_REQUIRED')
                for obj in candidates:store.delete(obj);c.execute(objects.delete().where(objects.c.id==obj['id']))
            return candidates
    def coverage(self):
        with self.engine.connect() as c:
            rows=c.execute(select(runs.c.state,sa.func.count().label('count')).group_by(runs.c.state)).mappings().all()
            return [dict(r) for r in rows]


