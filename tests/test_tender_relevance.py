from datetime import date, timedelta
import os
import pytest

from berja.search_dictionary import Matcher
from berja.tender_relevance import classify, GENERIC_CATEGORY

TERMS=[
    {"kind":"identifier","term":"A-775533","weight":100,"category":"Запасные части и комплектующие","brand":"Synthetic"},
    {"kind":"knowledge_part","term":"12345678","weight":90,"category":"Запасные части и комплектующие","brand":"Synthetic"},
    {"kind":"brand","term":"Synthetic","weight":35,"category":"Строительная спецтехника"},
    {"kind":"category","term":"spare parts","weight":55,"category":"Запасные части и комплектующие"},
    {"kind":"category","term":"air compressor","weight":55,"category":"Компрессорное оборудование"},
]

@pytest.mark.parametrize("text,priority,score", [
    ("Supply spare parts A775533", "high", 100),
    ("Supply spare parts 12345678", "high", 90),
    ("Supply spare parts price 12345678 UZS", "review", 55),
    ("Supply air compressor", "promising", 55),
    ("Supply spare parts", "review", 55),
    ("Synthetic advertising services", "review", 35),
    ("Supply A7755339", "no_match", 0),
    ("Supply fuel for schools", "no_match", 0),
])
def test_classifier(text,priority,score):
    outcome=classify(Matcher(TERMS).match(text))
    assert outcome["priority"]==priority and outcome["score"]==score

def test_feedback_and_evidence_dedup():
    hits=Matcher(TERMS+[TERMS[0]]).match("Supply spare parts A-775533")
    result=classify(hits,"unsuitable")
    assert result["priority"]=="rejected" and result["score"]==100
    assert len([h for h in result["hits"] if h["term"]=="A-775533"])==1
    assert classify([],"suitable")["priority"]=="high"
    assert classify([],"suitable")["score"]==0
    assert classify([])["reason"]=="no_match"

@pytest.mark.skipif(os.getenv("BERJA_TEST_DB")!="1",reason="Disposable DB required")
def test_full_population_rank_filter_and_feedback(monkeypatch):
    from fastapi.testclient import TestClient
    from berja.main import app
    from berja.db import db
    from berja.migrate import migrate
    from berja.tender_collection import today_uz
    migrate()
    monkeypatch.setenv("ADMIN_PASSWORD","rank-test-only-password-123456789")
    client=TestClient(app,headers={"X-Berja-Request":"1"})
    client.auth=("admin","rank-test-only-password-123456789")
    today=today_uz()
    with db() as conn:
        src=conn.execute("SELECT id,search_enabled FROM tender_sources WHERE url='https://tanlo.uz'").fetchone()
        source=src["id"]
        conn.execute("UPDATE tender_sources SET search_enabled=true WHERE id=%s",(source,))
        cat=conn.execute("INSERT INTO categories(name) VALUES('Synthetic Ranking Category') RETURNING id").fetchone()["id"]
        pid=conn.execute("INSERT INTO products(name,category_id) VALUES('Synthetic pump QQQ',%s) RETURNING id",(cat,)).fetchone()["id"]
        conn.execute("""INSERT INTO product_identifiers(product_id,kind,raw_value,normalized_value,verified)
             VALUES(%s,'MPN','ZZ-RANK-777','zzrank777',true)""",(pid,))
        # The older exact match is NOT in the 100 chronologically newest rows.
        for i in range(110):
            conn.execute("""INSERT INTO tenders(source_id,external_id,title,url,published_on,deadline_on,notice_status)
                VALUES(%s,%s,%s,'https://example.org/notice',%s,%s,'Published')""",
                (source,f"N{i}",f"Stationery tender {i}",today,today+timedelta(days=8)))
        exact=conn.execute("""INSERT INTO tenders(source_id,external_id,title,description,url,published_on,deadline_on,notice_status)
             VALUES(%s,'EXACT','Technical tender','Spare parts ZZ-RANK-777','https://example.org/notice',%s,%s,'Published') RETURNING id""",
             (source,today-timedelta(days=3),today+timedelta(days=10))).fetchone()["id"]
        promising=conn.execute("""INSERT INTO tenders(source_id,external_id,title,url,published_on,deadline_on,notice_status)
            VALUES(%s,'PROMISE','Supply air compressor','https://example.org/notice',%s,%s,'Published') RETURNING id""",
            (source,today,today+timedelta(days=5))).fetchone()["id"]
        broad=conn.execute("""INSERT INTO tenders(source_id,external_id,title,url,published_on,deadline_on,notice_status)
            VALUES(%s,'BROAD','Spare parts','https://example.org/notice',%s,%s,'Published') RETURNING id""",
            (source,today,today+timedelta(days=5))).fetchone()["id"]
    def ranked(**params):
        r=client.get("/api/tenders/ranked",params={"source_id":source,**params})
        assert r.status_code==200,r.text
        return r.json()
    def mark(tid,decision):
        r=client.put(f"/api/tenders/{tid}/feedback",json={"decision":decision})
        assert r.status_code==200,r.text
    try:
        assert TestClient(app).get("/api/tenders/ranked").status_code==401
        data=ranked(priority="all")
        assert data["scanned"]==113 and data["total"]==113
        assert data["counts"]=={"high":1,"promising":1,"review":1,"no_match":110,"rejected":0}
        assert [r["id"] for r in data["rows"][:3]]==[exact,promising,broad]
        assert data["rows"][0]["score"]==100
        page2=ranked(priority="all",offset=100)
        assert len(page2["rows"])==13
        assert not ({r["id"] for r in data["rows"]}&{r["id"] for r in page2["rows"]})
        assert ranked()["total"]==3
        assert ranked(priority="high",q="ZZ-RANK-777")["rows"][0]["id"]==exact
        assert ranked(category="Synthetic Ranking Category")["total"]==1
        assert ranked(sort="deadline")["rows"][0]["id"]!=exact
        mark(exact,"unsuitable")
        assert ranked()["total"]==2
        rejected=ranked(priority="rejected")
        assert rejected["rows"][0]["id"]==exact and rejected["rows"][0]["score"]==100
        mark(exact,"clear")
        assert ranked(priority="high")["rows"][0]["id"]==exact
        nomatch=ranked(priority="no_match")["rows"][0]["id"]
        mark(nomatch,"suitable")
        assert ranked(priority="liked")["rows"][0]["id"]==nomatch
        assert ranked(priority="liked")["rows"][0]["score"]==0
        # Feedback doesn't alter stored tenders; changed dictionary is effective immediately.
        with db() as conn:
            conn.execute("UPDATE categories SET enabled=false WHERE id=%s",(cat,))
        assert all(r["id"]!=exact for r in ranked(priority="high")["rows"])
        assert next(r for r in ranked(q="Technical tender",priority="all")["rows"] if r["id"]==exact)["score"]==55
        # Source switch affects list, not feedback or archive.
        assert client.put(f"/api/tender-sources/{source}/search",json={"enabled":False}).status_code==200
        assert ranked(priority="all")["total"]==0
        assert ranked(priority="all",include_disabled=True)["total"]==113
    finally:
        with db() as conn:
            conn.execute("DELETE FROM tenders WHERE source_id=%s",(source,))
            conn.execute("UPDATE tender_sources SET search_enabled=%s WHERE id=%s",(src["search_enabled"],source))
            conn.execute("DELETE FROM product_identifiers WHERE product_id=%s",(pid,))
            conn.execute("DELETE FROM products WHERE id=%s",(pid,))
            conn.execute("DELETE FROM categories WHERE id=%s",(cat,))

def test_multilingual_variants_and_separated_code():
    # Vocabulary is editable DB data now, not the removed module constants.
    # Supply a small multilingual vocabulary to test matching independently.
    terms=[{"kind":"category","term":v,"weight":55,"category":"Synthetic equipment"}
           for v in ("карьерных самосвалов","винтовых компрессоров","DTH burgʻilash qurilmasi")]
    terms += [{"kind":"category_generic","term":v,"weight":45,"category":GENERIC_CATEGORY}
              for v in ("эҳтиёт қисмлари","compressor")]
    terms += [{"kind":"knowledge_model","term":"SAC2200","weight":80,"brand":"Synthetic"}]
    m=Matcher(terms)
    assert classify(m.match("Поставка карьерных самосвалов"))["priority"]=="promising"
    assert classify(m.match("Закупка винтовых компрессоров"))["priority"]=="promising"
    assert classify(m.match("DTH burgʻilash qurilmasi"))["priority"]=="promising"
    assert classify(m.match("эҳтиёт қисмлари"))["priority"]=="review"
    assert classify(m.match("SAC 2200"))["score"]==80
    assert classify(m.match("SAC 22001"))["score"]==0
    assert classify(m.match("refrigerator compressor"))["priority"]=="review"

