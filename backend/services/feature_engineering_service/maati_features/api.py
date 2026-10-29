import os
from functools import lru_cache
import jwt
from fastapi import APIRouter,FastAPI,Depends,HTTPException,Query
from fastapi.security import HTTPBearer,HTTPAuthorizationCredentials
from .contracts import Build
from .runtime import settings,submit
from .outputs import query

app=FastAPI(title='MaatiTrace original Phase 4',docs_url=None,redoc_url=None)
admin_router=APIRouter()
bearer=HTTPBearer()
@lru_cache
def environment():return settings()
@lru_cache
def jwks():
    uri=os.environ.get('JWKS_URL','')
    if not uri.startswith('https://'):raise HTTPException(503,'Identity provider not configured')
    return jwt.PyJWKClient(uri)
def admin(token:HTTPAuthorizationCredentials=Depends(bearer)):
    if not os.environ.get('JWT_ISSUER') or not os.environ.get('JWT_AUDIENCE'):raise HTTPException(503,'Identity provider not configured')
    try:
        claims=jwt.decode(token.credentials,jwks().get_signing_key_from_jwt(token.credentials).key,algorithms=['RS256'],
            audience=os.environ['JWT_AUDIENCE'],issuer=os.environ['JWT_ISSUER'],options={'require':['iss','aud','exp','sub']})
    except jwt.PyJWKClientConnectionError:raise HTTPException(503,'Identity provider unavailable') from None
    except jwt.PyJWTError:raise HTTPException(401,'Invalid token') from None
    roles=claims.get(os.environ.get('JWT_ROLES_CLAIM','roles'),[])
    if isinstance(roles,str):roles=roles.split()
    if not isinstance(roles,list) or 'maatitrace_ml_admin' not in roles:raise HTTPException(403,'ML admin role required')
    return claims['sub']
@app.exception_handler(ValueError)
async def invalid(request,exc):
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=422,content={'detail':str(exc)})
@app.get('/healthz')
def health():return {'status':'alive'}
@app.get('/readyz')
def ready():
    try:environment()[0].list(1)
    except Exception:raise HTTPException(503,'Catalog unavailable') from None
    return {'status':'ready'}
@admin_router.post('/admin/features/builds',status_code=202)
def create(build:Build,actor=Depends(admin)):
    catalog,_,_,release=environment()
    if build.release!=release:raise ValueError('RELEASE_MISMATCH')
    return {'build_id':submit(catalog,build,actor)}
@admin_router.get('/admin/features/builds')
def list_builds(limit:int=Query(50,ge=1,le=200),after:str|None=None,actor=Depends(admin)):
    return environment()[0].list(limit,after)
@admin_router.get('/admin/features/builds/{ident}')
def detail(ident:str,actor=Depends(admin)):
    c=environment()[0];return {'run':c.get(ident),'events':c.history(ident)}
@admin_router.post('/admin/features/builds/{ident}/cancel')
def cancel(ident:str,actor=Depends(admin)):
    if not environment()[0].cancel(ident,actor):raise HTTPException(409,'Build is not cancellable')
    return {'state':'cancelled'}
@admin_router.post('/admin/features/builds/{ident}/retry')
def retry(ident:str,actor=Depends(admin)):
    if not environment()[0].retry(ident,actor):raise HTTPException(409,'Build is not retryable')
    return {'state':'pending'}
@admin_router.get('/admin/features/builds/{ident}/values')
def values(ident:str,h3_index:str,feature:str|None=None,actor=Depends(admin)):
    import h3
    if not h3.is_valid_cell(h3_index) or h3.get_resolution(h3_index)!=12:raise ValueError('RES12_CELL_REQUIRED')
    c,store,_,_=environment()
    return {'build_id':ident,'rows':query(c,store,ident,h3_index,feature,limit=10000).to_pylist()}

app.include_router(admin_router)


