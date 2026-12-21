import unittest
from io import BytesIO
from unittest.mock import patch
from openpyxl import Workbook
from pypdf import PdfWriter
from berja.importers import file_drafts,normalize_identifier,collect_drafts,ImportProblem
from berja.webimport import public_url,public_ips,page_drafts,website_bytes
from berja.catalog import Identifier,Product

class ImportTests(unittest.TestCase):
    def test_csv_ru(self):
        rows=list(file_drafts('csv','Наименование;Артикул;Цена\nПневмоударник;DHD-360;20\n'.encode()))
        self.assertEqual(rows[0].payload,{'name':'Пневмоударник','identifier':'DHD-360','price':'20'})
    def test_excel(self):
        book=Workbook();s=book.active;s.title='Бурение';s.append(['Product','OEM','Brand']);s.append(['Hammer','001-A','Demo']);f=BytesIO();book.save(f)
        row=list(file_drafts('xlsx',f.getvalue()))[0]
        self.assertEqual(row.payload['identifier'],'001-A')
        self.assertIn('Бурение',row.locator)
    def test_unknown_columns(self):
        rows=list(file_drafts('csv',b'ABC;123\nDEF;456'))
        self.assertEqual(len(rows),2)
        self.assertEqual(rows[0].payload,{})
    def test_pdf_scan(self):
        writer=PdfWriter();writer.add_blank_page(100,100);buf=BytesIO();writer.write(buf)
        rows=list(file_drafts('pdf',buf.getvalue()))
        self.assertIn('OCR',rows[0].raw['notice'])
        self.assertEqual(rows[0].payload,{})
    def test_website_jsonld(self):
        raw=b'<script type="application/ld+json">{"@type":"Product","name":"Hammer","mpn":"001-A","brand":{"name":"Demo"}}</script>'
        self.assertEqual(list(page_drafts(raw))[0].payload['identifier'],'001-A')
    def test_website_raw(self):
        rows=list(page_drafts(b'<p>Hammer</p><script>ignore</script>'))
        self.assertEqual(rows[0].raw['text'],'Hammer')
        self.assertEqual(rows[0].payload,{})
    def test_url_restrictions(self):
        for bad in ['http://example.com','https://abc:password@example.com','https://example.com:81','https://example.com/#hello','https://example.com/\n']:
            with self.assertRaises(ImportProblem): public_url(bad)
        with patch('berja.webimport.socket.getaddrinfo',return_value=[(0,0,0,'',('127.0.0.1',443))]):
            with self.assertRaises(ImportProblem): public_ips('internal.example')
    def test_robots(self):
        with patch('berja.webimport.fetch',return_value=b'User-agent: *\nDisallow: /catalog') as fetch:
            with self.assertRaises(ImportProblem): website_bytes('https://example.org/catalog')
            self.assertEqual(fetch.call_count,1)
    def test_identifier(self):
        self.assertEqual(normalize_identifier(' 001-r–42 '),'001R42')
    def test_empty(self):
        with self.assertRaises(ImportProblem): collect_drafts([])
    def test_schema(self):
        with self.assertRaises(ValueError): Product(name='   ',category_id=1)
        with self.assertRaises(ValueError): Identifier(product_id=1,raw_value='x',kind='bad')
