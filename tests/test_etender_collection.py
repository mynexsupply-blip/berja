from datetime import date, datetime, timezone, timedelta
import json
import os
import pytest
from berja import etender_collection as et
from berja import tender_collection as tc
from berja.diagnostics import DiagnosticProblem
from berja.webimport import fetch


def record(number=1,total=1,typ=2,**kwargs):
    return dict(rn=number,id=typ*100000+number,display_no=str(26100000000000+typ*100000+number),
                total_count=total,type_id=typ,name="Synthetic compressor TEST-ET-123",
                seller_name="Synthetic buyer",region_name="UZ test",category_name="Equipment",
                start_date="2026-12-20T13:00:00",end_date="2026-12-31T17:30:00",
                cost=1234567.50,currency_codeabc="UZS",**kwargs)


def encode(records):return json.dumps(records).encode()


def detail(row,**kwargs):
    return {"id":row["id"],"display_no":row["display_no"],"description":"<p>Industrial compressor TEST-ET-123</p>",
            "technical_description":"Pressure 25 bar", "customer_name":"Synthetic buyer",
            "customer_region_name":"UZ test","start_cost":1234567.5,"currency_codeabc":"UZS",
            "start_date":row["start_date"],"end_date":row["end_date"],"status_id":4,
            "contacts":"DO NOT STORE","customer_tin":"123456789",**kwargs}


def test_real_schema_and_detail_identity():
    raw=record()
    r=tc.new_report()
    total,n,rows=et.parse_page(encode([raw]),"tender",1,r)
    assert total==n==r["received"]==1
    row=rows[0]
    assert row["external_id"]==raw["display_no"] and row["url"]==et.SITE+str(raw["id"])
    assert row["notice_status"]=="" and row["deadline_on"]==date(2026,12,31) and row["deadline_local_time"]=="17:30"
    assert row["budget_amount"]=="1234567.5" and row["budget_currency"]=="UZS"
    d=et.parse_detail(encode(detail(raw)),row)
    assert d["notice_status"]=="Published" and "25 bar" in d["description"] and "DO NOT STORE" not in str(d)
    assert "contacts" not in d and "customer_tin" not in d
    wrong=detail(raw);wrong["display_no"]="999999"
    with pytest.raises(DiagnosticProblem,match="номер"):et.parse_detail(encode(wrong),row)
    closed=detail(raw);closed["status_id"]=6
    assert et.parse_detail(encode(closed),row)["notice_status"]==""
    for value in ("NaN","Infinity","-1","1e100",True):
        assert et.amount(value,"UZS")==("","")


def test_strict_pagination_and_type():
    for raw in (b'{"error":"denied"}',encode([record(total=2)]),encode([record(typ=1)]),
                encode([record(number=2,total=2)]),encode([{"rn":True,"total_count":1,"type_id":2}])):
        with pytest.raises(DiagnosticProblem):et.parse_page(raw,"tender",1,tc.new_report())
    assert et.parse_page(b"[]","tender",1,tc.new_report())==(0,0,[])
    with pytest.raises(DiagnosticProblem):et.parse_page(b"[]","tender",21,tc.new_report(),expected=25)
    with pytest.raises(DiagnosticProblem):et.parse_page(encode([record(number=21,total=21)]),"tender",21,tc.new_report(),expected=22)


def test_interleave_and_detail_rotation(monkeypatch):
    monkeypatch.setattr("berja.public_procurement.time.sleep",lambda _:None)
    monkeypatch.setattr(et,"MAX_DETAILS",1)
    calls=[]
    def poster(url,types,body):
        calls.append((body["TypeId"],body["From"]))
        typ=body["TypeId"]
        total=21 if typ==2 else 1
        return encode([record(n,total,typ) for n in range(body["From"],min(body["To"],total)+1)])
    def reader(url,types):
        if url.endswith("/robots.txt"):return None
        assert url==et.DETAIL+"200002/0"
        return encode(detail(record(2,21,2)))
    r=tc.new_report()
    rows=et.collect_etender(r,reader=reader,poster=poster,score=lambda row:90 if row["_internal"] in ("200001","200002") else 0,
                            previous={record()["display_no"]:datetime(2026,12,21,tzinfo=timezone.utc)})
    assert calls==[(2,1),(1,1),(2,21)]
    assert len(rows)==22 and r["source_total"]==22 and r["pages"]==3 and not r["partial"]
    assert r["details_fetched"]==1 and r["details_available"]==2
    assert next(x for x in rows if x["_internal"]=="200002")["notice_status"]=="Published"


def test_rate_limit_and_robots(monkeypatch):
    monkeypatch.setattr("berja.public_procurement.time.sleep",lambda _:None)
    calls=[]
    def poster(url,types,body):
        calls.append(body["TypeId"])
        if body["TypeId"]==2:return encode([record()])
        raise DiagnosticProblem("Rate limit",code="HTTP_429",http_status=429,retry_after=30)
    report=tc.new_report()
    rows=et.collect_etender(report,reader=lambda *_:None,poster=poster)
    assert calls==[2,1] and len(rows)==1 and report["partial"] and report["details_fetched"]==0
    assert any(e.get("retry_after_seconds")==30 for e in report["events"])
    calls.clear()
    with pytest.raises(DiagnosticProblem):
        et.collect_etender(tc.new_report(),reader=lambda *_:b"User-agent: *\nDisallow: /api/",poster=poster)
    assert not calls


def test_post_is_not_general_transport():
    body={"From":1,"To":20,"TypeId":2,"System_Id":0}
    for url,request in (("https://example.org",body),(et.LIST,{**body,"To":801}),(et.LIST,{**body,"TypeId":3}),
                        (et.LIST,{**body,"System_Id":1}),(et.LIST,{**body,"extra":"secret"})):
        with pytest.raises(DiagnosticProblem,match="Недопустимый"):fetch(url,("application/json",),json_body=request)


@pytest.mark.skipif(os.getenv("BERJA_TEST_DB")!="1",reason="disposable DB required")
def test_etender_worker_switch_data_and_refresh(monkeypatch):
    from berja.db import db
    from berja.migrate import migrate
    from berja.main import app
    from fastapi.testclient import TestClient
    migrate()
    monkeypatch.setenv("ADMIN_PASSWORD","test-only-etender-sources-password-123")
    c=TestClient(app,headers={"X-Berja-Request":"1"})
    c.auth=("admin","test-only-etender-sources-password-123")
    s=next(x for x in c.get("/api/tender-sources").json() if x["adapter"]=="etender_public")
    sid=s["id"];ep=f"/api/tender-sources/{sid}"
    assert s["integration_state"]=="ready" and not s["search_enabled"]
    assert c.post(ep+"/run",json={}).status_code==409
    monkeypatch.setattr("berja.public_procurement.time.sleep",lambda _:None)
    now=tc.today_uz()
    def sample(typ):
        row=record(typ=typ)
        row["start_date"]=(now-timedelta(days=1)).isoformat()+"T10:00:00"
        row["end_date"]=(now+timedelta(days=10)).isoformat()+"T17:30:00"
        return row
    def reader(url,types,**kw):
        if url.endswith("robots.txt"):return None
        if url==et.LIST:return encode([sample(kw["json_body"]["TypeId"])])
        return encode(detail(sample(int(url.removeprefix(et.DETAIL).split("/")[0])//100000)))
    monkeypatch.setattr(et,"fetch",reader)
    def run():
        assert c.post(ep+"/run",json={}).status_code==201
        assert tc.run_once()
        return c.get("/api/tender-jobs").json()[0]
    try:
        assert c.put(ep+"/search",json={"enabled":True}).status_code==200
        assert run()["report"]["inserted"]==2
        rows=c.get("/api/tenders/ranked",params={"source_id":sid,"scope":"open","priority":"all"}).json()["rows"]
        assert len(rows)==2 and rows[0]["budget_amount"]=="1234567.5" and rows[0]["detail_checked_at"]
        assert run()["report"]["unchanged"]==2
        monkeypatch.setattr(et,"MAX_DETAILS",0)
        assert run()["report"]["updated"]==2
        rows=c.get("/api/tenders/ranked",params={"source_id":sid,"priority":"all"}).json()["rows"]
        assert len(rows)==2 and all(not row["notice_status"] and "25 bar" in row["description"] for row in rows)
        assert not c.get("/api/tenders/ranked",params={"source_id":sid,"scope":"open","priority":"all"}).json()["rows"]
        assert c.put(ep+"/search",json={"enabled":False}).status_code==200
        assert c.post(ep+"/run",json={}).status_code==409
    finally:
        c.put(ep+"/search",json={"enabled":False})
        with db() as conn:
            conn.execute("DELETE FROM tender_jobs WHERE source_id=%s",(sid,))
            conn.execute("DELETE FROM tenders WHERE source_id=%s",(sid,))
