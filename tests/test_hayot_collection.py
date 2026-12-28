from datetime import date,timedelta
import os
from unittest.mock import patch
import pytest
from berja import hayot_collection as hc
from berja import tender_collection as tc
from berja.diagnostics import DiagnosticProblem

def listing(*, ident="100001", title="Synthetic compressor", deadline="31.12.2026", next_page=False, section="tender"):
    return f"""<main><section><article class="procedure-card"><header>
    <h2><a href="https://xt-xarid.uz/procedure/{ident}/core">{title}</a></h2>
    <p><span>Опубликовано: 20.12.2026</span><span>Дедлайн: <strong>{deadline}</strong></span></p></header>
    <p>Заказчик: <strong>Synthetic buyer</strong></p><p>Регион: Uzbekistan</p>
    <div class="goods"><p>Объекты закупки (3):</p><ul><li>Hydraulic pump TEST-123</li><li>...и ещё 2 позиции</li></ul></div>
    </article></section>{f'<nav class="pager"><a href="/procedure/{section}?page=2">Следующая страница →</a></nav>' if next_page else ''}
    </main>""".encode()

def test_parse_known_schema_and_dates():
    report=tc.new_report()
    rows,nxt=hc.parse_listing(listing(next_page=True),"tender",1,date(2026,12,22),report)
    assert rows[0]["deadline_on"]==date(2026,12,31)
    assert rows[0]["published_on"]==date(2026,12,20)
    assert rows[0]["notice_status"]==""
    assert rows[0]["external_id"]=="100001"
    assert "TEST-123" in rows[0]["description"]
    assert report["truncated_positions"]==1
    assert nxt==hc.ROOT+"/procedure/tender?page=2"
    for raw in (b"<html>login</html>",listing().replace(b'xt-xarid.uz',b'evil.test'),
                listing(next_page=True).replace(b'page=2',b'page=5')):
        with pytest.raises(DiagnosticProblem): hc.parse_listing(raw,"tender",1,date(2026,12,22),tc.new_report())

def test_partial_on_rate_limit():
    calls=[]
    def read(url,types):
        calls.append(url)
        if url.endswith("robots.txt"): return b"User-agent: *\nAllow: /"
        if url.endswith("tender"): return listing()
        raise DiagnosticProblem("Rate limited",code="HTTP_429",http_status=429)
    report=tc.new_report()
    with patch("berja.hayot_collection.time.sleep"):
        rows=hc.collect_hayot(report,reader=read,now=date(2026,12,22))
    assert len(rows)==1 and report["pages"]==1 and report["partial"]
    assert calls[-1].endswith("/selection") and len(calls)==3
    assert any(ev["http_status"]==429 for ev in report["events"] if "http_status" in ev)

def test_robots_blocks_before_listing():
    calls=[]
    def read(url,types):
        calls.append(url);return b"User-agent: *\nDisallow: /procedure/"
    with pytest.raises(DiagnosticProblem,match="robots"):
        hc.collect_hayot(tc.new_report(),reader=read)
    assert calls==[hc.ROOT+"/robots.txt"]

@pytest.mark.skipif(os.getenv("BERJA_TEST_DB")!="1",reason="disposable DB required")
def test_hayot_worker_and_switch(monkeypatch):
    from fastapi.testclient import TestClient
    from berja.main import app
    from berja.db import db
    from berja.migrate import migrate
    migrate()
    monkeypatch.setenv("ADMIN_PASSWORD","test-only-hayot-password-123456789")
    client=TestClient(app,headers={"X-Berja-Request":"1"})
    client.auth=("admin","test-only-hayot-password-123456789")
    sources=client.get("/api/tender-sources").json()
    hayot=next(s for s in sources if s["adapter"]=="hayot_public")
    sid=hayot["id"];ep=f"/api/tender-sources/{sid}"
    switch=lambda enabled:client.put(ep+"/search",json={"enabled":enabled})
    assert not hayot["search_enabled"]
    assert client.post(ep+"/run",json={}).status_code==409
    assert client.put(ep+"/schedule",json={"enabled":True}).status_code==409
    assert switch(True).status_code==200
    def read(url,types):
        if url.endswith("robots.txt"):return b"User-agent: *\nAllow: /"
        return listing(ident=str(100001+list(hc.SECTIONS).index(url.rsplit("/",1)[-1])),
            deadline=(tc.today_uz()+timedelta(days=10)).strftime("%d.%m.%Y"))
    monkeypatch.setattr(hc,"fetch",read)
    monkeypatch.setattr(hc.time,"sleep",lambda _:None)
    try:
        queued=client.post(ep+"/run",json={}).json()["id"]
        assert switch(False).status_code==200
        assert not tc.run_once()
        assert client.get("/api/tender-jobs").json()[0]["status"]=="cancelled"
        assert switch(True).status_code==200
        assert client.post(ep+"/run",json={}).status_code==201
        assert tc.run_once()
        assert client.get("/api/tender-jobs").json()[0]["report"]["inserted"]==5
        rows=client.get("/api/tenders?scope=deadline&q=Synthetic%20compressor").json()
        assert len(rows)==5 and "TEST-123" in rows[0]["description"]
        assert len(client.get("/api/tenders?q=TEST-123").json())==5
        assert client.get("/api/tenders?scope=open&q=Synthetic%20compressor").json()==[]
        assert client.post(ep+"/run",json={}).status_code==201
        assert tc.run_once()
        assert client.get("/api/tender-jobs").json()[0]["report"]["unchanged"]==5
        # Simulate disabling the switch while an external HTTP request is in flight.
        assert client.post(ep+"/run",json={}).status_code==201
        def stop_during_read(url,types):
            if url.endswith("robots.txt"):return read(url,types)
            assert switch(False).status_code==200
            return listing(ident="100003")
        monkeypatch.setattr(hc,"fetch",stop_during_read)
        assert tc.run_once()
        assert client.get("/api/tender-jobs").json()[0]["status"]=="cancelled"
        assert client.get("/api/tenders?q=Synthetic%20compressor").json()==[]
        assert len(client.get("/api/tenders?q=Synthetic%20compressor&include_disabled=true").json())==5
        assert client.post(ep+"/run",json={}).status_code==409
        assert not tc.enqueue_due()
        assert switch(True).status_code==200
        assert len(client.get("/api/tenders?q=Synthetic%20compressor").json())==5
        # Keep schedule preference but prevent scheduling while master is off.
        assert client.put(ep+"/schedule",json={"enabled":True}).status_code==200
        assert switch(False).json()["next_run_at"] is None
        assert not tc.enqueue_due()
        assert switch(True).json()["next_run_at"] is not None
        assert tc.enqueue_due()
        assert switch(False).status_code==200
        assert not tc.run_once()
        assert client.put(ep+"/schedule",json={"enabled":False}).status_code==200
    finally:
        switch(False)
        with db() as conn:
            conn.execute("DELETE FROM tender_jobs WHERE source_id=%s",(sid,))
            conn.execute("DELETE FROM tenders WHERE source_id=%s",(sid,))

def test_extended_hayot_auction_and_rfq():
    today=date(2026,12,22)
    for section in ("request_proposals","reduction","local_reduction"):
        raw=listing(section=section,next_page=True).replace("Дедлайн: <strong>31.12.2026".encode(),"Завершение: <strong>31.12.2026 18:45".encode())
        rows,nxt=hc.parse_listing(raw,section,1,today,tc.new_report())
        assert rows[0]["notice_type"]==hc.SECTIONS[section]
        assert rows[0]["deadline_on"]==date(2026,12,31)
        assert rows[0]["deadline_local_time"]=="18:45"
        assert rows[0]["notice_status"]==""
        assert nxt==hc.ROOT+"/procedure/"+section+"?page=2"

def test_first_pages_before_pagination():
    calls=[]
    def read(url,types):
        if url.endswith("robots.txt"):return b"User-agent: *\nAllow: /"
        calls.append(url)
        section=url.split("/")[-1].split("?")[0]
        page=2 if "?page=2" in url else 1
        return listing(ident=str(100000+100*list(hc.SECTIONS).index(section)+page),section=section,next_page=page==1)
    report=tc.new_report()
    with patch("berja.hayot_collection.time.sleep"):
        rows=hc.collect_hayot(report,reader=read,now=date(2026,12,22))
    assert calls[:5]==[hc.ROOT+"/procedure/"+s for s in hc.SECTIONS]
    assert len(rows)==10 and not report["partial"]
    assert all(r["pages"]==2 for r in report["sections"].values())


def test_explicit_empty_section_is_valid():
    raw='<main><h1>Местный аукцион</h1><p>Сейчас в этом разделе нет опубликованных позиций.</p></main>'
    rows,nxt=hc.parse_listing(raw,"local_reduction",1,date(2026,12,28),tc.new_report())
    assert rows==[] and nxt is None

@pytest.mark.parametrize("raw",[
    '<main><h1>Отбор</h1><p>Сейчас в этом разделе нет опубликованных позиций.</p></main>',
    '<main><h1>Местный аукцион</h1><p>Войдите в систему</p></main>',
    '<h1>Местный аукцион</h1><p>Сейчас в этом разделе нет опубликованных позиций.</p>',
])
def test_missing_or_wrong_empty_section_still_fails(raw):
    with pytest.raises(DiagnosticProblem):
        hc.parse_listing(raw,"local_reduction",1,date(2026,12,28),tc.new_report())


@pytest.mark.parametrize("section,heading",[
    ("local_reduction","Местный аукцион"),
    ("reduction","Редукцион (аукцион)"),
])
def test_empty_section_with_public_explanatory_suffix(section,heading):
    raw=f'<main><h1>{heading}</h1><p>Сейчас в этом разделе нет опубликованных позиций. Актуальные данные — на платформе Hayot Birja.</p></main>'
    assert hc.parse_listing(raw,section,1,date(2026,12,28),tc.new_report())==([],None)


def auction_listing(ident="123",published_id="123"):
    return f'''<main><h1>Список аукционов</h1><section class="auction-list">
      <article class="auction-card"><header><h2><a href="https://xt-xarid.uz/procedure/{ident}/core">Аукцион №{published_id}: Synthetic bucket</a></h2>
      <p>Завершение: <strong>31.12.2026 14:42</strong></p></header>
      <p>Регион: Test region</p><div class="goods"><p>Объекты закупки (1):</p>
      <ul><li>Synthetic bucket model TEST-1</li></ul></div></article>
      </section></main>'''

def test_auction_specific_card_schema():
    rows,nxt=hc.parse_listing(auction_listing(),"reduction",1,date(2026,12,28),tc.new_report())
    assert len(rows)==1 and nxt is None
    assert rows[0]["external_id"]==rows[0]["reference_no"]=="123"
    assert rows[0]["deadline_on"]==date(2026,12,31)
    assert rows[0]["deadline_local_time"]=="14:42"
    assert rows[0]["notice_type"]=="Аукцион" and rows[0]["notice_status"]==""
    assert "TEST-1" in rows[0]["description"]

def test_auction_id_and_section_must_match():
    report=tc.new_report()
    with pytest.raises(DiagnosticProblem):
        hc.parse_listing(auction_listing(published_id="456"),"reduction",1,date(2026,12,28),report)
    assert report["invalid_reasons"]=={"AUCTION_ID_MISMATCH":1}
    with pytest.raises(DiagnosticProblem):
        hc.parse_listing(auction_listing(),"tender",1,date(2026,12,28),tc.new_report())


def continuation_reader(calls, *, last=6, failure=None):
    from urllib.parse import urlsplit,parse_qs
    def read(url,types):
        if url.endswith("robots.txt"):
            return b"User-agent: *\nAllow: /"
        page=int(parse_qs(urlsplit(url).query).get("page",["1"])[0])
        calls.append(page)
        if page==4 and failure:
            raise DiagnosticProblem("Synthetic failure",code="HTTP_404" if failure==404 else "TIMEOUT",
                                    http_status=404 if failure==404 else None)
        raw=listing(ident=str(900000+page),next_page=page<last)
        return raw.replace(b"page=2",f"page={page+1}".encode())
    return read


def test_saved_pagination_refreshes_head_and_rotates_tail(monkeypatch):
    monkeypatch.setattr(hc,"SECTIONS",{"tender":"Тендер"})
    monkeypatch.setattr(hc.time,"sleep",lambda _:None)
    expected=[([1,2,3],4),([1,4,5],6),([1,6],1),([1,2,3],4)]
    state={}
    for pages,next_page in expected:
        calls=[];report=tc.new_report()
        hc.collect_hayot(report,reader=continuation_reader(calls),now=date(2026,12,28),next_pages=state)
        assert calls==pages
        progress=report["pagination"]["tender"]
        assert progress["next_page"]==next_page and progress["pages_read"]==pages
        assert progress["cycle_complete"]==(next_page==1)
        state={"tender":next_page}


@pytest.mark.parametrize("failure,next_page",[(True,4),(404,1)])
def test_cursor_stays_on_failed_page_or_restarts_missing_page(monkeypatch,failure,next_page):
    monkeypatch.setattr(hc,"SECTIONS",{"tender":"Тендер"})
    monkeypatch.setattr(hc.time,"sleep",lambda _:None)
    calls=[];report=tc.new_report()
    rows=hc.collect_hayot(report,reader=continuation_reader(calls,failure=failure),
                          now=date(2026,12,28),next_pages={"tender":4})
    assert calls==[1,4] and len(rows)==1
    assert report["partial"] and report["pagination"]["tender"]["next_page"]==next_page


def test_shrinking_list_resets_tail_after_head(monkeypatch):
    monkeypatch.setattr(hc,"SECTIONS",{"tender":"Тендер"})
    monkeypatch.setattr(hc.time,"sleep",lambda _:None)
    calls=[];report=tc.new_report()
    hc.collect_hayot(report,reader=continuation_reader(calls,last=1),
                     now=date(2026,12,28),next_pages={"tender":6})
    assert calls==[1]
    assert report["pagination"]["tender"]["next_page"]==1
