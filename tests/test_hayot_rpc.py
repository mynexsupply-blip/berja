import json
from copy import deepcopy
from unittest.mock import patch

import pytest
from berja.diagnostics import DiagnosticProblem
from berja.hayot_rpc import ENDPOINT, ROOT, detail, valid_request, decode
from berja.hayot_details import enrich
from berja.webimport import fetch


ROW = {"external_id": "123", "url": "https://xt-xarid.uz/procedure/123/core",
       "description": "Summary", "title": "Synthetic procurement"}


def field(value):
    return {"value": value}


def item(ident, lot=1):
    return {"lot_id": lot, "item_id": ident, "fields": {
        "product": field({"name": "Hydraulic motor"}),
        "spec": field("MODEL-TEST for excavator"),
        "spec_l2": field("MODEL-TEST for excavator"),
        "amount_clone": field("4 pcs"),
        "product_properties": field([{"prop_name": "Model", "val_name": "MODEL-TEST"}])}}


def responder(count=120, status="tech_check_docs"):
    calls=[]
    def call(method, params):
        calls.append((method, params))
        if method == "get_proc":
            return {"proc_id": 123, "status": status, "fields": {
                "anno": field("Spare parts for construction equipment"),
                "company_details": field("PRIVATE BANK DETAILS")}}
        if method == "get_lots":
            return {"proc_id": 123, "lots": [{"id": 1, "fields": {"item_count": field(count)}}]}
        return [item(i+1) for i in range(params["offset"], min(count,params["offset"]+params["limit"]))]
    return call,calls


def test_complete_pagination_and_facts_without_metadata():
    call,calls=responder()
    out,count=detail(ROW,call)
    assert count==120
    assert [p["offset"] for m,p in calls if m=="get_items"]==[0,50,100]
    assert "позиция 120" in out["description"]
    assert "MODEL-TEST" in out["description"] and "4 pcs" in out["description"]
    assert "PRIVATE BANK DETAILS" not in out["description"]
    assert "notice_status" not in out
    assert ROW["description"]=="Summary"
    assert out["detail_checked_at"].tzinfo is not None


@pytest.mark.parametrize("failure", ["wrong_proc", "wrong_lot", "duplicate", "short", "too_many", "missing_name"])
def test_bad_or_incomplete_response_is_not_marked_complete(failure):
    base,_=responder(501 if failure=="too_many" else 120)
    def call(method,params):
        data=base(method,params)
        if failure=="wrong_proc" and method=="get_proc":data["proc_id"]=456
        if method=="get_items":
            if failure=="wrong_lot":data[0]["lot_id"]=2
            if failure=="duplicate" and params["offset"]:data[0]["item_id"]=1
            if failure=="short":data.pop()
            if failure=="missing_name":data[0]["fields"]["product"]=field({})
        return data
    with pytest.raises(DiagnosticProblem):detail(ROW,call)
    assert "detail_checked_at" not in ROW


@pytest.mark.parametrize("status, expected", [("open","published"),("close","closed"),
    ("cancel","cancelled"),("not_realized","failed"),("frozen",None)])
def test_observed_status_codes_only(status,expected):
    out,_=detail(ROW,responder(1,status)[0])
    assert out.get("notice_status")==expected


def test_rpc_guard_rejects_mutations_bad_types_and_wrong_host_before_network():
    body={"id":1,"jsonrpc":"2.0","method":"get_items",
          "params":{"proc_id":123,"lot_id":1,"limit":50,"offset":0}}
    assert valid_request(body)
    bad=[]
    for method in ("delete_proc", "set_field", "get_participants"):
        b=deepcopy(body);b["method"]=method;bad.append((ENDPOINT,b))
    for key,val in (("limit",102),("offset",-1),("lot_id",True),("proc_id",0)):
        b=deepcopy(body);b["params"][key]=val;bad.append((ENDPOINT,b))
    bad.append(("https://example.test/urpc",body))
    with patch("berja.webimport.public_ips",side_effect=AssertionError("network forbidden")):
        for url,b in bad:
            with pytest.raises(DiagnosticProblem):fetch(url,("application/json",),json_body=b)


def test_enrichment_uses_verified_rpc_and_preserves_summary_on_failure():
    call,calls=responder(120)
    def post(url,types,body):
        assert url==ENDPOINT and valid_request(body)
        return json.dumps({"result":call(body["method"],body["params"])}).encode()
    def read(url,types):
        assert url==ROOT+"/robots.txt"
        return b"User-agent: *\nAllow: /"
    row=deepcopy(ROW);report={}
    with patch("berja.public_procurement.time.sleep"):
        enrich([row],report,score=lambda r:1,previous={},reader=read,
               poster=post,check_active=lambda:None,remaining=lambda:150)
    assert report["hayot_details_fetched"]==1 and report["hayot_items_fetched"]==120
    assert "позиция 120" in row["description"]
    # A late page failure cannot persist the earlier pages as full details.
    def fail(url,types,body):
        if body["method"]=="get_items" and body["params"]["offset"]==100:
            raise DiagnosticProblem("timeout",code="TIMEOUT")
        return post(url,types,body)
    row=deepcopy(ROW);report={}
    with patch("berja.public_procurement.time.sleep"):
        enrich([row],report,score=lambda r:1,previous={},reader=read,
               poster=fail,check_active=lambda:None,remaining=lambda:150)
    assert row==ROW and report["hayot_details_fetched"]==0 and report["partial"]


def test_rpc_errors_are_safe_and_not_source_text():
    for raw in (b"not json",b'{"error":{"message":"PRIVATE"}}',b'[]'):
        with pytest.raises(DiagnosticProblem) as exc:decode(raw)
        assert "PRIVATE" not in str(exc.value)


@pytest.mark.parametrize("code,status", [("HTTP_429",429),("HTTP_403",403),("TIME_LIMIT",None)])
def test_stop_conditions_do_not_attempt_other_candidates(code,status):
    attempts=[]
    def read(url,types):return b"User-agent: *\nAllow: /"
    def post(url,types,body):
        attempts.append(body)
        raise DiagnosticProblem("stop",code=code,http_status=status)
    report={}
    with patch("berja.public_procurement.time.sleep"):
        enrich([deepcopy(ROW),{**ROW,"external_id":"456","url":ROW["url"].replace("123","456")}],
               report,score=lambda r:1,previous={},reader=read,poster=post,
               check_active=lambda:None,remaining=lambda:150)
    assert len(attempts)==1 and report["hayot_details_fetched"]==0


def test_cancellation_propagates_before_result_is_mutated():
    row=deepcopy(ROW)
    def cancelled():raise DiagnosticProblem("cancelled",code="SEARCH_DISABLED")
    with pytest.raises(DiagnosticProblem) as exc:
        enrich([row],{},score=lambda r:1,previous={},reader=lambda *a:None,
               check_active=cancelled,remaining=lambda:150)
    assert exc.value.code=="SEARCH_DISABLED" and row==ROW


def test_summary_refresh_does_not_erase_saved_positions():
    from datetime import datetime, timezone
    from berja.tender_collection import persist, new_report
    from collections import defaultdict
    checked=datetime.now(timezone.utc)
    existing=defaultdict(str,{"id":1,"external_id":"123","title":"Old title",
        "description":"Full saved MODEL-TEST positions", "ingest_method":"collector",
        "detail_checked_at":checked,"origin_checked_at":None,
        "published_on":None,"deadline_on":None})
    class Result:
        def __init__(self,value):self.value=value
        def fetchone(self):return self.value
    class Connection:
        updates=[]
        def execute(self,sql,params=None):
            if sql.startswith("SELECT enabled"):return Result(None)
            if sql.startswith("SELECT * FROM tenders"):return Result(existing)
            self.updates.append((sql,params));return Result(None)
    conn=Connection();report=new_report()
    persist(conn,1,[{**ROW,"track":True,"_summary_only":True}],report)
    assert report["updated"]==1
    # title and description are the first two columns in the actual UPDATE.
    assert conn.updates[0][1][1]==existing["description"]
    assert conn.updates[0][1][-2]==checked


@pytest.mark.parametrize("count,offsets", [(4,[0]),(100,[0,50,100]),(120,[0,50,100])])
def test_null_count_reads_until_short_or_empty_page(count,offsets):
    base,calls=responder(count)
    def call(method,params):
        data=base(method,params)
        if method=="get_lots":
            data["lots"][0]["fields"]["item_count"]["value"]=None
            data["lots"][0]["fields"]["title"]=field(None)
        return data
    out,received=detail(ROW,call)
    assert received==count and "detail_checked_at" in out
    assert [p["offset"] for m,p in calls if m=="get_items"]==offsets


@pytest.mark.parametrize("failure", ["empty","duplicate","limit","bad_count"])
def test_unknown_count_does_not_hide_empty_repeated_or_unbounded_results(failure):
    base,_=responder(500 if failure=="limit" else 100)
    def call(method,params):
        data=base(method,params)
        if method=="get_lots":
            fields=data["lots"][0]["fields"]
            fields["item_count"]=field("100" if failure=="bad_count" else None)
        if method=="get_items":
            if failure=="empty":return []
            if failure=="duplicate" and params["offset"]:data[0]["item_id"]=1
        return data
    with pytest.raises(DiagnosticProblem):detail(ROW,call)
    assert ROW["description"]=="Summary" and "detail_checked_at" not in ROW


def test_empty_lot_fields_use_unknown_count_pagination():
    base,calls=responder(120)
    def call(method,params):
        data=base(method,params)
        if method=="get_lots":data["lots"][0]["fields"]={}
        return data
    out,count=detail(ROW,call)
    assert count==120 and "позиция 120" in out["description"]
    assert [p["offset"] for m,p in calls if m=="get_items"]==[0,50,100]


@pytest.mark.parametrize("fields", [None,[],{"item_count":{}},{"item_count":None},
                                    {"item_count":{"value":True}}])
def test_malformed_present_fields_remain_errors(fields):
    base,_=responder(1)
    def call(method,params):
        data=base(method,params)
        if method=="get_lots":data["lots"][0]["fields"]=fields
        return data
    with pytest.raises(DiagnosticProblem):detail(ROW,call)


@pytest.mark.parametrize("spec_length,oversize", [(300,False),(2000,True)])
def test_long_item_lists_are_saved_in_full_with_a_bounded_upper_limit(spec_length,oversize):
    from berja.hayot_rpc import MAX_TEXT
    base,_=responder(120)
    def call(method,params):
        data=base(method,params)
        if method=="get_items":
            for r in data:
                r["fields"]["spec"]=field("S"*spec_length)
                r["fields"].pop("spec_l2")
        return data
    if oversize:
        with pytest.raises(DiagnosticProblem) as exc:detail(ROW,call)
        assert exc.value.code=="HAYOT_TEXT_LIMIT"
        assert "detail_checked_at" not in ROW
    else:
        out,count=detail(ROW,call)
        assert count==120 and 20000<len(out["description"])<=MAX_TEXT
        assert "позиция 120" in out["description"]
        assert out["description"].count("S"*spec_length)==120


@pytest.mark.parametrize("count", [0,1,100,120])
def test_lot_stub_without_fields_reads_items_with_existing_safety_checks(count):
    base,calls=responder(count)
    def call(method,params):
        if method=="get_lots":
            return {"proc_id":123,"lots":[{"opts":{},"id":1}]}
        return base(method,params)
    if count==0:
        with pytest.raises(DiagnosticProblem) as exc:detail(ROW,call)
        assert exc.value.code=="HAYOT_ITEMS_EMPTY"
    else:
        out,received=detail(ROW,call)
        assert received==count and f"позиция {count}:" in out["description"]
        assert "detail_checked_at" in out
    assert [p["offset"] for m,p in calls if m=="get_items"]==list(range(0,count+1,50))
