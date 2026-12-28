"""Authentication, role isolation and verified audit identities."""
import sqlite3
import tempfile
import time
import unittest
from datetime import datetime,timedelta,timezone
from pathlib import Path
from fastapi.testclient import TestClient

from desk import auth
from desk.api import create_app
from desk.service import Desk
from support import HEADERS,PASSWORD,setup_accounts,session_client

class AuthTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"desk.db"
        self.now=datetime(2026,12,28,10,tzinfo=timezone.utc)
        self.app=create_app(self.path,lambda:self.now,testing=True)
        self.lifespan=TestClient(self.app);self.lifespan.__enter__();self.addCleanup(self.lifespan.__exit__,None,None,None)
        self.desk=self.app.state.desk
        setup_accounts(self.desk)
        self.admin=session_client(self.app,"alex",self)
        self.agent=session_client(self.app,"morgan",self)
        self.other=session_client(self.app,"sam",self)
        self.viewer=session_client(self.app,"viewer",self)

    def create(self,client,team=None,ref="reference-0001"):
        body={"client_ref":ref,"title":"VPN timeout","description":"Remote staff cannot connect to the VPN","impact":"team"}
        if team:body["team"]=team
        return client.post("/api/tickets",json=body)

    def action(self,client,ticket,version,action,**extra):
        return client.post(f"/api/tickets/{ticket}/actions",json={"expected_version":version,"action":action,**extra})

    def test_anonymous_and_mutation_header(self):
        with TestClient(self.app) as c:
            self.assertEqual(c.get("/api/tickets").status_code,401)
            self.assertEqual(c.get("/api/metrics").status_code,401)
            self.assertEqual(c.get("/api/escalations").status_code,401)
            self.assertEqual(c.post("/api/auth/login",json={"username":"alex","password":PASSWORD}).status_code,403)
            self.assertEqual(c.post("/api/auth/login",headers={**HEADERS,"Origin":"https://evil.example"},json={"username":"alex","password":PASSWORD}).status_code,403)
            self.assertEqual(c.get("/api/health",headers={"Host":"evil.example"}).status_code,400)

    def test_login_cookie_and_revoked_logout(self):
        with TestClient(self.app,headers=HEADERS) as c:
            self.assertEqual(c.post("/api/auth/login",json={"username":"alex","password":"wrong"}).status_code,401)
            r=c.post("/api/auth/login",json={"username":"alex","password":PASSWORD})
            self.assertEqual(r.status_code,200)
            self.assertIn("HttpOnly",r.headers["set-cookie"])
            self.assertIn("SameSite=strict",r.headers["set-cookie"])
            token=c.cookies.get(auth.COOKIE)
            with self.desk.connect() as db:
                self.assertIsNotNone(db.execute("SELECT 1 FROM sessions WHERE token_hash=?",(auth.digest(token),)).fetchone())
                self.assertIsNone(db.execute("SELECT 1 FROM sessions WHERE token_hash=?",(token,)).fetchone())
                self.assertNotIn(PASSWORD,db.execute("SELECT password_hash FROM accounts WHERE username='alex'").fetchone()[0])
            self.assertEqual(c.post("/api/auth/logout").status_code,200)
            c.cookies.set(auth.COOKIE,token)
            self.assertEqual(c.get("/api/me").status_code,401)

    def test_expired_or_disabled_account(self):
        with self.desk.connect() as db:
            db.execute("UPDATE sessions SET expires_at=0 WHERE username='morgan'")
            db.execute("UPDATE accounts SET active=0 WHERE username='sam'")
        self.assertEqual(self.agent.get("/api/tickets").status_code,401)
        self.assertEqual(self.other.get("/api/tickets").status_code,401)

    def test_login_throttle_persists(self):
        with self.desk.connect() as db:db.execute("INSERT INTO login_limits VALUES(?,?,20)",("testclient",int(time.time())))
        with TestClient(self.app,headers=HEADERS) as c:
            self.assertEqual(c.post("/api/auth/login",json={"username":"alex","password":PASSWORD}).status_code,429)

    def test_team_isolation_across_queue_detail_metrics_and_actions(self):
        a=self.create(self.agent).json()["id"]
        b=self.create(self.other).json()["id"]
        self.assertNotEqual(a,b)
        self.assertEqual([t["id"] for t in self.agent.get("/api/tickets").json()],[a])
        self.assertEqual(self.agent.get("/api/metrics").json()["total"],1)
        self.assertEqual(self.admin.get("/api/metrics").json()["total"],2)
        self.assertEqual(self.agent.get(f"/api/tickets/{b}").status_code,404)
        self.assertEqual(self.action(self.agent,b,1,"acknowledge").status_code,404)
        self.assertEqual(self.create(self.agent,team="network",ref="reference-other").status_code,404)
        self.assertEqual(self.agent.get("/api/teams/network/agents").status_code,404)

    def test_viewer_is_read_only(self):
        t=self.create(self.agent).json()["id"]
        self.assertEqual(self.viewer.get(f"/api/tickets/{t}").status_code,200)
        self.assertEqual(self.create(self.viewer).status_code,403)
        self.assertEqual(self.action(self.viewer,t,1,"acknowledge").status_code,403)
        self.assertEqual(self.viewer.post("/api/escalations/scan").status_code,403)

    def test_identity_is_never_client_supplied(self):
        t=self.create(self.agent).json()["id"]
        self.assertEqual(self.action(self.agent,t,1,"acknowledge",actor="alex").status_code,422)
        self.assertEqual(self.action(self.agent,t,1,"acknowledge").json()["assignee"],"morgan")
        history=self.admin.get(f"/api/tickets/{t}").json()["events"]
        self.assertEqual([e["actor"] for e in history],["morgan","morgan"])
        self.assertEqual(self.action(self.agent,t,2,"assign",assignee="sam").status_code,422)
        self.assertEqual(self.action(self.agent,t,2,"assign",assignee="viewer").status_code,422)

    def test_escalation_scope_and_global_admin_delivery(self):
        a=self.create(self.agent).json()["id"]
        b=self.create(self.other).json()["id"]
        self.now+=timedelta(hours=10)
        self.assertEqual(self.agent.post("/api/escalations/scan").status_code,403)
        self.assertEqual(self.admin.post("/api/escalations/scan").json()["created"],4)
        self.assertEqual(self.admin.post("/api/escalations/deliver").json()["delivered"],4)
        self.assertEqual({x["ticket_id"] for x in self.agent.get("/api/escalations").json()},{a})
        foreign=next(x["id"] for x in self.admin.get("/api/escalations").json() if x["ticket_id"]==b)
        own=self.agent.get("/api/escalations").json()[0]["id"]
        self.assertEqual(self.agent.post(f"/api/escalations/{foreign}/read").status_code,404)
        self.assertEqual(self.viewer.post(f"/api/escalations/{own}/read").status_code,403)
        self.assertEqual(self.agent.post(f"/api/escalations/{own}/read").json()["read_by"],"morgan")

    def test_legacy_database_is_not_overwritten(self):
        legacy=self.path.parent/"legacy.db"
        with sqlite3.connect(legacy) as db:
            db.execute("CREATE TABLE tickets(id INTEGER PRIMARY KEY,title TEXT)")
            db.execute("INSERT INTO tickets VALUES(1,'Legacy incident')")
        with self.assertRaises(RuntimeError):Desk(legacy)
        with sqlite3.connect(legacy) as db:
            self.assertEqual(db.execute("SELECT title FROM tickets").fetchone()[0],"Legacy incident")
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='accounts'").fetchone())

    def test_paginated_queue_scope_and_filtered_counts(self):
        a=self.create(self.agent).json()["id"];b=self.create(self.other).json()["id"]
        for client in (self.agent,self.viewer):
            page=client.get("/api/queue",params={"search":"VPN","limit":1}).json()
            self.assertEqual((page["total"],[r["id"] for r in page["items"]]),(1,[a]))
            self.assertEqual(client.get("/api/queue",params={"search":f"INC-{b:04d}"}).json()["total"],0)
            self.assertEqual(client.get("/api/queue",params={"team":"network"}).status_code,404)
            self.assertEqual(client.get("/api/metrics/summary").json()["total"],1)
        self.assertEqual(self.admin.get("/api/queue",params={"team":"network"}).json()["total"],1)
        self.assertEqual(self.admin.get("/api/metrics/summary").json()["total"],2)
        with TestClient(self.app) as client:
            self.assertEqual(client.get("/api/queue").status_code,401)
            self.assertEqual(client.get("/api/metrics/summary").status_code,401)

if __name__=="__main__":unittest.main()
