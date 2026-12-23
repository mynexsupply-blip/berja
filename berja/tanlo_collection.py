"""Limited, anonymous Tanlo public HTML lists (no /api, accounts or paid analysis)."""
from datetime import date, datetime, timezone
import re

from bs4 import BeautifulSoup
from berja.diagnostics import DiagnosticProblem, event
from berja.public_procurement import PublicReader, txt
from berja.tender_collection import invalid, problem
from berja.webimport import fetch

ROOT = "https://tanlo.uz"
HTML = ("text/html", "application/xhtml+xml")
CATEGORIES = ("oborudovanie", "transport", "stroitelstvo", "energetika")
REGIONS = {
    "tashkent": ("г. Ташкент", "Ташкентская область"),
    "samarkand": ("Самаркандская область",),
    "bukhara": ("Бухарская область",),
    "andijan": ("Андижанская область",),
    "namangan": ("Наманганская область",),
    "fergana": ("Ферганская область",),
    "kashkadarya": ("Кашкадарьинская область",),
    "surkhandarya": ("Сурхандарьинская область",),
    "khorezm": ("Хорезмская область",),
    "navoi": ("Навоийская область",),
    "jizzakh": ("Джизакская область",),
    "syrdarya": ("Сырдарьинская область",),
    "karakalpakstan": ("Каракалпакстан",),
}
UZ_REGIONS = {name for names in REGIONS.values() for name in names} | {"Вся республика"}
# Public URLs listed in Tanlo's sitemap. National lists first, then industrial
# equipment/transport by region. No search API or crawl of the full sitemap.
LISTS = tuple("/tenders/" + cat for cat in CATEGORIES) + tuple(
    "/tenders/" + cat + "-" + region for region in REGIONS for cat in CATEGORIES[:2])
LOT = re.compile(r"/tender/([a-z0-9]{10})")
MAX_CARDS = 20
MAX_DETAILS = 12
STOP_CODES = {"TIME_LIMIT", "ROBOTS_BLOCKED", "ROBOTS_FORMAT"}


def amount(value):
    m = re.fullmatch(r"([0-9]+(?: [0-9]{3})*(?:[.,][0-9]{1,2})?)\s+сум", value, re.I)
    if not m:
        return {}
    amount_text = m[1].replace(" ", "").replace(",", ".")
    if len(amount_text) > 25:
        return {}
    return {"budget_amount": amount_text, "budget_currency":"UZS"}


def canonical(soup, expected):
    link = soup.select_one("link[rel=canonical]")
    if not link or link.get("href") != expected:
        raise problem("TANLO_CANONICAL", "Канонический адрес страницы Tanlo не совпадает.")


def parse_list(raw, path, report):
    if path not in LISTS:
        raise problem("TANLO_PATH", "Неразрешённый раздел Tanlo.")
    soup = BeautifulSoup(raw, "html.parser")
    canonical(soup,ROOT+path)
    # Match only the visible count paragraph, not scripts or meta descriptions.
    total = None
    for p in soup.select("p"):
        m = re.search(r"Сейчас в базе Tanlo ([0-9\s]+) активн", txt(p,500))
        if m:
            total = int("".join(m[1].split()))
            break
    if total is None:
        raise problem("TANLO_FORMAT","Не найдена ожидаемая структура списка Tanlo.")
    cards = soup.select(".opp-grid a.opp-card[href]")
    if len(cards)>MAX_CARDS or len(cards)>total or (total>0 and not cards):
        raise problem("TANLO_FORMAT","Количество открытых карточек Tanlo не согласуется со счётчиком.")
    rows=[]
    regional = next((names for slug,names in REGIONS.items() if path.endswith("-"+slug)), None)
    for card in cards:
        report["received"] += 1
        m = LOT.fullmatch(card["href"])
        title = txt(card.select_one(".opp-title"))
        region = txt(card.select_one(".opp-foot > span"),100)
        if not m or not title:
            invalid(report,"NO_ID" if not m else "NO_TITLE")
            continue
        if region not in UZ_REGIONS or regional and region not in regional:
            invalid(report,"COUNTRY_FILTER")
            continue
        # "до 29 декабря" is not a complete date. Only details with year
        # populate deadline_on. Public summaries do not prove active status.
        rows.append(dict(external_id=m[1],title=title,url=ROOT+card["href"],
                         buyer=txt(card.select_one(".opp-buyer"),500),buyer_region=region,
                         notice_type="Tanlo — агрегатор",notice_status="",track=True,
                         **amount(txt(card.select_one(".opp-amount"),100))))
    return total,len(cards),rows


def exact_date(value):
    if not re.fullmatch(r"\d{2}\.\d{2}\.\d{4}",value):
        return None
    try:
        return datetime.strptime(value,"%d.%m.%Y").date()
    except ValueError:
        return None


def parse_detail(raw,row):
    soup=BeautifulSoup(raw,"html.parser")
    canonical(soup,row["url"])
    h1=soup.select_one("h1")
    if txt(h1)!=row["title"]:
        raise problem("TANLO_MISMATCH","Название подробной карточки Tanlo не совпадает со списком.")
    facts={}
    for li in soup.select("li"):
        bold=li.find("b",recursive=False)
        if bold is not None:
            key=txt(bold).rstrip(":")
            if key in {"Начальная цена","Заказчик","Регион","Приём заявок до","Опубликован","Статус"}:
                bold.extract()
                facts[key]=txt(li,500)
    if facts.get("Регион")!=row["buyer_region"]:
        raise problem("COUNTRY_FILTER","В подробной карточке Tanlo не подтверждён регион Узбекистана.")
    deadline=exact_date(facts.get("Приём заявок до",""))
    published=exact_date(facts.get("Опубликован",""))
    if not deadline and not published:
        raise problem("TANLO_DETAIL","Не найдены полные даты карточки Tanlo.")
    out={"detail_checked_at":datetime.now(timezone.utc)}
    from berja.procurement_lifecycle import terminal_status
    status=terminal_status(facts.get("Статус"))
    if status:out["notice_status"]=status
    if deadline:out["deadline_on"]=deadline
    if published:out["published_on"]=published
    # Do not store Tanlo's analysis, proprietary summaries, contacts, files
    # or claim that its status is confirmed on the procurement operator.
    out.update(amount(facts.get("Начальная цена","")))
    return out


def collect_tanlo(report,*,reader=None,check_active=lambda:None,score=lambda row:0,previous=None):
    r=PublicReader(ROOT,reader or fetch,check_active)
    previous=previous or {}
    result={}
    conflicts=set()
    report["tanlo_lists"]={path.rsplit("/",1)[-1]:{"status":"pending"} for path in LISTS}
    report["partial"]=True
    stopped=False
    for path in LISTS:
        label=path.rsplit("/",1)[-1]
        try:
            total,count,rows=parse_list(r.get(ROOT+path,HTML),path,report)
        except DiagnosticProblem as exc:
            if exc.code=="SEARCH_DISABLED":raise
            report["tanlo_lists"][label]={"status":"error","code":exc.code}
            event(report,exc,ROOT+path)
            if exc.http_status in (401,403,429,503) or exc.code in STOP_CODES:
                stopped=True
                break
            continue
        report["pages"]+=1
        report["tanlo_lists"][label]={"status":"limited" if total>count else "complete","total":total,"received":count}
        for row in rows:
            ident=row["external_id"]
            if ident in conflicts:continue
            if ident in result:
                old=result[ident]
                if any(old.get(k)!=row.get(k) for k in ("title","buyer","buyer_region")):
                    invalid(report,"DUPLICATE_CONFLICT");conflicts.add(ident);result.pop(ident)
                else:
                    report["duplicates"]+=1
                continue
            result[ident]=row
    if not report["pages"]:
        raise problem("TANLO_EMPTY","Не прочитан ни один открытый список Tanlo.")
    report["unique_cards"]=len(result)
    report["details_limit"]=MAX_DETAILS
    report["details_fetched"]=0
    def order(row):
        checked=previous.get(row["external_id"])
        weight=score(row)
        return (weight<=0,checked is not None,checked.timestamp() if checked else 0,-weight)
    if not stopped:
        for row in sorted(result.values(),key=order)[:MAX_DETAILS]:
            try:
                row.update(parse_detail(r.get(row["url"],HTML),row))
                report["details_fetched"]+=1
            except DiagnosticProblem as exc:
                if exc.code=="SEARCH_DISABLED":raise
                event(report,exc,row["url"])
                if exc.http_status in (401,403,429,503) or exc.code in STOP_CODES:break
    report["details_available"]=sum(bool(row.get("detail_checked_at") or previous.get(row["external_id"])) for row in result.values())
    event(report,problem("TANLO_LIMITED","Использованы только открытые списки Tanlo с ограниченным числом карточек.",
                         "Даты и суммы — сведения агрегатора; статус проверяйте на исходной площадке."),ROOT,severity="warning")
    return list(result.values())
