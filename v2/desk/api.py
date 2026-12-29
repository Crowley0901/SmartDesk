"""Authenticated local service-desk API."""
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
import os
import time
import secrets
from fastapi import FastAPI,Request,Response,Query,Depends,Path as ApiPath
from fastapi.responses import JSONResponse,FileResponse
from fastapi.exceptions import RequestValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel,ConfigDict,Field,StringConstraints,model_validator
from typing import Annotated
from .service import Desk,Problem,stamp
from . import auth,administration,policies,knowledge
from .triage import suggest
ROOT=Path(__file__).resolve().parents[1]
Text=Annotated[str,StringConstraints(strip_whitespace=True,min_length=4,max_length=120)]
Key=Annotated[str,StringConstraints(strip_whitespace=True,pattern=r"^[a-z][a-z0-9_.-]{2,63}$")]
class Login(BaseModel):
    model_config=ConfigDict(extra="forbid")
    username:Key
    password:Annotated[str,StringConstraints(min_length=1,max_length=128)]
Password=Annotated[str,StringConstraints(min_length=12,max_length=128)]
class TeamCreate(BaseModel):
    model_config=ConfigDict(extra="forbid")
    name:Key
class AccountCreate(BaseModel):
    model_config=ConfigDict(extra="forbid")
    username:Key
    password:Password
    role:Literal["admin","agent","viewer"]
    team:Key
class AccountState(BaseModel):
    model_config=ConfigDict(extra="forbid")
    active:bool=Field(strict=True)
Role=Literal["admin","agent","viewer"]
class Membership(BaseModel):
    model_config=ConfigDict(extra="forbid")
    role:Role
    team:Key
    expected_role:Role
    expected_team:Key
    expected_active:bool=Field(strict=True)
class Deadline(BaseModel):
    model_config=ConfigDict(extra="forbid")
    response_minutes:int=Field(strict=True,ge=1,le=43200)
    resolution_minutes:int=Field(strict=True,ge=1,le=43200)
class PolicyUpdate(BaseModel):
    model_config=ConfigDict(extra="forbid")
    expected_revision:int=Field(strict=True,ge=0,le=2**63-2)
    reason:Annotated[str,StringConstraints(strip_whitespace=True,min_length=4,max_length=300)]
    critical:Deadline
    high:Deadline
    normal:Deadline
class PasswordReset(BaseModel):
    model_config=ConfigDict(extra="forbid")
    password:Password
Category=Literal["Access","Network","Hardware","Software","Security","General"]
Priority=Literal["Critical","High","Normal"]
Status=Literal["Open","Acknowledged","In progress","Resolved","Closed"]
ArticleId=Annotated[str,StringConstraints(pattern=r"^KB-[A-Z0-9][A-Z0-9-]{1,27}$")]
class KnowledgeRevision(BaseModel):
    model_config=ConfigDict(extra="forbid")
    expected_revision:int=Field(strict=True,ge=0,le=2**63-2)
    category:Category
    title:Text
    english:Annotated[str,StringConstraints(strip_whitespace=True,min_length=4,max_length=1200)]
    spanish:Annotated[str,StringConstraints(strip_whitespace=True,min_length=4,max_length=1200)]
    guidance:Annotated[str,StringConstraints(strip_whitespace=True,min_length=8,max_length=2000)]
    state:Literal["published","archived"]="published"
    reason:Annotated[str,StringConstraints(strip_whitespace=True,min_length=4,max_length=300)]
class KnowledgeLink(BaseModel):
    model_config=ConfigDict(extra="forbid")
    expected_version:int=Field(strict=True,ge=1,le=2**63-2)
    article_id:ArticleId
    article_revision:int=Field(strict=True,ge=1,le=2**63-1)
    note:Annotated[str,StringConstraints(strip_whitespace=True,min_length=4,max_length=700)]
class Ticket(BaseModel):
    model_config=ConfigDict(extra="forbid")
    client_ref:Annotated[str,StringConstraints(pattern=r"^[A-Za-z0-9_.-]{8,80}$")]
    title:Text
    description:Annotated[str,StringConstraints(strip_whitespace=True,min_length=8,max_length=2000)]
    impact:Literal["individual","team","organization"]="individual"
    team:Key|None=None
class Action(BaseModel):
    model_config=ConfigDict(extra="forbid")
    expected_version:int=Field(strict=True,ge=1,le=2**63-1)
    action:Literal["acknowledge","start","assign","classify","resolve","reopen","close","note"]
    note:Annotated[str,StringConstraints(strip_whitespace=True,max_length=1000)]=""
    assignee:Key|None=None
    category:Category|None=None
    priority:Priority|None=None
    @model_validator(mode="after")
    def match(self):
        if self.assignee is not None and self.action!="assign":
            raise ValueError("Assignee is used with assign only.")
        if (self.category is not None or self.priority is not None) and self.action!="classify":
            raise ValueError("Category and priority require classify.")
        return self

def create_app(path=None,clock=None,*,testing=False):
    @asynccontextmanager
    async def lifespan(app):
        args=[path or os.getenv("SMARTDESK_V2_DB",str(ROOT/"smartdesk-auth.sqlite3"))]
        app.state.desk=Desk(*args,**({"clock":clock} if clock else {}))
        yield
    app=FastAPI(title="SmartDesk v2 | Service Operations",version="2.0.0a9",lifespan=lifespan)
    app.mount("/static",StaticFiles(directory=ROOT/"static"),name="static")
    @app.exception_handler(Problem)
    async def error(request:Request,exc:Problem):return JSONResponse({"detail":str(exc)},status_code=exc.code)
    app.add_middleware(TrustedHostMiddleware,allowed_hosts=["localhost","127.0.0.1"]+(["testserver"] if testing else []))
    dummy_hash=auth.hash_password(secrets.token_urlsafe(24))
    secure=os.getenv("SMARTDESK_SECURE_COOKIE","0")=="1"

    @app.middleware("http")
    async def guard(request,call_next):
        if request.method not in {"GET","HEAD","OPTIONS"}:
            if request.headers.get("X-SmartDesk-Request")!="1":
                return JSONResponse({"detail":"Mutation header required."},status_code=403)
            origin=request.headers.get("origin")
            if origin and origin!=f"{request.url.scheme}://{request.headers.get('host')}":
                return JSONResponse({"detail":"Cross-origin request denied."},status_code=403)
        response=await call_next(request)
        response.headers["X-Content-Type-Options"]="nosniff"
        response.headers["X-Frame-Options"]="DENY"
        response.headers["Referrer-Policy"]="no-referrer"
        response.headers["Cache-Control"]="no-store"
        if request.url.path=="/":
            response.headers["Content-Security-Policy"]="default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        return response

    @app.exception_handler(RequestValidationError)
    async def validation(_,exc):
        return JSONResponse({"detail":[{"loc":e["loc"],"msg":e["msg"],"type":e["type"]} for e in exc.errors()]},status_code=422)

    def session(request:Request):
        token=request.cookies.get(auth.COOKIE)
        with app.state.desk.connect() as db:auth.require(db,token)
        return token

    @app.post("/api/auth/login")
    def login(payload:Login,request:Request,response:Response):
        client=request.client.host if request.client else "unknown"
        t=int(time.time())
        with app.state.desk.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM login_limits WHERE window_start<=?",(t-300,))
            limit=db.execute("SELECT attempts FROM login_limits WHERE client=?",(client,)).fetchone()
            if limit and limit["attempts"]>=20:raise Problem(429,"Too many sign-in attempts. Try again in five minutes.")
            db.execute("INSERT INTO login_limits VALUES(?,?,1) ON CONFLICT(client) DO UPDATE SET attempts=attempts+1",(client,t))
            user=db.execute("SELECT * FROM accounts WHERE username=?",(payload.username,)).fetchone()
        valid=auth.verify_password(payload.password,user["password_hash"] if user else dummy_hash)
        if not valid or not user or not user["active"]:raise Problem(401,"Invalid username or password.")
        with app.state.desk.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current=db.execute("SELECT username,role,team,active,password_hash FROM accounts WHERE username=?",(user["username"],)).fetchone()
            if not current or not current["active"] or current["password_hash"]!=user["password_hash"]:raise Problem(401,"Invalid username or password.")
            old=request.cookies.get(auth.COOKIE)
            if old:db.execute("DELETE FROM sessions WHERE token_hash=?",(auth.digest(old),))
            token=auth.issue(db,user["username"])
            db.execute("DELETE FROM login_limits WHERE client=?",(client,))
        response.set_cookie(auth.COOKIE,token,httponly=True,secure=secure,samesite="strict",path="/",max_age=auth.SESSION_SECONDS)
        return {k:current[k] for k in ("username","role","team")}

    @app.post("/api/auth/logout")
    def logout(request:Request,response:Response):
        token=request.cookies.get(auth.COOKIE)
        if token:
            with app.state.desk.connect() as db:
                db.execute("DELETE FROM sessions WHERE token_hash=?",(auth.digest(token),))
        response.delete_cookie(auth.COOKIE,path="/",httponly=True,secure=secure,samesite="strict")
        return {"ok":True}

    @app.get("/api/me")
    def me(token=Depends(session)):
        with app.state.desk.connect() as db:return auth.require(db,token)

    @app.get("/api/teams")
    def teams(token=Depends(session)):
        with app.state.desk.connect() as db:
            user=auth.require(db,token)
            return [r["name"] for r in db.execute("SELECT name FROM teams ORDER BY name")] if user["role"]=="admin" else [user["team"]]

    @app.get("/api/teams/{team}/agents")
    def agents(team:Key,token=Depends(session)):
        with app.state.desk.connect() as db:
            user=auth.require(db,token)
            auth.scope(user,team)
            return [r["username"] for r in db.execute("SELECT username FROM accounts WHERE active=1 AND role IN ('agent','admin') AND (team=? OR role='admin') ORDER BY username",(team,))]

    @app.get("/api/admin")
    def admin_overview(before:int|None=Query(None,ge=1,le=2**63-1),token=Depends(session)):
        with app.state.desk.connect() as db:
            db.execute("BEGIN")
            auth.require(db,token,("admin",))
            return administration.overview(db,before)

    @app.post("/api/admin/teams",status_code=201)
    def admin_team(payload:TeamCreate,token=Depends(session)):
        with app.state.desk.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            user=auth.require(db,token,("admin",))
            return administration.create_team(db,payload.name,user["username"],"web")

    @app.post("/api/admin/accounts",status_code=201)
    def admin_account(payload:AccountCreate,token=Depends(session)):
        with app.state.desk.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            user=auth.require(db,token,("admin",))
            return administration.create_account(db,payload.username,payload.password,payload.role,payload.team,user["username"],"web")

    @app.post("/api/admin/accounts/{username}/state")
    def admin_state(username:Key,payload:AccountState,token=Depends(session)):
        with app.state.desk.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            user=auth.require(db,token,("admin",))
            return administration.set_active(db,username,payload.active,user["username"],"web")

    @app.post("/api/admin/accounts/{username}/membership")
    def admin_membership(username:Key,payload:Membership,token=Depends(session)):
        with app.state.desk.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            user=auth.require(db,token,("admin",))
            return administration.membership(db,username,**payload.model_dump(),actor=user["username"])

    @app.get("/api/admin/teams/{team}/sla")
    def admin_sla(team:Key,token=Depends(session)):
        with app.state.desk.connect() as db:
            db.execute("BEGIN")
            auth.require(db,token,("admin",))
            return policies.display(*policies.get(db,team))

    @app.post("/api/admin/teams/{team}/sla")
    def admin_update_sla(team:Key,payload:PolicyUpdate,token=Depends(session)):
        with app.state.desk.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            user=auth.require(db,token,("admin",))
            durations={k:(getattr(payload,k.lower()).response_minutes,getattr(payload,k.lower()).resolution_minutes) for k in policies.DEFAULT}
            return policies.update(db,team,payload.expected_revision,durations,user["username"],payload.reason)

    @app.post("/api/admin/accounts/{username}/password")
    def admin_password(username:Key,payload:PasswordReset,token=Depends(session)):
        with app.state.desk.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            user=auth.require(db,token,("admin",))
            return administration.reset_password(db,username,payload.password,user["username"],"web")

    @app.get("/",include_in_schema=False)
    def home():return FileResponse(ROOT/"static/index.html")
    @app.get("/api/health")
    def health():return {"status":"ok","environment":"local authenticated workspace"}
    @app.post("/api/triage")
    def triage(payload:Ticket,token=Depends(session)):
        with app.state.desk.connect() as db:
            db.execute("BEGIN")
            auth.require(db,token)
            return suggest(payload.title,payload.description,payload.impact,knowledge.published_corpus(db))

    @app.get("/api/kb")
    def kb_catalog(search:str|None=Query(None,max_length=120),include_archived:bool=False,
                   limit:int=Query(25,ge=1,le=100),offset:int=Query(0,ge=0,le=250),token=Depends(session)):
        with app.state.desk.connect() as db:
            db.execute("BEGIN")
            user=auth.require(db,token,("admin",) if include_archived else None)
            return knowledge.catalog(db,search,include_archived,limit,offset,include_audit=user["role"]=="admin")

    @app.get("/api/kb/{ident}/history")
    def kb_history(ident:ArticleId,before:int|None=Query(None,ge=1,le=2**63-1),
                   limit:int=Query(25,ge=1,le=100),token=Depends(session)):
        with app.state.desk.connect() as db:
            db.execute("BEGIN")
            auth.require(db,token,("admin",))
            return knowledge.history(db,ident,before,limit)

    @app.post("/api/kb/{ident}/revisions",status_code=201)
    def kb_publish(ident:ArticleId,payload:KnowledgeRevision,token=Depends(session)):
        with app.state.desk.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            user=auth.require(db,token,("admin",))
            return knowledge.publish(db,ident,payload.model_dump(),user["username"],stamp(app.state.desk.clock()))

    @app.post("/api/tickets/{ident}/knowledge",status_code=201)
    def link_knowledge(ident:Annotated[int,ApiPath(ge=1,le=2**63-1)],payload:KnowledgeLink,token=Depends(session)):
        return app.state.desk.link_knowledge(ident,payload,token)
    @app.post("/api/tickets",status_code=201)
    def new(payload:Ticket,response:Response,token=Depends(session)):
        item,created=app.state.desk.create(payload,token)
        response.status_code=201 if created else 200
        return item
    @app.get("/api/tickets")
    def queue(status:Status|None=None,token=Depends(session)):return app.state.desk.queue(token,status)
    @app.get("/api/queue")
    def queue_page(status:Status|None=None,priority:Priority|None=None,team:Key|None=None,
                   search:str|None=Query(None,max_length=120),
                   limit:int=Query(20,ge=1,le=100),offset:int=Query(0,ge=0,le=1000000),
                   token=Depends(session)):
        return app.state.desk.queue_page(token,status=status,priority=priority,team=team,
                                        search=search,limit=limit,offset=offset)
    @app.get("/api/queue/export.csv")
    def export_queue(status:Status|None=None,priority:Priority|None=None,team:Key|None=None,
                     search:str|None=Query(None,max_length=120),token=Depends(session)):
        data=app.state.desk.queue_export(token,status=status,priority=priority,team=team,search=search)
        return Response(content=data,media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition":'attachment; filename="smartdesk-sla-report.csv"'})
    @app.get("/api/metrics/summary")
    def metrics_summary(token=Depends(session)):
        return app.state.desk.metrics_summary(token)
    @app.get("/api/tickets/{ident}")
    def detail(ident:Annotated[int,ApiPath(ge=1,le=2**63-1)],token=Depends(session)):return app.state.desk.detail(ident,token)
    @app.post("/api/tickets/{ident}/actions")
    def act(ident:Annotated[int,ApiPath(ge=1,le=2**63-1)],payload:Action,token=Depends(session)):return app.state.desk.change(ident,payload,token)
    @app.get("/api/metrics")
    def metrics(token=Depends(session)):return app.state.desk.metrics(token)
    @app.get("/api/escalations")
    def escalations(limit:int=Query(100,ge=1,le=100),before:int|None=Query(None,ge=1,le=2**63-1),token=Depends(session)):
        return app.state.desk.escalation_inbox(token,limit,before)
    @app.post("/api/escalations/scan")
    def scan(token=Depends(session)):
        return app.state.desk.scan_escalations(token)
    @app.post("/api/escalations/deliver")
    def deliver(limit:int=Query(100,ge=1,le=100),token=Depends(session)):
        return app.state.desk.deliver_escalations(token,limit)
    @app.post("/api/escalations/{ident}/read")
    def read(ident:Annotated[int,ApiPath(ge=1,le=2**63-1)],token=Depends(session)):
        return app.state.desk.read_escalation(ident,token)
    return app
app=create_app()
