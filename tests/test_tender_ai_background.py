from unittest.mock import Mock
import pytest
from pydantic import ValidationError

from berja.tender_ai_background import reserve, fill
from berja.tender_relevance import classify
from berja.main import TenderAIPolicy


@pytest.mark.parametrize("used,limit,allowed", [(0,400,True),(399,400,True),(400,400,False),(500,400,False)])
def test_daily_budget_is_reserved_before_provider_calls(used,limit,allowed):
    conn=Mock();conn.execute.return_value.fetchone.return_value={"attempts":used}
    assert reserve(conn,limit) is allowed
    calls=[c.args[0] for c in conn.execute.call_args_list]
    assert "FOR UPDATE" in calls[1]
    assert all("America/Los_Angeles" in sql for sql in calls)
    if allowed:
        assert "attempts=attempts+1" in calls[-1]
    else:
        assert "DAILY_BUDGET" in calls[-1] and "interval '1 day'" in calls[-1]
        assert not any("attempts=attempts+1" in sql for sql in calls)


def test_background_does_not_grow_an_already_full_queue():
    conn=Mock();conn.execute.return_value.fetchone.return_value={"n":100}
    assert fill(conn)==0 and conn.execute.call_count==1


def test_background_fills_only_available_buffer_and_preserves_attempt_counts():
    conn=Mock()
    count=Mock();count.fetchone.return_value={"n":90}
    recovered=Mock(rowcount=3);inserted=Mock(rowcount=5)
    conn.execute.side_effect=[count,recovered,inserted]
    assert fill(conn)==8
    recovery,insert=conn.execute.call_args_list[1:]
    assert recovery.args[1]==(10,) and insert.args[1]==(7,)
    assert "j.attempts<3" in recovery.args[0] and "attempts=0" not in recovery.args[0]
    assert "v.search_enabled" in insert.args[0]
    assert "NOT EXISTS (SELECT 1 FROM tender_ai_evaluations" in insert.args[0]
    assert "NOT EXISTS (SELECT 1 FROM tender_ai_jobs" in insert.args[0]
    assert "f.decision='unsuitable'" in insert.args[0]
    assert "ON CONFLICT(tender_id) DO NOTHING" in insert.args[0]


def test_ai_relevance_rescues_an_excluded_lot_but_manual_decision_wins():
    rules=[{"rule_type":"exclude","group_name":"test","term":"repair","reason_code":"excluded_repair"}]
    assert classify([],text="repair",search_rules=rules)["priority"]=="no_match"
    out=classify([],text="repair",search_rules=rules,ai_decision="relevant")
    assert out["priority"]=="promising" and out["reason"]=="ai_relevant"
    assert classify([],"unsuitable",ai_decision="relevant")["priority"]=="rejected"
    assert classify([],"suitable",ai_decision="irrelevant")["priority"]=="high"
    assert classify([],ai_decision="irrelevant")["priority"]=="no_match"
    assert classify([{"weight":100,"term":"TEST-ID","kind":"identifier"}],ai_decision="relevant")["priority"]=="high"


def test_daily_budget_configuration_has_safe_defaults_and_bounds():
    config=TenderAIPolicy(instruction="Synthetic policy for tests")
    assert config.auto_scan_enabled is False and config.daily_attempt_limit==400
    for value in (0,501):
        with pytest.raises(ValidationError):
            TenderAIPolicy(instruction="Synthetic policy for tests",daily_attempt_limit=value)


def test_ai_promotion_requires_the_exact_reviewed_input():
    import hashlib,json
    from berja.tender_relevance import current_ai_decision
    payload={"title":"Synthetic pump","description":"TEST-123","buyer":"Buyer","buyer_region":"UZ"}
    digest=hashlib.sha256(json.dumps(payload,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
    row={**payload,"ai_decision":"relevant","ai_input_hash":digest}
    assert current_ai_decision(row)=="relevant"
    assert current_ai_decision({**row,"description":"Different application"}) is None
    assert current_ai_decision({**row,"ai_decision":None}) is None


def test_exhausted_budget_leaves_claimed_job_queued_without_provider_call(monkeypatch):
    from contextlib import contextmanager
    from berja import tender_ai,tender_ai_background
    conn=Mock()
    results=[{"enabled":True,"instruction":"Synthetic policy","daily_attempt_limit":400},
             {"tender_id":17,"priority":0},{"notice_status":"","deadline_on":None}]
    conn.execute.side_effect=lambda *args:Mock(**{"fetchone.return_value":results.pop(0)})
    @contextmanager
    def db():yield conn
    monkeypatch.setattr(tender_ai,"db",db)
    monkeypatch.setattr(tender_ai_background,"reserve",lambda conn,limit:False)
    provider=Mock(side_effect=AssertionError("No API call allowed"))
    monkeypatch.setattr(tender_ai,"evaluate_tender",provider)
    assert tender_ai.process_one() is False
    provider.assert_not_called()
    assert conn.execute.call_count==3
