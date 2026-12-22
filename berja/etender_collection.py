"""Public UZEX Etender lists and bounded procurement-detail requests.

Verified against the anonymous listing/detail requests of the public website.
No credentials, browser fingerprint impersonation or validation-header reproduction.
"""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import json
import re
from bs4 import BeautifulSoup

from berja.diagnostics import DiagnosticProblem, event
from berja.public_procurement import PublicReader
from berja.tender_collection import clean, invalid, problem
from berja.webimport import fetch

ROOT="https://apietender.uzex.uz"
LIST=ROOT+"/api/common/TradeList"
DETAIL=ROOT+"/api/common/GetTrade/"
SITE="https://etender.uzex.uz/lot/"
TYPES={"tender":(2,"Тендер"),"selection":(1,"Отбор наилучших предложений")}
PAGE_SIZE=20
MAX_PAGES=40
MAX_DETAILS=12
JSON_TYPES=("application/json",)
STOP_HTTP={401,403,429,503}
BAD_PAGE="ETENDER_PAGINATION"


def decode(raw):
    try:
        return json.loads(raw,parse_float=Decimal)
    except (ValueError,UnicodeError,TypeError):
        raise problem("ETENDER_FORMAT","Etender вернул некорректный JSON.") from None


def ident(value):
    if type(value) is int and value>0:
        value=str(value)
    return value if isinstance(value,str) and re.fullmatch(r"[0-9]{1,25}",value) and int(value)>0 else ""


def local_date(value):
    """The response contains local calendar values, without an explicit TZ."""
    if not isinstance(value,str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?",value):
        return None,""
    try:
        dt=datetime.fromisoformat(value)
        return dt.date(),dt.strftime("%H:%M")
    except ValueError:
        return None,""


def amount(value,currency):
    if isinstance(value,bool) or not isinstance(value,(int,Decimal,str)):
        return "",""
    if not isinstance(currency,str) or not re.fullmatch("[A-Z]{3}",currency):
        return "",""
    try:
        n=Decimal(value)
        if not n.is_finite() or n<0 or n>Decimal("1e20") or n.as_tuple().exponent < -6:
            return "",""
        text=format(n,"f")
        return (text.rstrip("0").rstrip(".") if "." in text else text),currency
    except (ValueError,InvalidOperation,OverflowError):
        return "",""


def plain(value,limit):
    if not isinstance(value,str):
        return ""
    # Strip markup and only retain a bounded textual field. No attachments,
    # contacts, tax IDs, addresses or application/participant information.
    return clean(BeautifulSoup(value[:40000],"html.parser").get_text(" ",strip=True),limit)


def parse_page(raw,section,first,report,expected=None):
    data=decode(raw)
    type_id,label=TYPES[section]
    if not isinstance(data,list) or len(data)>PAGE_SIZE:
        raise problem("ETENDER_FORMAT","Неожиданный формат списка Etender.")
    if not data:
        if first==1 and expected is None:
            return 0,0,[]
        raise problem(BAD_PAGE,"Etender вернул пустую промежуточную страницу.")
    total=data[0].get("total_count") if isinstance(data[0],dict) else None
    if type(total) is not int or total<first+len(data)-1 or expected is not None and total!=expected:
        raise problem(BAD_PAGE,"Количество лотов изменилось или пагинация некорректна.")
    if len(data)!=min(PAGE_SIZE,total-first+1):
        raise problem(BAD_PAGE,"Размер страницы Etender не совпал с заявленным количеством.")
    # Validate positions and type before accepting any part of the page.
    for index,row in enumerate(data,first):
        if not isinstance(row,dict) or type(row.get("rn")) is not int or row["rn"]!=index or row.get("total_count")!=total or type(row.get("type_id")) is not int or row["type_id"]!=type_id:
            raise problem(BAD_PAGE,"Порядок, количество или вид процедур Etender изменились.")
    rows=[]
    for record in data:
        report["received"]+=1
        public_id,internal_id=ident(record.get("display_no")),ident(record.get("id"))
        title=clean(record.get("name"),1000)
        if not public_id or not internal_id or not title:
            invalid(report,"NO_ID" if not public_id or not internal_id else "NO_TITLE")
            continue
        published,_=local_date(record.get("start_date"))
        deadline,deadline_time=local_date(record.get("end_date"))
        if not deadline:
            report["missing_deadline"]=report.get("missing_deadline",0)+1
        if published and deadline and deadline<published:
            invalid(report,"BAD_DATE_ORDER");continue
        budget,currency=amount(record.get("cost"),record.get("currency_codeabc"))
        rows.append(dict(external_id=public_id,reference_no=public_id,title=title,url=SITE+internal_id,
                         buyer=clean(record.get("seller_name"),500),
                         budget_amount=budget,budget_currency=currency,
                         notice_type="UZEX — "+label,notice_status="",published_on=published,
                         deadline_on=deadline,deadline_local_time=deadline_time,track=True,
                         _internal=internal_id,_category=clean(record.get("category_name"),250)))
        region=clean(record.get("region_name"),200)
        if region:rows[-1]["buyer_region"]=region
    return total,len(data),rows


def parse_detail(raw,row):
    d=decode(raw)
    if not isinstance(d,dict) or ident(d.get("id"))!=row["_internal"] or ident(d.get("display_no"))!=row["external_id"]:
        raise problem("ETENDER_DETAIL_MISMATCH","ID или номер подробной карточки Etender не совпал со списком.")
    published,_=local_date(d.get("start_date"))
    deadline,deadline_time=local_date(d.get("end_date"))
    if published and deadline and deadline<published:
        raise problem("BAD_DATE_ORDER","Некорректные даты в подробной карточке Etender.")
    portions=[plain(d.get(k),6000) for k in ("description","technical_description")]
    products=d.get("products")
    if isinstance(products,str) and len(products)<500000:
        try:products=json.loads(products)
        except (ValueError,TypeError):products=None
    if isinstance(products,list):
        for p in products[:100]:
            if not isinstance(p,dict):continue
            portions.extend(plain(p.get(key),1000) for key in ("name","product_name","description","technical_description"))
    # Status code 4 is Published in the public client and observed detail.
    # Do not infer other status meanings from their numeric code.
    status="Published" if type(d.get("status_id")) is int and d["status_id"]==4 else ""
    result=dict(description="\n".join(dict.fromkeys(x for x in portions if x))[:20000],
                notice_status=status,detail_checked_at=datetime.now(timezone.utc))
    if published:result["published_on"]=published
    if deadline:result.update(deadline_on=deadline,deadline_local_time=deadline_time)
    buyer=clean(d.get("customer_name"),500)
    if buyer:result["buyer"]=buyer
    region=clean(d.get("customer_region_name"),200)
    if region:result["buyer_region"]=region
    budget,currency=amount(d.get("start_cost"),d.get("currency_codeabc"))
    if budget:result.update(budget_amount=budget,budget_currency=currency)
    return result


def collect_etender(report,*,reader=None,poster=None,check_active=lambda:None,score=lambda row:0,previous=None):
    """Interleave the two queues; preserve valid observations after partial failures."""
    r=PublicReader(ROOT,reader or fetch,check_active)
    post=poster or (lambda url,types,body:fetch(url,types,json_body=body))
    previous=previous or {}
    stats=report["etender_sections"]={key:{"pages":0,"received":0,"status":"pending","total":None,"invalid":0,"duplicates":0} for key in TYPES}
    pending=[(key,1) for key in TYPES]
    seen={}
    conflicts=set()
    blocked=False
    while pending:
        section,first=pending.pop(0)
        st=stats[section]
        request={"From":first,"To":first+PAGE_SIZE-1,"TypeId":TYPES[section][0],"System_Id":0}
        try:
            raw=r.get(LIST,JSON_TYPES,reader=lambda u,t:post(u,t,request))
            before=report["invalid"]
            total,received,rows=parse_page(raw,section,first,report,st["total"])
        except DiagnosticProblem as exc:
            if exc.code=="SEARCH_DISABLED":raise
            st.update(status="error",code=exc.code)
            report["partial"]=True
            event(report,exc,LIST,locator=section)
            if exc.http_status in STOP_HTTP or exc.code in {"TIME_LIMIT","ROBOTS_BLOCKED"}:
                blocked=True;break
            continue
        st["pages"]+=1
        st["received"]+=received
        st["total"]=total
        report["pages"]+=1
        if st["pages"]==1:report["source_total"]+=total
        st["invalid"]+=report["invalid"]-before
        if report["invalid"]>before:report["partial"]=True
        for row in rows:
            k=row["external_id"]
            if k in conflicts:continue
            old=seen.get(k)
            if old:
                if old["_internal"]!=row["_internal"] or old["notice_type"]!=row["notice_type"]:
                    invalid(report,"DUPLICATE_CONFLICT");st["invalid"]+=1;seen.pop(k);conflicts.add(k)
                else:report["duplicates"]+=1;st["duplicates"]+=1
                report["partial"]=True
                continue
            seen[k]=row
        if first+received-1<total:
            if st["pages"]>=MAX_PAGES:
                st["status"]="limited";report["partial"]=True
                event(report,problem("PAGE_LIMIT","Достигнут лимит страниц Etender.","Охват ограничен, повторите сбор позже."),LIST,locator=section,severity="warning")
            else:
                pending.append((section,first+PAGE_SIZE))
        else:st["status"]="partial" if st["invalid"] or st["duplicates"] else "complete"
    if not report["pages"]:
        raise problem("ETENDER_EMPTY","Не удалось прочитать ни одного списка Etender.")
    if pending:report["partial"]=True
    report["unique_cards"]=len(seen)
    report["details_limit"]=MAX_DETAILS
    report["details_fetched"]=0
    def order(row):
        checked=previous.get(row["external_id"])
        weight=score(row)
        return (weight<=0,checked is not None,checked.timestamp() if checked else 0,-weight)
    if not blocked:
        for row in sorted(seen.values(),key=order)[:MAX_DETAILS]:
            url=DETAIL+row["_internal"]+"/0"
            try:
                row.update(parse_detail(r.get(url,JSON_TYPES),row))
                report["details_fetched"]+=1
            except DiagnosticProblem as exc:
                if exc.code=="SEARCH_DISABLED":raise
                report["partial"]=True;event(report,exc,url)
                if exc.http_status in STOP_HTTP or exc.code in {"TIME_LIMIT","ROBOTS_BLOCKED"}:
                    break
    report["details_available"]=sum(bool(row.get("detail_checked_at") or previous.get(row["external_id"])) for row in seen.values())
    if len(seen)>report["details_fetched"]:
        event(report,problem("DETAILS_LIMITED","Подробности проверяются ограниченными порциями; у остальных лотов статус не подтверждён.",
             "Полный текст, вложения и актуальность сверяйте на UZEX."),LIST,severity="warning")
    check_active()
    return list(seen.values())
