"""Local service-desk API; demo actors are not authenticated."""
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
import os
from fastapi import FastAPI,Request,Response,Query
from fastapi.responses import JSONResponse,FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel,ConfigDict,Field,StringConstraints,model_validator
from typing import Annotated
from .service import Desk,Problem
from .triage import suggest
ROOT=Path(__file__).resolve().parents[1]
Text=Annotated[str,StringConstraints(strip_whitespace=True,min_length=4,max_length=120)]
Agent=Literal["Alex Chen","Morgan Lee","Sam Rivera"]
Category=Literal["Access","Network","Hardware","Software","Security","General"]
Priority=Literal["Critical","High","Normal"]
Status=Literal["Open","Acknowledged","In progress","Resolved","Closed"]
class Ticket(BaseModel):
    model_config=ConfigDict(extra="forbid")
    client_ref:Annotated[str,StringConstraints(pattern=r"^[A-Za-z0-9_.-]{8,80}$")]
    title:Text
    description:Annotated[str,StringConstraints(strip_whitespace=True,min_length=8,max_length=2000)]
    impact:Literal["individual","team","organization"]="individual"
class Action(BaseModel):
    model_config=ConfigDict(extra="forbid")
    expected_version:int=Field(strict=True,ge=1)
    actor:Agent
    action:Literal["acknowledge","start","assign","classify","resolve","reopen","close","note"]
    note:Annotated[str,StringConstraints(strip_whitespace=True,max_length=1000)]=""
    assignee:Agent|None=None
    category:Category|None=None
    priority:Priority|None=None
    @model_validator(mode="after")
    def match(self):
        if self.assignee is not None and self.action!="assign":
            raise ValueError("Assignee is used with assign only.")
        if (self.category is not None or self.priority is not None) and self.action!="classify":
            raise ValueError("Category and priority require classify.")
        return self

def create_app(path=None,clock=None):
    @asynccontextmanager
    async def lifespan(app):
        args=[path or os.getenv("SMARTDESK_V2_DB",str(ROOT/"smartdesk-v2.sqlite3"))]
        app.state.desk=Desk(*args,**({"clock":clock} if clock else {}))
        yield
    app=FastAPI(title="SmartDesk v2 | Service Operations",version="2.0.0a2",lifespan=lifespan)
    app.mount("/static",StaticFiles(directory=ROOT/"static"),name="static")
    @app.exception_handler(Problem)
    async def error(request:Request,exc:Problem):return JSONResponse({"detail":str(exc)},status_code=exc.code)
    @app.get("/",include_in_schema=False)
    def home():return FileResponse(ROOT/"static/index.html")
    @app.get("/api/health")
    def health():return {"status":"ok","environment":"local demo"}
    @app.post("/api/triage")
    def triage(payload:Ticket):return suggest(payload.title,payload.description,payload.impact)
    @app.post("/api/tickets",status_code=201)
    def new(payload:Ticket,response:Response):
        item,created=app.state.desk.create(payload)
        response.status_code=201 if created else 200
        return item
    @app.get("/api/tickets")
    def queue(status:Status|None=None):return app.state.desk.queue(status)
    @app.get("/api/tickets/{ident}")
    def detail(ident:int):return app.state.desk.detail(ident)
    @app.post("/api/tickets/{ident}/actions")
    def act(ident:int,payload:Action):return app.state.desk.change(ident,payload)
    @app.get("/api/metrics")
    def metrics():return app.state.desk.metrics()
    @app.get("/api/escalations")
    def escalations(limit:int=Query(100,ge=1,le=100),before:int|None=Query(None,ge=1)):
        return app.state.desk.escalation_inbox(limit,before)
    @app.post("/api/escalations/scan")
    def scan():
        return app.state.desk.scan_escalations()
    @app.post("/api/escalations/deliver")
    def deliver(limit:int=Query(100,ge=1,le=100)):
        return app.state.desk.deliver_escalations(limit)
    @app.post("/api/escalations/{ident}/read")
    def read(ident:int):
        return app.state.desk.read_escalation(ident)
    return app
app=create_app()
