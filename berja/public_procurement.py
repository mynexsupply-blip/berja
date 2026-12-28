"""Bounded public procurement feeds. No guessed private endpoints or AI calls."""
from datetime import datetime, timezone
import re
import time
from urllib.parse import urlsplit, urljoin
from urllib.robotparser import RobotFileParser

from bs4 import BeautifulSoup
from berja.diagnostics import DiagnosticProblem, event
from berja.tender_collection import clean, invalid, problem
from berja.webimport import AGENT, fetch

TI = "https://tenderinfo.uz"
ORIGINS = {
    "etender": ("UZEX — Elektron tender", {"etender.uzex.uz"}),
    "uzex-auksion": ("UZEX — Elektron auksion", {"xarid.uzex.uz", "new-xarid.uzex.uz"}),
    "xt-tanlov": ("XT-Xarid (Hayot Birja) — Eng yaxşi takliflarni tanlaş", {"xt-xarid.uz"}),
    "xt-auksion": ("XT-Xarid (Hayot Birja) — Auksion", {"xt-xarid.uz"}),
    "xt-tender": ("XT-Xarid (Hayot Birja) — Tender", {"xt-xarid.uz"}),
    "ebirja": ("E-Birja — Toşkent tovar-xomaşyo birjasi", {"tender-xarid.ebirja.uz", "ebirja.uz"}),
    "shaffof": ("Quriliş vazirligi — shaffofxarid.uz", {"tender.mc.uz", "shaffofxarid.uz"}),
}
LABELS = {v[0]: k for k,v in ORIGINS.items()}
# Earlier exact labels, retained for canonicalization of existing cards.
LABELS.update({"E-Birja":"ebirja", "Şaffof Quriliş":"shaffof"})
# Use the actual published navigation, not a guessed URL from an internal key.
MANBA_ORIGINS = {
    **{"/manba/"+k:k for k in ORIGINS if k not in {"ebirja","shaffof"}},
    "/manba/tender-mc":"shaffof",
    "/manba/e-birja":"ebirja",
}
LISTS = {**{path:ORIGINS[key][0] for path,key in MANBA_ORIGINS.items()},
         "/soha/uskunalar":"Оборудование", "/soha/transport":"Транспорт",
         "/soha/materiallar":"Материалы", "/soha/energetika":"Энергетика",
         "/soha/qurilish":"Строительство и ремонт"}
# Fixed origin-specific channels, not additional providers or guessed endpoints.
ORIGIN_CHANNELS = {
    "tenderinfo_xarid": ("https://xarid.uzex.uz", "uzex-auksion"),
    "tenderinfo_ebirja": ("https://tender-xarid.ebirja.uz/tender", "ebirja"),
    "tenderinfo_mc": ("https://tender.mc.uz", "shaffof"),
}
MAX_DETAILS = 12
MAX_CARDS = 300
MAX_SECONDS = 240
LOT = re.compile(r"/lot/([0-9]{1,25})(?:\.html)?")


def tenderinfo_url(url):
    """Use published static URLs; never follow an arbitrary redirect."""
    u=urlsplit(url)
    if u.scheme=="https" and u.netloc=="tenderinfo.uz" and not u.query and not u.fragment:
        if re.fullmatch(r"/(?:manba|soha)/[a-z0-9-]+|/lot/[0-9]{1,25}",u.path):
            return url+".html"
    return url


def tenderinfo_lot_link(href, listing_path):
    """Resolve root-relative, parent-relative and absolute published lot links."""
    if not isinstance(href,str) or not href or len(href)>2000:
        return None
    if any(ord(c)<33 for c in href) or "\\" in href:
        return None
    try:
        u=urlsplit(urljoin(TI+listing_path,href))
        if (u.scheme!="https" or u.netloc!="tenderinfo.uz" or u.query or u.fragment):
            return None
        match=LOT.fullmatch(u.path)
        if match:
            return match[1],tenderinfo_url(TI+u.path)
    except ValueError:
        pass
    return None


class PublicReader:
    """Fixed hosts/URLs, respect robots and delays; never fetch origin links."""
    def __init__(self, root, read, check_active, report=None):
        self.read, self.check_active = read, check_active
        self.report = report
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
        if self.root==TI:
            url=tenderinfo_url(url)
        self.check_active()
        if not url.startswith(self.root+"/") or not self.robots.can_fetch(AGENT,url):
            raise problem("ROBOTS_BLOCKED","Получение страницы не разрешено robots.txt.")
        # At most one retry for an actual network timeout on TenderInfo.
        # Never retry access denial, rate limiting, parsing errors or other hosts.
        for attempt in range(2 if self.root==TI else 1):
            if time.monotonic()-self.started+self.delay>MAX_SECONDS:
                raise problem("TIME_LIMIT","Достигнут лимит времени сбора.")
            time.sleep(max(0,self.last+self.delay-time.monotonic()))
            self.check_active()
            self.last=time.monotonic()
            try:
                raw=(reader or self.read)(url,types)
            except DiagnosticProblem as exc:
                if (attempt or self.root!=TI or exc.code!="TIMEOUT"
                        or exc.http_status in (401,403,429,503)
                        or time.monotonic()-self.started+self.delay+15>MAX_SECONDS):
                    raise
                if self.report is not None:
                    self.report["timeout_retries"]=self.report.get("timeout_retries",0)+1
                    event(self.report,problem("TIMEOUT_RETRY",
                          "Тайм-аут TenderInfo: выполняется одна повторная попытка."),url,severity="warning")
                continue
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


def txt(node,limit=1000):
    return clean(node.get_text(" ",strip=True),limit) if node else ""


def parse_tenderinfo_list(raw,path,report):
    path=path.removesuffix(".html")
    expected=MANBA_ORIGINS.get(path)
    if path.startswith("/manba/") and expected is None:
        raise problem("TENDERINFO_PATH","Неизвестный раздел оператора TenderInfo.")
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
        parsed=tenderinfo_lot_link(a["href"],path) if a else None
        title=txt(a)
        who=c.select(".who > span")
        label=txt(who[-1]) if who else ""
        key=LABELS.get(label)
        if not parsed or not title or not key or expected and expected!=key:
            invalid(report,"NO_ID" if not parsed else "NO_TITLE" if not title else "UNKNOWN_ORIGIN")
            continue
        rows.append(dict(external_id=parsed[0],title=title,url=parsed[1],buyer=txt(who[0],500) if len(who)>1 else "",
                         origin_name=ORIGINS[key][0],notice_type="TenderInfo — "+ORIGINS[key][0],notice_status="",track=True))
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
    kind=LABELS.get(row["origin_name"])
    if not kind or data.get("Lot raqami")!=row["external_id"] or LABELS.get(data.get("Platforma"))!=kind:
        raise problem("ORIGIN_MISMATCH","Номер или площадка не совпадают с карточкой.")
    a=main.select_one(".cta-row a.btn-ghost[href]")
    link=safe_link(a["href"] if a else "",ORIGINS[kind][1])
    if link and kind=="ebirja" and urlsplit(link).hostname=="ebirja.uz":
        # The aggregator also links to the operator's parent domain. Only the
        # observed public lot routes are accepted; never request them here.
        if not re.fullmatch(r"/uz/(?:tender|auction)/[0-9]{1,25}",urlsplit(link).path) or urlsplit(link).fragment:
            link=""
    if link and kind=="shaffof":
        u=urlsplit(link)
        # The published detail links use these two verified lot routes.
        route=(r"/tender-list/tender/[0-9]{1,25}/view" if u.hostname=="tender.mc.uz"
               else r"/tender/(?:tenders|best-offer|invitation)/[0-9]{1,25}")
        if not re.fullmatch(route,u.path) or u.fragment:
            link=""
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
    out=dict(origin_url=link,origin_checked_at=datetime.now(timezone.utc),
             detail_checked_at=datetime.now(timezone.utc),reference_no=row["external_id"])
    # A missing date must not erase a previously observed full deadline.
    if deadline:
        out.update(deadline_on=deadline,deadline_local_time=deadline_time)
    from berja.procurement_lifecycle import terminal_status
    status=terminal_status(data.get("Holati") or data.get("Status") or data.get("Статус"))
    if status:
        out["notice_status"]=status
    return out


def collect_tenderinfo(report,*,reader=None,check_active=lambda:None,score=lambda row:0,previous=None,origin=None):
    if origin is not None and origin not in {v[1] for v in ORIGIN_CHANNELS.values()}:
        raise problem("UNKNOWN_ORIGIN_CHANNEL","Неизвестный канал TenderInfo.")
    lists=LISTS if origin is None else {
        path:label for path,label in LISTS.items()
        if path.startswith("/soha/") or MANBA_ORIGINS.get(path.removesuffix(".html"))==origin
    }
    if origin is not None:
        report["tenderinfo_origin"]=ORIGINS[origin][0]
        report["data_provider"]="TenderInfo"
    r=PublicReader(TI,reader or fetch,check_active,report=report)
    previous=previous or {}
    result={}
    conflicts=set()
    stats=report["lists"]={label:{"status":"pending"} for label in lists.values()}
    blocked=False
    for path,label in lists.items():
        url=TI+path
        try:
            total,count,rows=parse_tenderinfo_list(r.get(url,("text/html","application/xhtml+xml")),path,report)
        except DiagnosticProblem as exc:
            if exc.code=="SEARCH_DISABLED":raise
            stats[label]={"status":"error","code":exc.code}
            event(report,exc,url)
            if exc.http_status in (401,403,429,503) or exc.code in {"TIME_LIMIT","ROBOTS_BLOCKED","ROBOTS_FORMAT"}:
                blocked=True
                break
            continue
        stats[label]={"status":"limited" if total>count else "complete","total":total,"received":count}
        report["pages"]+=1
        if total>count:
            event(report,problem("PAGE_LIMIT","В открытом списке показана только часть лотов.",
                                 "Полный реестр не гарантирован."),url,severity="warning")
        for row in rows:
            if origin is not None and LABELS.get(row["origin_name"])!=origin:
                report["excluded"]+=1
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
    if origin is not None:
        result={ident:row for ident,row in result.items() if LABELS.get(row["origin_name"])==origin}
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
                if exc.code=="BAD_SOURCE_URL":
                    event(report,problem("ORIGIN_LINK_MISSING",
                        "TenderInfo не предоставил проверяемую ссылку на первоисточник для этой карточки.",
                        "Карточка остаётся в результатах как запись агрегатора; проверьте её на TenderInfo."),
                        row["url"],severity="warning")
                    continue
                event(report,exc,row["url"])
                if exc.http_status in (401,403,429,503) or exc.code in {"TIME_LIMIT","ROBOTS_BLOCKED","ROBOTS_FORMAT"}:
                    break
    report["details_available"]=sum(bool(row.get("origin_url") or previous.get(row["external_id"])) for row in result.values())
    event(report,problem("AGGREGATOR_LIMITED","Данные агрегатора: открытые списки и ограниченное число подробных карточек.",
                         "Ссылка и срок получены из TenderInfo, не проверены на исходной площадке. Отсутствие лота не означает закрытие."),
          TI,severity="warning")
    return list(result.values())
