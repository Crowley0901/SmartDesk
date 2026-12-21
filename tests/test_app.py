import tempfile,unittest
from pathlib import Path
from fastapi.testclient import TestClient
import app
from knowledge import analyze
class TriageTests(unittest.TestCase):
    def test_categories(self):
        for text,cat in [('password reset locked account','Access'),('wifi internet connection','Network'),('printer jam paper','Hardware'),('outlook email sync','Software'),('phishing malicious email','Security')]:
            self.assertEqual(analyze(text)['category'],cat)
    def test_security_priority(self):self.assertEqual(analyze('suspicious phishing email')['priority'],'Critical')
    def test_impact(self):
        self.assertEqual(analyze('wifi','organization')['priority'],'Critical');self.assertEqual(analyze('wifi','team')['priority'],'High')
    def test_unknown(self):self.assertEqual(analyze('xyz qqq zzzz')['category'],'General');self.assertTrue(analyze('xyz qqq zzzz')['needs_review'])
    def test_sources(self):
        a=analyze('VPN connection timeout');self.assertEqual(a['articles'][0]['id'],'KB-202');self.assertGreater(len(a['articles'][0]['steps']),0)
class API(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();app.DB=Path(self.temp.name)/'test.db';self.c=TestClient(app.app);self.c.__enter__()
    def tearDown(self):self.c.__exit__(None,None,None);self.temp.cleanup()
    def create(self):return self.c.post('/api/tickets',json={'title':'Printer offline','description':'Printer jam prevents printing','impact':'team'}).json()
    def test_seed(self):self.assertEqual(len(self.c.get('/api/tickets').json()),5)
    def test_create(self):
        t=self.create();self.assertEqual(t['category'],'Hardware');self.assertEqual(t['priority'],'High');self.assertEqual(t['status'],'Open')
    def test_update_and_audit(self):
        t=self.create();r=self.c.patch('/api/tickets/'+str(t['id']),json={'status':'Resolved','assignee':'Alex Chen','note':'Tested successfully'});self.assertEqual(r.json()['status'],'Resolved');d=self.c.get('/api/tickets/'+str(t['id'])).json();self.assertIn('Tested successfully',d['events'][0]['message'])
    def test_validation(self):self.assertEqual(self.c.post('/api/tickets',json={'title':'x','description':'y'}).status_code,422)
    def test_missing(self):self.assertEqual(self.c.get('/api/tickets/500').status_code,404)
    def test_human_override_preserves_ai(self):
        t=self.create();r=self.c.patch('/api/tickets/'+str(t['id']),json={'priority':'Normal','category':'General'}).json();self.assertEqual(r['category'],'General');self.assertEqual(r['analysis']['category'],'Hardware')
if __name__=='__main__':unittest.main()
