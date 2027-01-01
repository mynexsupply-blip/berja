"""Read public Hayot procedure listings, without login or private APIs.

A deadline is not proof that a procedure is active. These listings do not
provide reliable live statuses, so preserve blank status and show them in
the "deadline" view, not in the confirmed-open view.
"""
from datetime import datetime, timedelta
import re
import time
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

from bs4 import BeautifulSoup
from berja.diagnostics import DiagnosticProblem, event
from berja.webimport import AGENT, fetch

ROOT = "https://api.hayotbirja.uz"
SECTIONS = {"tender": "Тендер", "selection": "Отбор",
            "request_proposals": "Запрос предложений", "reduction": "Аукцион",
            "local_reduction": "Местный аукцион"}
MAX_PER_SECTION = 3
MAX_SECONDS = 180
LOT = re.compile(r"https://xt-xarid\.uz/procedure/([0-9]{1,20})/core")


def problem(code, message, advice="Проверьте публичный раздел Hayot Birja и повторите позже."):
    return DiagnosticProblem(message, stage="tender_source", code=code, advice=advice)


def text(node, limit):
    return " ".join(node.get_text(" ", strip=True).replace("\x00", "").split())[:limit] if node else ""


def date_label(card, labels):
    header=card.find("header")
    nodes=(header.select("span, p, time") if header else [])+card.find_all("p",recursive=False)
    for node in nodes:
        value=text(node,120)
        for label in labels:
            m=re.match(r"^"+re.escape(label)+r"\s*(\d{2}\.\d{2}\.\d{4})(?:\s+((?:[01]\d|2[0-3]):[0-5]\d))?(?:\s|$)",value)
            if m:
                try:
                    return datetime.strptime(m.group(1),"%d.%m.%Y").date(),m.group(2) or ""
                except ValueError:
                    continue
    return None,""


def parse_listing(raw, section, page, today, report):
    if section not in SECTIONS:
        raise ValueError("Unknown section")
    soup=BeautifulSoup(raw, "html.parser")
    main=soup.find("main")
    cards=main.select("article.procedure-card") if main else []
    if (not cards and main and section=="reduction"
            and text(main.find("h1"),100)=="Список аукционов"):
        cards=main.select("section.auction-list > article.auction-card")
    # Accept an empty section only with the exact observed heading/message.
    # A login wall, SPA shell or changed markup is still an error.
    if (not cards and main and text(main.find("h1"),100) in ({SECTIONS[section],"Редукцион (аукцион)"} if section=="reduction" else {SECTIONS[section]})
            and any(text(p,500).startswith("Сейчас в этом разделе нет опубликованных позиций.")
                    for p in main.find_all("p"))):
        return [],None
    if not cards or len(cards)>100:
        raise problem("HAYOT_FORMAT", "Не найдены ожидаемые карточки закупок Hayot (или изменился формат).")
    rows=[]
    cutoff=today-timedelta(days=90)
    for card in cards:
        report["received"]+=1
        header=card.find("header")
        link=header.select_one("h2 a[href]") if header else None
        match=LOT.fullmatch(link.get("href","")) if link else None
        title=text(link,1000)
        if "auction-card" in card.get("class",[]):
            published_id=re.match(r"^Аукцион №([0-9]{1,20}):",title)
            if not published_id or not match or published_id[1]!=match[1]:
                report["invalid"]+=1
                report["invalid_reasons"]["AUCTION_ID_MISMATCH"]=report["invalid_reasons"].get("AUCTION_ID_MISMATCH",0)+1
                continue
        if not match or not title:
            reason="NO_ID" if not match else "NO_TITLE"
            report["invalid"]+=1
            report["invalid_reasons"][reason]=report["invalid_reasons"].get(reason,0)+1
            continue
        published,_=date_label(card,("Опубликовано:",))
        deadline,deadline_time=date_label(card,("Дедлайн:","Завершение:"))
        buyer=""
        region=""
        for p in card.find_all("p",recursive=False):
            label=text(p,600)
            if label.startswith("Заказчик:"): buyer=label.removeprefix("Заказчик:").strip()[:500]
            if label.startswith("Регион:"): region=label.removeprefix("Регион:").strip()
        goods=card.select(".goods li")
        details=[text(g,1000) for g in goods]
        available=card.select_one(".goods p")
        count=re.search(r"\(([0-9]+)\)",text(available,200))
        visible=[d for d in details if not d.startswith(("...","…"))]
        if count and int(count.group(1))>len(visible):
            report["truncated_positions"]=report.get("truncated_positions",0)+1
        if not deadline: report["missing_deadline"]=report.get("missing_deadline",0)+1
        # Preserve unknown date records; never infer date/status from position in list.
        track=not (published or deadline) or any(d and d>=cutoff for d in (published,deadline))
        if not track: report["excluded"]+=1
        rows.append(dict(external_id=match.group(1),title=title,url=link["href"],buyer=buyer,
            description="\n".join(([region] if region else [])+visible)[:20000], _summary_only=True,
            reference_no=match[1] if "auction-card" in card.get("class",[]) else "",project_name="",notice_type=SECTIONS[section],notice_status="",
            published_on=published,deadline_on=deadline,deadline_local_time=deadline_time,track=track))
    if not rows:
        raise problem("HAYOT_FORMAT", "Все карточки Hayot имеют некорректную структуру.")
    pager=main.select_one("nav.pager")
    next_url=None
    if pager:
        for a in pager.select("a[href]"):
            if "Следующая" not in text(a,100): continue
            target=urlsplit(urljoin(ROOT,a["href"]))
            if (target.scheme,target.netloc,target.path,target.query,target.fragment)!=(
                    "https","api.hayotbirja.uz",f"/procedure/{section}",f"page={page+1}",""):
                raise problem("HAYOT_PAGINATION", "Неожиданная ссылка на следующую страницу Hayot.")
            next_url=target.geturl()
    return rows,next_url


def collect_hayot(report, *, check_active=lambda:None, reader=None, now=None,
                  score=lambda row:0, previous=None, next_pages=None):
    from berja.tender_collection import today_uz
    read=reader or fetch
    today=now or today_uz()
    check_active()
    robots=read(ROOT+"/robots.txt",("text/plain",))
    rp=RobotFileParser()
    rp.parse((robots or b"").decode("utf-8","replace").splitlines())
    delay=max(2,rp.crawl_delay(AGENT) or rp.crawl_delay("*") or 0)
    rate=rp.request_rate(AGENT) or rp.request_rate("*")
    if rate: delay=max(delay,rate.seconds/max(rate.requests,1))
    if delay>30: raise problem("ROBOTS_DELAY","Интервал robots.txt превышает лимит текущего сбора.")
    start=time.monotonic()
    result={}
    next_pages=next_pages or {}
    resume={}
    for section in SECTIONS:
        saved=next_pages.get(section,1)
        resume[section]=saved if isinstance(saved,int) and not isinstance(saved,bool) and 2<=saved<=100000 else 2
    progress=report["pagination"]={section:{"next_page":resume[section],"pages_read":[],
                                         "cycle_complete":False} for section in SECTIONS}
    # Read the first page of each section before spending the remaining
    # request budget on additional pages. A rate limit stops the entire host.
    pending=[(section,1,f"{ROOT}/procedure/{section}") for section in SECTIONS]
    sections=report["sections"]={s:{"pages":0,"received":0,"status":"pending"} for s in SECTIONS}
    while pending:
        section,page,url=pending.pop(0)
        stats=sections[section]
        check_active()
        if time.monotonic()-start>MAX_SECONDS:
            report["partial"]=True
            event(report,problem("TIME_LIMIT","Достигнут лимит времени сбора."),url)
            stats["status"]="limited"
            break
        if not rp.can_fetch(AGENT,url):
            exc=problem("ROBOTS_BLOCKED","robots.txt запрещает получение раздела.")
            stats["status"]="blocked"
            report["partial"]=True;event(report,exc,url)
            continue
        time.sleep(delay)
        check_active()
        received_before=report["received"]
        invalid_before=report["invalid"]
        try:
            raw=read(url,("text/html","application/xhtml+xml"))
            if not raw: raise problem("HAYOT_404","Раздел Hayot не найден или пуст.")
            rows,next_url=parse_listing(raw,section,page,today,report)
        except DiagnosticProblem as exc:
            stats["status"]="error"
            stats["received"]+=report["received"]-received_before
            stats["code"]=exc.code
            if page>1 and exc.http_status==404:
                # A shrinking list may invalidate a saved page. Restart the
                # tail on the next run; never treat disappeared pages as closed lots.
                progress[section]["next_page"]=1
                event(report,problem("PAGINATION_RESET",
                      "Сохранённая страница больше не существует; обход продолжится заново."),url,severity="warning")
            report["partial"]=True;event(report,exc,url)
            if exc.http_status in (401,403,429):
                if not result: raise
                break
            continue
        stats["pages"]+=1
        progress[section]["pages_read"].append(page)
        stats["received"]+=report["received"]-received_before
        stats["status"]="partial" if report["invalid"]>invalid_before else "complete"
        report["pages"]+=1
        for row in rows:
            key=row["external_id"]
            if key in result:
                report["duplicates"]+=1
                stats["status"]="partial"
                report["partial"]=True
                continue
            result[key]=row
        if report["invalid"]>invalid_before:
            # Retry a page with rejected cards instead of moving beyond it.
            progress[section]["next_page"]=page
            continue
        if next_url:
            following=resume[section] if page==1 else page+1
            if following>100000:
                raise problem("HAYOT_PAGINATION","Номер страницы превышает допустимый предел.")
            progress[section]["next_page"]=following
            stats["status"]="limited" if stats["pages"]>=MAX_PER_SECTION else "pending"
            if stats["pages"]>=MAX_PER_SECTION:
                report["partial"]=True
                event(report,problem("PAGE_LIMIT",
                    f"Прочитано {stats['pages']} страниц раздела; продолжение со страницы {following}.",
                    "Прогресс сохранится после записи закупок. Первая страница проверяется при каждом сборе."),
                    url,severity="warning")
            else:
                pending.append((section,following,f"{ROOT}/procedure/{section}?page={following}"))
        else:
            progress[section]["next_page"]=1
            progress[section]["cycle_complete"]=True
    if any(s["status"]=="pending" for s in sections.values()):
        report["partial"]=True
    check_active()
    if not result:
        if all(s["status"]=="blocked" for s in sections.values()):
            raise problem("ROBOTS_BLOCKED","robots.txt запрещает получение разделов.")
        if not all(s["pages"] and s["status"]=="complete" for s in sections.values()):
            raise problem("HAYOT_EMPTY","Не удалось получить карточки Hayot; причины указаны в журнале.")
    if report["invalid"]: report["partial"]=True
    if report.get("truncated_positions"):
        event(report,problem("POSITIONS_TRUNCATED","Некоторые перечни позиций сокращены на сайте.",
            "Полный список проверяйте в карточке процедуры."),severity="warning")
    event(report,problem("STATUS_UNVERIFIED","Список Hayot не передаёт подтверждённый статус процедур.",
        "Используйте фильтр по сроку и сверяйте статус на площадке."),severity="warning")
    from berja.hayot_details import enrich
    enrich(list(result.values()),report,score=score,previous=previous or {},reader=read,
           check_active=check_active,remaining=lambda:MAX_SECONDS-(time.monotonic()-start))
    return list(result.values())

