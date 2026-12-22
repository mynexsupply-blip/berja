"""Only the owner's 17 approved Uzbekistan source URLs are in the active scope."""
import os
import re
from pathlib import Path

import pytest
from berja.source_registry import APPROVED_SOURCE_URLS, OFFICIAL_SUCCESSORS
from berja.tender_collection import ADAPTERS

EXPECTED = {
    "https://xarid.uzex.uz", "https://etender.uzex.uz",
    "https://xt-xarid.uz", "https://tender.mc.uz", "https://xarid.mf.uz",
    "https://cooperation.uz", "https://tender-xarid.ebirja.uz/tender",
    "https://ekoplatforma.uz", "https://agro.uzex.uz", "https://farma.xarid.uz",
    "https://uzex.uz", "https://tendex.uz", "https://tenderinfo.uz",
    "https://tanlo.uz", "https://uztender.com", "https://tender.asia",
    "https://projects.worldbank.org",
}


def test_exact_scope_is_consistent():
    assert APPROVED_SOURCE_URLS == EXPECTED
    assert set(OFFICIAL_SUCCESSORS) == {"https://tender.mc.uz", "https://cooperation.uz"}
    assert not set(OFFICIAL_SUCCESSORS.values()) & APPROVED_SOURCE_URLS
    assert ADAPTERS == {"world_bank", "hayot_public", "tenderinfo_public", "etender_public", "tanlo_public", "tenderinfo_xarid", "tenderinfo_ebirja", "shaffof_public"}
    migration = (Path(__file__).resolve().parents[1] / "migrations/015_uzbekistan_only.sql").read_text()
    assert set(re.findall(r"'(https://[^']+)'", migration)) == EXPECTED


@pytest.mark.skipif(os.getenv("BERJA_TEST_DB") != "1", reason="Disposable PostgreSQL required")
def test_scope_registry_and_archived_rows_are_inaccessible(monkeypatch):
    from fastapi.testclient import TestClient
    from psycopg import errors
    from berja.db import db
    from berja.main import app
    from berja.migrate import migrate
    from berja import tender_collection as tc

    migrate()
    monkeypatch.setenv("ADMIN_PASSWORD", "test-scope-uzbekistan-password-1234")
    client = TestClient(app, headers={"X-Berja-Request": "1"})
    client.auth = ("admin", "test-scope-uzbekistan-password-1234")
    sources = client.get("/api/tender-sources").json()
    assert {s["url"] for s in sources} == EXPECTED
    assert all(s["region"] == "UZ" for s in sources)
    assert {s["adapter"] for s in sources if s["adapter"]} == ADAPTERS
    assert not next(s for s in sources if s["url"] == "https://uztender.com")["adapter"]

    # Simulate a legacy excluded source with historical records: keep the
    # data safely but never expose the source or reopen its collection.
    with db() as conn:
        sid = conn.execute("""INSERT INTO tender_sources(name,url,region)
            VALUES('Archived synthetic source','https://archive-scope.invalid','KZ')
            RETURNING id""").fetchone()["id"]
        tid = conn.execute("""INSERT INTO tenders(source_id,external_id,title,url)
            VALUES(%s,'SCOPE-ARCHIVE','Scope archive synthetic lot','https://archive-scope.invalid/1')
            RETURNING id""", (sid,)).fetchone()["id"]
        conn.execute("INSERT INTO tender_jobs(source_id) VALUES(%s)", (sid,))
        assert tc.queue(conn, sid) is None
    try:
        with pytest.raises(errors.CheckViolation):
            with db() as conn:
                conn.execute("UPDATE tender_sources SET region='UZ',in_scope=true WHERE id=%s", (sid,))
        endpoint = f"/api/tender-sources/{sid}"
        for action in ("search", "schedule"):
            assert client.put(endpoint + "/" + action, json={"enabled": True}).status_code == 404
        assert client.post(endpoint + "/run").status_code == 404
        assert client.post(endpoint + "/import", files={"file": ("t.csv", b"ignored")}).status_code == 404
        assert client.post("/api/tenders", json={"source_id": sid, "external_id": "x",
            "title": "x", "url": "https://archive-scope.invalid/x"}).status_code == 404
        assert client.put(f"/api/tenders/{tid}/feedback", json={"decision":"suitable"}).status_code == 404
        assert all(s["id"] != sid for s in client.get("/api/tender-sources").json())
        assert all(j["source_id"] != sid for j in client.get("/api/tender-jobs").json())
        assert client.get("/api/tenders?q=SCOPE-ARCHIVE&include_disabled=true").json() == []
        ranked=client.get(f"/api/tenders/ranked?source_id={sid}&priority=all&include_disabled=true").json()
        assert ranked["total"] == 0 and ranked["rows"] == []
        assert tc.claim() is None
        with db() as conn:
            assert conn.execute("SELECT id FROM tenders WHERE id=%s", (tid,)).fetchone()
    finally:
        with db() as conn:
            conn.execute("DELETE FROM tender_jobs WHERE source_id=%s", (sid,))
            conn.execute("DELETE FROM tenders WHERE source_id=%s", (sid,))
            conn.execute("DELETE FROM tender_sources WHERE id=%s", (sid,))
