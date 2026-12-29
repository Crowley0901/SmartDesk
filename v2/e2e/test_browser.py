import os
import socket
import sqlite3
from datetime import datetime,timedelta,timezone
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from urllib.request import urlopen
from playwright.sync_api import sync_playwright,expect
from desk.service import Desk
from desk import auth

PASSWORD="fictional-browser-password-123"

ROOT=Path(__file__).resolve().parents[1]
class Browser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory();cls.addClassCleanup(cls.tmp.cleanup)
        with socket.socket() as s:s.bind(("127.0.0.1",0));port=s.getsockname()[1]
        cls.url=f"http://127.0.0.1:{port}"
        env={**os.environ,"SMARTDESK_V2_DB":str(Path(cls.tmp.name)/"browser.db")}
        desk=Desk(env["SMARTDESK_V2_DB"])
        with desk.connect() as db:
            auth.add_team(db,"support");auth.add_team(db,"network")
            auth.add_account(db,"admin",PASSWORD,"admin","support")
            auth.add_account(db,"viewer",PASSWORD,"viewer","support")
            auth.add_account(db,"network-agent",PASSWORD,"agent","network")
        cls.server=subprocess.Popen([sys.executable,"-m","uvicorn","desk.api:app","--port",str(port)],cwd=ROOT,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        cls.addClassCleanup(cls.stop)
        for _ in range(100):
            if cls.server.poll() is not None:raise RuntimeError("API exited")
            try:
                with urlopen(cls.url+"/api/health",timeout=1):break
            except Exception:time.sleep(.15)
        else:raise RuntimeError("API did not start")
        cls.pw=sync_playwright().start();cls.addClassCleanup(cls.pw.stop)
        options={"headless":True,"args":["--no-sandbox"]}
        if os.getenv("CHROMIUM_PATH"):options["executable_path"]=os.environ["CHROMIUM_PATH"]
        cls.browser=cls.pw.chromium.launch(**options);cls.addClassCleanup(cls.browser.close)
    @classmethod
    def stop(cls):
        cls.server.terminate()
        try:cls.server.wait(timeout=5)
        except subprocess.TimeoutExpired:cls.server.kill();cls.server.wait()
    def setUp(self):
        self.page=self.browser.new_page(viewport={"width":1440,"height":1000});self.addCleanup(self.page.close)
        self.errors=[];self.page.on("pageerror",lambda e:self.errors.append(str(e)))
    def capture(self,name):
        if os.getenv("SMARTDESK_SCREENSHOTS"):
            root=Path(os.environ["SMARTDESK_SCREENSHOTS"]);root.mkdir(parents=True,exist_ok=True);self.page.screenshot(path=str(root/name),full_page=True)
    def signin(self,username="admin"):
        p=self.page
        p.get_by_label("Username",exact=True).fill(username)
        p.get_by_label("Password",exact=True).fill(PASSWORD)
        p.get_by_role("button",name="Sign in",exact=True).click()
        expect(p.locator("#identity")).to_contain_text(username)
        expect(p.locator("#workspace")).to_be_visible()

    def new(self,title,desc):
        p=self.page;p.goto(self.url);self.signin()
        p.get_by_role("button",name="+ New incident").click()
        p.get_by_label("Title",exact=True).fill(title);p.get_by_label("Description",exact=True).fill(desc)
        p.get_by_role("button",name="Create incident").click()
        expect(p.locator("#detail h2")).to_have_text(title)
    def apply(self,action,note=""):
        p=self.page;p.get_by_label("Action",exact=True).select_option(action)
        if note:p.get_by_label("Reason / note").fill(note)
        before=p.locator("#detail small").first.inner_text()
        p.get_by_role("button",name="Apply action").click()
        expect(p.locator("#detail small").first).not_to_have_text(before)
    def test_account_administration_and_recovery(self):
        p=self.page;p.goto(self.url);self.signin()
        p.get_by_role("button",name="Administration",exact=True).click()
        expect(p.locator("#admin-panel")).to_be_visible()
        p.get_by_label("Team key").fill("devices")
        p.get_by_role("button",name="Create team",exact=True).click()
        expect(p.locator("#team-list")).to_contain_text("devices")
        p.get_by_label("New username").fill("device-agent")
        p.get_by_label("Account role").select_option("agent")
        p.get_by_label("Account team").select_option("devices")
        p.get_by_label("Initial password").fill(PASSWORD)
        p.get_by_role("button",name="Create account",exact=True).click()
        row=p.locator("#account-list .directory-row").filter(has_text="device-agent")
        expect(row).to_contain_text("agent · devices")
        p.get_by_role("button",name="Reset password for device-agent").click()
        p.get_by_label("Replacement password").fill("replacement-browser-password-123")
        p.locator("#reset-dialog").get_by_role("button",name="Reset password",exact=True).click()
        expect(p.locator("#admin-status")).to_contain_text("Password reset")
        p.once("dialog",lambda dialog:dialog.accept())
        p.get_by_role("button",name="Disable device-agent").click()
        expect(row.locator(".tag")).to_have_text("disabled")
        p.get_by_role("button",name="Enable device-agent").click()
        expect(row.locator(".tag")).to_have_text("active")
        expect(p.locator("#admin-history")).to_contain_text("password reset")
        self.capture("account-administration.png")
        p.get_by_role("button",name="Sign out").click()
        p.get_by_label("Username",exact=True).fill("device-agent")
        p.get_by_label("Password",exact=True).fill("replacement-browser-password-123")
        p.get_by_role("button",name="Sign in",exact=True).click()
        expect(p.locator("#identity")).to_contain_text("device-agent · agent · devices")
        expect(p.locator("#admin-toggle")).to_be_hidden()
        expect(p.locator("#admin-panel")).to_be_hidden()
        self.assertFalse(self.errors)
    def test_desktop_incident_lifecycle(self):
        self.new("Remote VPN outage","Network VPN disconnect for a remote team")
        self.apply("acknowledge");self.apply("start");self.apply("resolve","Service restored.")
        expect(self.page.locator(".facts")).to_contain_text("Resolved")
        expect(self.page.locator(".event").first).to_contain_text("Service restored")
        self.capture("incident-lifecycle.png")
        self.apply("close","Requester confirmed.");expect(self.page.locator(".facts")).to_contain_text("Closed")
        self.assertFalse(self.errors)
    def test_escalation_inbox(self):
        self.new("Overdue printer request","The office printer is not responding.")
        # Backdate one isolated fictional ticket to exercise real SLA expiry.
        due=(datetime.now(timezone.utc)-timedelta(minutes=2)).isoformat(timespec="microseconds")
        with sqlite3.connect(Path(self.tmp.name)/"browser.db") as conn:
            conn.execute("UPDATE tickets SET response_due=? WHERE title=?",(due,"Overdue printer request"))
        p=self.page
        p.get_by_role("button",name="Check & deliver").click()
        card=p.locator(".escalation-row").filter(has_text="Overdue printer request")
        expect(card).to_contain_text("delivered")
        self.capture("escalation-inbox.png")
        card.get_by_role("button",name="Mark read").click()
        expect(card.locator(".tag")).to_have_text("read")
        p.reload()
        expect(card.locator(".tag")).to_have_text("read")
        self.assertFalse(self.errors)
    def test_knowledge_publication_and_historical_link(self):
        self.new("Fictional printer spooler incident","Zirconium spooler recovery required for the test.")
        p=self.page
        p.get_by_role("button",name="Knowledge base",exact=True).click()
        p.get_by_role("button",name="+ New article",exact=True).click()
        dialog=p.locator("#kb-editor")
        for label,value in (("Article ID","KB-BROWSER"),("Article title","Printer spooler recovery"),
                            ("English search terms","zirconium printer spooler recovery"),
                            ("Spanish search terms","cola impresora recuperación"),
                            ("Support guidance","Inspect the fictional print queue and record its current state."),
                            ("Revision reason","Publish the browser test procedure.")):
            dialog.get_by_label(label,exact=True).fill(value)
        dialog.get_by_label("Article category",exact=True).select_option("Hardware")
        dialog.get_by_role("button",name="Publish revision",exact=True).click()
        expect(p.locator("#kb-status")).to_contain_text("Saved KB-BROWSER revision 1")
        expect(p.locator("#kb-detail")).to_contain_text("Printer spooler recovery")
        expect(p.locator("#kb-detail")).to_contain_text("Revision history")
        p.get_by_role("button",name="Link knowledge article",exact=True).click()
        link=p.locator("#kb-link-dialog")
        link.get_by_label("Find published article").fill("KB-BROWSER")
        link.get_by_role("button",name="Search articles").click()
        link.get_by_role("button",name="Choose article KB-BROWSER").click()
        link.get_by_label("Link reason").fill("Used the documented troubleshooting procedure.")
        link.get_by_role("button",name="Attach revision").click()
        expect(p.locator("#detail")).to_contain_text("KB-BROWSER · Revision 1")
        expect(p.locator("#detail")).to_contain_text("knowledge_linked")
        p.locator("#kb-detail").get_by_role("button",name="New revision").click()
        dialog.get_by_label("Support guidance",exact=True).fill("Review the new fictional printer procedure.")
        dialog.get_by_label("Revision reason",exact=True).fill("Update the troubleshooting steps.")
        dialog.get_by_role("button",name="Publish revision",exact=True).click()
        expect(p.locator("#kb-status")).to_contain_text("Saved KB-BROWSER revision 2")
        expect(p.locator("#kb-detail")).to_contain_text("Revision 1 · published")
        expect(p.locator("#kb-detail")).to_contain_text("Revision 2 · published")
        if os.getenv("SMARTDESK_SCREENSHOTS"):
            root=Path(os.environ["SMARTDESK_SCREENSHOTS"]);root.mkdir(parents=True,exist_ok=True)
            p.locator("#kb-panel").screenshot(path=str(root/"knowledge-base.png"))
        p.get_by_role("button",name="Knowledge base",exact=True).click()
        p.locator("#detail summary").filter(has_text="KB-BROWSER · Revision 1").click()
        expect(p.locator("#detail")).to_contain_text("Inspect the fictional print queue")
        self.capture("knowledge-linked.png")
        self.assertFalse(self.errors)

    def test_knowledge_mobile_viewer(self):
        p=self.page;p.set_viewport_size({"width":390,"height":844});p.goto(self.url);self.signin("viewer")
        p.get_by_role("button",name="Knowledge base",exact=True).click()
        p.get_by_role("button",name="View article KB-101").click()
        expect(p.locator("#kb-detail")).to_contain_text("Account locked")
        expect(p.locator("#kb-new")).to_be_hidden()
        expect(p.get_by_role("button",name="New revision",exact=True)).to_have_count(0)
        self.assertEqual(p.evaluate("document.documentElement.scrollWidth"),390)
        self.assertFalse(self.errors)

    def test_mobile_bilingual_triage(self):
        self.page.set_viewport_size({"width":390,"height":844})
        self.new("Cuenta bloqueada","No puedo iniciar sesión con mi contraseña.")
        expect(self.page.locator(".suggested")).to_contain_text("Access")
        self.assertEqual(self.page.evaluate("document.documentElement.scrollWidth"),390)
        self.capture("mobile-triage.png");self.assertFalse(self.errors)
    def test_session_and_team_visibility(self):
        self.new("Scoped support incident","A fictional support request for scope checks.")
        p=self.page
        p.get_by_role("button",name="Sign out").click()
        expect(p.locator("#login-box")).to_be_visible()
        self.signin("network-agent")
        expect(p.locator("#queue")).not_to_contain_text("Scoped support incident")
        expect(p.locator("#scan-escalations")).to_be_hidden()
        p.get_by_role("button",name="Sign out").click()
        self.signin("viewer")
        expect(p.locator("#queue")).to_contain_text("Scoped support incident")
        expect(p.get_by_role("button",name="+ New incident")).to_be_hidden()
        p.locator("#queue .ticket").filter(has_text="Scoped support incident").click()
        expect(p.locator("#detail h2")).to_have_text("Scoped support incident")
        expect(p.get_by_role("button",name="Apply action")).to_have_count(0)
        self.assertFalse(self.errors)

    def test_z_search_and_paginated_queue(self):
        p=self.page;p.goto(self.url);self.signin()
        for i in range(22):
            response=p.request.post(self.url+"/api/tickets",headers={"X-SmartDesk-Request":"1"},
                data={"client_ref":f"browser-queue-{i:03d}","title":f"Pagination sample {i:03d}",
                      "description":"Fictional incident for queue validation.", "team":"support"})
            self.assertEqual(response.status,201)
        p.get_by_label("Search incidents").fill("Pagination sample")
        p.get_by_role("button",name="Apply filters").click()
        expect(p.locator("#queue-count")).to_have_text("1–20 of 22 incidents")
        expect(p.locator("#queue .ticket")).to_have_count(20)
        p.get_by_role("button",name="Next",exact=True).click()
        expect(p.locator("#queue-count")).to_have_text("21–22 of 22 incidents")
        expect(p.locator("#queue .ticket")).to_have_count(2)
        p.get_by_role("button",name="Previous",exact=True).click()
        expect(p.locator("#queue-count")).to_have_text("1–20 of 22 incidents")
        p.get_by_label("Search incidents").fill("Pagination sample 021")
        p.get_by_role("button",name="Apply filters").click()
        expect(p.locator("#queue-count")).to_have_text("1–1 of 1 incidents")
        expect(p.locator("#queue .ticket")).to_contain_text("Pagination sample 021")
        self.capture("queue-search.png")
        self.assertFalse(self.errors)


    def test_zz_export_all_filtered_rows(self):
        import csv
        p=self.page;p.goto(self.url);self.signin()
        for i in range(21):
            response=p.request.post(self.url+"/api/tickets",headers={"X-SmartDesk-Request":"1"},
                data={"client_ref":f"browser-export-{i:03d}","title":f"CSV validation {i:03d}",
                      "description":"Private fictional export test description.","team":"support"})
            self.assertEqual(response.status,201)
        p.get_by_label("Search incidents").fill("CSV validation")
        p.get_by_role("button",name="Apply filters").click()
        expect(p.locator("#queue-count")).to_have_text("1–20 of 21 incidents")
        with p.expect_download() as download:
            p.get_by_role("button",name="Export CSV",exact=True).click()
        result=download.value
        self.assertEqual(result.suggested_filename,"smartdesk-sla-report.csv")
        with open(result.path(),newline="",encoding="utf-8") as f:rows=list(csv.DictReader(f))
        self.assertEqual(len(rows),21)
        self.assertTrue(all(row["team"]=="support" for row in rows))
        self.assertNotIn("description",rows[0])
        expect(p.locator("#notice")).to_contain_text("CSV report downloaded")
        self.capture("sla-export.png")
        self.assertFalse(self.errors)

    def test_zzz_membership_and_team_sla(self):
        p=self.page;p.goto(self.url);self.signin()
        p.get_by_role("button",name="Administration",exact=True).click()
        p.get_by_role("button",name="Edit membership for network-agent").click()
        p.get_by_label("New role").select_option("viewer")
        p.get_by_label("New team").select_option("support")
        p.get_by_role("button",name="Save membership").click()
        expect(p.locator("#account-list .directory-row").filter(has_text="network-agent")).to_contain_text("viewer · support")
        p.get_by_role("button",name="SLA policy for support").click()
        expect(p.locator("#policy-target")).to_contain_text("Revision 0")
        p.get_by_label("Critical response (min)").fill("5")
        p.locator("#policy-form").get_by_label("Reason").fill("Fictional SLA change")
        p.get_by_role("button",name="Save policy").click()
        expect(p.locator("#admin-status")).to_have_text("SLA policy saved.")
        p.get_by_role("button",name="SLA policy for support").click()
        expect(p.locator("#policy-target")).to_contain_text("Revision 1")
        expect(p.get_by_label("Critical response (min)")).to_have_value("5")
        self.capture("team-sla-policy.png")
        p.get_by_role("button",name="Cancel",exact=True).click()
        expect(p.locator("#admin-history")).to_contain_text("sla policy updated")
        self.assertFalse(self.errors)

if __name__=="__main__":unittest.main()
