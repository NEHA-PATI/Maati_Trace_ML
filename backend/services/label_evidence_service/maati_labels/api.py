import os
from functools import lru_cache
from urllib.parse import urlsplit
import jwt
from fastapi import APIRouter,FastAPI,Depends,HTTPException,Query
from fastapi.security import HTTPBearer,HTTPAuthorizationCredentials
from pydantic import BaseModel,ConfigDict,Field
from .contracts import Target,Evidence,Review,Build
from .runtime import settings,ingest,submit,test_scope
from .outputs import query,audit

app=FastAPI(title='MaatiTrace Phase 5 labels and evidence',docs_url=None,redoc_url=None)
bearer=HTTPBearer()
@lru_cache
def environment():return settings()
@lru_cache
def jwks():
    uri=os.environ.get('JWKS_URL','');u=urlsplit(uri)
    local=os.environ.get('LABEL_TEST_MODE')=='1' and u.scheme=='http' and u.hostname in ('127.0.0.1','localhost','::1')
    if u.scheme!='https' and not local:raise HTTPException(503,'HTTPS identity provider required')
    return jwt.PyJWKClient(uri)
def principal(token:HTTPAuthorizationCredentials=Depends(bearer)):
    if not os.environ.get('JWT_ISSUER') or not os.environ.get('JWT_AUDIENCE'):raise HTTPException(503,'Identity provider not configured')
    try:
        claims=jwt.decode(token.credentials,jwks().get_signing_key_from_jwt(token.credentials).key,algorithms=['RS256'],audience=os.environ['JWT_AUDIENCE'],issuer=os.environ['JWT_ISSUER'],options={'require':['iss','aud','exp','sub']})
    except jwt.PyJWKClientConnectionError:raise HTTPException(503,'Identity provider unavailable') from None
    except jwt.PyJWTError:raise HTTPException(401,'Invalid token') from None
    roles=claims.get(os.environ.get('JWT_ROLES_CLAIM','roles'),[])
    if isinstance(roles,str):roles=roles.split()
    if not isinstance(roles,list):raise HTTPException(403,'Role claim invalid')
    return claims['sub'],set(roles)
def permission(role):
    def require(p=Depends(principal)):
        if role not in p[1] and 'maatitrace_ml_admin' not in p[1]:raise HTTPException(403,'Required label role missing')
        return p[0]
    return require
writer=permission('maatitrace_label_writer');reviewer=permission('maatitrace_label_reviewer');reader=permission('maatitrace_label_reader')
class StateRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')
    state:str
    reason:str=Field(min_length=10,max_length=1000)
@app.exception_handler(ValueError)
async def invalid(request,exc):
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=422,content={'detail':str(exc)})
@app.get('/healthz')
def health():return {'status':'alive'}
@app.get('/readyz')
def ready():
    try:environment()[0].list('target',1)
    except Exception:raise HTTPException(503,'Catalog unavailable') from None
    return {'status':'ready'}
@app.post('/admin/labels/targets',status_code=201)
def register_target(target:Target,actor=Depends(writer)):
    test_scope(target.test_only);return {'target_id':environment()[0].register_target(target,actor)}
@app.post('/admin/labels/targets/{ident}/state')
def target_state(ident:str,change:StateRequest,actor=Depends(reviewer)):
    environment()[0].target_state(ident,change.state,actor,change.reason);return {'state':change.state}
@app.post('/admin/labels/evidence',status_code=201)
def submit_evidence(item:Evidence,actor=Depends(writer)):
    c,_,roots,_=environment();return {'evidence_id':ingest(c,item,roots,actor)}
@app.post('/admin/labels/evidence/{ident}/reviews',status_code=201)
def review_evidence(ident:str,review:Review,actor=Depends(reviewer)):
    return {'review_id':environment()[0].review(ident,review,actor)}
@app.post('/admin/labels/builds',status_code=202)
def build_labels(build:Build,actor=Depends(writer)):
    c,s,roots,release=environment();return {'build_id':submit(c,s,build,roots,actor,release)}
@app.get('/admin/labels/records/{kind}')
def list_records(kind:str,limit:int=Query(50,ge=1,le=200),after:str|None=None,actor=Depends(reader)):
    if kind not in ('target','evidence','build'):raise ValueError('UNKNOWN_RECORD_KIND')
    return environment()[0].list(kind,limit,after)
@app.get('/admin/labels/records/{kind}/{ident}')
def detail(kind:str,ident:str,actor=Depends(reader)):
    if kind not in ('target','evidence','build'):raise ValueError('UNKNOWN_RECORD_KIND')
    c=environment()[0];return {'record':c.get(kind,ident),'events':c.history(ident)}
@app.post('/admin/labels/builds/{ident}/cancel')
def cancel(ident:str,actor=Depends(writer)):
    if not environment()[0].cancel(ident,actor):raise HTTPException(409,'Build not cancellable')
    return {'state':'cancelled'}
@app.post('/admin/labels/builds/{ident}/retry')
def retry(ident:str,actor=Depends(writer)):
    if not environment()[0].retry(ident,actor):raise HTTPException(409,'Build not retryable')
    return {'state':'pending'}
@app.get('/admin/labels/builds/{ident}/values')
def values(ident:str,h3_index:str|None=None,status:str|None=None,limit:int=Query(1000,ge=1,le=10000),actor=Depends(reader)):
    c,s,_,_=environment();return {'build_id':ident,'rows':query(c,s,ident,h3_index,status,limit).to_pylist()}
@app.get('/admin/labels/builds/{ident}/audit')
def audit_labels(ident:str,actor=Depends(reader)):
    c,s,_,_=environment();return audit(c,s,ident)

# The standalone app keeps public health probes.  The repository composition
# point imports only the authenticated administrative routes, avoiding duplicate
# health endpoints owned by the main application.
admin_router=APIRouter()
admin_router.routes=[route for route in app.routes if route.path.startswith('/admin/')]


