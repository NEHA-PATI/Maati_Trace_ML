import os
from functools import lru_cache
from uuid import UUID
import jwt
from fastapi import FastAPI,Depends,HTTPException,Query
from fastapi.security import HTTPBearer,HTTPAuthorizationCredentials
from pydantic import BaseModel,ConfigDict
from .contracts import Job
from .control import connect,submit,cancel,event

app=FastAPI(title="MaatiTrace Phase 3",docs_url=None,redoc_url=None)
bearer=HTTPBearer()

@lru_cache
def jwks():
    url=os.environ.get("JWKS_URL","")
    if not url.startswith("https://"):
        raise HTTPException(503,"Identity provider not configured")
    return jwt.PyJWKClient(url)

def admin(token:HTTPAuthorizationCredentials=Depends(bearer)):
    if not os.environ.get("JWT_ISSUER") or not os.environ.get("JWT_AUDIENCE"):
        raise HTTPException(503,"Identity provider not configured")
    try:
        claims=jwt.decode(token.credentials,jwks().get_signing_key_from_jwt(token.credentials).key,
            algorithms=["RS256"],audience=os.environ["JWT_AUDIENCE"],issuer=os.environ["JWT_ISSUER"],
            options={"require":["iss","aud","exp","sub"]})
    except jwt.PyJWKClientConnectionError:
        raise HTTPException(503,"Identity provider unavailable") from None
    except jwt.PyJWTError:
        raise HTTPException(401,"Invalid token") from None
    roles=claims.get(os.environ.get("JWT_ROLES_CLAIM","roles"),[])
    if isinstance(roles,str):
        roles=roles.split()
    if "maatitrace_ml_admin" not in roles:
        raise HTTPException(403,"ML admin role required")
    return claims["sub"]

class Submission(BaseModel):
    model_config=ConfigDict(extra="forbid")
    job:Job
    manifest_name:str

@app.get("/healthz")
def health():
    return {"status":"alive"}

@app.get("/readyz")
def ready():
    try:
        with connect() as db:
            db.execute("SELECT 1 FROM ml_processing.runs LIMIT 1")
    except Exception:
        raise HTTPException(503,"Database unavailable") from None
    return {"status":"ready"}

@app.post("/admin/processing/runs",status_code=202)
def create(body:Submission,actor=Depends(admin)):
    try:
        return {"run_id":str(submit(body.job,body.manifest_name,actor))}
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from None

@app.get("/admin/processing/runs")
def runs(limit:int=Query(50,ge=1,le=200),state:str|None=None,actor=Depends(admin)):
    with connect() as db:
        return {"runs":db.execute("""SELECT id,state,attempts,actor,created_at,finished_at,error_code,result
          FROM ml_processing.runs WHERE (%s::text IS NULL OR state=%s)
          ORDER BY created_at DESC LIMIT %s""",(state,state,limit)).fetchall()}

@app.get("/admin/processing/runs/{ident}")
def detail(ident:UUID,actor=Depends(admin)):
    with connect() as db:
        row=db.execute("SELECT * FROM ml_processing.runs WHERE id=%s",(ident,)).fetchone()
        if not row:
            raise HTTPException(404,"Run not found")
        history=db.execute("SELECT * FROM ml_processing.events WHERE run_id=%s ORDER BY id DESC LIMIT 200",
            (ident,)).fetchall()
        return {"run":row,"events":history}

@app.post("/admin/processing/runs/{ident}/cancel")
def stop(ident:UUID,actor=Depends(admin)):
    if not cancel(ident,actor):
        raise HTTPException(409,"Run is not cancellable")
    return {"state":"cancelled"}

@app.post("/admin/processing/runs/{ident}/retry",status_code=202)
def retry(ident:UUID,actor=Depends(admin)):
    with connect() as db:
        row=db.execute("SELECT * FROM ml_processing.runs WHERE id=%s",(ident,)).fetchone()
    if not row or row["state"] not in {"blocked","failed","cancelled"}:
        raise HTTPException(409,"Terminal failed run required")
    try:
        new=submit(row["request"]["job"],row["request"]["manifest_name"],actor)
        with connect() as db:
            event(db,new,"retried",{"previous_run":str(ident),"actor":actor})
        return {"run_id":str(new)}
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from None

