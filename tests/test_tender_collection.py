import json
import os
from datetime import date, timedelta
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from berja import tender_collection as tc
from berja.diagnostics import DiagnosticProblem

def notice(**kwargs):
    return {"id":"OP999001","bid_description":"Supply of air compressor and spare parts",
            "project_ctry_name":"Uzbekistan","project_name":"Synthetic project",
            "notice_type":"Invitation for Bids","notice_status":"Published",
            "noticedate":"01-Dec-2026","submission_date":"2026-12-01T00:00:00Z",
            "submission_deadline_date":"2027-01-07T00:00:00Z","submission_deadline_time":"15:00",
            "contact_organization":"Synthetic buyer","bid_reference_no":"TEST/01",**kwargs}

def test_exact_deadline_not_publication():
    row=tc.parse_notice(notice())
    assert row["published_on"]==date(2026,12,1)
    assert row["deadline_on"]==date(2027,1,7)
    assert row["deadline_local_time"]=="15:00"
    assert row["url"].endswith("/OP999001")
    assert tc.parse_notice(notice(submission_deadline_date=None))["deadline_on"] is None
    assert tc.parse_notice(notice(submission_deadline_date="nonsense"))["deadline_local_time"]==""
    assert tc.parse_notice(notice(submission_deadline_time="99:99"))["deadline_local_time"]==""

def test_api_params_and_invalid_format():
    def fetch(url,types):
        assert "project_ctry_name=Uzbekistan" in url
        assert "submission_deadline_date" in url
        assert "os=0" in url
        return json.dumps({"total":"1","os":"0","procnotices":[notice()]}).encode()
    with patch.object(tc,"fetch",side_effect=fetch):
        total,rows=tc.read_page(0)
    assert total==len(rows)==1
    with patch.object(tc,"fetch",return_value=b'{"total":100,"os":"0","procnotices":[]}'):
        with pytest.raises(DiagnosticProblem,match="пагинации"):
            tc.read_page(0)
    with patch.object(tc,"fetch",return_value=None):
        with pytest.raises(DiagnosticProblem) as e:
            tc.read_page(0)
        assert e.value.code=="HTTP_404"

def test_collect_filter_pagination_and_duplicate():
    records=[notice(),notice(id="OP999002",notice_type="Contract Award"),
             notice(id="OP999003",notice_status="Cancelled"),
             notice(id="OP999004",noticedate="01-Jan-2020",submission_deadline_date=None),
             notice(), notice(id="bad")]
    report=tc.new_report()
    def reader(offset):
        return len(records),records[offset:offset+3]
    data=tc.collect_world_bank(report,page_reader=reader,now=date(2026,12,22))
    assert report["pages"]==2
    assert report["received"]==6
    assert report["duplicates"]==report["invalid"]==1
    assert report["excluded"]==3 and report["partial"]
    assert [r["external_id"] for r in data if r["track"]]==["OP999001"]

def test_country_filter_and_total_change_fail_closed():
    with pytest.raises(DiagnosticProblem) as e:
        tc.collect_world_bank(tc.new_report(),page_reader=lambda _: (1,[notice(project_ctry_name="Other")]))
    assert e.value.code=="COUNTRY_FILTER"
    with pytest.raises(DiagnosticProblem) as e:
        tc.collect_world_bank(tc.new_report(),page_reader=lambda offset:(2+offset,[notice()]))
    assert e.value.code=="PAGINATION_CHANGED"

@pytest.mark.skipif(os.getenv("BERJA_TEST_DB")!="1",reason="Requires disposable PostgreSQL DB")
def test_worker_repeat_and_schedule(monkeypatch):
    from berja.main import app
    from berja.migrate import migrate
    from berja.db import db
    migrate(); migrate()
    monkeypatch.setenv("ADMIN_PASSWORD","test-only-collector-password-123456789")
    monkeypatch.setenv("ADMIN_USER","admin")
    client=TestClient(app,headers={"X-Berja-Request":"1"})
    client.auth=("admin","test-only-collector-password-123456789")
    assert TestClient(app).get("/api/tender-sources").status_code==401
    sources=client.get("/api/tender-sources").json()
    source=next(s for s in sources if s["adapter"]=="world_bank")
    sid=source["id"]
    disabled=next(s for s in sources if not s["adapter"])
    endpoint=f"/api/tender-sources/{sid}"
    assert client.post(f"/api/tender-sources/{disabled['id']}/run",json={}).status_code==409
    today=tc.today_uz()
    example=notice(noticedate=today.isoformat(),submission_deadline_date=(today+timedelta(days=20)).isoformat())
    def run(raw):
        monkeypatch.setattr(tc,"read_page",lambda offset:(1,[raw]))
        r=client.post(endpoint+"/run",json={})
        assert r.status_code==201,r.text
        assert client.post(endpoint+"/run",json={}).status_code==409
        assert tc.run_once()
        return client.get("/api/tender-jobs").json()[0]
    try:
        first=run(example)
        assert first["status"]=="complete",first
        assert first["report"]["inserted"]==1
        second=run(example)
        assert second["report"]["unchanged"]==1
        rows=client.get("/api/tenders?scope=open&q=OP999001").json()
        assert len(rows)==1 and rows[0]["deadline_on"]==(today+timedelta(days=20)).isoformat()
        revised=run({**example,"notice_status":"Cancelled"})
        assert revised["report"]["updated"]==1
        assert client.get("/api/tenders?scope=open&q=OP999001").json()==[]
        assert len(client.get("/api/tenders?q=OP999001").json())==1
        # Errors reported and no misleading success.
        def fail(_):
            raise DiagnosticProblem("API недоступен",code="HTTP_429",http_status=429,advice="Повторите позже.")
        monkeypatch.setattr(tc,"read_page",fail)
        assert client.post(endpoint+"/run",json={}).status_code==201
        assert tc.run_once()
        job=client.get("/api/tender-jobs").json()[0]
        assert job["status"]=="failed" and job["report"]["events"][0]["http_status"]==429
        assert client.put(endpoint+"/schedule",json={"enabled":True}).status_code==200
        assert tc.enqueue_due()
        assert not tc.enqueue_due()
        assert tc.run_once()
        assert client.get("/api/tender-jobs").json()[0]["scheduled"]
        assert not tc.enqueue_due()
    finally:
        client.put(endpoint+"/schedule",json={"enabled":False})
        with db() as conn:
            conn.execute("DELETE FROM tender_jobs WHERE source_id=%s",(sid,))
            conn.execute("DELETE FROM tenders WHERE source_id=%s AND external_id='OP999001'",(sid,))
