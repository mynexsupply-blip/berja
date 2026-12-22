"""Full browser + API + PostgreSQL + worker smoke test with synthetic fixtures.

No requests to external suppliers, Google or procurement platforms.
Requires a NEW, empty database whose name ends in _test.
"""
import json
import os
import sys
import threading
import time
from datetime import timedelta
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import uvicorn
from openpyxl import Workbook
from PIL import Image, ImageDraw, ImageFont
import xlwt
from playwright.sync_api import sync_playwright, expect
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
from berja.main import app
from berja.worker import run_once
from berja.migrate import migrate
from berja.db import db
from berja.diagnostics import DiagnosticProblem
from berja.gemini import GeminiProblem
from berja.tender_collection import today_uz
from tests.safety import require_empty_test_db

PASSWORD = "synthetic-browser-test-password-only"
ORIGIN = "https://example.org"
PRODUCT = "Synthetic E2E M100 excavator"
PART = "ZZ-E2E-98765"


def xlsx_bytes():
    book = Workbook()
    book.active.append(["Name", "Brand", "MPN", "Price"])
    book.active.append(["Hydraulic pump E2E", "Synthetic E2E", PART, 123])
    book.active.append(["Hydraulic pump E2E", "Synthetic E2E", PART, 123])
    buf = BytesIO()
    book.save(buf)
    return buf.getvalue()


def xls_bytes():
    book = xlwt.Workbook()
    sheet = book.add_sheet("Parts")
    for i, header in enumerate(["Name", "Brand", "MPN"]):
        sheet.write(0, i, header)
    for i, value in enumerate(["Hydraulic pump legacy E2E", "Synthetic E2E", "ZZ-XLS-001"]):
        sheet.write(1, i, value)
    buf = BytesIO()
    book.save(buf)
    return buf.getvalue()


def scan_bytes():
    # Raster-only PDF: OCR must actually read the pixels, not the text layer.
    image = Image.new("RGB", (1500, 500), "white")
    font = ImageFont.truetype("DejaVuSans.ttf", 52)
    ImageDraw.Draw(image).text((60, 120), "DTH HAMMER - MODEL TEST 87654",
                              font=font, fill="black")
    buf = BytesIO()
    image.save(buf, format="PDF", resolution=150)
    return buf.getvalue()


def pdf_bytes():
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                             NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica")})
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
    content = DecodedStreamObject()
    content.set_data(b"BT /F1 18 Tf 50 700 Td (Synthetic PDF hydraulic pump PD100) Tj ET")
    page[NameObject("/Contents")] = writer._add_object(content)
    buf = BytesIO()
    writer.write(buf)
    return buf.getvalue()


def check(name):
    print("PASS:", name, flush=True)


def scenario(page, url):
    def api(path, method="GET", data=None, status=None):
        r = page.request.fetch(url + "/api/" + path, method=method,
                               headers={"X-Berja-Request": "1"}, data=data)
        assert r.status == status if status is not None else r.ok, (path, r.status, r.text())
        return r.json() if r.ok else None

    def nav(label, heading):
        page.get_by_role("link", name=label).click()
        expect(page.get_by_role("heading", name=heading, exact=True)).to_be_visible()

    def refresh():
        page.get_by_role("button", name="Обновить", exact=True).click()

    def supplier_id():
        return api("catalog/suppliers")["rows"][0]["id"]

    def job(name):
        return next(r for r in api("jobs") if r["source"] == name)

    def results(name):
        refresh()
        row = page.get_by_role("row").filter(has_text=name).filter(
            has=page.get_by_role("button", name="Результаты импорта"))
        row.first.get_by_role("button", name="Результаты импорта").click()
        j = job(name)
        expect(page.get_by_role("heading", name=f"Результаты импорта №{j['id']}")).to_be_visible()
        return api(f"jobs/{j['id']}/results")

    def upload(name, filename, data, mime):
        nav("Каталоги / импорт", "Каталоги и импорт")
        page.get_by_role("button", name="+ Excel / PDF").click()
        page.locator("[name=supplier_id]").select_option(str(supplier_id()))
        page.locator("[name=name]").fill(name)
        page.locator("[name=file]").set_input_files(
            {"name": filename, "mimeType": mime, "buffer": data})
        page.get_by_role("button", name="Загрузить", exact=True).click()
        expect(page.get_by_text(name, exact=True).first).to_be_visible()
        with patch("berja.worker.enrich", side_effect=AssertionError("Private file sent to AI")) as ai:
            assert run_once()
            ai.assert_not_called()
        return results(name)

    assert page.request.get(url + "/healthz").json() == {"status": "ok"}
    assert page.request.get(url + "/api/summary").status == 401
    page.goto(url + "/")
    expect(page.get_by_role("heading", name="Добро пожаловать")).to_be_visible()
    page.get_by_label("Логин").fill("admin")
    page.get_by_label("Пароль", exact=True).fill("wrong")
    page.get_by_role("button", name="Войти в BERJA").click()
    expect(page.get_by_role("alert")).to_have_text("Неверный логин или пароль.")
    page.get_by_label("Пароль", exact=True).fill(PASSWORD)
    page.get_by_role("button", name="Войти в BERJA").click()
    expect(page.get_by_role("heading", name="Обзор каталога")).to_be_visible()
    assert page.request.post(url + "/api/catalog/brands", data={"name": "No CSRF"}).status == 403
    check("health, login, guest denial, CSRF")

    nav("Поставщики", "Поставщики")
    page.get_by_role("button", name="+ Добавить").click()
    page.get_by_label("Название", exact=True).fill("Synthetic E2E")
    page.get_by_role("button", name="Сохранить").click()
    expect(page.get_by_text("Synthetic E2E", exact=True)).to_be_visible()
    check("supplier CRUD via browser")

    csv = upload("E2E CSV", "demo.csv", b"Name;SKU\nDemo hammer;X001\n", "text/csv")
    assert csv["counts"] == {"pending": 1}, csv
    page.get_by_role("button", name="Перейти к проверке", exact=True).click()
    page.get_by_role("button", name="Проверить / утвердить").click()
    page.locator("[name=category_id]").select_option("1")
    page.get_by_role("button", name="Утвердить", exact=True).click()
    expect(page.get_by_text("В этой группе нет кандидатов.")).to_be_visible()
    nav("Товары", "Товары")
    expect(page.get_by_text("Demo hammer", exact=True)).to_be_visible()
    check("CSV upload, worker, manual approval, product list")

    excel = upload("E2E Excel", "demo.xlsx", xlsx_bytes(),
                   "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    assert excel["counts"] == {"approved": 1}, excel
    assert excel["job"]["report"]["duplicates"] == 1
    expect(page.get_by_role("heading", name="Hydraulic pump E2E")).to_be_visible()
    pid = excel["rows"][0]["product_id"]
    offers = api("catalog/supplier_offers")["rows"]
    offer = next(o for o in offers if o["product_id"] == pid)
    assert offer["price"] is None  # no automatic unverified price
    check("XLSX local extraction, auto approval, dedup, no automatic price")

    legacy = upload("E2E XLS", "legacy.xls", xls_bytes(), "application/vnd.ms-excel")
    assert legacy["counts"] == {"approved": 1}, legacy
    assert legacy["rows"][0]["payload"]["identifier"] == "ZZ-XLS-001"
    check("legacy XLS local extraction and auto approval")

    pdf = upload("E2E PDF", "demo.pdf", pdf_bytes(), "application/pdf")
    assert pdf["counts"] == {"pending": 1}
    assert pdf["rows"][0]["method"] == "pdf_text"
    candidates = api("candidates?job_id=" + str(pdf["job"]["id"]))
    assert "PD100" in candidates[0]["raw"]["text"]
    check("private PDF text extraction and review (not automatic product recognition)")

    scan = upload("E2E Scan", "scan.pdf", scan_bytes(), "application/pdf")
    assert scan["counts"] == {"pending": 1}, scan
    assert scan["rows"][0]["method"] == "ocr"
    scans = api("candidates?job_id=" + str(scan["job"]["id"]))
    assert "87654" in scans[0]["raw"]["text"]
    check("real local OCR on raster-only PDF, no external AI")

    broken = upload("E2E Broken", "bad.xlsx", b"not an Excel file",
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    assert broken["job"]["status"] == "failed"
    expect(page.get_by_role("heading", name="Ошибки и предупреждения")).to_be_visible()
    check("corrupt file safely fails with diagnostics")

    nav("Каталоги / импорт", "Каталоги и импорт")
    page.get_by_role("button", name="+ Сайт").click()
    page.locator("[name=supplier_id]").select_option(str(supplier_id()))
    page.locator("[name=name]").fill("E2E Site")
    page.locator("[name=url]").fill(ORIGIN + "/products")
    page.get_by_role("button", name="Добавить источник").click()
    expect(page.get_by_text("E2E Site", exact=True).first).to_be_visible()
    product = ('<script type="application/ld+json">' + json.dumps({
        "@type": "Product", "name": PRODUCT, "brand": {"name": "Synthetic E2E"},
        "model": "M100", "mpn": "ZZ-M100",
        "additionalProperty": [{"name": "Power", "value": "100 kW"}]
    }) + '</script>').encode()
    pages = {
        ORIGIN + "/robots.txt": b"User-agent: *\nDisallow: /private",
        ORIGIN + "/products": b'<a href="/products/model">equipment catalog</a>',
        ORIGIN + "/products/model": product + b'<nav>Contact us</nav>',
    }
    def web_fetch(address, types):
        return pages[address]
    with patch("berja.crawler.fetch", side_effect=web_fetch):
        assert run_once()
    site = results("E2E Site")
    assert site["counts"] == {"approved": 1}, site
    assert site["rows"][0]["url"] == ORIGIN + "/products/model"
    expect(page.get_by_role("heading", name=PRODUCT)).to_be_visible()
    page.get_by_text("Характеристики (1)", exact=True).click()
    expect(page.get_by_text("100 kW", exact=True)).to_be_visible()
    sid = site["job"]["source_id"]
    api(f"jobs/{site['job']['id']}/reprocess", "POST", {})
    with patch("berja.crawler.fetch", side_effect=AssertionError("Snapshot re-fetched")):
        assert run_once()
    assert api("catalog/products?q=" + PRODUCT)["total"] == 1
    api(f"sources/{sid}/schedule?enabled=true", "POST")
    with db() as conn:
        conn.execute("UPDATE catalog_sources SET next_refresh_at=now()-interval '1 minute' WHERE id=%s", (sid,))
    with patch("berja.crawler.fetch", side_effect=web_fetch):
        assert run_once()
    assert job("E2E Site")["scheduled"]
    assert not run_once()
    api(f"sources/{sid}/schedule?enabled=false", "POST")
    check("website crawl, model/MPN/spec/source, snapshot dedup, scheduled refresh")

    # Exercise error display from the worker without a real AI key.
    api("settings/gemini", "PUT", {"key": "test-only-fake-key", "model": "gemini-e2e", "enabled": True})
    assert "test-only-fake-key" not in json.dumps(api("settings/gemini"))
    api(f"sources/{sid}/run", "POST", {})
    with patch("berja.worker.crawl", return_value=([(ORIGIN + "/products", b"<main>Excavator M200</main>")], [], False)), \
         patch("berja.worker.enrich", side_effect=GeminiProblem("Synthetic quota exceeded", code="RESOURCE_EXHAUSTED", http_status=429, fatal=True)):
        assert run_once()
    nav("Каталоги / импорт", "Каталоги и импорт")
    diagnostic = results("E2E Site")
    assert diagnostic["job"]["report"]["ai_errors"] == 1
    expect(page.get_by_text("RESOURCE_EXHAUSTED", exact=True)).to_be_visible()
    expect(page.get_by_text("HTTP 429", exact=True)).to_be_visible()
    api("settings/gemini", "PUT", {"model": "gemini-e2e", "clear": True})
    check("Gemini key secrecy and quota error visible in admin (simulated API)")

    nav("База знаний", "База знаний")
    code = "KB-E2E-123456"
    pack = json.dumps({"version": 1, "entries": [{
        "kind": "part", "brand": "Synthetic E2E", "key": code,
        "name": "Synthetic knowledge part", "category": "Запасные части и комплектующие",
        "evidence": [{"document": "synthetic.xlsx", "locator": "Sheet1 row 2"}]
    }]}).encode()
    for label in ["Добавлено: 1", "Без изменений: 1"]:
        page.locator("input[type=file]").set_input_files(
            {"name": "test-pack.json", "mimeType": "application/json", "buffer": pack})
        page.get_by_role("button", name="Импортировать пакет").click()
        expect(page.get_by_text(label, exact=False)).to_be_visible()
    expect(page.get_by_text(code, exact=True)).to_be_visible()
    page.get_by_text("Источники (1)", exact=True).click()
    expect(page.get_by_text("Sheet1 row 2", exact=True)).to_be_visible()
    nav("Поисковый словарь", "Поисковый словарь")
    page.get_by_placeholder("Вставьте текст тендера для проверки").fill("Supply spare parts " + code)
    page.get_by_role("button", name="Проверить", exact=True).click()
    expect(page.get_by_text("Максимальный вес совпадения: 90", exact=True)).to_be_visible()
    check("private knowledge UI, evidence, repeat import, relevance preview")

    nav("Тендеры", "Тендеры")
    wb = page.get_by_role("row").filter(has_text="World Bank").filter(
        has=page.get_by_role("button", name="Собрать сейчас"))
    source = next(s for s in api("tender-sources") if s["adapter"] == "world_bank")
    now = today_uz()
    notice = {"id": "OP999000100", "bid_description": "Supply spare parts " + code,
              "project_ctry_name": "Uzbekistan", "notice_type": "Invitation for Bids",
              "notice_status": "Published", "noticedate": now.isoformat(),
              "submission_deadline_date": (now + timedelta(days=10)).isoformat(),
              "submission_deadline_time": "15:00", "contact_organization": "Synthetic buyer"}
    def collect(raw):
        # Disabled immediately on click does not mean the HTTP transaction has
        # committed. Observe the successful response before claiming the job.
        with page.expect_response(lambda r: r.url.endswith(
                f"/api/tender-sources/{source['id']}/run") and r.request.method == "POST") as queued:
            wb.get_by_role("button", name="Собрать сейчас").click()
        assert queued.value.status == 201, queued.value.text()
        queued_id = queued.value.json()["id"]
        assert api("tender-jobs")[0]["id"] == queued_id
        assert api("tender-jobs")[0]["status"] == "queued"
        with patch("berja.tender_collection.fetch", return_value=json.dumps(
                {"total": 1, "os": "0", "procnotices": [raw]}).encode()):
            assert run_once()
        refresh()
        expect(wb.get_by_role("button", name="Собрать сейчас")).to_be_enabled()
        result = api("tender-jobs")[0]
        assert result["id"] == queued_id
        return result
    assert collect(notice)["report"]["inserted"] == 1
    lot = page.get_by_role("row").filter(has_text=notice["bid_description"])
    expect(lot.get_by_text("90", exact=True)).to_be_visible()
    assert api("tenders?scope=open")[0]["score"] == 90
    assert collect(notice)["report"]["unchanged"] == 1
    assert collect({**notice, "notice_status": "Cancelled"})["report"]["updated"] == 1
    assert not api("tenders?scope=open")
    with page.expect_response(lambda r: r.url.endswith(
            f"/api/tender-sources/{source['id']}/schedule") and r.request.method == "PUT") as scheduled:
        wb.get_by_role("button", name="Каждые 24 часа").click()
    assert scheduled.value.ok
    expect(wb.get_by_role("button", name="Отключить автосбор")).to_be_visible()
    with patch("berja.tender_collection.fetch", side_effect=DiagnosticProblem(
            "Synthetic rate limit", code="HTTP_429", http_status=429, advice="Повторите позже.")):
        assert run_once()
    refresh()
    assert api("tender-jobs")[0]["scheduled"]
    assert api("tender-jobs")[0]["status"] == "failed"
    expect(wb.get_by_text("HTTP 429", exact=False)).to_be_visible()
    wb.get_by_role("button", name="Отключить автосбор").click()
    expect(wb.get_by_role("button", name="Каждые 24 часа")).to_be_visible()
    assert not next(s for s in api("tender-sources") if s["id"] == source["id"])["enabled"]
    check("World Bank fixture transport, collection, exact match, no duplicates, cancellation, auto schedule, HTTP error")
    switch=page.get_by_role("switch",name="Поиск: World Bank",exact=True)
    expect(switch).to_have_attribute("aria-checked","true")
    with page.expect_response(lambda r: r.url.endswith(
            f"/api/tender-sources/{source['id']}/search") and r.request.method=="PUT") as disabled:
        switch.click()
    assert disabled.value.ok
    expect(switch).to_have_attribute("aria-checked","false")
    expect(wb.get_by_role("button",name="Собрать сейчас")).to_be_disabled()
    expect(lot).to_have_count(0)
    page.get_by_label("Показать сохранённые закупки выключенных площадок").check()
    expect(lot).to_be_visible()
    with page.expect_response(lambda r: r.url.endswith(
            f"/api/tender-sources/{source['id']}/search") and r.request.method=="PUT") as enabled:
        switch.click()
    assert enabled.value.ok
    expect(switch).to_have_attribute("aria-checked","true")
    expect(wb.get_by_role("button",name="Собрать сейчас")).to_be_enabled()
    check("per-source master switch, disabled collection, archived results preserved")
    expect(lot.get_by_text("Высокий приоритет",exact=True)).to_be_visible()
    page.get_by_role("button",name="Фильтр: Высокий приоритет",exact=True).click()
    expect(lot).to_be_visible()
    tid=api("tenders/ranked?priority=high")["rows"][0]["id"]
    with page.expect_response(lambda r: r.url.endswith(f"/api/tenders/{tid}/feedback") and r.request.method=="PUT") as negative:
        lot.get_by_role("button",name="Не подходит",exact=True).click()
    assert negative.value.ok
    expect(lot).to_have_count(0)
    page.get_by_role("button",name="Фильтр: Не подходят",exact=True).click()
    expect(lot).to_be_visible()
    expect(lot.get_by_role("button",name="Не подходит",exact=True)).to_have_attribute("aria-pressed","true")
    with page.expect_response(lambda r: r.url.endswith(f"/api/tenders/{tid}/feedback") and r.request.method=="PUT") as positive:
        lot.get_by_role("button",name="Подходит",exact=True).click()
    assert positive.value.ok
    page.get_by_role("button",name="Фильтр: Отмечены вами",exact=True).click()
    expect(lot).to_be_visible()
    expect(lot.get_by_role("button",name="Подходит",exact=True)).to_have_attribute("aria-pressed","true")
    lot.get_by_role("button",name="Снять отметку",exact=True).click()
    expect(lot).to_have_count(0)
    check("ranked tender views, negative/positive feedback, reset")
    uzex=next(x for x in api("tender-sources") if x["url"]=="https://xarid.uzex.uz")
    api(f"tender-sources/{uzex['id']}/search","PUT",{"enabled":True})
    page.get_by_role("button",name="Обновить",exact=True).click()
    page.get_by_label("Площадка для импорта",exact=True).select_option(str(uzex["id"]))
    csv=("Номер лота;Название;Ссылка на лот;Описание;Дата окончания\n"
         f"FILE-E2E;Synthetic imported excavator;https://xarid.uzex.uz/lot/999;{code};{today_uz()+timedelta(days=5)}\n").encode("utf-8-sig")
    page.get_by_label("Файл закупок",exact=True).set_input_files({"name":"tenders.csv","mimeType":"text/csv","buffer":csv})
    with page.expect_response(lambda r:r.url.endswith(f"/api/tender-sources/{uzex['id']}/import") and r.request.method=="POST") as upload:
        page.get_by_role("button",name="Импортировать закупки",exact=True).click()
    assert upload.value.ok and upload.value.json()["report"]["inserted"]==1
    page.get_by_role("button",name="Открыть закупки площадки",exact=True).click()
    expect(page.get_by_text("Synthetic imported excavator",exact=True)).to_be_visible()
    page.get_by_role("button",name="Фильтр: Высокий приоритет",exact=True).click()
    expect(page.get_by_text("Synthetic imported excavator",exact=True)).to_be_visible()
    check("local procurement CSV import from enabled source and match in ranked list")
    # New public sources: show readiness separately from opt-in, collect one
    # synthetic public card, then verify its origin evidence in the browser.
    from berja import public_procurement as pp
    from tests.test_public_procurement import listing, card, detail, LABEL, rss, item
    sources = api("tender-sources")
    aiib = next(s for s in sources if s["adapter"]=="aiib_rss")
    ti = next(s for s in sources if s["adapter"]=="tenderinfo_public")
    assert not aiib["search_enabled"] and not ti["search_enabled"]
    assert len(sources)>=22
    for src in (ti,aiib):
        endpoint=f"tender-sources/{src['id']}"
        source_row=page.get_by_role("row").filter(has=page.get_by_role("switch",name="Поиск: "+src["name"],exact=True))
        expect(source_row.get_by_text("Ограниченный охват",exact=True)).to_be_visible()
        with page.expect_response(lambda r:r.url.endswith("/api/"+endpoint+"/search") and r.request.method=="PUT") as switched:
            source_row.get_by_role("switch").click()
        assert switched.value.ok
        with page.expect_response(lambda r:r.url.endswith("/api/"+endpoint+"/run") and r.request.method=="POST") as queued:
            source_row.get_by_role("button",name="Собрать сейчас").click()
        assert queued.value.status==201
        def read_public(address,types):
            if address.endswith("/robots.txt"):return b"User-agent: *\nAllow: /"
            if address==pp.RSS:return rss(item("REOI_synthetic.pdf",published=today_uz().strftime("%b %d, %Y"),title="Synthetic AIIB project "+code))
            if address.endswith("/manba/xt-tanlov"):
                return listing(card(title="Synthetic TenderInfo compressor "+code),total=2)
            return detail(deadline=(today_uz()+timedelta(days=6)).strftime("%d.%m.%Y")+" 23:59")
        with patch.object(pp,"fetch",side_effect=read_public),patch.object(pp,"LISTS",{"/manba/xt-tanlov":LABEL}),patch.object(pp.time,"sleep"):
            assert run_once()
        refresh()
        expect(source_row.get_by_text("Частично",exact=True)).to_be_visible()
        assert api("tender-jobs")[0]["report"]["inserted"]==1
    # Drop the source filter by going through the existing filter controls.
    page.get_by_label("Площадка",exact=True).select_option(str(ti["id"]))
    original=page.get_by_role("link",name="Открыть оригинал (ссылка из агрегатора)",exact=True)
    expect(original).to_have_attribute("href","https://xt-xarid.uz/procedure/99001/core")
    expect(page.get_by_text("Synthetic TenderInfo compressor "+code,exact=True)).to_be_visible()
    check("AIIB and TenderInfo opt-in, collection, partial coverage and original source link")
    # Anonymous Etender listing + detail, with real browser actions and
    # synthetic payloads for both procedure types.
    from berja import etender_collection as et
    from tests.test_etender_collection import record as et_record, detail as et_detail, encode as et_encode
    source=next(s for s in api("tender-sources") if s["adapter"]=="etender_public")
    endpoint=f"tender-sources/{source['id']}"
    source_row=page.get_by_role("row").filter(has=page.get_by_role("switch",name="Поиск: "+source["name"],exact=True))
    expect(source_row.get_by_text("Адаптер готов",exact=True)).to_be_visible()
    if not source["search_enabled"]:
        with page.expect_response(lambda r:r.url.endswith("/api/"+endpoint+"/search") and r.request.method=="PUT") as switched:
            source_row.get_by_role("switch").click()
        assert switched.value.ok
    with page.expect_response(lambda r:r.url.endswith("/api/"+endpoint+"/run") and r.request.method=="POST") as queued:
        source_row.get_by_role("button",name="Собрать сейчас").click()
    assert queued.value.status==201
    def et_sample(typ):
        sample=et_record(typ=typ)
        sample.update(name="Synthetic Etender "+str(typ)+" "+code,
                      start_date=today_uz().isoformat()+"T10:00:00",
                      end_date=(today_uz()+timedelta(days=5)).isoformat()+"T17:30:00")
        return sample
    def et_read(address,types,**kw):
        if address.endswith("/robots.txt"):return None
        if address==et.LIST:return et_encode([et_sample(kw["json_body"]["TypeId"])])
        return et_encode(et_detail(et_sample(int(address.removeprefix(et.DETAIL).split("/")[0])//100000)))
    with patch.object(et,"fetch",side_effect=et_read),patch("berja.public_procurement.time.sleep"):
        assert run_once()
    assert api("tender-jobs")[0]["report"]["inserted"]==2
    refresh()
    expect(source_row.get_by_text("Разделы UZEX Etender",exact=True)).to_be_visible()
    page.get_by_label("Площадка",exact=True).select_option(str(source["id"]))
    lot=page.get_by_role("row").filter(has_text="Synthetic Etender 2 "+code)
    expect(lot.get_by_role("link",name="Synthetic Etender 2 "+code)).to_have_attribute("href",et.SITE+"200001")
    expect(lot.get_by_text("Начальная сумма: 1 234 567,5 UZS",exact=True)).to_be_visible()
    expect(lot.get_by_text("Карточка получена:",exact=False)).to_be_visible()
    check("Etender direct tender and selection collection, budget, source link and details in the UI")







def main():
    require_empty_test_db()
    os.environ.update(ADMIN_USER="admin", ADMIN_PASSWORD=PASSWORD,
                      GEMINI_API_KEY="", GEMINI_PUBLIC_WEB_ENABLED="0")
    with TemporaryDirectory(prefix="berja-e2e-settings-") as settings:
        os.environ["BERJA_SETTINGS_DIR"] = settings
        migrate()
        migrate()
        try:
            require_empty_test_db()
        except RuntimeError:
            check("test runner rejects existing database")
        else:
            raise AssertionError("Empty database guard failed")
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=18347, log_level="error"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(.1)
            assert server.started
            with sync_playwright() as p:
                browser = p.chromium.launch(
                    **({"executable_path": os.environ["BERJA_CHROMIUM"]} if os.getenv("BERJA_CHROMIUM") else {}),
                    args=["--no-sandbox", "--disable-dev-shm-usage"])
                try:
                    page = browser.new_page(viewport={"width": 1440, "height": 900})
                    page.set_default_timeout(8000)
                    errors = []
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    scenario(page, "http://127.0.0.1:18347")
                    assert not errors, errors
                    check("no uncaught browser JavaScript errors")
                finally:
                    browser.close()
        finally:
            server.should_exit = True
            thread.join(timeout=10)
    print("BROWSER E2E PASS")


if __name__ == "__main__":
    main()
