from datetime import date, datetime, timezone
import os

import pytest
from berja import tanlo_collection as t
from berja import tender_collection as tc
from berja.diagnostics import DiagnosticProblem

PATH="/tenders/oborudovanie-navoi"
ID="abc123def4"


def listing(*cards,path=PATH,total=None):
    return (f'<link rel="canonical" href="{t.ROOT+path}"><p>Сейчас в базе Tanlo {len(cards) if total is None else total} активных тендеров.</p>'
            + '<div class="opp-grid">'+''.join(cards)+'</div>').encode()


def card(ident=ID,title="DTH compressor test",region="Навоийская область",amount="123&#8239;456 сум"):
    return (f'<a class="opp-card" href="/tender/{ident}"><p class="opp-title">{title}</p>'
            f'<div class="opp-amount">{amount}</div><div class="opp-buyer">Test buyer</div>'
            f'<div class="opp-foot"><span>{region}</span><span>до 29 декабря</span></div></a>')


def detail(ident=ID,region="Навоийская область",deadline="29.12.2026",title="DTH compressor test"):
    return (f'<link rel="canonical" href="{t.ROOT}/tender/{ident}"><h1>{title}</h1><ul>'
            f'<li><b>Начальная цена:</b> 123 456 сум</li><li><b>Регион:</b> {region}</li>'
            f'<li><b>Приём заявок до:</b> {deadline}</li><li><b>Опубликован:</b> 22.12.2026</li>'
            '<li><b>Статус:</b> идёт приём заявок</li></ul>'
            '<h2>Предмет закупки</h2><p>Do not copy proprietary generated content</p>').encode()


def test_public_summary_and_verified_dates():
    report=tc.new_report()
    total,n,rows=t.parse_list(listing(card(),card("bbb123def4",region="Казахстан"),total=5),PATH,report)
    assert (total,n,len(rows))==(5,2,1)
    assert report["invalid_reasons"]=={"COUNTRY_FILTER":1}
    row=rows[0]
    assert row["budget_amount"]=="123456" and row["budget_currency"]=="UZS"
    assert row["notice_status"]=="" and "deadline_on" not in row
    d=t.parse_detail(detail(),row)
    assert d["deadline_on"]==date(2026,12,29) and d["published_on"]==date(2026,12,22)
    assert "notice_status" not in d and "description" not in d
    assert "deadline_on" not in t.parse_detail(detail(deadline="до 29 декабря"),row)
    for bad in (detail(ident="bbb123def4"),detail(region="Казахстан"),detail(title="different")):
        with pytest.raises(DiagnosticProblem):t.parse_detail(bad,row)
    assert t.amount("123 USD")=={}


def test_malformed_or_offsite_list_rejected():
    report=tc.new_report()
    with pytest.raises(DiagnosticProblem):t.parse_list(b"<html>login</html>",PATH,report)
    with pytest.raises(DiagnosticProblem):t.parse_list(listing(card(),total=0),PATH,report)
    with pytest.raises(DiagnosticProblem):t.parse_list(listing(card()),"/api/tenders",report)
    _,_,rows=t.parse_list(listing(card("../../bad")),PATH,report)
    assert not rows


def test_limits_and_dedup_partial(monkeypatch):
    monkeypatch.setattr(t,"LISTS",(PATH,"/tenders/oborudovanie"))
    monkeypatch.setattr(t,"MAX_DETAILS",1)
    monkeypatch.setattr("berja.public_procurement.time.sleep",lambda _:None)
    calls=[]
    def read(url,types):
        calls.append(url)
        if url.endswith("robots.txt"):return b"User-agent: *\nDisallow: /api/"
        if url==t.ROOT+PATH:return listing(card(),card("bbb123def4"),total=9)
        if url==t.ROOT+"/tenders/oborudovanie":return listing(card(),path="/tenders/oborudovanie")
        return detail(ident="bbb123def4")
    report=tc.new_report()
    rows=t.collect_tanlo(report,reader=read,score=lambda r:100,previous={ID:datetime(2026,12,21,tzinfo=timezone.utc)})
    assert len(rows)==2 and report["duplicates"]==1 and report["partial"]
    assert report["details_fetched"]==1 and calls[-1]==t.ROOT+"/tender/bbb123def4"
    assert all("/api/" not in u for u in calls)
    assert rows[1]["deadline_on"]==date(2026,12,29)


def test_rate_limit_cancels_remaining_requests(monkeypatch):
    monkeypatch.setattr(t,"LISTS",(PATH,"/tenders/oborudovanie","/tenders/transport"))
    monkeypatch.setattr("berja.public_procurement.time.sleep",lambda _:None)
    calls=[]
    def reader(url,types):
        calls.append(url)
        if url.endswith("robots.txt"):return b"User-agent: *\nAllow: /"
        if url==t.ROOT+PATH:return listing(card())
        raise DiagnosticProblem("Rate limited",code="HTTP_429",http_status=429)
    report=tc.new_report()
    assert len(t.collect_tanlo(report,reader=reader))==1
    assert len(calls)==3 and report["details_fetched"]==0
    assert any(e.get("http_status")==429 for e in report["events"])


@pytest.mark.skipif(os.getenv("BERJA_TEST_DB")!="1",reason="Disposable PostgreSQL required")
def test_worker_opt_in_and_repeat(monkeypatch):
    from fastapi.testclient import TestClient
    from berja.db import db
    from berja.main import app
    from berja.migrate import migrate

    migrate()
    password="test-only-tanlo-password-123456"
    monkeypatch.setenv("ADMIN_PASSWORD",password)
    client=TestClient(app,headers={"X-Berja-Request":"1"})
    client.auth=("admin",password)
    source=next(s for s in client.get("/api/tender-sources").json() if s["url"]==t.ROOT)
    sid=source["id"];endpoint=f"/api/tender-sources/{sid}"
    assert source["adapter"]=="tanlo_public" and not source["enabled"]
    monkeypatch.setattr(t,"LISTS",(PATH,))
    monkeypatch.setattr("berja.public_procurement.time.sleep",lambda _:None)
    def reader(url,types):
        if url.endswith("robots.txt"):return b"User-agent: *\nDisallow: /api/"
        if url==t.ROOT+PATH:return listing(card())
        return detail()
    monkeypatch.setattr(t,"fetch",reader)
    try:
        assert client.put(endpoint+"/search",json={"enabled":True}).status_code==200
        for k in ("inserted","unchanged"):
            assert client.post(endpoint+"/run").status_code==201
            assert tc.run_once()
            job=client.get("/api/tender-jobs").json()[0]
            assert job["report"][k]==1 and job["status"]=="partial"
        rows=client.get(f"/api/tenders/ranked?source_id={sid}&priority=all").json()["rows"]
        assert len(rows)==1 and rows[0]["buyer_region"]=="Навоийская область"
        assert rows[0]["deadline_on"]=="2026-12-29" and rows[0]["notice_status"]==""
    finally:
        client.put(endpoint+"/search",json={"enabled":source["search_enabled"]})
        with db() as conn:
            conn.execute("DELETE FROM tender_jobs WHERE source_id=%s",(sid,))
            conn.execute("DELETE FROM tenders WHERE source_id=%s",(sid,))
