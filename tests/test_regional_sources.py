"""Synthetic checks for opt-in Central Asia World Bank collections."""
import json
import os
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

import pytest
from berja import tender_collection as tc
from berja.diagnostics import DiagnosticProblem
from berja.source_registry import WB_REGIONAL_SOURCES, source_profile
from berja.tender_file import source_link
from tests.test_tender_collection import notice


@pytest.mark.parametrize("country", sorted(WB_REGIONAL_SOURCES.values()))
def test_country_filter_and_exact_query(monkeypatch, country):
    def fetch(url, types):
        q = parse_qs(urlsplit(url).query)
        assert urlsplit(url).hostname == "search.worldbank.org"
        assert q["project_ctry_name"] == [country]
        assert q["os"] == ["0"]
        return json.dumps({"total":1, "os":0, "procnotices":[
            notice(project_ctry_name=country)]}).encode()

    monkeypatch.setattr(tc, "fetch", fetch)
    report = tc.new_report()
    data = tc.collect_world_bank(report, country=country, now=date(2026,12,22))
    assert report["country"] == country and report["received"] == 1
    assert data[0]["buyer_region"] == country
    assert data[0]["track"] and data[0]["url"].endswith("/OP999001")

    with pytest.raises(DiagnosticProblem) as exc:
        tc.collect_world_bank(tc.new_report(), country=country,
                              page_reader=lambda offset: (1,[notice(notice_type="Contract Award")]))
    assert exc.value.code == "COUNTRY_FILTER"


def test_zero_records_and_unknown_country(monkeypatch):
    monkeypatch.setattr(tc,"fetch",lambda *_: b'{"total":0,"os":0}')
    report=tc.new_report()
    assert tc.collect_world_bank(report,country="Turkmenistan") == []
    assert report["pages"] == 1 and not report["partial"]
    with pytest.raises(DiagnosticProblem) as exc:
        tc.read_page(0,country="Not configured")
    assert exc.value.code == "COUNTRY_CONFIG"
    monkeypatch.setattr(tc,"fetch",lambda *_: b'{"total":10,"os":0}')
    with pytest.raises(DiagnosticProblem) as exc:
        tc.read_page(0,country="Kazakhstan")
    assert exc.value.code == "API_FORMAT"


def test_registry_and_manual_links_match_migration():
    migration=(Path(__file__).resolve().parents[1]/"migrations/014_central_asia.sql").read_text()
    for url in WB_REGIONAL_SOURCES:
        assert "'"+url+"'" in migration
        assert source_profile({"url":url})["integration_state"]=="limited"
        detail=tc.DETAIL+"OP123"
        assert source_link(detail,url)==detail
        with pytest.raises(ValueError,match="BAD_SOURCE_URL"):
            source_link("https://evil.test/OP123",url)
        with pytest.raises(ValueError,match="BAD_SOURCE_URL"):
            source_link(detail+"?token=secret",url)


@pytest.mark.skipif(os.getenv("BERJA_TEST_DB")!="1",reason="Disposable PostgreSQL required")
def test_regional_worker_and_independent_schedule(monkeypatch):
    from fastapi.testclient import TestClient
    from berja.main import app
    from berja.migrate import migrate
    from berja.db import db

    migrate()
    password="test-regional-country-password-123456"
    monkeypatch.setenv("ADMIN_PASSWORD",password)
    client=TestClient(app,headers={"X-Berja-Request":"1"})
    client.auth=("admin",password)
    sources=client.get("/api/tender-sources").json()
    regional=[s for s in sources if s["adapter"]=="world_bank_regional"]
    assert set(s["url"] for s in regional)==set(WB_REGIONAL_SOURCES)
    assert all(not s["search_enabled"] and not s["enabled"] for s in regional)
    source=next(s for s in regional if s["region"]=="KZ")
    other=next(s for s in regional if s["region"]=="KG")
    sid=source["id"]
    endpoint=f"/api/tender-sources/{sid}"
    other_ep=f"/api/tender-sources/{other['id']}"
    today=tc.today_uz()
    raw=notice(id="OP999009991",project_ctry_name="Kazakhstan",
               noticedate=today.isoformat(),submission_deadline_date=(today+timedelta(days=5)).isoformat())
    def read(offset,*,country):
        assert country=="Kazakhstan" and offset==0
        return 1,[raw]
    monkeypatch.setattr(tc,"read_page",read)
    try:
        assert client.post(endpoint+"/run",json={}).status_code==409
        assert client.put(endpoint+"/search",json={"enabled":True}).status_code==200
        assert client.post(other_ep+"/run",json={}).status_code==409
        for field in ("inserted","unchanged"):
            assert client.post(endpoint+"/run",json={}).status_code==201
            assert tc.run_once()
            job=client.get("/api/tender-jobs").json()[0]
            assert job["status"]=="complete" and job["report"][field]==1
            assert job["report"]["country"]=="Kazakhstan"
        row=client.get(f"/api/tenders/ranked?source_id={sid}&q=OP999009991&priority=all").json()["rows"]
        assert len(row)==1 and row[0]["buyer_region"]=="Kazakhstan"
        assert client.put(endpoint+"/schedule",json={"enabled":True}).status_code==200
        assert tc.enqueue_due() and tc.run_once()
        assert client.get("/api/tender-jobs").json()[0]["scheduled"]
        assert client.put(endpoint+"/search",json={"enabled":False}).status_code==200
        assert not tc.enqueue_due()
        assert client.get(f"/api/tenders/ranked?source_id={sid}&q=OP999009991&priority=all").json()["rows"]==[]
    finally:
        client.put(endpoint+"/schedule",json={"enabled":False})
        with db() as conn:
            conn.execute("DELETE FROM tender_jobs WHERE source_id=%s",(sid,))
            conn.execute("DELETE FROM tenders WHERE source_id=%s",(sid,))
            conn.execute("UPDATE tender_sources SET search_enabled=false WHERE id=%s",(sid,))
