"""Bounded extraction of labelled fields from anonymous Hayot detail HTML."""
from datetime import datetime, timezone
import re
from urllib.parse import urlsplit
from bs4 import BeautifulSoup
from berja.hayot_collection import LOT, problem, text

FIELDS = {"наименование":"Наименование", "описание":"Описание",
          "код товара":"Код товара", "количество товара":"Количество",
          "модель":"Модель", "каталожный номер":"Каталожный номер",
          "назначение":"Назначение"}
MAX_DETAILS = 3

def parse_detail(raw, row):
    if not LOT.fullmatch(row["url"]):
        raise problem("HAYOT_DETAIL_URL","Неизвестный адрес карточки Hayot.")
    soup=BeautifulSoup(raw,"html.parser")
    canonical=soup.select_one('link[rel="canonical"][href]')
    if canonical and canonical["href"].rstrip("/") != row["url"].rstrip("/"):
        raise problem("HAYOT_DETAIL_ID","Адрес подробной карточки не совпадает.")
    # Read only explicit field/value pairs; scripts, navigation, alerts and
    # template text are not technical evidence.
    for node in soup.select("script,style,nav,aside,.alert"):
        node.decompose()
    facts=[]
    for label in soup.select("label"):
        key=re.sub(r"\s*:\s*$","",text(label,100)).casefold()
        if key not in FIELDS:
            continue
        target=soup.find(id=label.get("for")) if label.get("for") else None
        if target is None:
            container=label.find_parent(class_=re.compile(r"(?:^|\s)(?:form-group|row)(?:\s|$)"))
            target=container.find(["input","textarea"]) if container else None
        if target is None:
            continue
        value=(target.get("value","") if target.name=="input" else text(target,4000))
        value=" ".join(str(value).replace("\x00","").split())[:4000]
        if value and "{{" not in value and "[[" not in value:
            facts.append(FIELDS[key]+": "+value)
    if not any(f.startswith("Наименование: ") for f in facts) or not any(
        f.startswith(("Описание: ","Модель: ","Каталожный номер: ","Назначение: ")) for f in facts):
        raise problem("HAYOT_DETAIL_UNAVAILABLE",
                      "Подробные позиции отсутствуют в публичном HTML (возможно, страница требует JavaScript).",
                      "Сокращённое описание сохранено; при неясном назначении требуется ручная проверка.")
    return {"description":((row.get("description") or "")+"\n"+"\n".join(facts))[:20000],
            "detail_checked_at":datetime.now(timezone.utc)}

def enrich(rows, report, *, score, previous, reader, check_active, remaining):
    from berja.public_procurement import PublicReader
    candidates=[r for r in rows if score(r)>0]
    candidates.sort(key=lambda r:(previous.get(r["external_id"]) is not None,
                                  previous[r["external_id"]].timestamp() if previous.get(r["external_id"]) else 0,
                                  -score(r)))
    report["hayot_details_attempted"]=0
    report["hayot_details_fetched"]=0
    if not candidates or remaining()<5:
        return
    from berja.diagnostics import DiagnosticProblem,event
    try:
        public=PublicReader("https://xt-xarid.uz",reader,check_active)
        for row in candidates[:MAX_DETAILS]:
            if remaining()<=public.delay+2:
                break
            report["hayot_details_attempted"]+=1
            row.update(parse_detail(public.get(row["url"],("text/html","application/xhtml+xml")),row))
            report["hayot_details_fetched"]+=1
    except DiagnosticProblem as exc:
        if exc.code=="SEARCH_DISABLED":
            raise
        report["partial"]=True
        event(report,exc,"https://xt-xarid.uz")
