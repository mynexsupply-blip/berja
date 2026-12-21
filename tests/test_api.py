import os
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from berja.main import app
from berja.migrate import migrate
from berja.worker import run_once
from berja.db import db

PASSWORD='test-only-admin-password-123456789'
HEAD={'X-Berja-Request':'1'}

class SecurityTests(unittest.TestCase):
    def setUp(self):
        os.environ['ADMIN_PASSWORD']=PASSWORD
        os.environ['ADMIN_USER']='admin'
        self.client=TestClient(app)
    def test_no_guest(self):
        self.assertEqual(self.client.get('/').status_code,401)
        self.assertEqual(self.client.get('/api/summary').status_code,401)
    def test_csrf(self):
        self.assertEqual(self.client.post('/api/catalog/brands',auth=('admin',PASSWORD),json={'name':'Fake'}).status_code,403)
    def test_page(self):
        r=self.client.get('/',auth=('admin',PASSWORD))
        self.assertEqual(r.status_code,200)
        self.assertIn('BERJA',r.text)
        self.assertIn("frame-ancestors 'none'",r.headers['content-security-policy'])

@unittest.skipUnless(os.getenv('BERJA_TEST_DB')=='1','Requires disposable PostgreSQL DB')
class DatabaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ['ADMIN_PASSWORD']=PASSWORD
        os.environ['ADMIN_USER']='admin'
        migrate();migrate()
        cls.client=TestClient(app,headers=HEAD); cls.client.auth=('admin',PASSWORD)
    def post(self,url,data):
        r=self.client.post('/api/'+url,json=data)
        self.assertIn(r.status_code,(200,201),r.text)
        return r.json()
    def test_import_review_and_crud(self):
        supplier=self.post('catalog/suppliers',{'name':'Synthetic supplier'})
        brand=self.post('catalog/brands',{'name':'Synthetic brand'})
        self.assertEqual(self.client.post('/api/catalog/brands',json={'name':'Synthetic brand'}).status_code,409)
        cat=self.post('catalog/categories',{'name':'Synthetic category'})
        child=self.post('catalog/categories',{'name':'Synthetic child','parent_id':cat['id']})
        self.assertEqual(self.client.put('/api/catalog/categories/'+str(cat['id']),json={'name':cat['name'],'parent_id':child['id']}).status_code,422)
        model=self.post('catalog/equipment_models',{'brand_id':brand['id'],'name':'X001'})
        product=self.post('catalog/products',{'name':'Demo 1','category_id':cat['id'],'brand_id':brand['id'],'model_id':model['id']})
        self.post('catalog/product_identifiers',{'product_id':product['id'],'raw_value':'00-X1','kind':'OEM'})
        self.assertEqual(self.client.get('/api/catalog/product_identifiers?q=00-X1').json()['total'],1)
        self.assertEqual(self.client.get('/api/catalog/products?q=00X1').json()['total'],1)
        self.assertEqual(self.client.get('/api/catalog/products?q=X001').json()['total'],1)
        r=self.client.post('/api/import/upload',data={'supplier_id':supplier['id'],'name':'Synthetic catalog'},files={'file':('demo.csv',b'name;sku;price\nDemo 2;XX42;10\n','text/csv')})
        self.assertEqual(r.status_code,201,r.text)
        job=r.json()
        self.assertTrue(run_once())
        candidates=self.client.get('/api/candidates?job_id='+str(job['id'])).json()
        self.assertEqual(len(candidates),1)
        c=candidates[0]
        result=self.post('candidates/'+str(c['id'])+'/review',{'decision':'approve','product':{'name':'Demo 2','category_id':cat['id'],'brand_id':brand['id']},'identifier':'XX42','identifier_kind':'SKU','price':10,'currency':'UZS'})
        self.assertEqual(result['status'],'approved')
        url='/api/candidates/'+str(c['id'])+'/review'
        self.assertEqual(self.client.post(url,json={'decision':'reject'}).status_code,409)
        self.assertEqual(self.client.get('/api/jobs').json()[0]['status'],'complete')
        self.assertEqual(self.client.get('/api/summary').json()['pending'],0)
        with db() as conn:
            self.assertEqual(conn.execute("SELECT count(*) AS n FROM supplier_offers WHERE product_id=%s",(result['product_id'],)).fetchone()['n'],1)
        r=self.client.post('/api/import/upload',data={'supplier_id':supplier['id'],'name':'Synthetic catalog','source_id':job['source_id']},files={'file':('demo.csv',b'name;sku;price\nDemo 2;XX42;10\n','text/csv')})
        self.assertEqual(r.status_code,409)


    def test_website_reimport_and_failed_job(self):
        supplier=self.post('catalog/suppliers',{'name':'Synthetic web supplier'})
        source=self.post('sources/website',{'supplier_id':supplier['id'],'name':'Synthetic site','url':'https://example.org/catalog'})
        source_id=source['id']
        first=self.post(f'sources/{source_id}/run',{})
        self.assertEqual(self.client.post(f'/api/sources/{source_id}/run',json={}).status_code,409)
        with patch('berja.worker.crawl',side_effect=OSError('secret should not be logged')):
            self.assertTrue(run_once())
        job=next(j for j in self.client.get('/api/jobs').json() if j['id']==first['id'])
        self.assertEqual(job['status'],'failed')
        self.assertNotIn('secret',job['error'])
        self.post(f"jobs/{first['id']}/retry",{})
        data=b'<script type="application/ld+json">{"@type":"Product","name":"Test Web Excavator","mpn":"X0001"}</script>'
        with patch('berja.worker.crawl',return_value=([(source['url'],data)],[],False)):
            self.assertTrue(run_once())
            second=self.post(f'sources/{source_id}/run',{})
            self.assertTrue(run_once())
        rows=self.client.get('/api/candidates?job_id='+str(first['id'])).json()
        self.assertEqual(rows[0]['payload']['identifier'],'X0001')
        self.assertEqual(self.client.get('/api/jobs').json()[0]['status'],'duplicate')
        self.post('candidates/'+str(rows[0]['id'])+'/review',{'decision':'reject'})
        with db() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM documents WHERE source_id=%s',(source_id,)).fetchone()['n'],1)

    def test_intelligent_import_settings_auto_and_conflicts(self):
        cfg=self.client.get('/api/settings/import').json()
        self.assertEqual(cfg['mode'],'auto')
        self.assertEqual(cfg['max_pages'],100)
        self.assertEqual(len(cfg['categories']),10)
        self.assertEqual(self.client.put('/api/settings/import',json={'max_pages':101}).status_code,422)
        self.assertEqual(self.client.put('/api/settings/import',json={'categories':['Unknown']}).status_code,422)
        supplier=self.post('catalog/suppliers',{'name':'Synthetic smart supplier'})
        source=self.post('sources/website',{'supplier_id':supplier['id'],'name':'Smart demo','url':'https://example.org/catalog'})
        url=source['url']; sid=source['id']
        product=b'<script type="application/ld+json">{"@type":"Product","name":"Demo M100 excavator","brand":{"name":"Demo Heavy"},"model":"M100","mpn":"P-100","additionalProperty":[{"name":"Power","value":"100 kW"}]}</script>'
        noise=b'<nav>Excavator M99</nav><footer>Contact us</footer><main>Company history</main>'
        pages=[(url,product),(url+'/same',product),(url+'/about',noise)]
        job=self.post(f'sources/{sid}/run',{})
        with patch('berja.worker.crawl',return_value=(pages,[],False)) as crawl,patch('berja.worker.enabled',return_value=False):
            self.assertTrue(run_once())
            crawl.assert_called_with(url,max_pages=100)
        current=next(j for j in self.client.get('/api/jobs').json() if j['id']==job['id'])
        self.assertEqual(current['status'],'complete')
        self.assertEqual(current['report']['approved'],1)
        self.assertEqual(current['report']['duplicates'],1)
        self.assertEqual(current['report']['filtered'],1)
        approved=self.client.get(f"/api/candidates?job_id={job['id']}&status=approved").json()
        self.assertEqual(approved[0]['raw']['url'],url)
        pid=approved[0]['product_id']
        with db() as conn:
            p=conn.execute("SELECT * FROM products WHERE id=%s",(pid,)).fetchone()
            self.assertEqual(p['attributes'],{'Power':'100 kW'})
            self.assertIsNotNone(p['model_id'])
            offer=conn.execute("SELECT id FROM supplier_offers WHERE product_id=%s",(pid,)).fetchone()
            conn.execute("UPDATE supplier_offers SET price=123,currency='USD' WHERE id=%s",(offer['id'],))
        # Same snapshot can be reprocessed safely; no duplicate product or price overwrite.
        again=self.post(f"jobs/{job['id']}/reprocess",{})
        with patch('berja.worker.crawl') as crawler,patch('berja.worker.enabled',return_value=False):
            self.assertTrue(run_once())
            crawler.assert_not_called()
        rows=self.client.get(f"/api/candidates?job_id={again['id']}&status=approved").json()
        self.assertEqual(rows[0]['product_id'],pid)
        with db() as conn:
            self.assertEqual(conn.execute("SELECT count(*) AS n FROM products WHERE name='Demo M100 excavator'").fetchone()['n'],1)
            self.assertEqual(conn.execute("SELECT price FROM supplier_offers WHERE id=%s",(offer['id'],)).fetchone()['price'],123)
        # Conflicting manufacturer number must not create a new product.
        conflict=self.post(f'sources/{sid}/run',{})
        wrong=product.replace(b'Demo M100 excavator',b'Demo M200 excavator').replace(b'"model":"M100"',b'"model":"M200"')
        with patch('berja.worker.crawl',return_value=([(url,wrong)],[],False)),patch('berja.worker.enabled',return_value=False):
            self.assertTrue(run_once())
        pending=self.client.get(f"/api/candidates?job_id={conflict['id']}").json()
        self.assertEqual(len(pending),1)
        self.assertIn('конфликт',pending[0]['raw']['review_reason'].lower())
        self.post(f"candidates/{pending[0]['id']}/review",{'decision':'reject'})
        # Private Excel/CSV with explicit columns uses local parser, not Gemini.
        r=self.client.post('/api/import/upload',data={'supplier_id':supplier['id'],'name':'Local parts'},
            files={'file':('parts.csv',b'name;brand;mpn;price\nHydraulic pump;Demo Heavy;PU-987;90\n','text/csv')})
        self.assertEqual(r.status_code,201)
        with patch('berja.worker.enrich') as ai:
            self.assertTrue(run_once())
            ai.assert_not_called()
        local=self.client.get(f"/api/candidates?job_id={r.json()['id']}&status=approved").json()
        self.assertEqual(len(local),1)
        with db() as conn:
            self.assertIsNone(conn.execute("SELECT price FROM supplier_offers WHERE product_id=%s",(local[0]['product_id'],)).fetchone()['price'])
        # Manual switch saved and visible. It must stop automatic approval.
        cfg.pop('available_categories')
        self.assertEqual(self.client.put('/api/settings/import',json={**cfg,'mode':'manual','max_pages':5}).status_code,200)
        manual=self.post(f"jobs/{job['id']}/reprocess",{})
        with patch('berja.worker.enabled',return_value=False):
            self.assertTrue(run_once())
        pending=self.client.get(f"/api/candidates?job_id={manual['id']}").json()
        self.assertEqual(len(pending),1)
        self.post(f"candidates/{pending[0]['id']}/review",{'decision':'reject'})
        self.assertEqual(self.client.put('/api/settings/import',json=cfg).status_code,200)

    def test_results_diagnostics_and_generation_test(self):
        from berja.gemini import GeminiProblem
        supplier=self.post('catalog/suppliers',{'name':'Synthetic report supplier'})
        source=self.post('sources/website',{'supplier_id':supplier['id'],'name':'Report site','url':'https://example.org/products'})
        job=self.post(f"sources/{source['id']}/run",{})
        pages=[(source['url'],b'<main>Excavator X100</main>')]
        with patch('berja.worker.crawl',return_value=(pages,[],False)),patch('berja.worker.enabled',return_value=True),patch('berja.worker.enrich',side_effect=GeminiProblem("Quota",code="RESOURCE_EXHAUSTED",http_status=429,fatal=True)):
            self.assertTrue(run_once())
        result=self.client.get(f"/api/jobs/{job['id']}/results")
        self.assertEqual(result.status_code,200)
        d=result.json()
        self.assertEqual(d['job']['report']['ai_errors'],1)
        self.assertEqual(d['job']['report']['events'][0]['code'],'RESOURCE_EXHAUSTED')
        self.assertEqual(d['job']['report']['events'][0]['http_status'],429)
        self.assertIsNotNone(d['job']['document_id'])
        self.assertEqual(d['total'],0)
        # Heavy diagnostics are not replicated in the history list.
        history=next(x for x in self.client.get('/api/jobs').json() if x['id']==job['id'])
        self.assertNotIn('events',history['report'])
        with patch('berja.gemini.check_generation',return_value={'ok':True,'message':'test'}):
            self.assertEqual(self.post('settings/gemini/generate-check',{})['ok'],True)

    def test_html_card_links_same_explicit_model_without_renaming(self):
        from tests.test_catalog_diagnostics import LIST
        supplier=self.post('catalog/suppliers',{'name':'Synthetic existing card supplier'})
        brand=self.post('catalog/brands',{'name':'SANY'})
        model=self.post('catalog/equipment_models',{'brand_id':brand['id'],'name':'X100'})
        categories=self.client.get('/api/catalog/categories?limit=200').json()['rows']
        cat=next(x for x in categories if x['name']=='Строительная спецтехника')
        p=self.post('catalog/products',{'name':'Existing display name','category_id':cat['id'],'brand_id':brand['id'],'model_id':model['id']})
        src=self.post('sources/website',{'supplier_id':supplier['id'],'name':'Synthetic card list','url':'https://www.sanyasia.uz/products'})
        j=self.post(f"sources/{src['id']}/run",{})
        with patch('berja.worker.crawl',return_value=([(src['url'],LIST)],[],False)),patch('berja.worker.enabled',return_value=False):
            self.assertTrue(run_once())
        result=self.client.get(f"/api/jobs/{j['id']}/results").json()
        self.assertEqual(result['counts'],{'approved':2})
        row=next(x for x in result['rows'] if x['payload']['model']=='X100')
        self.assertEqual(row['product_id'],p['id'])
        found=self.client.get('/api/catalog/products/'+str(p['id'])).json()
        self.assertEqual(found['name'],'Existing display name')
        self.assertEqual(found['attributes'],{'Мощность':'11 кВт'})
