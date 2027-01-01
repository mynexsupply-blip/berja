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
    return f'<li class="slip"><h3><span>Yangi</span><a href="/lot/{ident}.html">{escape(title)}</a></h3><div class="who"><span>Test buyer</span><span>UZ</span><span>{label}</span></div></li>'


def detail(ident="99001",label=LABEL,url="https://xt-xarid.uz/procedure/99001/core",deadline="31.12.2026 23:59 — 9 kun"):
    return f'<main id="main"><dl class="facts"><div><dt>Lot raqami</dt><dd>{ident}</dd></div><div><dt>Platforma</dt><dd>{label}</dd></div><div><dt>Ariza muddati</dt><dd>{deadline}</dd></div></dl><div class="cta-row"><a class="btn-ghost" href="{escape(url,quote=True)}">Original</a></div></main>'.encode()


def test_tenderinfo_list_detail_and_links():
    report=tc.new_report()
    total,count,rows=pp.parse_tenderinfo_list(listing(card(),card("99002","Unrecognized origin"),total=10),"/soha/uskunalar.html",report)
    assert (total,count,len(rows))==(10,2,1) and report["invalid_reasons"]=={"UNKNOWN_ORIGIN":1}
    row=rows[0]
    assert row["notice_status"]=="" and row["url"]==pp.TI+"/lot/99001.html" and "deadline_on" not in row
    fields=pp.parse_tenderinfo_detail(detail(),row)
    assert fields["deadline_on"]==date(2026,12,31) and fields["deadline_local_time"]=="23:59"
    for raw in (detail(ident="99999"),detail(label="other"),detail(url="https://xt-xarid.uz.evil.test/procedure/99001"),
                detail(url="https://xt-xarid.uz/procedure/99001?token=secret"),detail(url="https://user@xt-xarid.uz/procedure/99001")):
        with pytest.raises(DiagnosticProblem):pp.parse_tenderinfo_detail(raw,row)
    assert "deadline_on" not in pp.parse_tenderinfo_detail(detail(deadline="3 days"),row)
    with pytest.raises(DiagnosticProblem):pp.parse_tenderinfo_list(b"<html>login</html>","/soha/uskunalar.html",tc.new_report())


def test_ebirja_exact_label_and_original_links():
    label="E-Birja — Toşkent tovar-xomaşyo birjasi"
    report=tc.new_report()
    _,_,rows=pp.parse_tenderinfo_list(
        listing(card(label=label),card("99002",label="E-Birja — unknown country")),
        "/soha/uskunalar.html",report)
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
    assert pp.parse_tenderinfo_list(listing(card(label=label)),"/manba/etender.html",tc.new_report())[2]==[]


def test_tenderinfo_rotation_overlap_and_partial(monkeypatch):
    monkeypatch.setattr(pp.time,"sleep",lambda _:None)
    monkeypatch.setattr(pp,"MAX_DETAILS",1)
    calls=[]
    def read(url,types):
        calls.append(url)
        if url.endswith("/robots.txt"):return b"User-agent: *\nAllow: /"
        if url==pp.TI+"/lot/99002.html":return detail("99002",url="https://xt-xarid.uz/procedure/99002/core")
        path=url.removeprefix(pp.TI)
        if path=="/manba/xt-tanlov.html" or path.startswith("/soha/"):
            return listing(card(),card("99002"),total=10)
        return listing()
    report=tc.new_report()
    rows=pp.collect_tenderinfo(report,reader=read,previous={"99001":datetime(2026,12,21,tzinfo=timezone.utc)},score=lambda r:80)
    assert len(rows)==2 and report["duplicates"]==10 and report["details_fetched"]==1
    assert report["details_available"]==2 and calls[-1].endswith("/lot/99002.html")
    assert report["partial"] and all(url.startswith(pp.TI+"/") for url in calls)


def test_public_reader_respects_robots_and_rate_limit(monkeypatch):
    monkeypatch.setattr(pp.time,"sleep",lambda _:None)
    calls=[]
    def blocked(url,types):
        calls.append(url);return b"User-agent: *\nDisallow: /"
    with pytest.raises(DiagnosticProblem,match="robots"):
        pp.PublicReader(pp.TI,blocked,lambda:None).get(pp.TI+"/manba/etender.html",("text/html",))
    assert calls==[pp.TI+"/robots.txt"]
    calls.clear()
    def limited(url,types):
        calls.append(url)
        if url.endswith("robots.txt"):return b"User-agent: *\nAllow: /"
        if url.endswith("/manba/etender.html"):return listing(card(label=pp.ORIGINS["etender"][0]))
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
    monkeypatch.setattr(pp,"LISTS",{"/manba/xt-tanlov.html":LABEL})
    def read(url,types):
        if url.endswith("robots.txt"):return b"User-agent: *\nAllow: /"
        if url.endswith("/manba/xt-tanlov.html"):return listing(card())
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


@pytest.mark.parametrize("origin",["uzex-auksion","ebirja","shaffof"])
def test_targeted_tenderinfo_channel_reads_only_selected_origin(monkeypatch,origin):
    monkeypatch.setattr(pp.time,"sleep",lambda _:None)
    x=pp.ORIGINS["uzex-auksion"][0]
    e=pp.ORIGINS["ebirja"][0]
    mc=pp.ORIGINS["shaffof"][0]
    operators={"/manba/uzex-auksion.html":card("99011",x),
               "/manba/e-birja.html":card("99012",e),
               "/manba/tender-mc.html":card("99014",mc)}
    calls=[]
    def read(url,types):
        calls.append(url)
        path=url.removeprefix(pp.TI)
        if path=="/robots.txt":return b"User-agent: *\nAllow: /"
        if path in operators:return listing(operators[path])
        if path.startswith("/soha/"):
            return listing(card("99011",x),card("99012","E-Birja"),
                           card("99013",LABEL),card("99014","Şaffof Quriliş"))
        if path=="/lot/99011.html":return detail("99011",label=x,url="https://xarid.uzex.uz/auction/detail/123")
        if path=="/lot/99012.html":return detail("99012",label="E-Birja",url="https://ebirja.uz/uz/tender/123")
        if path=="/lot/99014.html":return detail("99014",label=mc,url="https://shaffofxarid.uz/tender/tenders/123")
        pytest.fail("Unexpected request: "+url)
    report=tc.new_report()
    rows=pp.collect_tenderinfo(report,reader=read,origin=origin)
    assert len(rows)==1 and rows[0]["origin_name"]==pp.ORIGINS[origin][0]
    assert rows[0]["notice_status"]=="" and rows[0]["origin_url"]
    assert report["tenderinfo_origin"]==pp.ORIGINS[origin][0] and report["partial"]
    assert report["excluded"]==15 and report["details_fetched"]==1
    assert all(u.startswith(pp.TI+"/") for u in calls)
    assert sum("/lot/" in u for u in calls)==1
    assert [u.removeprefix(pp.TI) for u in calls if "/manba/" in u]==[
        path+".html" for path,key in pp.MANBA_ORIGINS.items() if key==origin]
    assert pp.TI+"/soha/qurilish.html" in calls
    assert pp.TI+"/manba/ebirja.html" not in calls and pp.TI+"/manba/shaffof.html" not in calls


def test_mc_exact_label_and_verified_original_links():
    mc=pp.ORIGINS["shaffof"][0]
    report=tc.new_report()
    _,_,rows=pp.parse_tenderinfo_list(listing(card("99020",mc),card("99021",LABEL)),
                                     "/manba/tender-mc.html",report)
    assert len(rows)==1 and report["invalid_reasons"]=={"UNKNOWN_ORIGIN":1}
    assert rows[0]["origin_name"]==mc and rows[0]["notice_status"]==""
    for url in ("https://tender.mc.uz/tender-list/tender/123/view",
                "https://shaffofxarid.uz/tender/tenders/456"):
        assert pp.parse_tenderinfo_detail(detail("99020",mc,url),rows[0])["origin_url"]==url
    for url in ("https://shaffofxarid.uz.evil.test/tender/tenders/123",
                "https://shaffofxarid.uz/tender/tenders/123#fake",
                "https://shaffofxarid.uz/tender/tenders/123?token=secret",
                "https://tender.mc.uz/tender-list/tender/123",
                "https://shaffofxarid.uz/rating/123"):
        with pytest.raises(DiagnosticProblem,match="ссылка"):
            pp.parse_tenderinfo_detail(detail("99020",mc,url),rows[0])
    with pytest.raises(DiagnosticProblem,match="раздел"):
        pp.parse_tenderinfo_list(listing(card("99020",mc)),"/manba/shaffof.html",tc.new_report())
    assert pp.parse_tenderinfo_list(listing(card("99020",mc)),"/manba/e-birja.html",tc.new_report())[2]==[]


def test_ebirja_dedicated_list_adds_cards_not_in_thematic_lists(monkeypatch):
    monkeypatch.setattr(pp.time,"sleep",lambda _:None)
    monkeypatch.setattr(pp,"MAX_DETAILS",0)
    e=pp.ORIGINS["ebirja"][0]
    def read(url,types):
        if url.endswith("robots.txt"):return b"User-agent: *\nAllow: /"
        if url.endswith("/manba/e-birja.html"):return listing(card("99121",e),card("99122",e))
        if "/soha/" in url:return listing(card("99121",e))
        pytest.fail("Unexpected request: "+url)
    report=tc.new_report()
    rows=pp.collect_tenderinfo(report,reader=read,origin="ebirja")
    assert {r["external_id"] for r in rows}=={"99121","99122"}
    assert report["lists"][e]=={"status":"complete","total":2,"received":2}


def test_targeted_tenderinfo_channel_rejects_conflicting_id_and_unknown_origin(monkeypatch):
    monkeypatch.setattr(pp.time,"sleep",lambda _:None)
    def read(url,types):
        if url.endswith("robots.txt"):return b"User-agent: *\nAllow: /"
        return listing(card("99011",pp.ORIGINS["ebirja"][0]),card("99011",LABEL))
    report=tc.new_report()
    assert pp.collect_tenderinfo(report,reader=read,origin="ebirja")==[]
    assert report["invalid_reasons"]["DUPLICATE_CONFLICT"]==1
    with pytest.raises(DiagnosticProblem,match="Неизвестный"):
        pp.collect_tenderinfo(tc.new_report(),reader=lambda *a:pytest.fail("network"),origin="unknown")


@pytest.mark.skipif(os.getenv("BERJA_TEST_DB")!="1",reason="disposable DB required")
def test_targeted_channels_share_cards_visibility_and_feedback(monkeypatch):
    from berja.db import db
    from berja.migrate import migrate
    from berja.main import app
    from fastapi.testclient import TestClient
    migrate()
    monkeypatch.setenv("ADMIN_PASSWORD","test-only-origin-channels-password-123")
    client=TestClient(app,headers={"X-Berja-Request":"1"})
    client.auth=("admin","test-only-origin-channels-password-123")
    sources={s["adapter"]:s for s in client.get("/api/tender-sources").json() if s["adapter"]}
    ti,xarid,ebirja,mc=(sources[k] for k in ("tenderinfo_public","tenderinfo_xarid","tenderinfo_ebirja","shaffof_public"))
    assert not xarid["enabled"] and not ebirja["enabled"] and not mc["enabled"]
    assert xarid["integration_state"]==ebirja["integration_state"]=="limited"
    assert mc["integration_state"]=="ready"
    # Exercise the explicit fallback path for the same source.
    from berja import shaffof_collection as sh
    def unavailable(*a,**k):
        raise DiagnosticProblem("Unavailable",code="HTTP_503",http_status=503)
    monkeypatch.setattr(sh,"collect_shaffof",unavailable)
    assert mc["official_successor_url"]=="https://shaffofxarid.uz"
    x=pp.ORIGINS["uzex-auksion"][0]
    e=pp.ORIGINS["ebirja"][0]
    m=pp.ORIGINS["shaffof"][0]
    xid,eid,mid="990000000011","990000000012","990000000014"
    q="Synthetic origin-channel DTH compressor"
    monkeypatch.setattr(pp.time,"sleep",lambda _:None)
    monkeypatch.setattr(pp,"LISTS",{"/manba/uzex-auksion.html":x,"/manba/e-birja.html":e,"/manba/tender-mc.html":m,"/soha/uskunalar.html":"Оборудование"})
    def read(url,types):
        if url.endswith("/robots.txt"):return b"User-agent: *\nAllow: /"
        if url.endswith("/manba/uzex-auksion.html"):return listing(card(xid,x,title=q))
        if url.endswith("/manba/e-birja.html"):return listing(card(eid,e,title=q))
        if url.endswith("/manba/tender-mc.html"):return listing(card(mid,m,title=q))
        if url.endswith("/soha/uskunalar.html"):return listing(card(xid,x,title=q),card(eid,e,title=q),card(mid,m,title=q))
        deadline=(tc.today_uz()+timedelta(days=10)).strftime("%d.%m.%Y")+" 23:59"
        if url.endswith("/lot/"+xid+".html"):return detail(xid,label=x,url="https://xarid.uzex.uz/auction/detail/123",deadline=deadline)
        if url.endswith("/lot/"+eid+".html"):return detail(eid,label=e,url="https://ebirja.uz/uz/tender/456",deadline=deadline)
        if url.endswith("/lot/"+mid+".html"):return detail(mid,label=m,url="https://shaffofxarid.uz/tender/tenders/789",deadline=deadline)
        pytest.fail("Unexpected request: "+url)
    monkeypatch.setattr(pp,"fetch",read)
    def switch(s,enabled):
        assert client.put(f"/api/tender-sources/{s['id']}/search",json={"enabled":enabled}).status_code==200
    def run(s):
        assert client.post(f"/api/tender-sources/{s['id']}/run").status_code==201
        assert tc.run_once()
        job=client.get("/api/tender-jobs").json()[0]
        assert job["source_id"]==s["id"] and job["status"]=="partial"
        return job["report"]
    def rows(source=None,**extra):
        params={"q":q,"priority":"all",**extra}
        if source:params["source_id"]=source["id"]
        return client.get("/api/tenders/ranked",params=params).json()["rows"]
    try:
        switch(ti,False)
        switch(xarid,True)
        switch(ebirja,True)
        switch(mc,True)
        assert run(xarid)["inserted"]==1
        xr=rows(xarid)
        assert len(xr)==1 and xr[0]["source_id"]==ti["id"] and xr[0]["origin_name"]==x
        assert len(rows())==1 and not rows(ti) and not rows(ebirja)
        tid=xr[0]["id"]
        assert client.put(f"/api/tenders/{tid}/feedback",json={"decision":"suitable"}).status_code==200
        assert run(ebirja)["inserted"]==1 and len(rows())==2 and len(rows(ebirja))==1
        assert run(mc)["inserted"]==1 and len(rows())==3 and len(rows(mc))==1
        assert rows(mc)[0]["origin_name"]==m and rows(mc)[0]["origin_url"].endswith("/789")
        mtid=rows(mc)[0]["id"]
        assert client.put(f"/api/tenders/{mtid}/feedback",json={"decision":"suitable"}).status_code==200
        assert run(xarid)["inserted"]==0
        switch(ti,True)
        assert run(ti)["inserted"]==0
        assert len(rows(ti))==len(rows())==3
        assert next(r for r in rows(ti) if r["id"]==mtid)["feedback"]=="suitable"
        assert rows(xarid)[0]["id"]==tid and rows(xarid)[0]["feedback"]=="suitable"
        assert len(client.get("/api/tenders",params={"q":q}).json())==3
        assert len(client.get("/api/tenders",params={"q":q,"source_id":xarid["id"]}).json())==1
        assert not rows(xarid,scope="open") and len(rows(xarid,scope="deadline"))==1
        counts={s["id"]:s["tender_count"] for s in client.get("/api/tender-sources").json()}
        assert counts[xarid["id"]]>=1 and counts[ebirja["id"]]>=1 and counts[mc["id"]]>=1
        switch(xarid,False)
        assert not rows(xarid) and len(rows())==3 and len(rows(xarid,include_disabled=True))==1
        switch(ti,False)
        assert {r["origin_name"] for r in rows()}=={e,m}
        switch(ebirja,False)
        assert len(rows())==1 and rows()[0]["id"]==mtid
        switch(mc,False)
        assert not rows() and len(rows(include_disabled=True))==3
        with db() as conn:
            saved=conn.execute("SELECT source_id,external_id FROM tenders WHERE external_id=ANY(%s)",([xid,eid,mid],)).fetchall()
            assert len(saved)==3 and all(r["source_id"]==ti["id"] for r in saved)
    finally:
        for s in (ti,xarid,ebirja,mc):switch(s,False)
        with db() as conn:
            conn.execute("DELETE FROM tender_jobs WHERE source_id=ANY(%s)",([ti["id"],xarid["id"],ebirja["id"],mc["id"]],))
            conn.execute("DELETE FROM tenders WHERE external_id=ANY(%s) AND source_id=%s",([xid,eid,mid],ti["id"]))
            for s in (ti,xarid,ebirja,mc):
                conn.execute("UPDATE tender_sources SET search_enabled=%s,enabled=%s,next_run_at=%s WHERE id=%s",
                             (s["search_enabled"],s["enabled"],s["next_run_at"],s["id"]))

def test_static_urls_only_for_tenderinfo():
    assert pp.tenderinfo_url(pp.TI+"/manba/e-birja")==pp.TI+"/manba/e-birja.html"
    assert pp.tenderinfo_url(pp.TI+"/soha/uskunalar.html")==pp.TI+"/soha/uskunalar.html"
    assert pp.tenderinfo_url(pp.TI+"/robots.txt")==pp.TI+"/robots.txt"
    assert pp.tenderinfo_url("https://example.invalid/lot/123")=="https://example.invalid/lot/123"
    assert pp.tenderinfo_url(pp.TI+"/lot/123?token=x")==pp.TI+"/lot/123?token=x"

def test_legacy_and_static_links_have_same_identity():
    raw=listing(card())
    legacy=raw.replace(b"/lot/99001.html",b"/lot/99001")
    rows=[pp.parse_tenderinfo_list(value,"/manba/xt-tanlov.html",tc.new_report())[2][0]
          for value in (raw,legacy)]
    assert rows[0]["external_id"]==rows[1]["external_id"]=="99001"
    assert rows[0]["url"]==rows[1]["url"]==pp.TI+"/lot/99001.html"


@pytest.mark.parametrize("href",[
    "/lot/123", "/lot/123.html", "../lot/123.html",
    "https://tenderinfo.uz/lot/123.html",
])
def test_published_relative_static_links(href):
    assert pp.tenderinfo_lot_link(href,"/soha/uskunalar.html")==(
        "123",pp.TI+"/lot/123.html")
    raw=listing(card("123")).replace(b"/lot/123.html",href.encode())
    report=tc.new_report()
    row=pp.parse_tenderinfo_list(raw,"/soha/uskunalar.html",report)[2][0]
    assert row["external_id"]=="123" and row["url"]==pp.TI+"/lot/123.html"
    assert report["invalid"]==0

@pytest.mark.parametrize("href",[
    "https://evil.invalid/lot/123.html", "//evil.invalid/lot/123.html",
    "/lot/123.html?token=x", "/lot/123.html#x",
    "https://user@tenderinfo.uz/lot/123.html",
])
def test_relative_static_link_keeps_host_and_route_checks(href):
    assert pp.tenderinfo_lot_link(href,"/soha/uskunalar.html") is None


def test_tenderinfo_timeout_retries_once(monkeypatch):
    monkeypatch.setattr(pp.time,"sleep",lambda _:None)
    calls=[]
    def read(url,types):
        if url.endswith("robots.txt"):return b"User-agent: *\nAllow: /"
        calls.append(url)
        if len(calls)==1:
            raise DiagnosticProblem("Timeout",code="TIMEOUT")
        return b"HTML"
    report={}
    reader=pp.PublicReader(pp.TI,read,lambda:None,report=report)
    assert reader.get(pp.TI+"/soha/uskunalar",("text/html",))==b"HTML"
    assert calls==[pp.TI+"/soha/uskunalar.html"]*2
    assert report["timeout_retries"]==1

@pytest.mark.parametrize("code,status,root",[
    ("HTTP_429",429,pp.TI),("HTTP_403",403,pp.TI),
    ("TIMEOUT",None,"https://example.invalid"),
])
def test_retry_does_not_repeat_rate_limit_denial_or_other_hosts(monkeypatch,code,status,root):
    monkeypatch.setattr(pp.time,"sleep",lambda _:None)
    calls=[]
    def read(url,types):
        if url.endswith("robots.txt"):return b"User-agent: *\nAllow: /"
        calls.append(url)
        raise DiagnosticProblem("Failure",code=code,http_status=status)
    reader=pp.PublicReader(root,read,lambda:None)
    with pytest.raises(DiagnosticProblem):
        reader.get(root+"/soha/uskunalar",("text/html",))
    assert len(calls)==1
