"""Incident lifecycle, UTC SLA clocks, optimistic concurrency and event history."""
from contextlib import contextmanager
from datetime import datetime,timedelta,timezone
from pathlib import Path
import hashlib
import json
import sqlite3
from . import escalation

POLICY={"Critical":(15,240),"High":(60,480),"Normal":(240,1440)}
AGENTS=("Alex Chen","Morgan Lee","Sam Rivera")
CATEGORIES=("Access","Network","Hardware","Software","Security","General")
STATUSES=("Open","Acknowledged","In progress","Resolved","Closed")

class Problem(Exception):
    def __init__(self,code,message):
        super().__init__(message);self.code=code

def utc_now():
    return datetime.now(timezone.utc)

def stamp(value):
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")

def date(value):
    return datetime.fromisoformat(value)

def canonical(data):
    return json.dumps(data,sort_keys=True,separators=(",",":"),ensure_ascii=False)

def sla(ticket,now):
    def metric(deadline,actual):
        due=date(deadline);end=date(actual) if actual else now
        state="breached" if end>due else ("met" if actual else "pending")
        return {"due_at":deadline,"completed_at":actual,"state":state,
                "overdue_seconds":max(0,int((end-due).total_seconds()))}
    return {"response":metric(ticket["response_due"],ticket["acknowledged_at"]),
            "resolution":metric(ticket["resolution_due"],ticket["resolved_at"])}

class Desk:
    def __init__(self,path,clock=utc_now):
        self.path=Path(path);self.clock=clock
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with self.connect() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS tickets (
              id INTEGER PRIMARY KEY, client_ref TEXT NOT NULL UNIQUE, request_sha TEXT NOT NULL,
              title TEXT NOT NULL, description TEXT NOT NULL, impact TEXT NOT NULL,
              suggested TEXT NOT NULL, category TEXT NOT NULL, priority TEXT NOT NULL,
              sla_priority TEXT NOT NULL, status TEXT NOT NULL, assignee TEXT,
              created_at TEXT NOT NULL, updated_at TEXT NOT NULL, version INTEGER NOT NULL,
              response_due TEXT NOT NULL, resolution_due TEXT NOT NULL,
              acknowledged_at TEXT, resolved_at TEXT, closed_at TEXT
            );
            CREATE TABLE IF NOT EXISTS events(
              id INTEGER PRIMARY KEY,ticket_id INTEGER NOT NULL REFERENCES tickets(id),
              action TEXT NOT NULL, actor TEXT NOT NULL, note TEXT NOT NULL,
              before_state TEXT, after_state TEXT NOT NULL, occurred_at TEXT NOT NULL,
              version INTEGER NOT NULL, UNIQUE(ticket_id,version)
            );
            CREATE INDEX IF NOT EXISTS tickets_status_due ON tickets(status,resolution_due);
            """)
            db.executescript(escalation.SCHEMA)
    @contextmanager
    def connect(self):
        db=sqlite3.connect(self.path,timeout=10)
        db.row_factory=sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            yield db;db.commit()
        except Exception:
            db.rollback();raise
        finally:db.close()
    def get(self,db,ident):
        row=db.execute("SELECT * FROM tickets WHERE id=?",(ident,)).fetchone()
        if not row:raise Problem(404,"Ticket not found.")
        return dict(row)
    def public(self,row,now):
        d=dict(row);d.pop("request_sha")
        d["suggested"]=json.loads(d["suggested"])
        d["sla"]=sla(d,now)
        return d
    def snapshot(self,row):
        return {key:row[key] for key in ("status","category","priority","assignee","acknowledged_at","resolved_at","closed_at","version")}
    def event(self,db,row,action,actor,note,before=None):
        db.execute("INSERT INTO events(ticket_id,action,actor,note,before_state,after_state,occurred_at,version) VALUES(?,?,?,?,?,?,?,?)",
            (row["id"],action,actor,note,canonical(self.snapshot(before)) if before else None,canonical(self.snapshot(row)),row["updated_at"],row["version"]))
    def create(self,request):
        from .triage import suggest
        payload=request.model_dump()
        sha=hashlib.sha256(canonical(payload).encode()).hexdigest()
        prediction=suggest(payload["title"],payload["description"],payload["impact"])
        priority=prediction["priority"];response,resolution=POLICY[priority]
        now=self.clock();t=stamp(now)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing=db.execute("SELECT * FROM tickets WHERE client_ref=?",(payload["client_ref"],)).fetchone()
            if existing:
                if existing["request_sha"]!=sha:raise Problem(409,"Reference already used for another request.")
                return self.public(dict(existing),now),False
            cursor=db.execute("""INSERT INTO tickets(client_ref,request_sha,title,description,impact,suggested,category,priority,sla_priority,status,created_at,updated_at,version,response_due,resolution_due) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
              (payload["client_ref"],sha,payload["title"],payload["description"],payload["impact"],canonical(prediction),prediction["category"],priority,priority,"Open",t,t,1,stamp(now+timedelta(minutes=response)),stamp(now+timedelta(minutes=resolution))))
            row=self.get(db,cursor.lastrowid)
            self.event(db,row,"created","requester","Initial local triage suggestion")
            return self.public(row,now),True
    def detail(self,ident):
        with self.connect() as db:
            row=self.get(db,ident)
            events=[]
            for r in db.execute("SELECT * FROM events WHERE ticket_id=? ORDER BY version",(ident,)):
                d=dict(r)
                for key in ("before_state","after_state"):
                    if d[key]:d[key]=json.loads(d[key])
                events.append(d)
            return {**self.public(row,self.clock()),"events":events}
    def change(self,ident,request):
        p=request.model_dump()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row=self.get(db,ident)
            if row["version"]!=p["expected_version"]:raise Problem(409,"Stale ticket version; refresh before retrying.")
            if row["status"]=="Closed":raise Problem(409,"Closed incidents are immutable; create a linked follow-up externally.")
            action=p["action"];actor=p["actor"];note=p["note"]
            now=self.clock();t=stamp(now)
            if date(row["updated_at"])>now:raise Problem(409,"System clock moved backwards.")
            changes={}
            if action=="acknowledge":
                if row["status"]!="Open":raise Problem(409,"Only open incidents can be acknowledged.")
                changes={"status":"Acknowledged","assignee":actor,"acknowledged_at":t}
            elif action=="start":
                if row["status"]!="Acknowledged" or row["assignee"]!=actor:raise Problem(409,"Assigned agent must acknowledge first.")
                changes={"status":"In progress"}
            elif action=="assign":
                if not p["assignee"] or row["status"] not in ("Acknowledged","In progress"):raise Problem(409,"Assign an active acknowledged incident.")
                if row["assignee"]==p["assignee"]:raise Problem(409,"Incident already assigned to that agent.")
                changes={"assignee":p["assignee"]}
            elif action=="classify":
                if not note:raise Problem(422,"Classification requires a reason.")
                for key in ("category","priority"):
                    if p[key] is not None and p[key]!=row[key]:changes[key]=p[key]
                if not changes:raise Problem(422,"Select a different category or priority.")
                # Baseline SLA is immutable; increasing urgency can tighten, never extend.
                if "priority" in changes:
                    response,resolution=POLICY[changes["priority"]]
                    created=date(row["created_at"])
                    for key,duration in (("response_due",response),("resolution_due",resolution)):
                        changes[key]=min(row[key],stamp(created+timedelta(minutes=duration)))
                    if POLICY[changes["priority"]][0]<POLICY[row["sla_priority"]][0]:
                        changes["sla_priority"]=changes["priority"]
            elif action=="resolve":
                if row["status"]!="In progress" or row["assignee"]!=actor or not note:raise Problem(409,"Assigned agent must start work and enter a resolution note.")
                changes={"status":"Resolved","resolved_at":t}
            elif action=="reopen":
                if row["status"]!="Resolved" or not note:raise Problem(409,"Only resolved incidents with a reopen reason may reopen.")
                changes={"status":"In progress","resolved_at":None}
            elif action=="close":
                if row["status"]!="Resolved" or not note:raise Problem(409,"Only resolved incidents with a close note may close.")
                changes={"status":"Closed","closed_at":t}
            elif action=="note":
                if not note:raise Problem(422,"A note is required.")
            changes.update(updated_at=t,version=row["version"]+1)
            # Keys above are constrained to literal server-owned field names.
            db.execute("UPDATE tickets SET "+",".join(k+"=?" for k in changes)+" WHERE id=?",(*changes.values(),ident))
            updated=self.get(db,ident);self.event(db,updated,action,actor,note,row)
            # Detect before and after the transition so a late completion,
            # reopened incident or tightened deadline cannot erase a breach.
            escalation.detect(db,row,now,stamp)
            escalation.detect(db,updated,now,stamp)
            return self.public(updated,now)
    def queue(self,status=None):
        with self.connect() as db:
            rows=[dict(r) for r in db.execute("SELECT * FROM tickets"+(" WHERE status=?" if status else "")+" ORDER BY id DESC",(status,) if status else ())]
        now=self.clock()
        out=[self.public(row,now) for row in rows]
        def rank(r):
            active=r["status"] not in ("Resolved","Closed")
            breached=any(v["state"]=="breached" and not v["completed_at"] for v in r["sla"].values())
            return (not active,not breached,POLICY[r["priority"]][0],r["resolution_due"],r["id"])
        return sorted(out,key=rank)
    def metrics(self):
        rows=self.queue()
        return {"total":len(rows),"active":sum(r["status"] not in ("Resolved","Closed") for r in rows),
                "response_breached":sum(r["sla"]["response"]["state"]=="breached" for r in rows),
                "resolution_breached":sum(r["sla"]["resolution"]["state"]=="breached" for r in rows),
                "escalation_queue":[{"id":r["id"],"title":r["title"],"priority":r["priority"],
                  "breached":[k for k,v in r["sla"].items() if v["state"]=="breached" and not v["completed_at"]]}
                  for r in rows if r["status"] not in ("Resolved","Closed") and any(v["state"]=="breached" and not v["completed_at"] for v in r["sla"].values())]}

    def scan_escalations(self):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            now=self.clock()
            rows=db.execute("SELECT * FROM tickets ORDER BY id").fetchall()
            created=sum(escalation.detect(db,row,now,stamp) for row in rows)
            return {"scanned":len(rows),"created":created,"checked_at":stamp(now)}

    def deliver_escalations(self,limit=100):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            now=self.clock()
            count=escalation.deliver(db,now,stamp,limit)
            return {"delivered":count,"delivered_at":stamp(now)}

    def escalation_inbox(self,limit=100,before=None):
        with self.connect() as db:
            return escalation.list_items(db,limit,before)

    def read_escalation(self,ident):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            now=self.clock()
            row=db.execute("SELECT * FROM escalations WHERE id=?",(ident,)).fetchone()
            if row is None:
                raise Problem(404,"Escalation not found.")
            if row["delivered_at"] is None:
                raise Problem(409,"Escalation has not been delivered.")
            if row["read_at"] is None:
                if now < date(row["delivered_at"]):
                    raise Problem(409,"System clock moved backwards.")
                db.execute("UPDATE escalations SET read_at=? WHERE id=?",(stamp(now),ident))
            return escalation.display(db.execute("SELECT * FROM escalations WHERE id=?",(ident,)).fetchone())
