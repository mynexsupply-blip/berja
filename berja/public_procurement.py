"""Bounded public procurement feeds. No guessed private endpoints or AI calls."""
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import re
import time
from urllib.parse import urlsplit, unquote
from urllib.robotparser import RobotFileParser

from bs4 import BeautifulSoup
from defusedxml.ElementTree import fromstring
from defusedxml.common import DefusedXmlException
from xml.etree.ElementTree import ParseError
from berja.diagnostics import DiagnosticProblem, event
from berja.tender_collection import clean, invalid, problem, today_uz, MONTHS
from berja.webimport import AGENT, fetch

AIIB = "https://www.aiib.org"
RSS = AIIB + "/en/rss/aiib-project-procurements-rss.xml"
TI = "https://tenderinfo.uz"
ORIGINS = {
    "etender": ("UZEX — Elektron tender", {"etender.uzex.uz"}),
    "uzex-auksion": ("UZEX — Elektron auksion", {"xarid.uzex.uz", "new-xarid.uzex.uz"}),
    "xt-tanlov": ("XT-Xarid (Hayot Birja) — Eng yaxşi takliflarni tanlaş", {"xt-xarid.uz"}),
    "xt-auksion": ("XT-Xarid (Hayot Birja) — Auksion", {"xt-xarid.uz"}),
    "xt-tender": ("XT-Xarid (Hayot Birja) — Tender", {"xt-xarid.uz"}),
    "ebirja": ("E-Birja", {"tender-xarid.ebirja.uz"}),
    "shaffof": ("Şaffof Quriliş", {"tender.mc.uz", "shaffofxarid.uz"}),
}
LABELS = {v[0]: k for k,v in ORIGINS.items()}
LISTS = {**{"/manba/"+k:v[0] for k,v in ORIGINS.items() if k not in {"ebirja","shaffof"}},
         "/soha/uskunalar":"Оборудование", "/soha/transport":"Транспорт",
         "/soha/materiallar":"Материалы", "/soha/energetika":"Энергетика"}
MAX_DETAILS = 12
MAX_CARDS = 300
MAX_SECONDS = 240
LOT = re.compile(r"/lot/([0-9]{1,25})")


class PublicReader:
    """Fixed hosts/URLs, respect robots and delays; never fetch origin links."""
    def __init__(self, root, read, check_active):
        self.read, self.check_active = read, check_active
        self.root = root
        check_active()
        raw = read(root+"/robots.txt", ("text/plain",))
        robots = (raw or b"").decode("utf-8-sig","replace")
        if raw is not None and (len(raw)>250000 or not re.search(r"(?im)^\s*(User-agent|Sitemap):",robots)):
            # A truly empty file or comments-only file is valid; HTML is not.
            if any(line.strip() and not line.lstrip().startswith("#") for line in robots.splitlines()):
                raise problem("ROBOTS_FORMAT","Не удалось проверить правила robots.txt.")
        self.robots=RobotFileParser()
        self.robots.parse(robots.splitlines())
        self.delay=max(2,self.robots.crawl_delay(AGENT) or self.robots.crawl_delay("*") or 0)
        rate=self.robots.request_rate(AGENT) or self.robots.request_rate("*")
        if rate:
            self.delay=max(self.delay,rate.seconds/max(1,rate.requests))
        if self.delay>30:
            raise problem("ROBOTS_DELAY","Интервал robots.txt превышает лимит сбора.")
        self.started=self.last=time.monotonic()

    def get(self,url,types,*,reader=None):
        self.check_active()
        if not url.startswith(self.root+"/") or not self.robots.can_fetch(AGENT,url):
            raise problem("ROBOTS_BLOCKED","Получение страницы не разрешено robots.txt.")
        if time.monotonic()-self.started+self.delay>MAX_SECONDS:
            raise problem("TIME_LIMIT","Достигнут лимит времени сбора.")
        time.sleep(max(0,self.last+self.delay-time.monotonic()))
        self.check_active()
        self.last=time.monotonic()
        raw=(reader or self.read)(url,types)
        if not raw:
            raise problem("EMPTY_RESPONSE","Источник вернул пустой ответ.")
        return raw


def safe_link(link,hosts):
    if not isinstance(link,str) or len(link)>2000 or any(ord(c)<33 for c in link) or "\\" in link:
        return ""
    try:
        u=urlsplit(link)
        if u.scheme!="https" or u.hostname not in hosts or u.username is not None or u.password is not None or u.port not in (None,443):
            return ""
        # Only plain source URLs. Avoid persisting arbitrary credentials/query tokens.
        if u.query or re.search(r"(?i)(?:token|password|session|api.?key)=",u.fragment):
            return ""
        if not u.path or u.path=="/" and not u.fragment:
            return ""
        return link
    except ValueError:
        return ""


def rss_date(value):
    m=re.fullmatch(r"([A-Za-z]{3})\s+(\d{1,2})\s*,\s*(\d{4})",value.strip())
    try:
        return date(int(m[3]),MONTHS[m[1].title()],int(m[2])) if m else None
    except (ValueError,KeyError):
        return None


def parse_aiib(raw,report,now):
    try:
        root=fromstring(raw,forbid_dtd=True,forbid_entities=True,forbid_external=True)
    except (ParseError,DefusedXmlException,ValueError):
        raise problem("RSS_FORMAT","Некорректный или небезопасный XML AIIB.") from None
    channels=root.findall("channel")
    if root.tag!="rss" or len(channels)!=1 or "project procurement" not in (channels[0].findtext("title") or "").casefold():
        raise problem("RSS_FORMAT","Получен не ожидаемый RSS закупок AIIB.")
    items=channels[0].findall("item")
    if len(items)>200 or not items:
        raise problem("RSS_FORMAT","Неожиданный размер RSS закупок AIIB.")
    report.update(pages=1,source_total=len(items))
    result={}
    for item in items:
        report["received"]+=1
        link=clean(item.findtext("link"),2001)
        link=safe_link(link,{"www.aiib.org","aiib.org"})
        path=unquote(urlsplit(link).path) if link else ""
        if not link:
            invalid(report,"BAD_SOURCE_URL");continue
        if "/_download/Uzbekistan/" not in path:
            report["excluded"]+=1;continue
        filename=path.rsplit("/",1)[-1]
        # Plans, awards, amendments and ambiguous filenames are not new invitations.
        if re.search(r"(?i)(?:award|procurement.plan|(?:^|[-_])PP[-_]|amendment|corrigendum)",filename):
            report["excluded"]+=1;continue
        kind=re.search(r"(?i)(?:^|[-_ ])(REOI|SPN|IFB|RFB|RFQ|RFP|GPN)(?=[-_. ]|$)",filename)
        if not kind:
            report["excluded"]+=1;continue
        title=clean(item.findtext("title"),1000)
        published=rss_date(item.findtext("pubDate") or "")
        if not title:
            invalid(report,"NO_TITLE");continue
        if not published:
            invalid(report,"BAD_DATE");continue
        ident=sha256(link.encode()).hexdigest()
        if ident in result:
            report["duplicates"]+=1;continue
        desc=clean(BeautifulSoup(item.findtext("description") or "","html.parser").get_text(" ",strip=True),2000)
        recent=published>=now-timedelta(days=90)
        if not recent:report["excluded"]+=1
        report["missing_deadline"]=report.get("missing_deadline",0)+1
        result[ident]=dict(external_id=ident,title=title,url=link,project_name=title,description=desc,
                           notice_type="AIIB — "+kind[1].upper()+" (RSS)",notice_status="",
                           published_on=published,track=recent)
    report["partial"]=True
    event(report,problem("RSS_WINDOW","RSS содержит только последние объявления, без полного архива и сроков.",
                         "Статус и условия необходимо проверять в документах банка."),RSS,severity="warning")
    return list(result.values())


def collect_aiib(report,*,reader=None,check_active=lambda:None,now=None):
    r=PublicReader(AIIB,reader or fetch,check_active)
    return parse_aiib(r.get(RSS,("application/rss+xml","text/xml","application/xml")),report,now or today_uz())


def txt(node,limit=1000):
    return clean(node.get_text(" ",strip=True),limit) if node else ""


def parse_tenderinfo_list(raw,path,report):
    main=BeautifulSoup(raw,"html.parser").select_one("main#main")
    if not main:
        raise problem("TENDERINFO_FORMAT","Не найдена ожидаемая структура списка TenderInfo.")
    head=txt(main.select_one(".page-head p"))
    total=re.search(r"([0-9][0-9\s]*)\s+ta faol lot",head)
    if not total:
        raise problem("TENDERINFO_FORMAT","Не найдено заявленное количество лотов TenderInfo.")
    total=int("".join(total[1].split()))
    cards=main.select("ul.slips > li.slip")
    if not cards and total or len(cards)>MAX_CARDS or len(cards)>total:
        raise problem("TENDERINFO_FORMAT","Некорректное число карточек TenderInfo.")
    rows=[]
    for c in cards:
        report["received"]+=1
        a=c.select_one("h3 a[href]")
        m=LOT.fullmatch(a["href"]) if a else None
        title=txt(a)
        who=c.select(".who > span")
        label=txt(who[-1]) if who else ""
        key=LABELS.get(label)
        expected=path.removeprefix("/manba/") if path.startswith("/manba/") else ""
        if not m or not title or not key or expected and expected!=key:
            invalid(report,"NO_ID" if not m else "NO_TITLE" if not title else "UNKNOWN_ORIGIN")
            continue
        rows.append(dict(external_id=m[1],title=title,url=TI+a["href"],buyer=txt(who[0],500) if len(who)>1 else "",
                         origin_name=label,notice_type="TenderInfo — "+label,notice_status="",track=True))
    return total,len(cards),rows


def parse_tenderinfo_detail(raw,row):
    main=BeautifulSoup(raw,"html.parser").select_one("main#main")
    facts=main.select_one("dl.facts") if main else None
    if not facts:
        raise problem("TENDERINFO_DETAIL","Не найдены реквизиты лота TenderInfo.")
    data={}
    for dt in facts.select("dt"):
        dd=dt.find_next_sibling("dd")
        if dd:
            data[txt(dt)]=txt(dd)
    if data.get("Lot raqami")!=row["external_id"] or data.get("Platforma")!=row["origin_name"]:
        raise problem("ORIGIN_MISMATCH","Номер или площадка не совпадают с карточкой.")
    kind=LABELS[row["origin_name"]]
    a=main.select_one(".cta-row a.btn-ghost[href]")
    link=safe_link(a["href"] if a else "",ORIGINS[kind][1])
    if not link:
        raise problem("BAD_SOURCE_URL","Не найдена допустимая ссылка на исходную площадку.")
    deadline=None
    deadline_time=""
    m=re.match(r"(\d{2}\.\d{2}\.\d{4})(?:\s+((?:[01]\d|2[0-3]):[0-5]\d))?(?:\s|$)",data.get("Ariza muddati",""))
    if m:
        try:
            deadline=datetime.strptime(m[1],"%d.%m.%Y").date()
            deadline_time=m[2] or ""
        except ValueError:
            pass
    return dict(origin_url=link,origin_checked_at=datetime.now(timezone.utc),reference_no=row["external_id"],
                deadline_on=deadline,deadline_local_time=deadline_time)


def collect_tenderinfo(report,*,reader=None,check_active=lambda:None,score=lambda row:0,previous=None):
    r=PublicReader(TI,reader or fetch,check_active)
    previous=previous or {}
    result={}
    conflicts=set()
    stats=report["lists"]={label:{"status":"pending"} for label in LISTS.values()}
    blocked=False
    for path,label in LISTS.items():
        url=TI+path
        try:
            total,count,rows=parse_tenderinfo_list(r.get(url,("text/html","application/xhtml+xml")),path,report)
        except DiagnosticProblem as exc:
            if exc.code=="SEARCH_DISABLED":raise
            stats[label]={"status":"error","code":exc.code}
            event(report,exc,url)
            if exc.http_status in (401,403,429,503) or exc.code=="TIME_LIMIT":
                blocked=True
                break
            continue
        stats[label]={"status":"limited" if total>count else "complete","total":total,"received":count}
        report["pages"]+=1
        if total>count:
            event(report,problem("PAGE_LIMIT","В открытом списке показана только часть лотов.",
                                 "Полный реестр не гарантирован."),url,severity="warning")
        for row in rows:
            ident=row["external_id"]
            if ident in conflicts:continue
            old=result.get(ident)
            if old:
                if old["origin_name"]!=row["origin_name"]:
                    invalid(report,"DUPLICATE_CONFLICT");conflicts.add(ident);result.pop(ident)
                else:
                    report["duplicates"]+=1
                continue
            result[ident]=row
    if not report["pages"]:
        raise problem("TENDERINFO_EMPTY","Не удалось прочитать ни одного списка TenderInfo.")
    report["partial"]=True
    report["unique_cards"]=len(result)
    report["details_limit"]=MAX_DETAILS
    report["details_fetched"]=0
    # Rotate older/missing details first within relevant and other groups.
    def order(row):
        checked=previous.get(row["external_id"])
        weight=score(row)
        return (weight<=0,checked is not None,checked.timestamp() if checked else 0,-weight)
    if not blocked:
        for row in sorted(result.values(),key=order)[:MAX_DETAILS]:
            try:
                detail=parse_tenderinfo_detail(r.get(row["url"],("text/html","application/xhtml+xml")),row)
                row.update(detail)
                report["details_fetched"]+=1
            except DiagnosticProblem as exc:
                if exc.code=="SEARCH_DISABLED":raise
                event(report,exc,row["url"])
                if exc.http_status in (401,403,429,503) or exc.code=="TIME_LIMIT":
                    break
    report["details_available"]=sum(bool(row.get("origin_url") or previous.get(row["external_id"])) for row in result.values())
    event(report,problem("AGGREGATOR_LIMITED","Данные агрегатора: открытые списки и ограниченное число подробных карточек.",
                         "Ссылка и срок получены из TenderInfo, не проверены на исходной площадке. Отсутствие лота не означает закрытие."),
          TI,severity="warning")
    return list(result.values())
