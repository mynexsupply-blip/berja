from io import BytesIO
import os
from datetime import date,timedelta
import pytest
from berja.tender_file import parse_file,template
from berja.importers import ImportProblem

SOURCE="https://xarid.uzex.uz"
def csvfile(*rows):
    return template()+("\n".join(";".join(r) for r in rows)+"\n").encode()
def row(ident="SYN-1",name="Synthetic drill",url="https://new-xarid.uzex.uz/lot/123",description="DTH drilling rig"):
    return [ident,name,url,"Test buyer",description,"2026-12-20","2026-12-31","Synthetic tender","REF-1"]

def test_validate_source_date_dedup_and_conflicts():
    data=csvfile(row(),row(),row("SYN-2"),row("SYN-2","different"),
                 row("SYN-3",url="https://evil.test/lot/1"),row("SYN-4",url="https://xarid.uzex.uz/lot?token=secret"),
                 row("SYN-5",url="https://xarid.uzex.uz@evil.test/lot"),row("SYN-6",url="https://xarid.uzex.uz/"),
                 row("SYN-7",url="http://xarid.uzex.uz/lot/1"))
    rows,report=parse_file("list.csv",data,SOURCE)
    assert len(rows)==1 and rows[0][0]["external_id"]=="SYN-1"
    assert report["duplicates"]==1 and report["invalid"]==7 and report["partial"]
    assert rows[0][0]["deadline_on"]==date(2026,12,31)
    assert "secret" not in str(report)
    bad=row("SYN-DATE");bad[6]="31.11.2026"
    _,rep=parse_file("a.csv",csvfile(bad),SOURCE)
    assert rep["invalid_reasons"]=={"BAD_DATE":1}

def test_xlsx_and_formula():
    from openpyxl import Workbook
    book=Workbook();sheet=book.active
    sheet.append(["Номер лота","Название","Ссылка на лот","Дата окончания"])
    sheet.append(["00001","Excavator","https://xarid.uzex.uz/lot/1",date(2026,12,31)])
    sheet.append(["00002","=1+1","https://xarid.uzex.uz/lot/2",date(2026,12,31)])
    out=BytesIO();book.save(out)
    records,report=parse_file("a.xlsx",out.getvalue(),SOURCE)
    assert records[0][0]["external_id"]=="00001"
    assert report["invalid_reasons"]=={"FORMULA":1}
    book.create_sheet();out=BytesIO();book.save(out)
    with pytest.raises(ImportProblem,match="один лист"):parse_file("a.xlsx",out.getvalue(),SOURCE)

def test_limits_and_headers():
    for filename,data in [("a.csv",b"junk\nhello"),("a.xlsx",b"not zip"),("a.csv",csvfile(*[row(str(i)) for i in range(2001)])),("a.xls",b"x")]:
        with pytest.raises(ImportProblem):parse_file(filename,data,SOURCE)

@pytest.mark.skipif(os.getenv("BERJA_TEST_DB")!="1",reason="disposable DB required")
def test_file_import_api(monkeypatch):
    from fastapi.testclient import TestClient
    from berja.main import app
    from berja.db import db
    from berja.migrate import migrate
    migrate()
    password="test-file-import-password-123456"
    monkeypatch.setenv("ADMIN_PASSWORD",password)
    client=TestClient(app,headers={"X-Berja-Request":"1"})
    client.auth=("admin",password)
    src=next(s for s in client.get("/api/tender-sources").json() if s["url"]==SOURCE)
    sid=src["id"];ep=f"/api/tender-sources/{sid}"
    assert TestClient(app).get("/api/tender-import-template").status_code==401
    assert client.get("/api/tender-import-template").content==template()
    def upload(data):
        return client.post(ep+"/import",files={"file":("list.csv",data,"text/csv")})
    try:
        assert client.put(ep+"/search",json={"enabled":False}).status_code==200
        assert upload(csvfile(row())).status_code==409
        assert client.put(ep+"/search",json={"enabled":True}).status_code==200
        with db() as conn:
            conn.execute("INSERT INTO tender_jobs(source_id) VALUES(%s)",(sid,))
        assert upload(csvfile(row())).status_code==409
        with db() as conn:
            conn.execute("DELETE FROM tender_jobs WHERE source_id=%s",(sid,))
        # Unknown source status is preserved; ranking works immediately.
        r=row();r[5]=(date.today()-timedelta(days=1)).isoformat();r[6]=(date.today()+timedelta(days=5)).isoformat()
        first=upload(csvfile(r,row("BAD",url="https://bad.test/lot")))
        assert first.status_code==201,first.text
        assert first.json()["status"]=="partial" and first.json()["report"]["inserted"]==1
        assert upload(csvfile(r)).json()["report"]["unchanged"]==1
        sparse=list(r);sparse[4]=""
        assert upload(csvfile(sparse)).json()["report"]["unchanged"]==1
        got=client.get("/api/tenders/ranked",params={"source_id":sid,"priority":"relevant"}).json()
        assert len(got["rows"])==1 and got["rows"][0]["ingest_method"]=="file"
        assert got["rows"][0]["notice_status"]==""
        assert not client.get("/api/tenders/ranked",params={"source_id":sid,"scope":"open","priority":"all"}).json()["rows"]
        assert client.get("/api/tenders/ranked",params={"source_id":sid,"scope":"deadline","priority":"all"}).json()["total"]==1
        # Existing collector/legacy record is never overwritten by a file.
        with db() as conn:
            conn.execute("UPDATE tenders SET ingest_method='collector' WHERE source_id=%s AND external_id='SYN-1'",(sid,))
        revised=list(r);revised[1]="Updated title"
        result=upload(csvfile(revised)).json()
        assert result["report"]["conflicts"]==1 and result["status"]=="failed"
        assert client.get("/api/tenders/ranked",params={"source_id":sid,"priority":"all"}).json()["rows"][0]["title"]==r[1]
        # Xarid now has the independent TenderInfo channel, so a run can
        # be queued, but the manual import still cannot overwrite collector data.
        assert client.post(ep+"/run",json={}).status_code==201
        assert client.post(ep+"/run",json={}).status_code==409
        assert client.put(ep+"/search",json={"enabled":False}).status_code==200
        assert client.post(ep+"/run",json={}).status_code==409
        assert client.get("/api/tenders/ranked",params={"source_id":sid,"priority":"all"}).json()["total"]==0
        assert client.get("/api/tenders/ranked",params={"source_id":sid,"priority":"all","include_disabled":True}).json()["total"]==1
    finally:
        with db() as conn:
            conn.execute("DELETE FROM tender_jobs WHERE source_id=%s",(sid,))
            conn.execute("DELETE FROM tenders WHERE source_id=%s",(sid,))
            conn.execute("UPDATE tender_sources SET search_enabled=%s WHERE id=%s",(src["search_enabled"],sid))


@pytest.mark.parametrize("source,url",[
    ("https://tender.mc.uz","https://shaffofxarid.uz/tender/tenders/123"),
    ("https://cooperation.uz","https://new.cooperation.uz/example/123"),
])
def test_confirmed_successor_urls_are_accepted_for_manual_import_only(source,url):
    from berja.source_registry import APPROVED_SOURCE_URLS
    assert source in APPROVED_SOURCE_URLS and len(APPROVED_SOURCE_URLS)==17
    records,report=parse_file("manual.csv",csvfile(row(url=url)),source)
    assert len(records)==1 and report["invalid"]==0
    for bad in (url.replace("https://","https://evil.test@"),url+"?token=secret",
                "https://unapproved.invalid/lot/1"):
        records,report=parse_file("manual.csv",csvfile(row(url=bad)),source)
        assert not records and report["invalid_reasons"]=={"BAD_SOURCE_URL":1}
