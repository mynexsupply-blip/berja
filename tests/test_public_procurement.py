from datetime import date, datetime, timedelta, timezone
from html import escape
import os
import pytest
from berja import public_procurement as pp
from berja import tender_collection as tc
from berja.diagnostics import DiagnosticProblem

NOW=date(2026,12,22)
LABEL=pp.ORIGINS["xt-tanlov"][0]


def listing(*cards,total=None):
    return (f'<main id="main"><div class="page-head"><p>{len(cards) if total is None else total} ta faol lot.</p></div><ul class="slips">'
            +''.join(cards)+'</ul></main>').encode()


def card(ident="99001",label=LABEL,title="Synthetic DTH compressor"):
    return f'<li class="slip"><h3><span>Yangi</span><a href="/lot/{ident}">{escape(title)}</a></h3><div class="who"><span>Test buyer</span><span>UZ</span><span>{label}</span></div></li>'


def detail(ident="99001",label=LABEL,url="https://xt-xarid.uz/procedure/99001/core",deadline="31.12.2026 23:59 — 9 kun"):
    return f'<main id="main"><dl class="facts"><div><dt>Lot raqami</dt><dd>{ident}</dd></div><div><dt>Platforma</dt><dd>{label}</dd></div><div><dt>Ariza muddati</dt><dd>{deadline}</dd></div></dl><div class="cta-row"><a class="btn-ghost" href="{escape(url,quote=True)}">Original</a></div></main>'.encode()


def test_tenderinfo_list_detail_and_links():
    report=tc.new_report()
    total,count,rows=pp.parse_tenderinfo_list(listing(card(),card("99002","Unrecognized origin"),total=10),"/soha/uskunalar",report)
    assert (total,count,len(rows))==(10,2,1) and report["invalid_reasons"]=={"UNKNOWN_ORIGIN":1}
    row=rows[0]
    assert row["notice_status"]=="" and row["url"]==pp.TI+"/lot/99001" and "deadline_on" not in row
    fields=pp.parse_tenderinfo_detail(detail(),row)
    assert fields["deadline_on"]==date(2026,12,31) and fields["deadline_local_time"]=="23:59"
    for raw in (detail(ident="99999"),detail(label="other"),detail(url="https://xt-xarid.uz.evil.test/procedure/99001"),
                detail(url="https://xt-xarid.uz/procedure/99001?token=secret"),detail(url="https://user@xt-xarid.uz/procedure/99001")):
        with pytest.raises(DiagnosticProblem):pp.parse_tenderinfo_detail(raw,row)
    assert pp.parse_tenderinfo_detail(detail(deadline="3 days"),row)["deadline_on"] is None
    with pytest.raises(DiagnosticProblem):pp.parse_tenderinfo_list(b"<html>login</html>","/soha/uskunalar",tc.new_report())


def test_ebirja_exact_label_and_original_links():
    label="E-Birja — Toşkent tovar-xomaşyo birjasi"
    report=tc.new_report()
    _,_,rows=pp.parse_tenderinfo_list(
        listing(card(label=label),card("99002",label="E-Birja — unknown country")),
        "/soha/uskunalar",report)
    assert len(rows)==1 and report["invalid_reasons"]=={"UNKNOWN_ORIGIN":1}
    assert rows[0]["origin_name"]==label and rows[0]["notice_status"]==""
    for url in ("https://ebirja.uz/uz/tender/123","https://ebirja.uz/uz/auction/456",
                "https://tender-xarid.ebirja.uz/tender/123"):
        fields=pp.parse_tenderinfo_detail(detail(label=label,url=url),rows[0])
        assert fields["origin_url"]==url and fields["reference_no"]=="99001"
    for url in ("https://ebirja.uz/uz/tender/123?token=secret","https://ebirja.uz/uz/tender/123#other",
                "https://ebirja.uz/sales/123","https://ebirja.uz/uz/tender","https://ebirja.uz.evil.test/uz/tender/123"):
        with pytest.raises(DiagnosticProblem,match="ссылка"):
            pp.parse_tenderinfo_detail(detail(label=label,url=url),rows[0])
    assert pp.parse_tenderinfo_list(listing(card(label=label)),"/manba/etender",tc.new_report())[2]==[]


def test_tenderinfo_rotation_overlap_and_partial(monkeypatch):
    monkeypatch.setattr(pp.time,"sleep",lambda _:None)
    monkeypatch.setattr(pp,"MAX_DETAILS",1)
    calls=[]
    def read(url,types):
        calls.append(url)
        if url.endswith("/robots.txt"):return b"User-agent: *\nAllow: /"
        if url==pp.TI+"/lot/99002":return detail("99002",url="https://xt-xarid.uz/procedure/99002/core")
        path=url.removeprefix(pp.TI)
        if path=="/manba/xt-tanlov" or path.startswith("/soha/"):
            return listing(card(),card("99002"),total=10)
        return listing()
    report=tc.new_report()
    rows=pp.collect_tenderinfo(report,reader=read,previous={"99001":datetime(2026,12,21,tzinfo=timezone.utc)},score=lambda r:80)
    assert len(rows)==2 and report["duplicates"]==8 and report["details_fetched"]==1
    assert report["details_available"]==2 and calls[-1].endswith("/lot/99002")
    assert report["partial"] and all(url.startswith(pp.TI+"/") for url in calls)


def test_public_reader_respects_robots_and_rate_limit(monkeypatch):
    monkeypatch.setattr(pp.time,"sleep",lambda _:None)
    calls=[]
    def blocked(url,types):
        calls.append(url);return b"User-agent: *\nDisallow: /"
    with pytest.raises(DiagnosticProblem,match="robots"):
        pp.PublicReader(pp.TI,blocked,lambda:None).get(pp.TI+"/manba/etender",("text/html",))
    assert calls==[pp.TI+"/robots.txt"]
    calls.clear()
    def limited(url,types):
        calls.append(url)
        if url.endswith("robots.txt"):return b"User-agent: *\nAllow: /"
        if url.endswith("/manba/etender"):return listing(card(label=pp.ORIGINS["etender"][0]))
        raise DiagnosticProblem("Rate limit",code="HTTP_429",http_status=429,retry_after=60)
    report=tc.new_report()
    rows=pp.collect_tenderinfo(report,reader=limited)
    assert len(rows)==1 and report["partial"] and len(calls)==3
    assert any(e.get("retry_after_seconds")==60 for e in report["events"])


@pytest.mark.skipif(os.getenv("BERJA_TEST_DB")!="1",reason="disposable DB required")
def test_public_sources_api_worker_and_preserve_details(monkeypatch):
    from berja.db import db
    from berja.migrate import migrate
    from berja.main import app
    from fastapi.testclient import TestClient
    migrate()
    monkeypatch.setenv("ADMIN_PASSWORD","test-only-public-sources-password-123")
    client=TestClient(app,headers={"X-Berja-Request":"1"})
    client.auth=("admin","test-only-public-sources-password-123")
    sources=client.get("/api/tender-sources").json()
    assert len(sources)==17 and all(s["integration_state"] for s in sources)
    ti=next(s for s in sources if s["adapter"]=="tenderinfo_public")
    assert not ti["search_enabled"] and ti["integration_state"]=="limited"
    monkeypatch.setattr(pp.time,"sleep",lambda _:None)
    monkeypatch.setattr(pp,"LISTS",{"/manba/xt-tanlov":LABEL})
    def read(url,types):
        if url.endswith("robots.txt"):return b"User-agent: *\nAllow: /"
        if url.endswith("/manba/xt-tanlov"):return listing(card())
        return detail(deadline=(tc.today_uz()+timedelta(days=10)).strftime("%d.%m.%Y")+" 23:59")
    monkeypatch.setattr(pp,"fetch",read)
    def run(source):
        endpoint=f"/api/tender-sources/{source['id']}"
        assert client.put(endpoint+"/search",json={"enabled":True}).status_code==200
        assert client.post(endpoint+"/run",json={}).status_code==201
        assert tc.run_once()
        return client.get("/api/tender-jobs").json()[0]
    try:
        assert run(ti)["report"]["inserted"]==1
        rows=client.get("/api/tenders/ranked",params={"source_id":ti["id"],"priority":"all"}).json()["rows"]
        assert len(rows)==1 and rows[0]["origin_url"].endswith("/99001/core")
        assert rows[0]["deadline_on"] and rows[0]["notice_status"]==""
        original=rows[0]["origin_checked_at"]
        assert client.get("/api/tenders",params={"source_id":ti["id"],"scope":"open"}).json()==[]
        monkeypatch.setattr(pp,"MAX_DETAILS",0)
        assert run(ti)["report"]["unchanged"]==1
        row=client.get("/api/tenders/ranked",params={"source_id":ti["id"],"priority":"all"}).json()["rows"][0]
        assert row["origin_checked_at"]==original and row["origin_url"].endswith("/99001/core")
        assert row["deadline_on"]==rows[0]["deadline_on"]
    finally:
        sid=ti["id"]
        client.put(f"/api/tender-sources/{sid}/search",json={"enabled":False})
        with db() as conn:
            conn.execute("DELETE FROM tender_jobs WHERE source_id=%s",(sid,))
            conn.execute("DELETE FROM tenders WHERE source_id=%s",(sid,))
