"""Membership guards and prospective team SLA configuration."""
from datetime import datetime,timezone,timedelta
from pathlib import Path
import tempfile
import unittest
from fastapi.testclient import TestClient
from desk.api import create_app
from desk.service import Desk,date
from support import setup_accounts,session_client

class MembershipPolicyTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"desk.db"
        self.now=datetime(2026,1,1,tzinfo=timezone.utc)
        self.app=create_app(self.path,lambda:self.now,testing=True)
        client=TestClient(self.app);client.__enter__();self.addCleanup(client.__exit__,None,None,None)
        setup_accounts(self.app.state.desk)
        self.admin=session_client(self.app,"alex",self)
        self.agent=session_client(self.app,"morgan",self)
        self.viewer=session_client(self.app,"viewer",self)
        self.other=session_client(self.app,"sam",self)
        self.membership="/api/admin/accounts/morgan/membership"
        self.policy="/api/admin/teams/support/sla"

    def body(self,**kwargs):
        return {"role":"agent","team":"network","expected_role":"agent","expected_team":"support","expected_active":True,**kwargs}

    def policy_body(self,**kwargs):
        return {"expected_revision":0,"reason":"Fictional service agreement","critical":{"response_minutes":5,"resolution_minutes":60},"high":{"response_minutes":30,"resolution_minutes":120},"normal":{"response_minutes":120,"resolution_minutes":480},**kwargs}

    def ticket(self,ref,client=None,team=None,impact="individual"):
        body={"client_ref":ref,"title":"Printer offline","description":"The printer is not responding to office requests.","impact":impact}
        if team:body["team"]=team
        response=(client or self.admin).post("/api/tickets",json=body)
        self.assertEqual(response.status_code,201,response.text)
        return response.json()

    def action(self,t,action,client=None,**kwargs):
        response=(client or self.admin).post(f"/api/tickets/{t['id']}/actions",json={"expected_version":t["version"],"action":action,**kwargs})
        self.assertEqual(response.status_code,200,response.text)
        return response.json()

    def test_membership_revokes_sessions_and_changes_scope(self):
        t=self.ticket("membership-scope")
        other=self.ticket("membership-network",team="network")
        self.assertEqual(self.admin.post(self.membership,json=self.body()).status_code,200)
        self.assertEqual(self.agent.get("/api/me").status_code,401)
        new=session_client(self.app,"morgan",self)
        self.assertEqual(new.get("/api/me").json()["team"],"network")
        self.assertEqual(new.get(f"/api/tickets/{t['id']}").status_code,404)
        self.assertEqual(new.get(f"/api/tickets/{other['id']}").status_code,200)
        self.assertEqual(self.admin.post(self.membership,json=self.body()).status_code,409)
        event=self.admin.get("/api/admin").json()["events"][0]
        self.assertEqual(event["action"],"membership_changed")

    def test_membership_validation_and_noop(self):
        for client in (self.agent,self.viewer):
            self.assertEqual(client.post(self.membership,json=self.body()).status_code,403)
        self.assertEqual(self.admin.post(self.membership,json=self.body(team="unknown")).status_code,422)
        self.assertEqual(self.admin.post(self.membership,json=self.body(expected_active=False)).status_code,409)
        self.assertEqual(self.admin.post("/api/admin/accounts/alex/membership",json=self.body(expected_role="admin")).status_code,409)
        self.assertEqual(self.admin.post(self.membership,json=self.body(team="support")).status_code,200)
        self.assertEqual(self.agent.get("/api/me").status_code,200)
        self.assertEqual(self.admin.get("/api/admin").json()["events"],[])

    def test_membership_requires_handoff(self):
        t=self.action(self.ticket("membership-handoff",self.agent),"acknowledge",self.agent)
        for body in (self.body(),self.body(team="support",role="viewer")):
            self.assertEqual(self.admin.post(self.membership,json=body).status_code,409)
        self.action(t,"assign",assignee="alex")
        self.assertEqual(self.admin.post(self.membership,json=self.body(role="viewer")).status_code,200)

    def test_reopen_after_membership_change_reassigns(self):
        t=self.action(self.ticket("membership-reopen",self.agent),"acknowledge",self.agent)
        t=self.action(t,"start",self.agent)
        t=self.action(t,"resolve",self.agent,note="Printer restored")
        self.assertEqual(self.admin.post(self.membership,json=self.body()).status_code,200)
        t=self.action(t,"reopen",note="Issue returned")
        self.assertEqual((t["status"],t["assignee"]),("Acknowledged","alex"))
        self.action(t,"start")

    def test_policy_scope_and_validation(self):
        for client in (self.agent,self.viewer):
            self.assertEqual(client.get(self.policy).status_code,403)
            self.assertEqual(client.post(self.policy,json=self.policy_body()).status_code,403)
        self.assertEqual(self.admin.get("/api/admin/teams/missing/sla").status_code,404)
        self.assertEqual(self.admin.post(self.policy,json=self.policy_body(critical={"response_minutes":80,"resolution_minutes":60})).status_code,422)
        self.assertEqual(self.admin.post(self.policy,json=self.policy_body(critical={"response_minutes":31,"resolution_minutes":60})).status_code,422)
        self.assertEqual(self.admin.post(self.policy,json=self.policy_body(critical={"response_minutes":True,"resolution_minutes":60})).status_code,422)
        self.assertEqual(self.admin.get(self.policy).json()["revision"],0)
        self.assertEqual(self.admin.get("/api/admin").json()["events"],[])

    def test_policy_versioning_and_immutable_historical_deadlines(self):
        old=self.ticket("policy-original")
        new=self.admin.post(self.policy,json=self.policy_body()).json()
        self.assertEqual(new["revision"],1)
        self.assertEqual(self.admin.post(self.policy,json=self.policy_body()).status_code,409)
        self.assertEqual(self.admin.post(self.policy,json=self.policy_body(expected_revision=1)).json()["revision"],1)
        fresh=self.ticket("policy-newticket")
        other=self.ticket("policy-otherteam",team="network")
        self.assertEqual((old["sla_policy_revision"],fresh["sla_policy_revision"],other["sla_policy_revision"]),(0,1,0))
        self.assertEqual(date(fresh["response_due"]),self.now+timedelta(minutes=120))
        self.assertEqual(date(fresh["resolution_due"]),self.now+timedelta(minutes=480))
        revised=self.admin.post(self.policy,json=self.policy_body(expected_revision=1,critical={"response_minutes":2,"resolution_minutes":45})).json()
        self.assertEqual(revised["revision"],2)
        older=self.action(old,"classify",priority="Critical",note="Escalate older incident")
        upgraded=self.action(fresh,"classify",priority="Critical",note="Escalate new incident")
        self.assertEqual(date(older["response_due"]),self.now+timedelta(minutes=15))
        self.assertEqual(date(upgraded["response_due"]),self.now+timedelta(minutes=5))
        downgrade=self.action(upgraded,"classify",priority="Normal",note="Impact reduced")
        self.assertEqual(downgrade["response_due"],upgraded["response_due"])
        self.assertEqual(downgrade["resolution_due"],upgraded["resolution_due"])
        self.assertEqual(date(self.ticket("policy-newcritical",impact="organization")["response_due"]),self.now+timedelta(minutes=2))
        self.assertEqual(len(self.admin.get("/api/admin").json()["events"]),2)

    def test_idempotent_creation_keeps_original_policy(self):
        old=self.ticket("policy-idempotent")
        self.assertEqual(self.admin.post(self.policy,json=self.policy_body()).status_code,200)
        repeated=self.admin.post("/api/tickets",json={"client_ref":"policy-idempotent","title":"Printer offline","description":"The printer is not responding to office requests.","impact":"individual"})
        self.assertEqual(repeated.status_code,200)
        self.assertEqual(repeated.json()["sla_policy_revision"],old["sla_policy_revision"])
        self.assertEqual(repeated.json()["response_due"],old["response_due"])

    def test_additive_migration_keeps_existing_tickets(self):
        old=self.ticket("policy-migration")
        with self.app.state.desk.connect() as db:
            db.execute("ALTER TABLE tickets DROP COLUMN sla_policy_revision")
            db.execute("DROP TABLE sla_policies")
        Desk(self.path)
        recovered=self.admin.get(f"/api/tickets/{old['id']}").json()
        self.assertEqual(recovered["sla_policy_revision"],0)
        self.assertEqual(recovered["response_due"],old["response_due"])

if __name__=="__main__":unittest.main()
