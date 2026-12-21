"""SmartDesk local NLP-assisted service desk API."""
from datetime import datetime,timezone
from pathlib import Path
from contextlib import contextmanager,asynccontextmanager
import sqlite3, os,json
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel,Field
from typing import Literal
from knowledge import analyze
ROOT=Path(__file__).parent
DB=Path(os.getenv('SMARTDESK_DB',ROOT/'smartdesk.db'))
def now():return datetime.now(timezone.utc).isoformat(timespec='seconds')
@contextmanager
def conn():
    db=sqlite3.connect(DB,timeout=10);db.row_factory=sqlite3.Row
    try: yield db;db.commit()
    except Exception:db.rollback();raise
    finally:db.close()
def initialize():
    DB.parent.mkdir(parents=True,exist_ok=True)
    with conn() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS tickets(id INTEGER PRIMARY KEY,title TEXT NOT NULL,description TEXT NOT NULL,impact TEXT NOT NULL,analysis TEXT NOT NULL,category TEXT NOT NULL,priority TEXT NOT NULL,status TEXT NOT NULL,assignee TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,ticket_id INTEGER NOT NULL REFERENCES tickets(id),message TEXT NOT NULL,created_at TEXT NOT NULL);
        """)
        if not db.execute('SELECT 1 FROM tickets LIMIT 1').fetchone():
            for title,desc,impact in [('VPN connection times out','Remote staff cannot connect to our VPN','team'),('Printer offline','Printer queue is stuck and printing fails','individual'),('Suspicious email attachment','Potential phishing email with malicious link','individual'),('Unable to sign in','Account locked after password attempts','individual'),('Outlook not syncing','Email inbox fails to sync on desktop','individual')]:
                record(db,title,desc,impact)
def record(db,title,desc,impact):
    prediction=analyze(title+' '+desc,impact); t=now()
    row=db.execute('INSERT INTO tickets(title,description,impact,analysis,category,priority,status,assignee,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)',(title,desc,impact,json.dumps(prediction),prediction['category'],prediction['priority'],'Open','Unassigned',t,t))
    db.execute('INSERT INTO events(ticket_id,message,created_at) VALUES (?,?,?)',(row.lastrowid,'Created · local triage suggestion saved',t))
    return row.lastrowid
def get(db,id):
    r=db.execute('SELECT * FROM tickets WHERE id=?',(id,)).fetchone()
    if not r:raise HTTPException(404,'Ticket not found.')
    r=dict(r); r['analysis']=json.loads(r['analysis']); return r
@asynccontextmanager
async def lifespan(app):initialize();yield
app=FastAPI(title='SmartDesk API',description='Free local NLP support desk demo with explainable suggestions.',version='0.1.0',lifespan=lifespan)
app.mount('/static',StaticFiles(directory=ROOT/'static'),name='static')
@app.get('/',include_in_schema=False)
def home():return FileResponse(ROOT/'static/index.html')
class CreateTicket(BaseModel):
    title:str=Field(min_length=4,max_length=120)
    description:str=Field(min_length=8,max_length=2000)
    impact:Literal['individual','team','organization']='individual'
class UpdateTicket(BaseModel):
    status:Literal['Open','In progress','Resolved']|None=None
    assignee:Literal['Unassigned','Alex Chen','Morgan Lee','Sam Rivera']|None=None
    priority:Literal['Normal','High','Critical']|None=None
    category:Literal['Access','Network','Hardware','Software','Security','General']|None=None
    note:str|None=Field(default=None,max_length=1000)
@app.post('/api/triage')
def triage(payload:CreateTicket):return analyze(payload.title+' '+payload.description,payload.impact)
@app.get('/api/tickets')
def list_tickets():
    with conn() as db:
        return [{k:v for k,v in dict(r).items() if k not in ['analysis','description']} for r in db.execute('SELECT * FROM tickets ORDER BY id DESC LIMIT 200')]
@app.post('/api/tickets',status_code=201)
def create_ticket(payload:CreateTicket):
    with conn() as db:return get(db,record(db,payload.title,payload.description,payload.impact))
@app.get('/api/tickets/{id}')
def detail(id:int):
    with conn() as db:return {**get(db,id),'events':[dict(r) for r in db.execute('SELECT * FROM events WHERE ticket_id=? ORDER BY id DESC',(id,))]}
@app.patch('/api/tickets/{id}')
def update(id:int,payload:UpdateTicket):
    with conn() as db:
        db.execute('BEGIN IMMEDIATE')
        current=get(db,id); fields=payload.model_dump(exclude_none=True);note=fields.pop('note',None)
        allowed={'status','assignee','priority','category'}; changes=[]
        for k,v in fields.items():
            assert k in allowed
            if current[k]!=v:
                db.execute(f'UPDATE tickets SET {k}=? WHERE id=?',(v,id))
                changes.append(f'{k}: {current[k]} → {v}')
        if note and note.strip(): changes.append('Note: '+note.strip())
        if changes:
            t=now();db.execute('UPDATE tickets SET updated_at=? WHERE id=?',(t,id));db.execute('INSERT INTO events(ticket_id,message,created_at) VALUES (?,?,?)',(id,'; '.join(changes),t))
        return get(db,id)
