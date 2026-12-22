import json
import os
from datetime import date,timedelta
import pytest
from berja import shaffof_collection as sh, tender_collection as tc
from berja.diagnostics import DiagnosticProblem


def sample(ident=123,kind="tenders",number=None):
    today=tc.today_uz()
    return dict(id=ident,unique_name=number or ("26411006"+str(ident)),name="Synthetic compressor",
                type=kind,status=2,status_info={"code":2,"text":"Faol lot"},
                region_id=14,region={"id":14,"name":"Toshkent shahri"},
                customer={"name":"Synthetic buyer","sensitive":"omit"},
                start_price="1234567.50",placement_term=(today+timedelta(days=7)).isoformat()+" 23:59:59",
                confirmed_date=today.isoformat()+" 12:00:00",lot_type="Synthetic works",
                service_type={"name":"Equipment"},object_type={"name":"Industrial"},
                sensitive="omit",gnk_id=98765)


def response(rows,page=1,total=None):
    total=len(rows) if total is None else total
    return json.dumps({"success":True,"data":rows,"meta":{"total":total,"current_page":page,
        "last_page":max(1,(total+sh.PAGE_SIZE-1)//sh.PAGE_SIZE),"per_page":sh.PAGE_SIZE}}).encode()


def test_shaffof_exact_public_fields_and_validation():
    r=sample()
    row=sh.parse_lot(r)
    assert row["external_id"]==r["unique_name"] and row["url"]==sh.SITE+"/tender/tenders/123"
    assert row["notice_status"]=="published" and row["deadline_local_time"]=="23:59"
    assert row["budget_currency"]=="UZS" and row["budget_amount"]=="1234567.50"
    assert row["buyer_region"]=="Toshkent shahri" and row["buyer"]=="Synthetic buyer"
    assert "sensitive" not in str(row) and "gnk_id" not in str(row)
    for changes in ({"status":4},{"status_info":{"code":2,"text":"Unknown"}},
        {"region":{"id":14,"name":"Foreign"}},{"region_id":13},{"unique_name":"bad"},
        {"type":"admin"},{"type":[]},{"placement_term":"tomorrow"}):
        with pytest.raises(ValueError):sh.parse_lot({**r,**changes})
    for k in ("best-offer","invitation"):
        assert sh.parse_lot(sample(kind=k))["url"]==sh.SITE+"/tender/"+k+"/123"
    assert sh.mc_link_id("https://tender.mc.uz/tender-list/tender/123/view")=="123"
    assert sh.mc_link_id("https://shaffofxarid.uz/tender/best-offer/123")=="123"
    assert not sh.mc_link_id("https://shaffofxarid.uz.evil.test/tender/tenders/123")


def test_shaffof_pages_and_partial(monkeypatch):
    monkeypatch.setattr(sh.PublicReader,"get",lambda self,url,types:self.read(url,types))
    calls=[]
    def read(url,types):
        calls.append(url)
        if url.endswith("robots.txt"):return b"User-agent: *\nAllow: /"
        if "page=1&" in url:return response([sample(i) for i in range(1,11)],total=12)
        if "page=2&" in url:return response([sample(11),sample(12,kind="best-offer")],page=2,total=12)
        pytest.fail("Unexpected URL")
    report=tc.new_report()
    rows=sh.collect_shaffof(report,reader=read)
    assert len(rows)==12 and report["source_total"]==12 and report["pages"]==2 and not report["partial"]
    assert all("status=2" in u for u in calls[1:])
    def failing(url,types):
        if "page=2&" in url:raise DiagnosticProblem("Unavailable",code="HTTP_503",http_status=503)
        return read(url,types)
    report=tc.new_report()
    assert len(sh.collect_shaffof(report,reader=failing))==10 and report["partial"]
    with pytest.raises(DiagnosticProblem):sh.parse_page(response([sample()],page=2,total=20),2)


@pytest.mark.skipif(os.getenv("BERJA_TEST_DB")!="1",reason="disposable DB required")
def test_direct_mc_promotes_proxy_preserving_id_and_feedback(monkeypatch):
    from berja.db import db
    from berja.migrate import migrate
    from berja.main import app
    from berja import public_procurement as pp
    from fastapi.testclient import TestClient
    from tests.test_public_procurement import listing,card,detail
    migrate()
    monkeypatch.setenv("ADMIN_PASSWORD","synthetic-mc-direct-test-password")
    client=TestClient(app,headers={"X-Berja-Request":"1"})
    client.auth=("admin","synthetic-mc-direct-test-password")
    sources={s["adapter"]:s for s in client.get("/api/tender-sources").json() if s["adapter"]}
    mc=sources["shaffof_public"];ti=sources["tenderinfo_public"]
    number="990000000088"; raw=sample(888,number=number)
    origin=pp.ORIGINS["shaffof"][0]
    monkeypatch.setattr(pp.time,"sleep",lambda _:None)
    monkeypatch.setattr(pp,"LISTS",{"/manba/tender-mc":origin})
    def read(url,types):
        if url.endswith("robots.txt"):return b"User-agent: *\nAllow: /"
        if url.endswith("/manba/tender-mc"):return listing(card(number,origin,title=raw["name"]))
        return detail(number,origin,url="https://tender.mc.uz/tender-list/tender/888/view")
    monkeypatch.setattr(pp,"fetch",read)
    def switch(s,enabled):
        assert client.put(f"/api/tender-sources/{s['id']}/search",json={"enabled":enabled}).status_code==200
    def run(s):
        assert client.post(f"/api/tender-sources/{s['id']}/run",json={}).status_code==201
        assert tc.run_once()
        j=client.get("/api/tender-jobs").json()[0]
        assert j["source_id"]==s["id"] and j["status"] in {"complete","partial"},j
        return j["report"]
    def get(source=None,scope="all"):
        params={"q":number,"priority":"all","scope":scope}
        if source:params["source_id"]=source["id"]
        return client.get("/api/tenders/ranked",params=params).json()["rows"]
    try:
        switch(ti,True);switch(mc,True)
        assert run(ti)["inserted"]==1
        tid=get(mc)[0]["id"]
        assert client.put(f"/api/tenders/{tid}/feedback",json={"decision":"suitable"}).status_code==200
        monkeypatch.setattr(sh,"fetch",lambda url,types:b"User-agent: *\nAllow: /" if url.endswith("robots.txt") else response([raw]))
        assert run(mc)["promoted"]==1
        rows=get()
        assert len(rows)==1 and rows[0]["id"]==tid and rows[0]["source_id"]==mc["id"]
        assert rows[0]["tenderinfo_url"]==pp.TI+"/lot/"+number
        assert rows[0]["notice_status"]=="published" and rows[0]["feedback"]=="suitable"
        assert rows[0]["budget_currency"]=="UZS" and len(get(mc,"open"))==1 and len(get(ti))==1
        assert run(ti)["shared_matched"]==1
        assert get()[0]["id"]==tid and get()[0]["notice_status"]=="published"
        # Direct endpoint returns a valid empty active list. Missing is NOT closed,
        # but a stale card is no longer shown as confirmed open.
        monkeypatch.setattr(sh,"fetch",lambda url,types:b"User-agent: *\nAllow: /" if url.endswith("robots.txt") else response([]))
        run(mc)
        assert get()[0]["notice_status"]=="" and not get(mc,"open")
        assert get(ti)[0]["feedback"]=="suitable"
    finally:
        switch(ti,False);switch(mc,False)
        with db() as conn:
            conn.execute("DELETE FROM tender_jobs WHERE source_id=ANY(%s)",([ti["id"],mc["id"]],))
            conn.execute("DELETE FROM tenders WHERE source_id=ANY(%s) AND external_id=%s",([ti["id"],mc["id"]],number))
            for s in (ti,mc):conn.execute("UPDATE tender_sources SET search_enabled=%s,enabled=%s,next_run_at=%s WHERE id=%s",(s["search_enabled"],s["enabled"],s["next_run_at"],s["id"]))
