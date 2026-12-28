"""Administrative authority, transactional lifecycle and recovery."""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from desk import auth,administration
from desk.service import Desk,Problem
from desk.api import create_app
from support import HEADERS,PASSWORD,setup_accounts,session_client

NEW_PASSWORD="fictional-replacement-2026"
class AdministrationTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"desk.db"
        self.app=create_app(self.path,testing=True)
        client=TestClient(self.app);client.__enter__();self.addCleanup(client.__exit__,None,None,None)
        self.desk=self.app.state.desk
        setup_accounts(self.desk)
        self.admin=session_client(self.app,"alex",self)
        self.agent=session_client(self.app,"morgan",self)
        self.viewer=session_client(self.app,"viewer",self)

    def create(self,username="new-agent",team="support",role="agent",password=NEW_PASSWORD):
        return self.admin.post("/api/admin/accounts",json={"username":username,"team":team,"role":role,"password":password})

    def test_team_creation_account_directory_and_no_secrets(self):
        self.assertEqual(self.admin.post("/api/admin/teams",json={"name":"devices"}).status_code,201)
        self.assertEqual(self.create(team="devices").status_code,201)
        result=self.admin.get("/api/admin").json()
        account=next(a for a in result["accounts"] if a["username"]=="new-agent")
        self.assertEqual(set(account),{"username","role","team","active"})
        self.assertEqual(account["team"],"devices")
        self.assertEqual([e["action"] for e in result["events"]],["account_created","team_created"])
        self.assertTrue(all(e["actor"]=="alex" and e["source"]=="web" for e in result["events"]))
        self.assertNotIn(NEW_PASSWORD,str(result));self.assertNotIn("password_hash",str(result))
        with TestClient(self.app,headers=HEADERS) as client:
            self.assertEqual(client.post("/api/auth/login",json={"username":"new-agent","password":NEW_PASSWORD}).json()["team"],"devices")

    def test_admin_only_and_csrf(self):
        for client in (self.agent,self.viewer):
            self.assertEqual(client.get("/api/admin").status_code,403)
            for path,body in [("teams",{"name":"forbidden"}),("accounts",{"username":"fake-admin","password":NEW_PASSWORD,"role":"admin","team":"support"}),("accounts/morgan/state",{"active":False}),("accounts/morgan/password",{"password":NEW_PASSWORD})]:
                self.assertEqual(client.post("/api/admin/"+path,json=body).status_code,403)
        self.assertEqual(self.admin.post("/api/admin/teams",headers={"Origin":"https://example.invalid"},json={"name":"forbidden"}).status_code,403)
        self.assertEqual(self.admin.get("/api/admin").json()["events"],[])

    def test_validation_conflicts_do_not_record_events(self):
        self.assertEqual(self.admin.post("/api/admin/teams",json={"name":"support"}).status_code,409)
        self.assertEqual(self.create(username="morgan").status_code,409)
        self.assertEqual(self.create(team="not-a-team").status_code,422)
        response=self.create(password="secret")
        self.assertEqual(response.status_code,422);self.assertNotIn('"input"',response.text)
        self.assertEqual(self.admin.post("/api/admin/accounts/morgan/state",json={"active":"false"}).status_code,422)
        self.assertEqual(self.admin.get("/api/admin").json()["events"],[])

    def test_disable_enable_never_revives_old_sessions(self):
        old=self.agent.cookies.get(auth.COOKIE)
        self.assertEqual(self.admin.post("/api/admin/accounts/morgan/state",json={"active":False}).status_code,200)
        self.assertEqual(self.agent.get("/api/me").status_code,401)
        with TestClient(self.app,headers=HEADERS) as c:
            self.assertEqual(c.post("/api/auth/login",json={"username":"morgan","password":PASSWORD}).status_code,401)
        self.assertEqual(self.admin.post("/api/admin/accounts/morgan/state",json={"active":True}).status_code,200)
        self.agent.cookies.set(auth.COOKIE,old)
        self.assertEqual(self.agent.get("/api/me").status_code,401)
        with TestClient(self.app,headers=HEADERS) as c:
            self.assertEqual(c.post("/api/auth/login",json={"username":"morgan","password":PASSWORD}).status_code,200)
        self.assertEqual(self.admin.post("/api/admin/accounts/morgan/state",json={"active":True}).status_code,200)
        self.assertEqual(len(self.admin.get("/api/admin").json()["events"]),2)

    def test_password_reset_revokes_sessions_and_old_credentials(self):
        self.assertEqual(self.admin.post("/api/admin/accounts/morgan/password",json={"password":NEW_PASSWORD}).status_code,200)
        self.assertEqual(self.agent.get("/api/me").status_code,401)
        with TestClient(self.app,headers=HEADERS) as c:
            self.assertEqual(c.post("/api/auth/login",json={"username":"morgan","password":PASSWORD}).status_code,401)
            self.assertEqual(c.post("/api/auth/login",json={"username":"morgan","password":NEW_PASSWORD}).status_code,200)
        self.assertNotIn(NEW_PASSWORD,str(self.admin.get("/api/admin").json()))

    def test_login_cannot_issue_session_for_concurrently_reset_password(self):
        actual=auth.verify_password
        def reset_after_verify(password,stored):
            result=actual(password,stored)
            with self.desk.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                administration.reset_password(db,"morgan",NEW_PASSWORD,"local-operator","cli")
            return result
        with patch("desk.api.auth.verify_password",side_effect=reset_after_verify):
            with TestClient(self.app,headers=HEADERS) as c:
                response=c.post("/api/auth/login",json={"username":"morgan","password":PASSWORD})
                self.assertEqual(response.status_code,401)
                self.assertIsNone(c.cookies.get(auth.COOKIE))

    def test_cannot_disable_self_or_last_admin_even_offline(self):
        self.assertEqual(self.admin.post("/api/admin/accounts/alex/state",json={"active":False}).status_code,409)
        with self.assertRaisesRegex(Problem,"at least one"):
            with self.desk.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                administration.set_active(db,"alex",False,"local-operator","cli")
        self.assertEqual(self.admin.get("/api/me").status_code,200)

    def test_assigned_active_incidents_require_handoff(self):
        t=self.agent.post("/api/tickets",json={"client_ref":"test-assignment-01","title":"Printer offline","description":"The support team needs help restoring the printer."}).json()
        self.assertEqual(self.agent.post(f"/api/tickets/{t['id']}/actions",json={"expected_version":1,"action":"acknowledge"}).status_code,200)
        self.assertEqual(self.admin.post("/api/admin/accounts/morgan/state",json={"active":False}).status_code,409)
        self.assertEqual(self.admin.post(f"/api/tickets/{t['id']}/actions",json={"expected_version":2,"action":"assign","assignee":"alex"}).status_code,200)
        self.assertEqual(self.admin.post("/api/admin/accounts/morgan/state",json={"active":False}).status_code,200)

    def test_history_pagination_and_additive_migration(self):
        with self.desk.connect() as db:
            db.execute("DROP TABLE administration_events")
        Desk(self.path)
        self.assertEqual(self.admin.get("/api/me").status_code,200)
        with self.desk.connect() as db:
            for n in range(52):
                administration.event(db,"local-operator","cli","team_created",f"team-{n}","Test")
        first=self.admin.get("/api/admin").json()
        second=self.admin.get("/api/admin",params={"before":first["next_before"]}).json()
        self.assertEqual(len(first["events"]),50);self.assertEqual(len(second["events"]),2)
        self.assertFalse({e["id"] for e in first["events"]}&{e["id"] for e in second["events"]})
        self.assertIsNone(second["next_before"])

if __name__=="__main__":unittest.main()
