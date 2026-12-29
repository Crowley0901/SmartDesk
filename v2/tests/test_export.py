"""CSV snapshot authorization, stable filters, privacy and SLA calculations."""
import csv
import io
import tempfile
import unittest
from datetime import datetime,timedelta,timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from desk.api import create_app
from support import setup_accounts,session_client

class ExportTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.now=datetime(2026,1,1,tzinfo=timezone.utc)
        self.app=create_app(Path(tmp.name)/"desk.db",lambda:self.now,testing=True)
        self.guest=TestClient(self.app);self.guest.__enter__();self.addCleanup(self.guest.__exit__,None,None,None)
        setup_accounts(self.app.state.desk)
        self.admin=session_client(self.app,"alex",self)
        self.agent=session_client(self.app,"morgan",self)
        self.viewer=session_client(self.app,"viewer",self)
        self.other=session_client(self.app,"sam",self)
        self.path="/api/queue/export.csv"

    def ticket(self,ref,team="support",title="Printer offline",impact="individual"):
        response=self.admin.post("/api/tickets",json={"client_ref":ref,"title":title,
            "description":"Private diagnostic details for a fictional incident.","team":team,"impact":impact})
        self.assertEqual(response.status_code,201,response.text)
        return response.json()

    def export(self, client, **params):
        response=client.get(self.path,params=params)
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.headers["content-disposition"],'attachment; filename="smartdesk-sla-report.csv"')
        self.assertIn("text/csv",response.headers["content-type"])
        self.assertEqual(response.headers["cache-control"],"no-store")
        return list(csv.DictReader(io.StringIO(response.text)))

    def test_access_scope_applies_to_export(self):
        a=self.ticket("export-support")
        b=self.ticket("export-network",team="network")
        self.assertEqual(self.guest.get(self.path).status_code,401)
        for client in (self.agent,self.viewer):
            self.assertEqual([r["id"] for r in self.export(client)],[str(a["id"])])
            self.assertEqual(client.get(self.path,params={"team":"network"}).status_code,404)
        self.assertEqual([r["id"] for r in self.export(self.other)],[str(b["id"])])
        self.assertEqual(len(self.export(self.admin)),2)

    def test_matches_applied_filters_but_exports_all_pages(self):
        for i in range(23):self.ticket(f"export-row-{i:03d}",title=f"Conexión 100%_{i:03d}")
        self.ticket("export-different",title="Conexión wildcard")
        self.ticket("export-foreign",team="network",title="Conexión 100%_outside")
        params={"team":"support","search":"CONEXIÓN 100%_","status":"Open","priority":"Normal"}
        page=self.admin.get("/api/queue",params=params).json()
        rows=self.export(self.admin,**params)
        self.assertEqual(page["total"],23)
        self.assertEqual(len(page["items"]),20)
        self.assertEqual(len(rows),23)
        self.assertEqual(len({r["id"] for r in rows}),23)
        self.assertEqual(len(self.export(self.admin,search="INC-"+rows[-1]["id"])),1)

    def test_metadata_only_and_current_sla_calculation(self):
        item=self.ticket("export-privacy",title='=HYPERLINK("example")',impact="organization")
        self.now+=timedelta(minutes=20)
        row=self.export(self.admin)[0]
        detail=self.admin.get(f"/api/tickets/{item['id']}").json()
        self.assertEqual(row["response_state"],detail["sla"]["response"]["state"])
        self.assertEqual(int(row["response_overdue_seconds"]),detail["sla"]["response"]["overdue_seconds"])
        self.assertEqual(row["snapshot_utc"],self.now.isoformat(timespec="microseconds"))
        self.assertEqual(row["response_due"],detail["response_due"])
        self.assertEqual(row["sla_policy_revision"],str(detail["sla_policy_revision"]))
        self.assertNotIn("title",row);self.assertNotIn("description",row);self.assertNotIn("assignee",row)
        body=self.admin.get(self.path).text
        for secret in ("HYPERLINK","Private diagnostic","export-privacy","password_hash","morgan"):
            self.assertNotIn(secret,body)

    def test_export_limit_refuses_instead_of_silent_truncation(self):
        self.ticket("export-limit-1",title="Network cable")
        self.ticket("export-limit-2",title="Second network cable")
        self.ticket("export-limit-3",title="Printer issue")
        with patch("desk.service.EXPORT_LIMIT",2):
            r=self.admin.get(self.path)
            self.assertEqual(r.status_code,413)
            self.assertNotIn("content-disposition",r.headers)
            self.assertEqual(len(self.export(self.admin,search="network cable")),2)

    def test_empty_and_invalid_filter(self):
        response=self.agent.get(self.path)
        self.assertEqual(response.status_code,200)
        self.assertIn("snapshot_utc",response.text)
        self.assertEqual(list(csv.DictReader(io.StringIO(response.text))),[])
        for params in ({"status":"invalid"},{"priority":"invalid"},{"search":"x"*121},{"team":"../support"}):
            self.assertEqual(self.agent.get(self.path,params=params).status_code,422)

    def test_revoked_session_cannot_export(self):
        self.ticket("export-revoked")
        self.assertEqual(self.admin.post("/api/admin/accounts/morgan/state",json={"active":False}).status_code,200)
        self.assertEqual(self.agent.get(self.path).status_code,401)
