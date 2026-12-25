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

ROOT=Path(__file__).resolve().parents[1]
class Browser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory();cls.addClassCleanup(cls.tmp.cleanup)
        with socket.socket() as s:s.bind(("127.0.0.1",0));port=s.getsockname()[1]
        cls.url=f"http://127.0.0.1:{port}"
        env={**os.environ,"SMARTDESK_V2_DB":str(Path(cls.tmp.name)/"browser.db")}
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
    def new(self,title,desc):
        p=self.page;p.goto(self.url);p.get_by_role("button",name="+ New incident").click()
        p.get_by_label("Title",exact=True).fill(title);p.get_by_label("Description",exact=True).fill(desc)
        p.get_by_role("button",name="Create incident").click()
        expect(p.locator("#detail h2")).to_have_text(title)
    def apply(self,action,note=""):
        p=self.page;p.get_by_label("Action",exact=True).select_option(action)
        if note:p.get_by_label("Reason / note").fill(note)
        before=p.locator("#detail small").first.inner_text()
        p.get_by_role("button",name="Apply action").click()
        expect(p.locator("#detail small").first).not_to_have_text(before)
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
    def test_mobile_bilingual_triage(self):
        self.page.set_viewport_size({"width":390,"height":844})
        self.new("Cuenta bloqueada","No puedo iniciar sesión con mi contraseña.")
        expect(self.page.locator(".suggested")).to_contain_text("Access")
        self.assertEqual(self.page.evaluate("document.documentElement.scrollWidth"),390)
        self.capture("mobile-triage.png");self.assertFalse(self.errors)
if __name__=="__main__":unittest.main()
