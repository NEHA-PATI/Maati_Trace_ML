"""Durable work queue and atomic publication pointer; PostgreSQL deployment, SQLite local tests."""
from contextlib import contextmanager
import time
import uuid
import sqlalchemy as sa
from .contracts import Build

meta=sa.MetaData()
runs=sa.Table('maati_feature_runs',meta,
    sa.Column('id',sa.String,primary_key=True),sa.Column('request',sa.JSON,nullable=False),
    sa.Column('release',sa.String,nullable=False),sa.Column('state',sa.String,index=True,nullable=False),
    sa.Column('created',sa.Float,nullable=False),sa.Column('ready_at',sa.Float,nullable=False),
    sa.Column('attempts',sa.Integer,nullable=False),sa.Column('token',sa.String),sa.Column('lease_until',sa.Float),
    sa.Column('result',sa.JSON),sa.Column('error',sa.String),sa.Column('pins_released',sa.Integer,default=0))
events=sa.Table('maati_feature_events',meta,sa.Column('id',sa.String,primary_key=True),
    sa.Column('run_id',sa.String,index=True,nullable=False),sa.Column('created',sa.Float,nullable=False),
    sa.Column('kind',sa.String,nullable=False),sa.Column('details',sa.JSON))


class Catalog:
    def __init__(self,url):
        if not url.startswith(('sqlite:///','postgresql+psycopg://')):raise ValueError('SUPPORTED_DATABASE_REQUIRED')
        self.engine=sa.create_engine(url,pool_pre_ping=True)
        if self.engine.dialect.name=='sqlite':
            @sa.event.listens_for(self.engine,'connect')
            def connect(db,_):db.isolation_level=None;db.execute('PRAGMA busy_timeout=30000')
            @sa.event.listens_for(self.engine,'begin')
            def begin(c):c.exec_driver_sql('BEGIN IMMEDIATE')
    def migrate(self):meta.create_all(self.engine)
    def now(self,c):
        return float(c.execute(sa.select(sa.extract('epoch',sa.func.clock_timestamp()))).scalar_one()) if self.engine.dialect.name=='postgresql' else time.time()
    def event(self,c,ident,kind,details=None):
        c.execute(events.insert().values(id=uuid.uuid4().hex,run_id=ident,created=self.now(c),kind=kind,details=details or {}))
    def submit(self,build,actor):
        build=Build.model_validate(build)
        with self.engine.begin() as c:
            if self.engine.dialect.name=='postgresql':from sqlalchemy.dialects.postgresql import insert
            else:from sqlalchemy.dialects.sqlite import insert
            now=self.now(c)
            added=c.execute(insert(runs).values(id=build.identity,request=build.model_dump(mode='json'),release=build.release,
                state='pending',created=now,ready_at=now,attempts=0,pins_released=0).on_conflict_do_nothing())
            if added.rowcount:self.event(c,build.identity,'submitted',{'actor':actor})
        return build.identity
    def claim(self,release):
        with self.engine.begin() as c:
            now=self.now(c)
            condition=sa.or_(sa.and_(runs.c.state.in_(['pending','retryable']),runs.c.ready_at<=now),sa.and_(runs.c.state=='running',runs.c.lease_until<now))
            row=c.execute(sa.select(runs).where(condition,runs.c.release==release).order_by(runs.c.created,runs.c.id).limit(1).with_for_update(skip_locked=True)).mappings().first()
            if row is None:return None
            if row['attempts']>=5:
                c.execute(runs.update().where(runs.c.id==row['id']).values(state='failed',error='ATTEMPTS_EXHAUSTED',token=None,lease_until=None));self.event(c,row['id'],'failed');return None
            token=uuid.uuid4().hex
            c.execute(runs.update().where(runs.c.id==row['id']).values(state='running',token=token,attempts=row['attempts']+1,lease_until=now+180))
            self.event(c,row['id'],'claimed',{'attempt':row['attempts']+1})
            return dict(row,state='running',token=token,attempts=row['attempts']+1)
    def fence(self,c,row):
        current=c.execute(sa.select(runs).where(runs.c.id==row['id']).with_for_update()).mappings().one()
        if current['token']!=row['token'] or current['state']!='running' or (current['lease_until'] or 0)<self.now(c):raise RuntimeError('LEASE_LOST')
        return current
    def heartbeat(self,row):
        with self.engine.begin() as c:
            now=self.now(c)
            return c.execute(runs.update().where(runs.c.id==row['id'],runs.c.state=='running',runs.c.token==row['token'],runs.c.lease_until>=now).values(lease_until=now+180)).rowcount==1
    def finish(self,row,result,store):
        # Verify outside the transaction, then fence again at commit. No object deletion is allowed to workers.
        for obj in result['artifacts'].values():store.verify(obj)
        if result['build_id']!=row['id']:raise ValueError('RESULT_BUILD_MISMATCH')
        with self.engine.begin() as c:
            self.fence(c,row);state='succeeded' if result['passed'] else 'blocked'
            c.execute(runs.update().where(runs.c.id==row['id']).values(state=state,result=result,error=None if result['passed'] else 'QUALITY_GATE_FAILED',token=None,lease_until=None))
            self.event(c,row['id'],state,{'quality':result['quality']})
    def fail(self,row,error,retry=False):
        with self.engine.begin() as c:
            current=self.fence(c,row)
            state='retryable' if retry and current['attempts']<5 else ('failed' if retry else 'blocked')
            c.execute(runs.update().where(runs.c.id==row['id']).values(state=state,error=error,token=None,lease_until=None,ready_at=self.now(c)+min(300,10*2**current['attempts'])))
            self.event(c,row['id'],state,{'error':error})
    def get(self,ident):
        with self.engine.connect() as c:
            r=c.execute(sa.select(runs).where(runs.c.id==ident)).mappings().first()
            if r is None:raise ValueError('BUILD_NOT_FOUND')
            return dict(r)
    def list(self,limit=50,before=None):
        if not 1<=limit<=200:raise ValueError('BOUNDED_LIST_REQUIRED')
        with self.engine.connect() as c:
            q=sa.select(runs).order_by(runs.c.id).limit(limit)
            if before:q=q.where(runs.c.id>before)
            rows=[dict(r) for r in c.execute(q).mappings()]
            return {'items':rows,'next_after':rows[-1]['id'] if len(rows)==limit else None}
    def history(self,ident):
        with self.engine.connect() as c:return [dict(r) for r in c.execute(sa.select(events).where(events.c.run_id==ident).order_by(events.c.created.desc()).limit(200)).mappings()]
    def cancel(self,ident,actor):
        with self.engine.begin() as c:
            changed=c.execute(runs.update().where(runs.c.id==ident,runs.c.state.in_(['pending','running','retryable'])).values(state='cancelled',token=None,lease_until=None)).rowcount
            if changed:self.event(c,ident,'cancelled',{'actor':actor})
            return bool(changed)
    def retry(self,ident,actor):
        with self.engine.begin() as c:
            changed=c.execute(runs.update().where(runs.c.id==ident,runs.c.state.in_(['blocked','failed','cancelled']),runs.c.pins_released==0).values(state='pending',attempts=0,error=None,result=None,ready_at=self.now(c))).rowcount
            if changed:self.event(c,ident,'retried',{'actor':actor})
            return bool(changed)
    def retire(self,ident,actor):
        with self.engine.begin() as c:
            row=c.execute(sa.select(runs).where(runs.c.id==ident).with_for_update()).mappings().first()
            if row is None:raise ValueError('BUILD_NOT_FOUND')
            if row['state'] in ('pending','running','retryable'):raise ValueError('CANCEL_ACTIVE_BUILD_BEFORE_RETIREMENT')
            c.execute(runs.update().where(runs.c.id==ident).values(state='retired'))
            self.event(c,ident,'retired',{'actor':actor})
            return Build.model_validate(row['request'])
    def mark_unpinned(self,ident):
        with self.engine.begin() as c:c.execute(runs.update().where(runs.c.id==ident,runs.c.state=='retired').values(pins_released=1))


