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
        with patch('berja.worker.website_bytes',side_effect=OSError('secret should not be logged')):
            self.assertTrue(run_once())
        job=next(j for j in self.client.get('/api/jobs').json() if j['id']==first['id'])
        self.assertEqual(job['status'],'failed')
        self.assertNotIn('secret',job['error'])
        self.post(f"jobs/{first['id']}/retry",{})
        data=b'<script type="application/ld+json">{"@type":"Product","name":"Test Web Drill","mpn":"X0001"}</script>'
        with patch('berja.worker.website_bytes',return_value=data):
            self.assertTrue(run_once())
            second=self.post(f'sources/{source_id}/run',{})
            self.assertTrue(run_once())
        rows=self.client.get('/api/candidates?job_id='+str(first['id'])).json()
        self.assertEqual(rows[0]['payload']['identifier'],'X0001')
        self.assertEqual(self.client.get('/api/jobs').json()[0]['status'],'duplicate')
        self.post('candidates/'+str(rows[0]['id'])+'/review',{'decision':'reject'})
        with db() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM documents WHERE source_id=%s',(source_id,)).fetchone()['n'],1)
