import unittest
from pathlib import Path
from playwright.sync_api import expect
from browser_fixture import browser_session
class SmartDeskUI(unittest.TestCase):
    def test_ticket_triage_and_resolution(self):
        with browser_session("SMARTDESK_DB",{"width":1440,"height":950}) as (page,url,errors):
            page.goto(url);expect(page.locator("#inspector #update-form")).to_be_visible()
            Path("screenshots").mkdir(exist_ok=True)
            page.screenshot(path="screenshots/smartdesk-dashboard.png",full_page=True)
            page.locator("#create-top").click()
            page.locator("#subject").fill("VPN connection issue")
            page.locator("#description").fill("VPN tunnel times out and remote network is not connecting")
            page.locator("#impact").select_option("team")
            page.get_by_role("button",name="Analyze and create ticket").click()
            expect(page.get_by_text("Ticket created and analyzed locally.")).to_be_visible()
            expect(page.locator("#inspector h2")).to_have_text("VPN connection issue")
            expect(page.locator(".triage")).to_contain_text("Network")
            expect(page.locator(".triage")).to_contain_text("High")
            expect(page.locator(".source").first).to_contain_text("KB-202")
            page.screenshot(path="screenshots/smartdesk-triage.png",full_page=True)
            page.locator("#update-form select[name=status]").select_option("Resolved")
            page.locator("#update-form textarea").fill("Resolved in test")
            page.get_by_role("button",name="Save changes").click()
            expect(page.get_by_text("Ticket updated.")).to_be_visible()
            expect(page.locator(".event").first).to_contain_text("Resolved in test")
            self.assertFalse(errors,errors)
    def test_mobile_layout(self):
        with browser_session("SMARTDESK_DB",{"width":390,"height":844}) as (page,url,errors):
            page.goto(url);expect(page.locator("#inspector #update-form")).to_be_visible()
            self.assertFalse(page.evaluate("document.documentElement.scrollWidth>innerWidth"))
            Path("screenshots").mkdir(exist_ok=True)
            page.screenshot(path="screenshots/smartdesk-mobile.png",full_page=True)
            self.assertFalse(errors,errors)
