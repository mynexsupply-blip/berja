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
SECTIONS = {"tender": "Тендер", "selection": "Отбор"}
MAX_PER_SECTION = 3
MAX_SECONDS = 180
LOT = re.compile(r"https://xt-xarid\.uz/procedure/([0-9]{1,20})/core")


def problem(code, message, advice="Проверьте публичный раздел Hayot Birja и повторите позже."):
    return DiagnosticProblem(message, stage="tender_source", code=code, advice=advice)


def text(node, limit):
    return " ".join(node.get_text(" ", strip=True).replace("\x00", "").split())[:limit] if node else ""


def date_label(header, label):
    for node in header.select("span"):
        value=text(node, 80)
        if value.startswith(label):
            try:
                return datetime.strptime(value.removeprefix(label).strip(), "%d.%m.%Y").date()
            except ValueError:
                return None
    return None


def parse_listing(raw, section, page, today, report):
    if section not in SECTIONS:
        raise ValueError("Unknown section")
    soup=BeautifulSoup(raw, "html.parser")
    main=soup.find("main")
    cards=main.select("article.procedure-card") if main else []
    # No cards can be a changed layout, login wall or an anti-bot response.
    # Reject instead of claiming a successful empty list.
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
        if not match or not title:
            reason="NO_ID" if not match else "NO_TITLE"
            report["invalid"]+=1
            report["invalid_reasons"][reason]=report["invalid_reasons"].get(reason,0)+1
            continue
        published=date_label(header,"Опубликовано:")
        deadline=date_label(header,"Дедлайн:")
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
            description="\n".join(([region] if region else [])+visible)[:20000],
            reference_no="",project_name="",notice_type=SECTIONS[section],notice_status="",
            published_on=published,deadline_on=deadline,deadline_local_time="",track=track))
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


def collect_hayot(report, *, check_active=lambda:None, reader=None, now=None):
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
    stopped=False
    for section in SECTIONS:
        if stopped: break
        url=f"{ROOT}/procedure/{section}"
        for page in range(1,MAX_PER_SECTION+1):
            check_active()
            if time.monotonic()-start>MAX_SECONDS:
                report["partial"]=True
                event(report,problem("TIME_LIMIT","Достигнут лимит времени сбора."),url)
                stopped=True
                break
            if not rp.can_fetch(AGENT,url):
                exc=problem("ROBOTS_BLOCKED","robots.txt запрещает получение раздела.")
                if not result: raise exc
                report["partial"]=True;event(report,exc,url)
                break
            time.sleep(delay)
            check_active()
            try:
                raw=read(url,("text/html","application/xhtml+xml"))
                if not raw: raise problem("HAYOT_404","Раздел Hayot не найден или пуст.")
                rows,next_url=parse_listing(raw,section,page,today,report)
            except DiagnosticProblem as exc:
                if not result: raise
                report["partial"]=True;event(report,exc,url)
                if exc.http_status in (401,403,429): stopped=True
                break
            report["pages"]+=1
            for row in rows:
                key=row["external_id"]
                if key in result:
                    report["duplicates"]+=1
                    report["partial"]=True
                    continue
                result[key]=row
            if not next_url: break
            if page==MAX_PER_SECTION:
                report["partial"]=True
                event(report,problem("PAGE_LIMIT","Прочитаны первые 3 страницы раздела; есть продолжение.",
                    "Охват ограничен; не считайте этот результат полным реестром."),url,severity="warning")
            url=next_url
    check_active()
    if not result: raise problem("HAYOT_EMPTY","Не удалось получить карточки Hayot.")
    if report["invalid"]: report["partial"]=True
    if report.get("truncated_positions"):
        event(report,problem("POSITIONS_TRUNCATED","Некоторые перечни позиций сокращены на сайте.",
            "Полный список проверяйте в карточке процедуры."),severity="warning")
    event(report,problem("STATUS_UNVERIFIED","Список Hayot не передаёт подтверждённый статус процедур.",
        "Используйте фильтр по сроку и сверяйте статус на площадке."),severity="warning")
    return list(result.values())
