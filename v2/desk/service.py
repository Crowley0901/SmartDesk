"""Incident lifecycle, UTC SLA clocks, optimistic concurrency and event history."""
from contextlib import contextmanager
from datetime import datetime,timedelta,timezone
from pathlib import Path
import csv
import io
import hashlib
import json
import sqlite3
import re
from . import escalation, auth, policies, knowledge

POLICY=policies.DEFAULT
CATEGORIES=("Access","Network","Hardware","Software","Security","General")
STATUSES=("Open","Acknowledged","In progress","Resolved","Closed")
EXPORT_LIMIT=5000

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
            old_columns={r["name"] for r in db.execute("PRAGMA table_info(tickets)")}
            if old_columns and "team" not in old_columns:
                raise RuntimeError("Legacy unauthenticated database; use a new database path. Existing data was not changed.")
            db.executescript(auth.SCHEMA)
            db.executescript("""
            CREATE TABLE IF NOT EXISTS tickets (
              id INTEGER PRIMARY KEY, client_ref TEXT NOT NULL, request_sha TEXT NOT NULL,
              team TEXT NOT NULL REFERENCES teams(name), created_by TEXT NOT NULL REFERENCES accounts(username),
              title TEXT NOT NULL, description TEXT NOT NULL, impact TEXT NOT NULL,
              suggested TEXT NOT NULL, category TEXT NOT NULL, priority TEXT NOT NULL,
              sla_priority TEXT NOT NULL, status TEXT NOT NULL, assignee TEXT REFERENCES accounts(username),
              created_at TEXT NOT NULL, updated_at TEXT NOT NULL, version INTEGER NOT NULL,
              response_due TEXT NOT NULL, resolution_due TEXT NOT NULL,
              acknowledged_at TEXT, resolved_at TEXT, closed_at TEXT, UNIQUE(team,client_ref)
            );
            CREATE TABLE IF NOT EXISTS events(
              id INTEGER PRIMARY KEY,ticket_id INTEGER NOT NULL REFERENCES tickets(id),
              action TEXT NOT NULL, actor TEXT NOT NULL, note TEXT NOT NULL,
              before_state TEXT, after_state TEXT NOT NULL, occurred_at TEXT NOT NULL,
              version INTEGER NOT NULL, UNIQUE(ticket_id,version)
            );
            CREATE INDEX IF NOT EXISTS tickets_status_due ON tickets(status,resolution_due);
            CREATE INDEX IF NOT EXISTS tickets_team_id ON tickets(team,id DESC);
            """)
            db.executescript(escalation.SCHEMA)
            from . import administration
            db.executescript(administration.SCHEMA)
            db.executescript(policies.SCHEMA)
            db.executescript(knowledge.SCHEMA)
            db.execute("BEGIN IMMEDIATE")
            if "sla_policy_revision" not in {r["name"] for r in db.execute("PRAGMA table_info(tickets)")}:
                db.execute("ALTER TABLE tickets ADD COLUMN sla_policy_revision INTEGER NOT NULL DEFAULT 0")
            knowledge.seed(db,stamp(self.clock()))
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
        return {key:row[key] for key in ("status","category","priority","assignee","acknowledged_at","resolved_at","closed_at","version","sla_policy_revision","response_due","resolution_due")}
    def event(self,db,row,action,actor,note,before=None):
        db.execute("INSERT INTO events(ticket_id,action,actor,note,before_state,after_state,occurred_at,version) VALUES(?,?,?,?,?,?,?,?)",
            (row["id"],action,actor,note,canonical(self.snapshot(before)) if before else None,canonical(self.snapshot(row)),row["updated_at"],row["version"]))
    def create(self,request,token):
        from .triage import suggest
        payload=request.model_dump()
        now=self.clock();t=stamp(now)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            user=auth.require(db,token,("admin","agent"))
            team=payload.pop("team") or user["team"]
            auth.scope(user,team)
            if not db.execute("SELECT 1 FROM teams WHERE name=?",(team,)).fetchone():
                raise Problem(404,"Team not found.")
            sha=hashlib.sha256(canonical({**payload,"team":team}).encode()).hexdigest()
            existing=db.execute("SELECT * FROM tickets WHERE team=? AND client_ref=?",(team,payload["client_ref"])).fetchone()
            if existing:
                if existing["request_sha"]!=sha:raise Problem(409,"Reference already used for another request.")
                return self.public(dict(existing),now),False
            prediction=suggest(payload["title"],payload["description"],payload["impact"],knowledge.published_corpus(db))
            priority=prediction["priority"]
            revision, durations = policies.get(db, team)
            response,resolution = durations[priority]
            cursor=db.execute("""INSERT INTO tickets(client_ref,request_sha,team,created_by,title,description,impact,suggested,category,priority,sla_priority,status,created_at,updated_at,version,response_due,resolution_due,sla_policy_revision) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
              (payload["client_ref"],sha,team,user["username"],payload["title"],payload["description"],payload["impact"],canonical(prediction),prediction["category"],priority,priority,"Open",t,t,1,stamp(now+timedelta(minutes=response)),stamp(now+timedelta(minutes=resolution)),revision))
            row=self.get(db,cursor.lastrowid)
            self.event(db,row,"created",user["username"],"Initial local triage suggestion")
            return self.public(row,now),True
    def detail(self,ident,token):
        with self.connect() as db:
            db.execute("BEGIN")
            user=auth.require(db,token)
            row=self.get(db,ident)
            auth.scope(user,row["team"])
            events=[]
            for r in db.execute("SELECT * FROM events WHERE ticket_id=? ORDER BY version",(ident,)):
                d=dict(r)
                for key in ("before_state","after_state"):
                    if d[key]:d[key]=json.loads(d[key])
                events.append(d)
            return {**self.public(row,self.clock()),"events":events,"knowledge_links":knowledge.linked(db,ident)}
    def link_knowledge(self,ident,request,token):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            user=auth.require(db,token,("admin","agent"))
            row=self.get(db,ident)
            auth.scope(user,row["team"])
            if row["version"]!=request.expected_version:
                raise Problem(409,"Stale ticket version; refresh before linking.")
            if row["status"]=="Closed":raise Problem(409,"Closed incidents are immutable.")
            knowledge.validate_link(db,ident,request.article_id,request.article_revision)
            now=self.clock();t=stamp(now)
            if date(row["updated_at"])>now:raise Problem(409,"System clock moved backwards.")
            version=row["version"]+1
            db.execute("UPDATE tickets SET version=?,updated_at=? WHERE id=?",(version,t,ident))
            updated=self.get(db,ident)
            self.event(db,updated,"knowledge_linked",user["username"],
                       f"{request.article_id} revision {request.article_revision}: {request.note}",row)
            db.execute("""INSERT INTO incident_knowledge(ticket_id,article_id,article_revision,ticket_version,actor,note,linked_at)
                VALUES(?,?,?,?,?,?,?)""",(ident,request.article_id,request.article_revision,version,user["username"],request.note,t))
            escalation.detect(db,updated,now,stamp)
            return {**self.public(updated,now),"knowledge_links":knowledge.linked(db,ident)}
    def change(self,ident,request,token):
        p=request.model_dump()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            user=auth.require(db,token,("admin","agent"))
            row=self.get(db,ident)
            auth.scope(user,row["team"])
            if row["version"]!=p["expected_version"]:raise Problem(409,"Stale ticket version; refresh before retrying.")
            if row["status"]=="Closed":raise Problem(409,"Closed incidents are immutable; create a linked follow-up externally.")
            action=p["action"];actor=user["username"];note=p["note"]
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
                candidate=db.execute("SELECT username FROM accounts WHERE username=? AND active=1 AND role IN ('admin','agent') AND (team=? OR role='admin')",(p["assignee"],row["team"])).fetchone()
                if not candidate:raise Problem(422,"Select an active agent assigned to this team.")
                if row["assignee"]==p["assignee"]:raise Problem(409,"Incident already assigned to that agent.")
                changes={"assignee":p["assignee"]}
            elif action=="classify":
                if not note:raise Problem(422,"Classification requires a reason.")
                for key in ("category","priority"):
                    if p[key] is not None and p[key]!=row[key]:changes[key]=p[key]
                if not changes:raise Problem(422,"Select a different category or priority.")
                # Baseline SLA is immutable; increasing urgency can tighten, never extend.
                if "priority" in changes:
                    _, durations=policies.get(db,row["team"],row["sla_policy_revision"])
                    response,resolution=durations[changes["priority"]]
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
                candidate=db.execute("SELECT 1 FROM accounts WHERE username=? AND active=1 AND role IN ('admin','agent') AND (team=? OR role='admin')",(row["assignee"],row["team"])).fetchone()
                if not candidate:
                    changes.update(status="Acknowledged",assignee=actor)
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
    def queue(self,token,status=None):
        with self.connect() as db:
            db.execute("BEGIN")
            user=auth.require(db,token)
            clauses=[];params=[]
            if user["role"]!="admin":clauses.append("team=?");params.append(user["team"])
            if status:clauses.append("status=?");params.append(status)
            rows=[dict(r) for r in db.execute("SELECT * FROM tickets"+(" WHERE "+" AND ".join(clauses) if clauses else "")+" ORDER BY id DESC",params)]
        now=self.clock()
        out=[self.public(row,now) for row in rows]
        def rank(r):
            active=r["status"] not in ("Resolved","Closed")
            breached=any(v["state"]=="breached" and not v["completed_at"] for v in r["sla"].values())
            return (not active,not breached,POLICY[r["priority"]][0],r["resolution_due"],r["id"])
        return sorted(out,key=rank)
    def queue_scope(self, db, token, status, priority, team, search):
        """Shared filter and authorization logic for the queue and CSV snapshot."""
        user = auth.require(db, token)
        if team:
            auth.scope(user, team)
        clauses, params = [], []
        for key, value in (("team", team if user["role"] == "admin" else user["team"]),
                           ("status", status), ("priority", priority)):
            if value:
                clauses.append(key+"=?")
                params.append(value)
        if search and search.strip():
            query = search.strip()
            # Unicode case folding handles Spanish text; instr treats % and _ literally.
            db.create_function("fold_text", 1, lambda value: value.casefold(), deterministic=True)
            match = re.fullmatch(r"(?:inc-)?([0-9]{1,19})", query, flags=re.ASCII|re.IGNORECASE)
            ident = int(match.group(1)) if match else 0
            ident = ident if 1 <= ident <= 2**63-1 else 0
            clauses.append("(instr(fold_text(title),?)>0 OR instr(fold_text(description),?)>0 OR id=?)")
            params.extend((query.casefold(), query.casefold(), ident))
        where = " WHERE "+" AND ".join(clauses) if clauses else ""
        return where, params

    def queue_page(self, token, *, status=None, priority=None, team=None, search=None, limit=20, offset=0):
        """Stable ranked page within one authorized SQLite read snapshot."""
        if not 1 <= limit <= 100 or not 0 <= offset <= 1000000:
            raise Problem(422, "Invalid queue page.")
        now = self.clock()
        with self.connect() as db:
            db.execute("BEGIN")
            where, params = self.queue_scope(db, token, status, priority, team, search)
            total = db.execute("SELECT COUNT(*) FROM tickets"+where, params).fetchone()[0]
            rows = db.execute("SELECT * FROM tickets"+where+"""
                ORDER BY (status IN ('Resolved','Closed')),
                  NOT ((acknowledged_at IS NULL AND response_due<?)
                    OR (resolved_at IS NULL AND resolution_due<?)),
                  CASE priority WHEN 'Critical' THEN 0 WHEN 'High' THEN 1 ELSE 2 END,
                  resolution_due, id
                LIMIT ? OFFSET ?""", (*params, stamp(now), stamp(now), limit, offset)).fetchall()
            items = [self.public(row, now) for row in rows]
        return {"items":items,"total":total,"limit":limit,"offset":offset,
                "has_next":offset+len(items)<total,"has_previous":offset>0}

    def queue_export(self, token, *, status=None, priority=None, team=None, search=None):
        """Bounded incident/SLA metadata from one authorized read snapshot."""
        with self.connect() as db:
            db.execute("BEGIN")
            where, params = self.queue_scope(db, token, status, priority, team, search)
            now=self.clock()
            total=db.execute("SELECT COUNT(*) FROM tickets"+where,params).fetchone()[0]
            if total>EXPORT_LIMIT:raise Problem(413,f"Export exceeds {EXPORT_LIMIT:,} incidents. Narrow the filters and retry.")
            fields=("id","team","category","priority","sla_priority","status","sla_policy_revision","version",
                    "created_at","updated_at","response_due","acknowledged_at","resolution_due","resolved_at","closed_at")
            rows=db.execute("SELECT "+",".join(fields)+" FROM tickets"+where+" ORDER BY id",params).fetchall()
            out=io.StringIO(newline="")
            writer=csv.writer(out,lineterminator="\r\n")
            writer.writerow((*fields,"response_state","response_overdue_seconds","resolution_state","resolution_overdue_seconds","snapshot_utc"))
            def safe(value):
                if isinstance(value,str) and (value.lstrip().startswith(("=","+","-","@")) or value.startswith(("\t","\r","\n"))):
                    return "'"+value
                return value
            for row in rows:
                state=sla(row,now)
                writer.writerow([safe(row[k]) for k in fields]+[state["response"]["state"],state["response"]["overdue_seconds"],
                    state["resolution"]["state"],state["resolution"]["overdue_seconds"],stamp(now)])
            return out.getvalue()

    def metrics(self,token):
        rows=self.queue(token)
        return {"total":len(rows),"active":sum(r["status"] not in ("Resolved","Closed") for r in rows),
                "response_breached":sum(r["sla"]["response"]["state"]=="breached" for r in rows),
                "resolution_breached":sum(r["sla"]["resolution"]["state"]=="breached" for r in rows),
                "escalation_queue":[{"id":r["id"],"title":r["title"],"priority":r["priority"],
                  "breached":[k for k,v in r["sla"].items() if v["state"]=="breached" and not v["completed_at"]]}
                  for r in rows if r["status"] not in ("Resolved","Closed") and any(v["state"]=="breached" and not v["completed_at"] for v in r["sla"].values())]}

    def metrics_summary(self, token):
        now = stamp(self.clock())
        with self.connect() as db:
            db.execute("BEGIN")
            user = auth.require(db, token)
            where, args = ("", ()) if user["role"] == "admin" else (" WHERE team=?", (user["team"],))
            row = db.execute("""SELECT COUNT(*) AS total,
                COUNT(CASE WHEN status NOT IN ('Resolved','Closed') THEN 1 END) AS active,
                COUNT(CASE WHEN COALESCE(acknowledged_at,?)>response_due THEN 1 END) AS response_breached,
                COUNT(CASE WHEN COALESCE(resolved_at,?)>resolution_due THEN 1 END) AS resolution_breached
                FROM tickets"""+where, (now, now, *args)).fetchone()
            return dict(row)

    def scan_escalations(self,token):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            auth.require(db,token,("admin",))
            now=self.clock()
            rows=db.execute("SELECT * FROM tickets ORDER BY id").fetchall()
            created=sum(escalation.detect(db,row,now,stamp) for row in rows)
            return {"scanned":len(rows),"created":created,"checked_at":stamp(now)}

    def deliver_escalations(self,token,limit=100):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            auth.require(db,token,("admin",))
            now=self.clock()
            count=escalation.deliver(db,now,stamp,limit)
            return {"delivered":count,"delivered_at":stamp(now)}

    def escalation_inbox(self,token,limit=100,before=None):
        with self.connect() as db:
            db.execute("BEGIN")
            user=auth.require(db,token)
            return escalation.list_items(db,limit,before,None if user["role"]=="admin" else user["team"])

    def read_escalation(self,ident,token):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            user=auth.require(db,token,("admin","agent"))
            now=self.clock()
            row=db.execute("SELECT e.*,t.team FROM escalations e JOIN tickets t ON t.id=e.ticket_id WHERE e.id=?",(ident,)).fetchone()
            if row is None:
                raise Problem(404,"Escalation not found.")
            auth.scope(user,row["team"])
            if row["delivered_at"] is None:
                raise Problem(409,"Escalation has not been delivered.")
            if row["read_at"] is None:
                if now < date(row["delivered_at"]):
                    raise Problem(409,"System clock moved backwards.")
                db.execute("UPDATE escalations SET read_at=?,read_by=? WHERE id=?",(stamp(now),user["username"],ident))
            return escalation.display(db.execute("SELECT * FROM escalations WHERE id=?",(ident,)).fetchone())
