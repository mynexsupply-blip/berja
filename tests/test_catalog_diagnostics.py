import io
import json
import urllib.error
from unittest.mock import patch
from berja.catalog_cards import extract_cards, merge_cards
from berja.auto_import import eligibility
from berja.worker import web_drafts,new_report
from berja.import_policy import ImportPolicy,category_for
from berja.gemini import http_problem, GeminiProblem, generate
from berja.crawler import crawl, discover

# Synthetic fixtures mirror the DOM pattern, not the supplier's catalogue/data.
LIST="""<title>Catalog | SANY Uzbekistan</title><main><p>Найдено: 2 моделей</p>
<a href="/products/demo-one"><img alt="SANY X100 Прицепной бетононасос - demo"><span>Прицепной бетононасос</span>
<div><span>Мощность</span><span>11 кВт</span></div><h3>X100</h3><p>Демонстрационный насос</p></a>
<a href="/products/demo-two"><img alt="SANY X200 Дорожный каток - demo"><span>Дорожный каток</span>
<div><span>Масса</span><span>20 кг</span></div><h3>X200</h3></a>
</main>""".encode()
DETAIL="""<title>X100 — Прицепной бетононасос | SANY Uzbekistan</title><meta property="og:title" content="SANY X100 — Прицепной бетононасос | SANY Uzbekistan">
<main><div><span>Прицепной бетононасос</span><h1>X100</h1><p>Демонстрационный насос</p>
<div><p>Цена</p><p>999 USD</p></div></div>
<section><h2>Технические характеристики</h2><div><span>Мощность</span><span>11 кВт</span></div><div><span>Масса</span><span>15 кг</span></div></section></main>""".encode()
BASE="https://www.sanyasia.uz/products"
def test_cards_merge_without_gemini():
    report=new_report()
    with patch("berja.worker.enabled",return_value=False),patch("berja.worker.enrich") as ai:
        rows=list(web_drafts([(BASE,LIST),(BASE+"/demo-one",DETAIL)],ImportPolicy(),report))
    ai.assert_not_called()
    assert len(rows)==2
    assert all(eligibility(x,x.raw["category"])=="" for x in rows)
    first=rows[0]
    assert first.payload["brand"]=="SANY" and first.payload["model"]=="X100"
    assert first.raw["specifications"]=={"Мощность":"11 кВт","Масса":"15 кг"}
    assert first.raw["url"]==BASE+"/demo-one"
    assert first.raw["sources"]==[BASE,BASE+"/demo-one"]
    assert report["found_direct"]==2
    assert report["duplicates"]==1

def test_card_conflict_review_and_no_brand_inference():
    first=extract_cards(BASE,LIST)[0]
    other=extract_cards(BASE+"/demo-one",DETAIL.replace(b"11 ",b"99 "))[0]
    merged=merge_cards(first,other)
    assert eligibility(merged,category_for(merged.payload["name"]))
    generic=extract_cards("https://example.com/products",LIST)[0]
    assert not generic.payload.get("brand")

def test_public_documents_discovery():
    links=b'<a href="/brochure/demo.pdf">PDF</a><a href="https://other.test/secret.pdf">Outside</a><a href="/products?page=2">Next</a><a href="/products?token=abc">Secret</a>'
    assert set(discover("https://example.com/",links,include_documents=True))=={"https://example.com/brochure/demo.pdf","https://example.com/products?page=2"}

def test_http_errors_safe_quota():
    payload={"error":{"message":"raw secret API key and response","status":"RESOURCE_EXHAUSTED","details":[{"violations":[{"quotaId":"GenerateContentPerDay","quotaValue":"10"}]},{"retryDelay":"34.2s"}]}}
    exc=urllib.error.HTTPError("https://example.com/?token=secret",429,"secret",{},io.BytesIO(json.dumps(payload).encode()))
    problem=http_problem(exc)
    e=problem.event()
    assert problem.fatal and e["code"]=="RESOURCE_EXHAUSTED" and e["retry_after_seconds"]==35
    assert e["details"]["quotaId"]=="GenerateContentPerDay"
    assert "secret" not in json.dumps(e)

def test_ai_stops_on_quota_but_retains_direct_cards():
    report=new_report()
    with patch("berja.worker.enabled",return_value=True),patch("berja.worker.enrich",side_effect=GeminiProblem("Quota",code="RESOURCE_EXHAUSTED",fatal=True,http_status=429)) as ai:
        rows=list(web_drafts([(BASE,LIST),("https://example.com/one",b"<main>excavator X900</main>"),("https://example.com/two",b"<main>excavator X901</main>")],ImportPolicy(),report))
    assert len(rows)==2 and ai.call_count==1
    assert report["ai_errors"]==1 and report["ai_skipped"]==1
    assert any(e["http_status"]==429 for e in report["events"] if "http_status" in e)
    assert report["skip_reasons"]=={"RESOURCE_EXHAUSTED":1}

def test_generation_uses_actual_text_and_finish_reason():
    class Response(io.BytesIO):
        pass
    with patch("berja.gemini.urllib.request.urlopen",return_value=Response(json.dumps({"usageMetadata":{"totalTokenCount":12},"candidates":[{"finishReason":"STOP","content":{"parts":[{"thought":True,"text":"hidden"},{"text":"[{\"test\":\"BERJA\"}]"}]}}]}).encode())):
        usage={}
        assert generate({"key":"dummy","model":"gemini-test"},"test",usage)==[{"test":"BERJA"}]
        assert usage["totalTokenCount"]==12
    with patch("berja.gemini.urllib.request.urlopen",return_value=Response(b'{"candidates":[{"finishReason":"MAX_TOKENS"}]}')):
        try: generate({"key":"dummy","model":"gemini-test"},"test")
        except GeminiProblem as exc: assert exc.code=="MAX_TOKENS"
        else: assert False

def test_linked_pdf_ocr_diagnostic_and_local_spreadsheet():
    from berja.importers import Draft
    report=new_report()
    with patch("berja.worker.file_drafts",return_value=iter([Draft("PDF p1",{"notice":"OCR"},{})])),patch("berja.worker.enabled",return_value=True),patch("berja.worker.enrich") as ai:
        assert list(web_drafts([("https://example.com/catalog.pdf",b"%PDF-1.4")],ImportPolicy(),report))==[]
    ai.assert_not_called()
    assert report["documents"]==1 and report["parse_errors"]==1
    assert report["events"][0]["code"]=="PDF_OCR_REQUIRED"

def test_public_sitemap_discovery(monkeypatch):
    from berja import crawler
    def fetch(url,types):
        if url.endswith("robots.txt"): return b"User-agent: *\nAllow: /\nSitemap: https://example.com/sitemap.xml"
        if url.endswith("sitemap.xml"): return b'<urlset><url><loc>https://example.com/products/x1</loc></url><url><loc>https://outside.test/products/y</loc></url></urlset>'
        return b"<main>Example</main>"
    monkeypatch.setattr(crawler,"fetch",fetch)
    monkeypatch.setattr(crawler.time,"sleep",lambda _:None)
    pages,errors,truncated=crawl("https://example.com/",max_pages=5)
    assert [u for u,_ in pages]==["https://example.com/","https://example.com/products/x1"]
    assert not errors and not truncated
