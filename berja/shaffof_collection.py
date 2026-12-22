"""Public, anonymous active lots from Shaffof Xarid (the Tender MC operator)."""
from datetime import datetime
import json
import re
from urllib.parse import urlencode, urlsplit

from berja.diagnostics import DiagnosticProblem, event
from berja.public_procurement import PublicReader
from berja.tender_collection import clean, invalid, problem
from berja.webimport import fetch

ROOT="https://api.shaffofxarid.uz"
SITE="https://shaffofxarid.uz"
API=ROOT+"/api/tender/all"
PAGE_SIZE=10
MAX_PAGES=40
TYPES={"tenders":"Тендер", "best-offer":"Отбор предложений", "invitation":"Приглашение"}
REGIONS={"Toshkent shahri","Toshkent viloyati","Qoraqalpog'iston Respublikasi",
         "Andijon viloyati","Buxoro viloyati","Farg'ona viloyati","Jizzax viloyati",
         "Namangan viloyati","Navoiy viloyati","Qashqadaryo viloyati","Samarqand viloyati",
         "Sirdaryo viloyati","Surxondaryo viloyati","Xorazm viloyati"}
PUBLIC_NUMBER=re.compile(r"[0-9]{1,25}")


def mc_link_id(url):
    """Exact public lot routes only; never match on title or approximate data."""
    try:
        u=urlsplit(url)
        if u.scheme!="https" or u.username or u.password or u.port not in (None,443) or u.query or u.fragment:
            return None
        if u.hostname=="shaffofxarid.uz":
            m=re.fullmatch(r"/tender/(?:tenders|best-offer|invitation)/([0-9]{1,25})",u.path)
        elif u.hostname=="tender.mc.uz":
            m=re.fullmatch(r"/tender-list/tender/([0-9]{1,25})/view",u.path)
        else:return None
        return m[1] if m else None
    except (TypeError,ValueError):
        return None


def local_datetime(value):
    if not isinstance(value,str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}",value):
        return None
    try:return datetime.strptime(value,"%Y-%m-%d %H:%M:%S")
    except ValueError:return None


def parse_lot(raw):
    if not isinstance(raw,dict):raise ValueError("BAD_RECORD")
    ident=raw.get("id"); number=raw.get("unique_name")
    if type(ident) is not int or not 0<ident<10**25 or not isinstance(number,str) or not PUBLIC_NUMBER.fullmatch(number):
        raise ValueError("NO_ID")
    title=clean(raw.get("name"),1000)
    if not title:raise ValueError("NO_TITLE")
    kind=raw.get("type")
    if not isinstance(kind,str) or kind not in TYPES:raise ValueError("UNKNOWN_TYPE")
    status=raw.get("status_info")
    if type(raw.get("status")) is not int or raw["status"]!=2 or not isinstance(status,dict) or status.get("code")!=2 or status.get("text")!="Faol lot":
        raise ValueError("STATUS_FILTER")
    region=raw.get("region")
    if (not isinstance(region,dict) or type(region.get("id")) is not int or not 1<=region["id"]<=14
        or type(raw.get("region_id")) is not int or raw["region_id"]!=region["id"]
        or not isinstance(region.get("name"),str) or region["name"] not in REGIONS):
        raise ValueError("COUNTRY_FILTER")
    deadline=local_datetime(raw.get("placement_term"))
    published=local_datetime(raw.get("confirmed_date"))
    if not deadline or not published or deadline<published:raise ValueError("BAD_DATE")
    buyer=raw.get("customer")
    amount=raw.get("start_price")
    money={}
    if isinstance(amount,str) and re.fullmatch(r"[0-9]{1,22}(?:\.[0-9]{1,2})?",amount):
        money={"budget_amount":amount,"budget_currency":"UZS"}
    elif type(amount) is int and 0<=amount<10**22:
        money={"budget_amount":str(amount),"budget_currency":"UZS"}
    terms=[clean(raw.get("lot_type"),250)]
    for field in ("object_type","service_type"):
        if isinstance(raw.get(field),dict):terms.append(clean(raw[field].get("name"),250))
    desc="; ".join(dict.fromkeys(t for t in terms if t))
    return dict(external_id=number,reference_no=number,title=title,
                url=f"{SITE}/tender/{kind}/{ident}", description=desc,
                buyer=clean(buyer.get("name"),500) if isinstance(buyer,dict) else "",
                buyer_region=region["name"],notice_type="Shaffof Xarid — "+TYPES[kind],
                notice_status="published",published_on=published.date(),deadline_on=deadline.date(),
                deadline_local_time=deadline.strftime("%H:%M"),
                origin_name="",origin_url="",origin_checked_at=None,track=True,**money)


def parse_page(raw,page):
    try:
        d=json.loads(raw)
        m=d["meta"]; rows=d["data"]
        if d["success"] is not True or not isinstance(rows,list) or not isinstance(m,dict):raise ValueError()
        total,cur,last,per=(m[k] for k in ("total","current_page","last_page","per_page"))
        if (any(type(x) is not int for x in (total,cur,last,per)) or total<0 or per!=PAGE_SIZE or cur!=page
            or last!=max(1,(total+PAGE_SIZE-1)//PAGE_SIZE) or len(rows)!=max(0,min(PAGE_SIZE,total-(page-1)*PAGE_SIZE))):
            raise ValueError()
        return total,last,rows
    except (ValueError,TypeError,KeyError,UnicodeError):
        raise problem("SHAFFOF_FORMAT","API Shaffof Xarid вернул некорректный список или метаданные.") from None


def collect_shaffof(report,*,reader=None,check_active=lambda:None):
    r=PublicReader(ROOT,reader or fetch,check_active)
    result={}; conflicts=set(); expected=None
    report["data_provider"]="Shaffof Xarid"
    report["direct_channel"]=True
    for page in range(1,MAX_PAGES+1):
        url=API+"?"+urlencode({"per_page":PAGE_SIZE,"page":page,"status":2})
        try:
            total,last,raw=parse_page(r.get(url,("application/json",)),page)
        except DiagnosticProblem as exc:
            if exc.code=="SEARCH_DISABLED" or not report["pages"]:raise
            report["partial"]=True
            event(report,exc,url)
            break
        if expected is None:expected=total;report["source_total"]=total
        elif total!=expected:
            report["partial"]=True
            event(report,problem("PAGINATION_CHANGED","Число активных лотов Shaffof Xarid изменилось."),url,severity="warning")
            break
        report["pages"]+=1
        for raw_row in raw:
            report["received"]+=1
            try:row=parse_lot(raw_row)
            except ValueError as exc:
                invalid(report,str(exc));report["partial"]=True;continue
            key=row["external_id"]
            if key in conflicts:continue
            if key in result:
                if mc_link_id(result[key]["url"])!=mc_link_id(row["url"]):
                    invalid(report,"DUPLICATE_CONFLICT");result.pop(key);conflicts.add(key)
                else:report["duplicates"]+=1
                report["partial"]=True
                continue
            result[key]=row
        if page>=last:break
    else:
        report["partial"]=True
        event(report,problem("PAGE_LIMIT","Достигнут лимит страниц Shaffof Xarid."),API,severity="warning")
    report["unique_cards"]=len(result)
    return list(result.values())
