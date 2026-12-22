import json
import os
import pytest
from pydantic import ValidationError
from berja.knowledge import Pack, merge_entry, canonical
from berja.search_dictionary import Matcher,match

def entry(**kwargs):
    return {"kind":"part","brand":"Demo","key":"12345678","name":"Hydraulic pump",
            "category":"Запасные части и комплектующие","aliases":[],
            "evidence":[{"document":"synthetic.xlsx","locator":"Sheet1: row 2"}],**kwargs}

def test_pack_validation():
    doc={"version":1,"entries":[entry()]}
    pack=Pack.model_validate_json(json.dumps(doc))
    assert pack.entries[0].key=="12345678"
    for change in ({"price":1},{"evidence":[]},{"website":"http://example.com"},{"key":"x"},{"category":"fake"}):
        with pytest.raises(ValidationError):
            Pack.model_validate({"version":1,"entries":[entry(**change)]})
    assert canonical(" Ab‐123 ")=="ab‐123"

def test_numeric_context_and_boundaries():
    terms=[{"kind":"knowledge_part","term":"12345678","brand":"Demo","weight":90},
           {"kind":"knowledge_part","term":"X-1234","brand":"Demo","weight":90},
           {"kind":"knowledge_brand","term":"CAT","weight":35},{"kind":"knowledge_term","term":"挖掘机","weight":55}]
    m=Matcher(terms)
    assert m.match("total 12345678")[0]["weight"]==40
    assert m.match("purchase spare parts 12345678")[0]["weight"]==90
    assert m.match("Demo 12345678")[0]["weight"]==90
    assert m.match("X1234")[0]["weight"]==90
    assert m.match("extra X12345")==[]
    assert m.match("catalog") == []
    assert m.match("供应挖掘机")[0]["weight"]==55

@pytest.mark.skipif(os.getenv("BERJA_TEST_DB")!="1",reason="Disposable PostgreSQL required")
def test_private_import_api(monkeypatch):
    from fastapi.testclient import TestClient
    from berja.main import app
    from berja.migrate import migrate
    from berja.db import db
    from berja.search_dictionary import vocabulary
    migrate();migrate()
    password="test-password-for-knowledge-only-12345"
    monkeypatch.setenv("ADMIN_USER","admin")
    monkeypatch.setenv("ADMIN_PASSWORD",password)
    client=TestClient(app,headers={"X-Berja-Request":"1"});client.auth=("admin",password)
    assert TestClient(app).get("/api/knowledge").status_code==401
    def send(entries):
        return client.post("/api/knowledge/import",files={"file":("pack.json",json.dumps({"version":1,"entries":entries}),"application/json")})
    with db() as conn:
        before=conn.execute("SELECT (SELECT count(*) FROM products) AS products,(SELECT count(*) FROM supplier_offers) AS offers,(SELECT count(*) FROM product_identifiers) AS identifiers").fetchone()
    try:
        a=entry()
        b=entry(name="Pump alternate",evidence=[{"document":"synthetic2.pdf","locator":"page 2"}])
        r=send([a,b]);assert r.status_code==200,r.text
        assert r.json()=={"received":2,"unique":1,"inserted":1,"updated":0,"unchanged":0}
        r=send([a,b]);assert r.json()["unchanged"]==1
        data=client.get("/api/knowledge?q=12345678").json();assert data["total"]==1
        row=data["rows"][0]
        assert row["aliases"]==["Pump alternate"] and len(row["evidence"])==2
        assert client.get("/api/search-dictionary?q=12345678").json()["total"]>=1
        hits=client.post("/api/search-dictionary/preview",json={"text":"Spare parts 12345678"}).json()
        assert hits["score"]==90
        assert client.put(f"/api/knowledge/{row['id']}/enabled",json={"enabled":False}).status_code==200
        assert not client.post("/api/search-dictionary/preview",json={"text":"Spare parts 12345678"}).json()["score"]==90
        assert send([a]).json()["unchanged"]==1
        assert not client.get("/api/knowledge?q=12345678").json()["rows"][0]["enabled"]
        assert send([entry(price=1)]).status_code==422
        with db() as conn:
            assert conn.execute("SELECT (SELECT count(*) FROM products) AS products,(SELECT count(*) FROM supplier_offers) AS offers,(SELECT count(*) FROM product_identifiers) AS identifiers").fetchone()==before
    finally:
        with db() as conn:conn.execute("DELETE FROM knowledge_entries WHERE brand='Demo' AND code='12345678'")
