from contextlib import contextmanager
from datetime import date, timedelta
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from berja import main, tender_ai, tender_relevance


@pytest.fixture
def batch_client(monkeypatch):
    monkeypatch.setenv("ADMIN_PASSWORD","batch-test-password-1234567890")
    client=TestClient(main.app,headers={"X-Berja-Request":"1"})
    client.auth=("admin","batch-test-password-1234567890")
    return client


def setup_batch(monkeypatch, *, enabled=True, eligible=(1,2,3), outcomes=None):
    conn=Mock()
    def execute(sql,params=None):
        result=Mock()
        if "SELECT enabled" in sql:result.fetchone.return_value={"enabled":enabled}
        elif "SELECT t.id" in sql:
            result.fetchone.return_value={"id":params[0]} if params[0] in eligible else None
        else:raise AssertionError(sql)
        return result
    conn.execute.side_effect=execute
    @contextmanager
    def db():yield conn
    monkeypatch.setattr(main,"db",db)
    rank=Mock(return_value={"ids":[1,2,3],"total":214})
    monkeypatch.setattr(tender_relevance,"ranked_tenders",rank)
    queue=Mock(side_effect=outcomes or [True,False,True])
    monkeypatch.setattr(tender_ai,"queue",queue)
    audit=Mock();monkeypatch.setattr(main,"audit",audit)
    return conn,rank,queue,audit


def test_batch_reuses_all_filters_and_only_enqueues_once(batch_client,monkeypatch):
    conn,rank,queue,audit=setup_batch(monkeypatch)
    response=batch_client.post("/api/tenders/ai-evaluate-batch",json={
        "source_id":7,"scope":"deadline","priority":"no_match","category":"Hydraulics",
        "q":"synthetic","include_disabled":False,"sort":"newest","limit":500})
    assert response.status_code==202,response.text
    assert response.json()=={"queued":2,"matched":214,"selected":3,"skipped":1,"limit":500}
    args=rank.call_args.kwargs
    assert args==dict(offset=0,ai="unrated",read_only=False,ids_only=True,page_size=500,
        source_id=7,scope="deadline",priority="no_match",category="Hydraulics",q="synthetic",
        include_disabled=False,sort="newest")
    assert [c.args[1] for c in queue.call_args_list]==[1,2,3]
    for call in conn.execute.call_args_list[1:]:
        sql,params=call.args
        assert "v.search_enabled" in sql and "NOT EXISTS" in sql and "FOR UPDATE OF t" in sql
        assert params[1:]==(False,7,7)
    assert audit.call_count==1


def test_disabled_policy_does_not_queue(batch_client,monkeypatch):
    _,_,queue,_=setup_batch(monkeypatch,enabled=False)
    assert batch_client.post("/api/tenders/ai-evaluate-batch",json={}).status_code==409
    queue.assert_not_called()


def test_recheck_omits_unavailable_or_already_evaluated_ids(batch_client,monkeypatch):
    _,_,queue,_=setup_batch(monkeypatch,eligible=(2,),outcomes=[True])
    result=batch_client.post("/api/tenders/ai-evaluate-batch",json={}).json()
    assert result["queued"]==1 and result["skipped"]==2
    assert queue.call_args.args[1]==2 and queue.call_count==1


@pytest.mark.parametrize("body", [{"limit":501},{"limit":0},{"source_id":0},
    {"priority":"invalid"},{"scope":"closed"},{"ids":[1,2]},{"q":"x"*201}])
def test_batch_limits_validated_before_db(batch_client,monkeypatch,body):
    db=Mock(side_effect=AssertionError("DB forbidden"));monkeypatch.setattr(main,"db",db)
    assert batch_client.post("/api/tenders/ai-evaluate-batch",json=body).status_code==422
    db.assert_not_called()


def test_authentication_and_request_header_required(batch_client,monkeypatch):
    db=Mock(side_effect=AssertionError("DB forbidden"));monkeypatch.setattr(main,"db",db)
    assert TestClient(main.app).post("/api/tenders/ai-evaluate-batch",json={}).status_code==401
    client=TestClient(main.app);client.auth=batch_client.auth
    assert client.post("/api/tenders/ai-evaluate-batch",json={}).status_code==403
    db.assert_not_called()


@pytest.mark.parametrize("status,deadline", [("closed",None),("cancelled",None),
    ("published",date.today()-timedelta(days=2))])
def test_queue_never_enqueues_terminal_or_expired_lots(status,deadline):
    conn=Mock();conn.execute.return_value.fetchone.return_value={"notice_status":status,"deadline_on":deadline}
    assert tender_ai.queue(conn,1) is False
    assert conn.execute.call_count==1


@pytest.mark.parametrize("rowcount,expected", [(0,False),(1,True)])
def test_queue_reports_insert_or_pending_conflict(rowcount,expected):
    conn=Mock();result=Mock();result.fetchone.return_value={"notice_status":"","deadline_on":None}
    result.rowcount=rowcount;conn.execute.return_value=result
    assert tender_ai.queue(conn,1) is expected
    assert "NOT IN ('queued','processing')" in conn.execute.call_args.args[0]


@pytest.mark.parametrize("size,read_only,count", [(100,True,100),(500,False,214)])
def test_ranking_selects_ids_across_pages_without_loading_all_details(monkeypatch,size,read_only,count):
    monkeypatch.setattr(tender_relevance,"vocabulary",lambda conn:[])
    monkeypatch.setattr(tender_relevance,"load_search_rules",lambda conn:[])
    records=[{"id":i,"title":"Synthetic office supplies","description":"Paper",
        "decision":None,"note":None,"feedback_at":None,"deadline_on":None}
        for i in range(1,215)]
    class Cursor:
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def execute(self,sql,params):
            assert "tender_ai_evaluations" in sql and params[-1]=="unrated"
        def __iter__(self):return iter(records)
    conn=Mock();conn.cursor.return_value=Cursor();conn.execute.return_value.fetchall.return_value=[]
    result=tender_relevance.ranked_tenders(conn,offset=0,scope="all",q="",include_disabled=False,
        source_id=7,priority="no_match",category="",sort="newest",ai="unrated",
        ids_only=True,page_size=size,read_only=read_only)
    assert result=={"ids":list(range(1,count+1)),"total":214}
    assert conn.execute.call_args_list[0].args[0].endswith("READ ONLY" if read_only else "READ WRITE")
    assert not any("SELECT t.*" in c.args[0] for c in conn.execute.call_args_list)
