import tempfile
import unittest
from datetime import datetime,timedelta,timezone
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from fastapi.testclient import TestClient
from desk.api import create_app
from desk.triage import suggest
from support import setup_accounts,session_client,HEADERS

class TestDesk(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"desk.db"
        self.now=datetime(2026,12,23,12,tzinfo=timezone.utc)
        self.app=create_app(self.path,lambda:self.now,testing=True)
        self.lifespan=TestClient(self.app);self.lifespan.__enter__();self.addCleanup(self.lifespan.__exit__,None,None,None)
        setup_accounts(self.app.state.desk)
        self.clients={u:session_client(self.app,u,self) for u in ("alex","morgan")}
        self.client=self.clients["alex"]
    def create(self,ref="ticket-0001",**kw):
        payload={"client_ref":ref,"title":"VPN timeout","description":"Remote staff cannot connect to the VPN","impact":"team",**kw}
        return self.client.post("/api/tickets",json=payload)
    def act(self,id,version,action,actor="alex",**kw):
        return self.clients[actor].post(f"/api/tickets/{id}/actions",json={"expected_version":version,"action":action,**kw})
    def get(self,id):return self.client.get(f"/api/tickets/{id}").json()
    def test_health(self):self.assertEqual(self.client.get("/api/health").json()["status"],"ok")
    def test_creation_and_prediction(self):
        r=self.create();self.assertEqual(r.status_code,201);d=r.json()
        self.assertEqual((d["category"],d["priority"],d["version"],d["status"]),("Network","High",1,"Open"))
        self.assertEqual(len(self.get(d["id"])["events"]),1)
    def test_idempotent_create(self):
        a=self.create();b=self.create()
        self.assertEqual((a.status_code,b.status_code),(201,200))
        self.assertEqual(a.json()["id"],b.json()["id"])
        self.assertEqual(len(self.client.get("/api/tickets").json()),1)
    def test_conflicting_ref(self):
        self.create();self.assertEqual(self.create(title="Changed title").status_code,409)
    def test_invalid_input(self):self.assertEqual(self.create(description=" ").status_code,422)
    def test_start_before_ack(self):
        id=self.create().json()["id"];self.assertEqual(self.act(id,1,"start").status_code,409)
        self.assertEqual(self.get(id)["version"],1)
    def test_ack_response_and_version(self):
        id=self.create().json()["id"];self.now+=timedelta(minutes=30)
        a=self.act(id,1,"acknowledge").json()
        self.assertEqual((a["status"],a["version"],a["assignee"],a["sla"]["response"]["state"]),("Acknowledged",2,"alex","met"))
    def test_response_breach_persists(self):
        id=self.create().json()["id"];self.now+=timedelta(minutes=61)
        self.assertEqual(self.get(id)["sla"]["response"]["state"],"breached")
        self.act(id,1,"acknowledge")
        self.assertEqual(self.get(id)["sla"]["response"]["state"],"breached")
    def test_exact_deadline_is_met(self):
        id=self.create().json()["id"];self.now+=timedelta(minutes=60)
        self.assertEqual(self.act(id,1,"acknowledge").json()["sla"]["response"]["state"],"met")
    def test_stale_version(self):
        id=self.create().json()["id"];self.act(id,1,"acknowledge")
        self.assertEqual(self.act(id,1,"note",note="obsolete").status_code,409);self.assertEqual(len(self.get(id)["events"]),2)
    def test_actor_assignment_guard(self):
        id=self.create().json()["id"];self.act(id,1,"acknowledge")
        self.assertEqual(self.act(id,2,"start",actor="morgan").status_code,409)
        self.assertEqual(self.act(id,2,"assign",assignee="morgan").status_code,200)
        self.assertEqual(self.act(id,3,"start",actor="morgan").status_code,200)
    def test_full_lifecycle(self):
        id=self.create().json()["id"]
        self.act(id,1,"acknowledge");self.act(id,2,"start")
        self.assertEqual(self.act(id,3,"resolve").status_code,409)
        self.now+=timedelta(minutes=40)
        self.assertEqual(self.act(id,3,"resolve",note="Connectivity restored").json()["sla"]["resolution"]["state"],"met")
        self.assertEqual(self.act(id,4,"close",note="Requester confirmed").json()["status"],"Closed")
        self.assertEqual(self.act(id,5,"note",note="Late update").status_code,409)
        self.assertEqual(len(self.get(id)["events"]),5)
    def test_reopen_does_not_reset_deadline(self):
        id=self.create().json()["id"];due=self.get(id)["resolution_due"]
        self.act(id,1,"acknowledge");self.act(id,2,"start");self.act(id,3,"resolve",note="Temporary fix")
        self.now+=timedelta(hours=9)
        d=self.act(id,4,"reopen",note="Problem returned").json()
        self.assertEqual(d["resolution_due"],due);self.assertIsNone(d["resolved_at"]);self.assertEqual(d["sla"]["resolution"]["state"],"breached")
    def test_human_classification_original_retained(self):
        id=self.create().json()["id"];d=self.act(id,1,"classify",category="Software",note="Application-specific").json()
        self.assertEqual(d["category"],"Software");self.assertEqual(d["suggested"]["category"],"Network")
        self.assertEqual(self.get(id)["events"][-1]["before_state"]["category"],"Network")
    def test_priority_can_tighten_not_extend(self):
        id=self.create().json()["id"];initial=self.get(id)
        high=self.act(id,1,"classify",priority="Critical",note="Entire site outage").json()
        self.assertLess(high["response_due"],initial["response_due"])
        low=self.act(id,2,"classify",priority="Normal",note="Scope revised").json()
        self.assertEqual(low["response_due"],high["response_due"]);self.assertEqual(low["resolution_due"],high["resolution_due"])
    def test_no_empty_classification(self):
        id=self.create().json()["id"];self.assertEqual(self.act(id,1,"classify",category="Access").status_code,422)
    def test_escalation_queue_and_order(self):
        a=self.create().json()["id"];self.now+=timedelta(minutes=65)
        self.create("ticket-0002",impact="organization")
        q=self.client.get("/api/tickets").json();m=self.client.get("/api/metrics").json()
        self.assertEqual(q[0]["id"],a);self.assertEqual(m["escalation_queue"][0]["id"],a)
    def test_filter_and_404(self):
        id=self.create().json()["id"];self.act(id,1,"acknowledge")
        self.assertEqual(self.client.get("/api/tickets?status=Open").json(),[])
        self.assertEqual(self.client.get("/api/tickets/999").status_code,404)
    def test_racing_actions(self):
        id=self.create().json()["id"]
        with ThreadPoolExecutor(max_workers=2) as p:
            results=list(p.map(lambda _:self.act(id,1,"acknowledge").status_code,range(2)))
        self.assertEqual(sorted(results),[200,409]);self.assertEqual(len(self.get(id)["events"]),2)
    def test_unrelated_abstain(self):
        d=suggest("Birthday cake","Order a chocolate cake for a birthday","individual")
        self.assertEqual(d["category"],"General");self.assertTrue(d["abstained"])
    def test_bilingual_access(self):
        d=suggest("No puedo iniciar sesión","Mi cuenta está bloqueada","individual");self.assertEqual(d["category"],"Access")
    def test_security_override(self):
        d=suggest("Correo inesperado","Hay un enlace malicioso en el mensaje","individual");self.assertEqual((d["category"],d["priority"]),("Security","Critical"))
    def test_invalid_action_fields(self):
        id=self.create().json()["id"];self.assertEqual(self.act(id,1,"note",priority="Normal",note="Hello").status_code,422)

    def test_queue_pages_match_legacy_rank_and_summary(self):
        first=self.create("queue-001").json()["id"]
        self.now+=timedelta(minutes=65)
        second=self.create("queue-002",impact="organization").json()["id"]
        third=self.create("queue-003",title="Printer offline",description="Printer cannot print documents",impact="individual").json()["id"]
        fourth=self.create("queue-004").json()["id"]
        self.act(fourth,1,"acknowledge")
        self.act(fourth,2,"start")
        self.act(fourth,3,"resolve",note="Restored service.")
        legacy=self.client.get("/api/tickets").json()
        pages=[self.client.get("/api/queue",params={"limit":2,"offset":o}).json() for o in (0,2,4)]
        self.assertEqual([r["id"] for p in pages for r in p["items"]],[r["id"] for r in legacy])
        self.assertEqual(pages[0]["items"][0]["id"],first)
        self.assertTrue(pages[0]["has_next"]);self.assertFalse(pages[0]["has_previous"])
        self.assertFalse(pages[1]["has_next"]);self.assertTrue(pages[1]["has_previous"])
        self.assertEqual(pages[2]["items"],[])
        self.assertEqual(pages[2]["total"],4)
        summary=self.client.get("/api/metrics/summary").json()
        self.assertEqual(summary,{k:v for k,v in self.client.get("/api/metrics").json().items() if k!="escalation_queue"})

    def test_queue_search_unicode_literal_and_identifier(self):
        a=self.create("search-001",title="Conexión fallida %",description="The printer has no network connection").json()["id"]
        b=self.create("search-002",title="Other incident",description="The service is under maintenance").json()["id"]
        for term in ("CONEXIÓN","%","printer",f"INC-{a:04d}",str(a)):
            with self.subTest(term=term):
                self.assertEqual([r["id"] for r in self.client.get("/api/queue",params={"search":term}).json()["items"]],[a])
        self.assertEqual(self.client.get("/api/queue",params={"search":"_"}).json()["total"],0)
        self.assertEqual(self.client.get("/api/queue",params={"search":"<script>"}).json()["total"],0)

    def test_queue_filter_combinations_and_limits(self):
        a=self.create("filter-001").json()["id"]
        b=self.create("filter-002",impact="organization").json()["id"]
        self.act(a,1,"acknowledge")
        query={"status":"Open","priority":"Critical","search":"VPN","limit":1}
        self.assertEqual([r["id"] for r in self.client.get("/api/queue",params=query).json()["items"]],[b])
        for params in ({"limit":0},{"limit":101},{"offset":-1},{"offset":1000001},{"priority":"urgent"},{"search":"x"*121}):
            self.assertEqual(self.client.get("/api/queue",params=params).status_code,422)

if __name__=="__main__":unittest.main()
