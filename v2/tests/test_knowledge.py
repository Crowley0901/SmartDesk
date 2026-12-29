import tempfile
import unittest
from datetime import datetime,timezone
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from fastapi.testclient import TestClient
from desk.api import create_app
from desk.service import Desk
from desk.triage import suggest
from support import setup_accounts,session_client

class TestKnowledge(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"desk.db"
        self.now=datetime(2026,12,23,12,tzinfo=timezone.utc)
        self.app=create_app(self.path,lambda:self.now,testing=True)
        life=TestClient(self.app);life.__enter__();self.addCleanup(life.__exit__,None,None,None)
        setup_accounts(self.app.state.desk)
        self.clients={u:session_client(self.app,u,self) for u in ("alex","morgan","sam","viewer")}
        self.admin=self.clients["alex"]
    def payload(self,version=0,**kw):
        return {"expected_revision":version,"category":"Hardware","title":"Zirconium spooler recovery",
                "english":"zirconium spooler queue recovery","spanish":"cola zirconium recuperación",
                "guidance":"Inspect the fictional spooler and record its state.","state":"published",
                "reason":"Document support procedure.",**kw}
    def publish(self,version=0,actor="alex",ident="KB-ZIRCON",**kw):
        return self.clients[actor].post(f"/api/kb/{ident}/revisions",json=self.payload(version,**kw))
    def create(self,ref="kb-ticket-0001",**kw):
        r=self.admin.post("/api/tickets",json={"client_ref":ref,"title":"Zirconium spooler recovery",
            "description":"Zirconium spooler queue recovery needed","team":"support",**kw})
        self.assertIn(r.status_code,(200,201),r.text);return r.json()
    def get(self,id,actor="alex"):
        return self.clients[actor].get(f"/api/tickets/{id}")
    def link(self,id,version=1,revision=1,actor="alex",ident="KB-ZIRCON"):
        return self.clients[actor].post(f"/api/tickets/{id}/knowledge",json={
            "expected_version":version,"article_id":ident,"article_revision":revision,"note":"Consulted this procedure."})
    def history(self, ident="KB-ZIRCON",**query):
        return self.admin.get(f"/api/kb/{ident}/history",params=query).json()
    def test_seed_and_scoped_directory(self):
        self.assertEqual(self.admin.get("/api/kb").json()["total"],10)
        data=self.clients["viewer"].get("/api/kb").json()["items"][0]
        self.assertEqual(data["revision"],1);self.assertNotIn("actor",data);self.assertNotIn("reason",data)
        self.assertEqual(self.clients["viewer"].get("/api/kb?include_archived=true").status_code,403)
        self.assertEqual(self.clients["morgan"].get("/api/kb/KB-101/history").status_code,403)
    def test_authorization_validation_and_history(self):
        self.assertEqual(self.publish(actor="morgan").status_code,403)
        self.assertEqual(self.publish(actor="viewer").status_code,403)
        self.assertEqual(self.publish(ident="bad").status_code,422)
        self.assertEqual(self.publish(state="archived").status_code,422)
        r=self.publish();self.assertEqual(r.status_code,201,r.text);self.assertEqual(r.json()["actor"],"alex")
        self.assertEqual(self.publish(1).status_code,422)
        self.assertEqual(self.publish(0,title="Stale update").status_code,409)
        self.assertEqual(self.publish(1,guidance="Revised fictional diagnostic guidance.").status_code,201)
        h=self.history(limit=1);self.assertEqual(h["items"][0]["revision"],2)
        self.assertEqual(self.history(before=h["next_before"])["items"][0]["revision"],1)
    def test_dynamic_corpus_and_idempotent_original(self):
        self.publish()
        first=self.create()
        match=first["suggested"]["matches"][0]
        self.assertEqual((match["id"],match["revision"]),("KB-ZIRCON",1))
        self.assertEqual(first["suggested"]["category"],"Hardware")
        self.publish(1,category="Software",guidance="A new fictional diagnostic procedure.")
        second=self.create("kb-ticket-0002")
        self.assertEqual(second["suggested"]["matches"][0]["revision"],2)
        self.assertEqual(second["suggested"]["category"],"Software")
        self.assertEqual(self.create()["suggested"],first["suggested"])
        self.publish(2,category="Software",guidance="A new fictional diagnostic procedure.",state="archived")
        third=self.create("kb-ticket-0003")
        self.assertNotIn("KB-ZIRCON",[m["id"] for m in third["suggested"]["matches"]])
        self.assertEqual(self.get(first["id"]).json()["suggested"],first["suggested"])
    def test_archive_visibility_and_republish(self):
        self.publish();self.assertEqual(self.publish(1,state="archived").status_code,201)
        self.assertEqual(self.clients["viewer"].get("/api/kb?search=KB-ZIRCON").json()["total"],0)
        data=self.admin.get("/api/kb?include_archived=true&search=KB-ZIRCON").json()["items"][0]
        self.assertEqual((data["state"],data["revision"]),("archived",2))
        self.assertEqual(self.publish(2).json()["revision"],3)
        self.assertEqual(self.clients["viewer"].get("/api/kb?search=KB-ZIRCON").json()["total"],1)
    def test_link_preserves_exact_guidance_after_archive(self):
        self.publish();ticket=self.create();id=ticket["id"]
        response=self.link(id,actor="morgan");self.assertEqual(response.status_code,201,response.text)
        self.publish(1,guidance="Different guidance replaces the old content.",state="archived")
        data=self.get(id,"viewer").json();link=data["knowledge_links"][0]
        self.assertEqual((link["article_revision"],link["ticket_version"],link["actor"]),(1,2,"morgan"))
        self.assertEqual(link["guidance"],self.payload()["guidance"])
        self.assertEqual(data["events"][-1]["action"],"knowledge_linked")
        self.assertEqual(data["response_due"],ticket["response_due"])
        self.assertEqual(self.get(id,"sam").status_code,404)
        self.assertEqual(self.link(id,2).status_code,404)
    def test_links_guard_roles_stale_and_duplicates(self):
        self.publish();id=self.create()["id"]
        self.assertEqual(self.link(id,actor="viewer").status_code,403)
        self.assertEqual(self.link(id,actor="sam").status_code,404)
        self.publish(1,title="Updated spooler article")
        self.assertEqual(self.link(id).status_code,409)
        self.assertEqual(self.link(id,revision=2).status_code,201)
        self.assertEqual(self.link(id,revision=2).status_code,409)
        self.assertEqual(self.link(id,2,2).status_code,409)
        self.assertEqual(self.link(id,2,1,ident="KB-101").status_code,201)
        data=self.get(id).json()
        self.assertEqual(len(data["events"]),3);self.assertEqual(len(data["knowledge_links"]),2)
    def test_closed_incidents_immutable(self):
        self.publish();id=self.create()["id"]
        for version,action in enumerate(("acknowledge","start","resolve","close"),1):
            response=self.admin.post(f"/api/tickets/{id}/actions",json={"expected_version":version,"action":action,"note":"Fictional work completed."})
            self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(self.link(id,5).status_code,409)
        self.assertEqual(self.get(id).json()["knowledge_links"],[])
    def test_literal_search_and_pagination(self):
        self.publish(title="Zirconium 100%")
        self.assertEqual(self.admin.get("/api/kb",params={"search":"100%"}).json()["total"],1)
        self.assertEqual(self.admin.get("/api/kb",params={"search":"RECUPERACIÓN"}).json()["total"],1)
        pages=[self.admin.get("/api/kb",params={"limit":4,"offset":i}).json() for i in (0,4,8)]
        self.assertEqual(len({a["article_id"] for p in pages for a in p["items"]}),11)
        self.assertFalse(pages[-1]["has_next"])
    def test_racing_revisions(self):
        self.publish()
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(lambda i:self.publish(1,title=f"Edited title {i}").status_code,range(2)))
        self.assertEqual(sorted(results),[201,409]);self.assertEqual(len(self.history()["items"]),2)
    def test_racing_links(self):
        self.publish();id=self.create()["id"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(lambda _:self.link(id).status_code,range(2)))
        self.assertEqual(sorted(results),[201,409]);self.assertEqual(len(self.get(id).json()["knowledge_links"]),1)
    def test_additive_migration_and_seed_not_resurrected(self):
        ticket=self.create()
        with self.app.state.desk.connect() as db:
            db.execute("DROP TABLE incident_knowledge");db.execute("DROP TABLE knowledge_revisions")
        Desk(self.path,lambda:self.now)
        self.assertEqual(self.admin.get("/api/kb").json()["total"],10)
        self.assertEqual(self.get(ticket["id"]).json()["suggested"],ticket["suggested"])
        article=self.admin.get("/api/kb?search=KB-101").json()["items"][0]
        content={k:article[k] for k in ("category","title","english","spanish","guidance")}
        self.assertEqual(self.publish(1,ident="KB-101",state="archived",**content).status_code,201)
        Desk(self.path,lambda:self.now)
        self.assertEqual(self.admin.get("/api/kb").json()["total"],9)
    def test_empty_corpus_safe_abstention_and_security(self):
        d=suggest("Birthday party","Chocolate cake preparation","individual",[])
        self.assertEqual(d["matches"],[]);self.assertTrue(d["abstained"])
        s=suggest("Suspicious email","Malicious link detected","individual",[])
        self.assertEqual((s["category"],s["priority"]),("Security","Critical"))
