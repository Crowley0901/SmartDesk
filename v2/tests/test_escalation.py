import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from desk.api import create_app
from desk.service import Desk
from desk import escalation,auth
from support import setup_accounts,session_client


class EscalationTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"desk.db"
        self.now=datetime(2026,12,23,12,tzinfo=timezone.utc)
        self.app=create_app(self.path,lambda:self.now,testing=True)
        self.lifespan=TestClient(self.app)
        self.lifespan.__enter__()
        self.addCleanup(self.lifespan.__exit__,None,None,None)
        setup_accounts(self.app.state.desk)
        self.client=session_client(self.app,"alex",self)
        self.token=self.client.cookies.get(auth.COOKIE)

    def ticket(self,ref="test-0001"):
        return self.client.post("/api/tickets",json={"client_ref":ref,"title":"VPN timeout",
            "description":"Remote staff cannot connect to the VPN","impact":"team"}).json()

    def scan(self):
        return self.client.post("/api/escalations/scan").json()

    def deliver(self):
        return self.client.post("/api/escalations/deliver").json()

    def inbox(self,url="/api/escalations"):
        return self.client.get(url).json()

    def act(self,ident,version,action,**kw):
        return self.client.post(f"/api/tickets/{ident}/actions",json={
            "expected_version":version,"action":action,**kw})

    def test_due_boundary_and_no_read_side_effect(self):
        self.ticket()
        self.now+=timedelta(minutes=60)
        self.assertEqual(self.scan()["created"],0)
        self.now+=timedelta(microseconds=1)
        self.assertEqual(self.inbox(),[])
        self.assertEqual(self.scan()["created"],1)
        self.assertEqual(self.inbox()[0]["clock"],"response")
        self.assertEqual(self.scan()["created"],0)

    def test_distinct_clocks_and_idempotent_delivery(self):
        self.ticket()
        self.now+=timedelta(hours=9)
        self.assertEqual(self.scan()["created"],2)
        self.assertEqual({x["status"] for x in self.inbox()},{"pending"})
        self.assertEqual(self.deliver()["delivered"],2)
        self.assertEqual(self.deliver()["delivered"],0)
        self.assertEqual({x["status"] for x in self.inbox()},{"delivered"})

    def test_read_requires_delivery_and_is_idempotent(self):
        self.ticket()
        self.now+=timedelta(minutes=61)
        self.scan()
        ident=self.inbox()[0]["id"]
        path=f"/api/escalations/{ident}/read"
        self.assertEqual(self.client.post(path).status_code,409)
        self.deliver()
        first=self.client.post(path).json()
        self.now+=timedelta(minutes=10)
        second=self.client.post(path).json()
        self.assertEqual(first["read_at"],second["read_at"])
        self.assertEqual(second["status"],"read")
        self.assertEqual(self.client.post("/api/escalations/999/read").status_code,404)

    def test_late_acknowledgment_records_before_poll(self):
        t=self.ticket()
        self.now+=timedelta(minutes=61)
        self.assertEqual(self.act(t["id"],1,"acknowledge").status_code,200)
        self.assertEqual(self.inbox()[0]["clock"],"response")
        self.assertEqual(self.scan()["created"],0)

    def test_late_resolution_and_closed_ticket_are_retained(self):
        ident=self.ticket()["id"]
        self.act(ident,1,"acknowledge")
        self.act(ident,2,"start")
        self.now+=timedelta(hours=9)
        self.act(ident,3,"resolve",note="Restored")
        self.act(ident,4,"close",note="Confirmed")
        items=self.inbox()
        self.assertEqual(len(items),1)
        self.assertEqual((items[0]["clock"],items[0]["ticket_status"]),("resolution","Closed"))

    def test_reopen_after_due_detects_once(self):
        ident=self.ticket()["id"]
        self.act(ident,1,"acknowledge")
        self.act(ident,2,"start")
        self.act(ident,3,"resolve",note="Temporary fix")
        self.now+=timedelta(hours=9)
        self.assertEqual(self.scan()["created"],0)
        self.act(ident,4,"reopen",note="Issue returned")
        self.assertEqual(self.inbox()[0]["clock"],"resolution")
        self.assertEqual(self.scan()["created"],0)

    def test_tightening_deadline_keeps_first_observed_event(self):
        ident=self.ticket()["id"]
        self.now+=timedelta(minutes=61)
        self.scan()
        before=self.inbox()[0]
        self.act(ident,1,"classify",priority="Critical",note="Broader impact")
        after=self.inbox()[0]
        self.assertEqual((before["id"],before["due_at"]),(after["id"],after["due_at"]))

    def test_parallel_scans_and_deliveries(self):
        self.ticket()
        self.now+=timedelta(hours=9)
        with ThreadPoolExecutor(max_workers=4) as pool:
            counts=list(pool.map(lambda _:self.scan()["created"],range(4)))
        self.assertEqual(sum(counts),2)
        with ThreadPoolExecutor(max_workers=4) as pool:
            counts=list(pool.map(lambda _:self.deliver()["delivered"],range(4)))
        self.assertEqual(sum(counts),2)
        self.assertEqual(len(self.inbox()),2)

    def test_failed_local_delivery_rolls_back_for_retry(self):
        self.ticket()
        self.now+=timedelta(minutes=61)
        self.scan()
        desk=self.app.state.desk
        original=escalation.deliver
        def fail(*args):
            original(*args)
            raise RuntimeError("simulated local transaction failure")
        with patch("desk.escalation.deliver",side_effect=fail):
            with self.assertRaises(RuntimeError):desk.deliver_escalations(self.token)
        self.assertEqual(self.inbox()[0]["status"],"pending")
        self.assertEqual(self.deliver()["delivered"],1)

    def test_restart_persists_inbox_and_paging(self):
        self.ticket("test-0001")
        self.ticket("test-0002")
        self.now+=timedelta(hours=9)
        self.scan()
        self.deliver()
        reopened=Desk(self.path,lambda:self.now)
        self.assertEqual(len(reopened.escalation_inbox(self.token)),4)
        page=self.inbox("/api/escalations?limit=2")
        older=self.inbox(f"/api/escalations?limit=2&before={page[-1]['id']}")
        self.assertEqual(len({x["id"] for x in page+older}),4)
        self.assertEqual(self.client.get("/api/escalations?limit=101").status_code,422)

    def test_storage_upgrade_adds_escalation_table(self):
        import sqlite3
        ident=self.ticket()["id"]
        conn=sqlite3.connect(self.path)
        conn.execute("DROP TABLE escalations")
        conn.commit()
        conn.close()
        upgraded=Desk(self.path,lambda:self.now)
        self.assertEqual(upgraded.escalation_inbox(self.token),[])
        self.assertEqual(upgraded.detail(ident,self.token)["title"],"VPN timeout")


if __name__=="__main__":
    unittest.main()
