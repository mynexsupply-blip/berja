from contextlib import contextmanager
from datetime import datetime, timezone
from unittest.mock import Mock

import pytest
from berja import tender_ai
from berja.gemini import GeminiProblem
from berja.tender_ai_limits import quota_delay, safe_details


@pytest.mark.parametrize("retry,expected", [(None,900),(0,60),(12,60),(125,125),(999999,86400)])
def test_retry_hints_have_a_floor_and_ceiling(retry,expected):
    exc=GeminiProblem("quota",code="RESOURCE_EXHAUSTED",retry_after=retry)
    assert quota_delay(exc)[0]==expected


def test_daily_quota_waits_until_pacific_reset_and_zero_limit_does_not_spin():
    exc=GeminiProblem("quota",details={"quotaId":"RequestsPerDayPerProject"},retry_after=5)
    seconds,_=quota_delay(exc,datetime(2027,1,1,7,59,tzinfo=timezone.utc))
    assert seconds==120
    exc=GeminiProblem("quota",details={"quotaValue":"0"},retry_after=5)
    assert quota_delay(exc)[0]==3600


def test_provider_details_do_not_store_arbitrary_messages_or_secrets():
    assert safe_details({"message":"PRIVATE","key":"PRIVATE","quotaId":"bad key=PRIVATE",
                         "quotaValue":True,"quotaMetric":"safe.metric"})=={"quotaMetric":"safe.metric"}


def test_paused_policy_returns_without_claiming_or_calling_provider(monkeypatch):
    conn=Mock();conn.execute.return_value.fetchone.return_value=None
    @contextmanager
    def db():yield conn
    monkeypatch.setattr(tender_ai,"db",db)
    generate=Mock(side_effect=AssertionError("No API allowed"))
    monkeypatch.setattr(tender_ai,"evaluate_tender",generate)
    assert tender_ai.process_one() is False
    assert conn.execute.call_count==1
    assert "pause_until<=now()" in conn.execute.call_args.args[0]
    assert "FOR UPDATE SKIP LOCKED" in conn.execute.call_args.args[0]
    generate.assert_not_called()


def test_quota_failure_pauses_the_whole_queue_and_preserves_other_jobs(monkeypatch):
    from berja import tender_relevance
    conn=Mock()
    def execute(sql,params=None):
        result=Mock();value=None
        if "SELECT enabled,instruction" in sql:value={"enabled":True,"instruction":"Synthetic policy"}
        elif "SELECT tender_id" in sql:value={"tender_id":17}
        elif "SELECT attempts FROM tender_ai_daily_usage" in sql:value={"attempts":0}
        elif "SELECT id,title" in sql:value={"id":17,"title":"Synthetic pump","description":"Model TEST",
            "buyer":"","buyer_region":"","notice_status":"","deadline_on":None}
        result.fetchone.return_value=value
        return result
    conn.execute.side_effect=execute
    @contextmanager
    def db():yield conn
    monkeypatch.setattr(tender_ai,"db",db)
    monkeypatch.setattr(tender_ai,"load",lambda:{"model":"test-model"})
    monkeypatch.setattr(tender_relevance,"load_search_rules",lambda c:[])
    exc=GeminiProblem("quota",code="RESOURCE_EXHAUSTED",retry_after=125,details={"quotaValue":"10"})
    generate=Mock(side_effect=exc);monkeypatch.setattr(tender_ai,"evaluate_tender",generate)
    assert tender_ai.process_one() is True and generate.call_count==1
    updates=[(c.args[0],c.args[1] if len(c.args)>1 else None) for c in conn.execute.call_args_list if c.args[0].startswith("UPDATE")]
    pause=next((s,p) for s,p in updates if "GREATEST" in s)
    assert pause[1][0]==125
    job=updates[-1]
    assert job[1]==(3,3,17) and "THEN 'queued' ELSE 'failed'" in job[0]
    assert "WHERE tender_id=%s" in job[0]
    assert not any("INSERT INTO tender_ai_evaluations" in c.args[0] for c in conn.execute.call_args_list)
