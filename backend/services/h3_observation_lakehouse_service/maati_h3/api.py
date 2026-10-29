import os
from functools import lru_cache
import jwt
import sqlalchemy as sa
from fastapi import FastAPI,Depends,HTTPException,Query
from fastapi.security import HTTPBearer,HTTPAuthorizationCredentials
from .contracts import Job
from .catalog import Catalog,runs,events,datasets,snapshots
from .store import Store
from .query import query

app=FastAPI(title='MaatiTrace original Phase 3',docs_url=None,redoc_url=None)
bearer=HTTPBearer()
@lru_cache
def catalog():return Catalog(os.environ['H3_DATABASE_URL'])
@lru_cache
def jwks():
    url=os.environ.get('JWKS_URL','')
    if not url.startswith('https://'):raise HTTPException(503,'Identity provider not configured')
    return jwt.PyJWKClient(url)
def admin(token:HTTPAuthorizationCredentials=Depends(bearer)):
    if not os.environ.get('JWT_ISSUER') or not os.environ.get('JWT_AUDIENCE'):raise HTTPException(503,'Identity provider not configured')
    try:
        claims=jwt.decode(token.credentials,jwks().get_signing_key_from_jwt(token.credentials).key,algorithms=['RS256'],
            audience=os.environ['JWT_AUDIENCE'],issuer=os.environ['JWT_ISSUER'],options={'require':['iss','aud','exp','sub']})
    except jwt.PyJWKClientConnectionError:raise HTTPException(503,'Identity provider unavailable') from None
    except jwt.PyJWTError:raise HTTPException(401,'Invalid token') from None
    roles=claims.get(os.environ.get('JWT_ROLES_CLAIM','roles'),[])
    if isinstance(roles,str):roles=roles.split()
    if 'maatitrace_ml_admin' not in roles:raise HTTPException(403,'ML admin role required')
    return claims['sub']
@app.get('/healthz')
def health():return {'status':'alive'}
@app.get('/readyz')
def ready():
    try:
        with catalog().engine.connect() as c:c.execute(sa.select(datasets).limit(1))
    except Exception:raise HTTPException(503,'Catalog unavailable') from None
    return {'status':'ready'}
@app.post('/admin/h3/runs',status_code=202)
def submit(job:Job,actor=Depends(admin)):
    try:return {'run_id':catalog().submit(job,os.environ['MAATI_BUILD_ID'],actor)}
    except ValueError as exc:raise HTTPException(422,str(exc)) from None
@app.get('/admin/h3/runs')
def list_runs(limit:int=Query(50,ge=1,le=200),actor=Depends(admin)):
    with catalog().engine.connect() as c:return [dict(r) for r in c.execute(sa.select(runs).order_by(runs.c.created.desc()).limit(limit)).mappings()]
@app.get('/admin/h3/runs/{ident}')
def detail(ident:str,actor=Depends(admin)):
    with catalog().engine.connect() as c:
        row=c.execute(sa.select(runs).where(runs.c.id==ident)).mappings().first()
        if not row:raise HTTPException(404,'Run not found')
        history=[dict(e) for e in c.execute(sa.select(events).where(events.c.run_id==ident).order_by(events.c.created.desc()).limit(200)).mappings()]
        return {'run':dict(row),'events':history}
@app.post('/admin/h3/runs/{ident}/cancel')
def cancel(ident:str,actor=Depends(admin)):
    if not catalog().cancel(ident,actor):raise HTTPException(409,'Run is not cancellable')
    return {'state':'cancelled'}
@app.post('/admin/h3/runs/{ident}/retry')
def retry(ident:str,actor=Depends(admin)):
    if not catalog().retry(ident,actor):raise HTTPException(409,'Run is not retryable')
    return {'state':'pending'}
@app.get('/admin/h3/coverage')
def coverage(actor=Depends(admin)):return {'planned_job_states':catalog().coverage()}
@app.get('/admin/h3/datasets')
def list_datasets(limit:int=Query(100,ge=1,le=200),actor=Depends(admin)):
    with catalog().engine.connect() as c:return [dict(r) for r in c.execute(sa.select(datasets).order_by(datasets.c.key).limit(limit)).mappings()]
@app.get('/admin/h3/snapshots/{ident}/observations')
def observations(ident:str,h3_index:str,actor=Depends(admin)):
    try:
        import h3
        if not h3.is_valid_cell(h3_index) or h3.get_resolution(h3_index)!=12:raise ValueError('RESOLUTION_12_CELL_REQUIRED')
        table=query(catalog(),Store(os.environ['H3_STORE_URI']),ident,[h3_index],limit=1000)
        return {'snapshot':ident,'observations':table.to_pylist()}
    except ValueError as exc:raise HTTPException(422,str(exc)) from None


