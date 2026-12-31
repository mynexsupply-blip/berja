"""Public procurement adapters and durable opt-in collection queue."""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
import json
import re
import time
from urllib.parse import urlencode

from berja.catalog import audit
from berja.db import db, jsonb
from berja.diagnostics import DiagnosticProblem, event
from berja.webimport import fetch

API = "https://search.worldbank.org/api/procnotices"
DETAIL = "https://projects.worldbank.org/en/projects-operations/procurement-detail/"
FIELDS = ("id,notice_type,notice_status,project_ctry_name,project_id,project_name,"
          "bid_reference_no,bid_description,contact_organization,submission_deadline_date,"
          "submission_deadline_time,noticedate")
PAGE_SIZE = 1000
MAX_PAGES = 20
MAX_SECONDS = 240
ADAPTERS = {"world_bank", "hayot_public", "tenderinfo_public", "etender_public", "tanlo_public", "tenderinfo_xarid", "tenderinfo_ebirja", "shaffof_public", "cooperation_public"}
ACTIVE_STATUSES = {"published", "revised"}
NOTICE_TYPES = {"invitation for bids", "request for bids", "request for quotations",
                "request for expression of interest", "request for expressions of interest",
                "general procurement notice", "invitation for prequalification",
                "specific procurement notice", "request for proposals",
                "invitation for initial selection", "request for information"}
MONTHS = {m: i for i, m in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(), 1)}


def problem(code, message, advice="Проверьте доступность официального API и повторите сбор."):
    return DiagnosticProblem(message, stage="tender_source", code=code, advice=advice)


def today_uz():
    return datetime.now(ZoneInfo("Asia/Tashkent")).date()


def clean(value, limit):
    return " ".join(value.replace("\x00", "").split())[:limit] if isinstance(value, str) else ""


def source_date(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        if re.fullmatch(r"\d{2}-[A-Za-z]{3}-\d{4}", value):
            day, month, year = value.split("-")
            return date(int(year), MONTHS[month.title()], int(day))
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?)?", value):
            return date.fromisoformat(value[:10])
    except (ValueError, KeyError):
        pass
    return None


def parse_notice(raw):
    if not isinstance(raw, dict):
        raise ValueError("record")
    ident = clean(raw.get("id"), 250)
    title = clean(raw.get("bid_description"), 1000)
    if not re.fullmatch(r"OP[0-9]{1,20}", ident):
        raise ValueError("NO_ID")
    if not title:
        raise ValueError("NO_TITLE")
    if clean(raw.get("project_ctry_name"), 100).casefold() != "uzbekistan":
        raise problem("COUNTRY_FILTER", "API вернул запись не из Узбекистана. Сбор остановлен.")
    typ = clean(raw.get("notice_type"), 150)
    status = clean(raw.get("notice_status"), 100)
    if not typ or not status:
        raise ValueError("NO_STATUS_OR_TYPE")
    deadline = source_date(raw.get("submission_deadline_date"))
    # API gives local time, not a time zone. Never invent a UTC deadline.
    local_time = clean(raw.get("submission_deadline_time"), 20)
    if not deadline or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", local_time):
        local_time = ""
    return dict(external_id=ident, title=title, url=DETAIL+ident,
                buyer=clean(raw.get("contact_organization"), 500),
                reference_no=clean(raw.get("bid_reference_no"), 250),
                project_name=clean(raw.get("project_name"), 500),
                notice_type=typ, notice_status=status,
                published_on=source_date(raw.get("noticedate")),
                deadline_on=deadline, deadline_local_time=local_time)


def read_page(offset):
    url = API + "?" + urlencode({"format":"json", "project_ctry_name":"Uzbekistan",
                                 "rows":PAGE_SIZE, "os":offset, "srt":"id", "order":"desc", "fl":FIELDS})
    try:
        raw = fetch(url, ("application/json", "text/plain"))
        if raw is None:
            raise DiagnosticProblem("API вернул HTTP 404.", stage="tender_source", code="HTTP_404", http_status=404, advice="Проверьте актуальный адрес API.")
        data = json.loads(raw)
        total = int(data["total"])
        records = data.get("procnotices", []) if total == 0 and offset == 0 else data["procnotices"]
        if (not isinstance(records, list) or total < 0 or int(data["os"]) != offset
                or len(records) > PAGE_SIZE or offset+len(records) > total
                or (offset < total and not records)):
            raise ValueError("pagination")
    except (ValueError, TypeError, KeyError, UnicodeError) as exc:
        # DiagnosticProblem subclasses ImportProblem (ValueError in some versions).
        if isinstance(exc, DiagnosticProblem):
            raise
        raise problem("API_FORMAT", "API вернул некорректный JSON или данные пагинации.") from None
    return total, records


def invalid(report, reason):
    report["invalid"] += 1
    reasons=report["invalid_reasons"]
    reasons[reason]=reasons.get(reason,0)+1


def collect_world_bank(report, *, page_reader=None, now=None):
    """Scan the full country result set with an explicit stable ID sort."""
    reader = page_reader or read_page
    cutoff = (now or today_uz()) - timedelta(days=90)
    result = {}
    seen = set()
    offset = 0
    expected_total = None
    previous_id = None
    start = time.monotonic()
    for _ in range(MAX_PAGES):
        if time.monotonic()-start > MAX_SECONDS:
            raise problem("TIME_LIMIT", "Достигнут лимит времени сбора.")
        total, records = reader(offset)
        if expected_total is None:
            expected_total = total
            report["source_total"] = total
        if total != expected_total:
            raise problem("PAGINATION_CHANGED", "Количество записей изменилось во время сбора.")
        report["pages"] += 1
        for raw in records:
            report["received"] += 1
            # Validate country and pagination order even for excluded award records.
            if not isinstance(raw, dict):
                invalid(report,"BAD_RECORD")
                continue
            if clean(raw.get("project_ctry_name"),100).casefold() != "uzbekistan":
                raise problem("COUNTRY_FILTER","API вернул запись не из Узбекистана. Сбор остановлен.")
            raw_id = clean(raw.get("id"),250)
            if re.fullmatch(r"OP[0-9]{1,20}",raw_id):
                if previous_id is not None and raw_id > previous_id:
                    report["partial"] = True
                previous_id = raw_id
                if raw_id in seen:
                    report["duplicates"] += 1
                    continue
                seen.add(raw_id)
            typ = clean(raw.get("notice_type"),150).casefold()
            if typ and typ not in NOTICE_TYPES:
                report["excluded"] += 1
                continue
            try:
                row = parse_notice(raw)
            except ValueError as exc:
                if isinstance(exc, DiagnosticProblem):
                    raise
                reason=str(exc)
                invalid(report,reason if reason in {"NO_ID","NO_TITLE","NO_STATUS_OR_TYPE"} else "BAD_RECORD")
                continue
            ident = row["external_id"]
            # Keep recent/current actionable notices; retain closed status updates for existing rows.
            recent = any(d and d >= cutoff for d in (row["published_on"], row["deadline_on"]))
            row["track"] = recent and row["notice_status"].casefold() in ACTIVE_STATUSES
            if not row["track"]:
                report["excluded"] += 1
            result[ident] = row
        offset += len(records)
        if offset >= total:
            if report["duplicates"] or report["invalid"]:
                report["partial"] = True
            if report["partial"]:
                event(report,problem("INCOMPLETE_COVERAGE","API содержал повторяющиеся, неполные или несортированные записи; охват не гарантирован.",
                                     "Допустимые записи сохранены. Повторите сбор позже."),API,severity="warning")
            return list(result.values())
        time.sleep(0.15)
    raise problem("PAGE_LIMIT", "Достигнут лимит страниц. Неполный обход не записан.")


def new_report():
    return {**dict.fromkeys(("pages","source_total","received","invalid","excluded","duplicates",
                            "inserted","updated","unchanged"), 0),
            "partial":False,"events":[],"invalid_reasons":{}}


def queue(conn, source_id, *, scheduled=False):
    return conn.execute("""INSERT INTO tender_jobs(source_id,scheduled) SELECT id,%s FROM tender_sources WHERE id=%s AND in_scope AND search_enabled
        ON CONFLICT (source_id) WHERE status IN ('queued','processing') DO NOTHING
        RETURNING id""",(scheduled,source_id)).fetchone()


def enqueue_due():
    with db() as conn:
        row = conn.execute("""SELECT id FROM tender_sources s WHERE in_scope AND enabled AND search_enabled AND adapter=ANY(%s)
            AND next_run_at<=now() AND NOT EXISTS (SELECT 1 FROM tender_jobs j WHERE j.source_id=s.id
            AND j.status IN ('queued','processing')) ORDER BY next_run_at,id
            LIMIT 1 FOR UPDATE SKIP LOCKED""",(list(ADAPTERS),)).fetchone()
        if not row:
            return False
        job = queue(conn,row["id"],scheduled=True)
        if job:
            conn.execute("UPDATE tender_sources SET next_run_at=now()+interval '24 hours' WHERE id=%s",(row["id"],))
        return bool(job)


def claim():
    with db() as conn:
        conn.execute("""UPDATE tender_jobs SET status='failed',error='WORKER_INTERRUPTED: Сбор прерван. Запустите повторно.',
            finished_at=now() WHERE status='processing' AND started_at<now()-interval '20 minutes'""")
        return conn.execute("""UPDATE tender_jobs SET status='processing',started_at=now()
            WHERE id=(SELECT j.id FROM tender_jobs j JOIN tender_sources s ON s.id=j.source_id
                WHERE j.status='queued' AND s.in_scope AND s.search_enabled ORDER BY j.id LIMIT 1 FOR UPDATE OF j SKIP LOCKED)
            RETURNING *""").fetchone()


def persist(conn, source_id, data, report):
    keys = ("title","description","url","buyer","reference_no","project_name","notice_type","notice_status",
            "published_on","deadline_on","deadline_local_time","origin_name","origin_url",
            "budget_amount","budget_currency","buyer_region")
    dates={"published_on","deadline_on"}
    ai_policy=conn.execute("SELECT enabled,minimum_match_weight FROM tender_ai_policy WHERE id=1").fetchone()
    ai_matcher=None
    ai_rules=[]
    if ai_policy and ai_policy["enabled"]:
        from berja.search_dictionary import Matcher,vocabulary
        ai_matcher=Matcher(vocabulary(conn))
        from berja.tender_relevance import load_search_rules,exclusion_reason
        ai_rules=load_search_rules(conn)
    for row in data:
        existing = conn.execute("SELECT * FROM tenders WHERE source_id=%s AND external_id=%s FOR UPDATE",
                                (source_id,row["external_id"])).fetchone()
        # Summary-only observations must not erase previously verified detail fields.
        if existing and existing["origin_name"] and row.get("origin_name") and existing["origin_name"]!=row["origin_name"]:
            invalid(report,"DUPLICATE_CONFLICT")
            report["partial"]=True
            continue
        # Aggregator summaries always carry an empty status; this is missing
        # evidence and must never reopen an explicitly closed saved procedure.
        if existing and not row.get("notice_status") and existing["notice_status"]:
            row={**row,"notice_status":existing["notice_status"]}
        if existing and row.get("_summary_only") and existing["detail_checked_at"]:
            row={**row,"description":existing["description"]}
        values = tuple(row.get(k,existing[k] if existing else None if k in dates else "") for k in keys)
        ai_candidate=bool(ai_matcher and row.get("track") and not exclusion_reason((row.get("title") or "")+" "+(row.get("description") or ""),ai_rules) and max((h["weight"] for h in ai_matcher.match((row.get("title") or "")+" "+(row.get("description") or ""))),default=0)>=ai_policy["minimum_match_weight"])
        checked=row.get("origin_checked_at",existing["origin_checked_at"] if existing else None)
        detail_checked=row.get("detail_checked_at",existing["detail_checked_at"] if existing else None)
        if not existing:
            if not row["track"]:
                continue
            # Column names come only from the fixed tuple above.
            conn.execute(f"""INSERT INTO tenders(source_id,external_id,{','.join(keys)},last_seen_at,ingest_method,origin_checked_at,detail_checked_at)
                VALUES(%s,%s,{','.join(['%s']*len(keys))},now(),'collector',%s,%s)""",
                (source_id,row["external_id"],*values,checked,detail_checked))
            report["inserted"] += 1
            if ai_candidate:
                from berja.tender_ai import queue
                tender_id=conn.execute("SELECT id FROM tenders WHERE source_id=%s AND external_id=%s",(source_id,row["external_id"])).fetchone()["id"]
                queue(conn,tender_id)
        elif existing["ingest_method"]!="collector" or any(existing[k] != v for k,v in zip(keys,values)):
            conn.execute(f"""UPDATE tenders SET {','.join(k+'=%s' for k in keys)},
                updated_at=now(),last_seen_at=now(),ingest_method='collector',origin_checked_at=%s,detail_checked_at=%s WHERE id=%s""",(*values,checked,detail_checked,existing["id"]))
            report["updated"] += 1
            if ai_candidate:
                from berja.tender_ai import queue
                queue(conn,existing["id"])
        else:
            conn.execute("UPDATE tenders SET last_seen_at=now(),origin_checked_at=%s,detail_checked_at=%s WHERE id=%s",(checked,detail_checked,existing["id"]))
            report["unchanged"] += 1


def persist_tenderinfo(conn, source_id, data, report):
    """Don't overwrite direct Shaffof facts with a summary from TenderInfo."""
    from berja.shaffof_collection import mc_link_id
    from berja.public_procurement import ORIGINS
    mc=conn.execute("SELECT id FROM tender_sources WHERE in_scope AND url='https://tender.mc.uz' AND adapter='shaffof_public'").fetchone()
    other=[]
    for row in data:
        if not mc or row.get("origin_name")!=ORIGINS["shaffof"][0]:
            other.append(row);continue
        direct=conn.execute("""SELECT * FROM tenders WHERE source_id=%s AND external_id=%s
            AND ingest_method='collector' FOR UPDATE""",(mc["id"],row["external_id"])).fetchone()
        if not direct or not mc_link_id(direct["url"]) or not direct["url"].startswith("https://shaffofxarid.uz/"):
            other.append(row);continue
        if row.get("origin_url") and mc_link_id(row["origin_url"])!=mc_link_id(direct["url"]):
            invalid(report,"DUPLICATE_CONFLICT");report["partial"]=True;continue
        is_new=direct["tenderinfo_url"]!=row["url"]
        conn.execute("UPDATE tenders SET tenderinfo_url=%s,tenderinfo_seen_at=now() WHERE id=%s",
                     (row["url"],direct["id"]))
        report["updated" if is_new else "unchanged"]+=1
        report["shared_matched"]=report.get("shared_matched",0)+1
    persist(conn,source_id,other,report)


def persist_shaffof(conn, source_id, ti_id, data, report):
    """Promote an exact TenderInfo match without replacing its ID or feedback."""
    from berja.shaffof_collection import mc_link_id
    from berja.public_procurement import ORIGINS,TI
    confirmed=[]
    for row in data:
        ident=row["external_id"]
        direct=conn.execute("SELECT * FROM tenders WHERE source_id=%s AND external_id=%s FOR UPDATE",
                            (source_id,ident)).fetchone()
        proxy=conn.execute("""SELECT * FROM tenders WHERE source_id=%s AND external_id=%s
            AND ingest_method='collector' AND origin_name=%s AND url=%s FOR UPDATE""",
            (ti_id,ident,ORIGINS["shaffof"][0],TI+"/lot/"+ident)).fetchone()
        # A manually supplied or ambiguous same-ID card is never silently merged.
        if direct and (direct["ingest_method"]!="collector" or
                       mc_link_id(direct["url"])!=mc_link_id(row["url"]) or proxy):
            invalid(report,"DUPLICATE_CONFLICT");report["partial"]=True;continue
        if proxy:
            if proxy["origin_url"] and mc_link_id(proxy["origin_url"])!=mc_link_id(row["url"]):
                invalid(report,"DUPLICATE_CONFLICT");report["partial"]=True;continue
            conn.execute("""UPDATE tenders SET source_id=%s,tenderinfo_url=url,
                tenderinfo_seen_at=last_seen_at WHERE id=%s""",(source_id,proxy["id"]))
            report["promoted"]=report.get("promoted",0)+1
        persist(conn,source_id,[row],report)
        confirmed.append(ident)
    # A missing record is not proven closed. Do not present old records
    # as confirmed active after a new successful snapshot failed to see them.
    unconfirm_shaffof(conn,source_id,confirmed,report)


def unconfirm_shaffof(conn,source_id,confirmed,report):
    n=conn.execute("""UPDATE tenders SET notice_status='',updated_at=now()
        WHERE source_id=%s AND ingest_method='collector' AND notice_status='published'
        AND url ~ '^https://shaffofxarid[.]uz/tender/(tenders|best-offer|invitation)/[0-9]{1,25}$'
        AND NOT (external_id=ANY(%s))""",(source_id,confirmed)).rowcount
    if n:report["unconfirmed"]=n


def run_once():
    enqueue_due()
    job = claim()
    if not job:
        return False
    report = new_report()
    source=None
    storage_source_id=job["source_id"]
    ti_lock_id=None
    write_mode="normal"
    try:
        with db() as conn:
            source = conn.execute("SELECT * FROM tender_sources WHERE id=%s AND in_scope",(job["source_id"],)).fetchone()
        if not source or source["adapter"] not in ADAPTERS:
            raise problem("NO_ADAPTER","Нет реализованного адаптера для площадки.")
        def check_active():
            with db() as conn:
                active=conn.execute("""SELECT 1 FROM tender_jobs j JOIN tender_sources s ON s.id=j.source_id
                    WHERE j.id=%s AND j.status='processing' AND s.in_scope AND s.search_enabled""",(job["id"],)).fetchone()
            if not active:
                raise problem("SEARCH_DISABLED","Сбор остановлен: поиск отключён.")
        check_active()
        if source["adapter"]=="world_bank":
            def checked_reader(offset):
                check_active()
                return read_page(offset)
            data = collect_world_bank(report,page_reader=checked_reader)
        elif source["adapter"]=="hayot_public":
            from berja.hayot_collection import collect_hayot
            from berja.search_dictionary import Matcher,vocabulary
            with db() as conn:
                matcher=Matcher(vocabulary(conn))
                previous={r["external_id"]:r["detail_checked_at"] for r in conn.execute(
                    "SELECT external_id,detail_checked_at FROM tenders WHERE source_id=%s AND detail_checked_at IS NOT NULL",
                    (source["id"],)).fetchall()}
            def score(row):
                return max((h["weight"] for h in matcher.match(row["title"]+" "+row.get("description",""))),default=0)
            with db() as conn:
                next_pages={r["section"]:r["next_page"] for r in conn.execute(
                    "SELECT section,next_page FROM tender_collection_progress WHERE source_id=%s",
                    (source["id"],)).fetchall()}
            data = collect_hayot(report,check_active=check_active,score=score,previous=previous,next_pages=next_pages)
        elif source["adapter"]=="cooperation_public":
            if source["url"]!="https://new.cooperation.uz":
                raise problem("ORIGIN_MISMATCH","Канал не соответствует новому Кооперационному порталу.")
            from berja.cooperation_collection import collect_cooperation
            from berja.search_dictionary import Matcher,vocabulary
            with db() as conn:
                matcher=Matcher(vocabulary(conn))
                previous={r["external_id"]:r["detail_checked_at"] for r in conn.execute(
                    "SELECT external_id,detail_checked_at FROM tenders WHERE source_id=%s AND detail_checked_at IS NOT NULL",
                    (job["source_id"],)).fetchall()}
            def score(row):
                return max((h["weight"] for h in matcher.match(row["title"])),default=0)
            data=collect_cooperation(report,check_active=check_active,score=score,previous=previous)
        elif source["adapter"]=="etender_public":
            from berja.etender_collection import collect_etender
            from berja.search_dictionary import Matcher,vocabulary
            with db() as conn:
                matcher=Matcher(vocabulary(conn))
                previous={r["external_id"]:r["detail_checked_at"] for r in conn.execute(
                    "SELECT external_id,detail_checked_at FROM tenders WHERE source_id=%s AND detail_checked_at IS NOT NULL",
                    (job["source_id"],)).fetchall()}
            def score(row):
                return max((h["weight"] for h in matcher.match(row["title"]+" "+row.get("_category",""))),default=0)
            data=collect_etender(report,check_active=check_active,score=score,previous=previous)
        elif source["adapter"]=="tanlo_public":
            from berja.tanlo_collection import collect_tanlo
            from berja.search_dictionary import Matcher,vocabulary
            with db() as conn:
                matcher=Matcher(vocabulary(conn))
                previous={r["external_id"]:r["detail_checked_at"] for r in conn.execute(
                    "SELECT external_id,detail_checked_at FROM tenders WHERE source_id=%s AND detail_checked_at IS NOT NULL",
                    (job["source_id"],)).fetchall()}
            def score(row):
                return max((h["weight"] for h in matcher.match(row["title"])),default=0)
            data=collect_tanlo(report,check_active=check_active,score=score,previous=previous)
        elif source["adapter"]=="shaffof_public":
            if source["url"]!="https://tender.mc.uz":
                raise problem("ORIGIN_MISMATCH","Канал не соответствует утверждённой площадке.")
            from berja.shaffof_collection import collect_shaffof
            from berja.public_procurement import collect_tenderinfo,TI
            from berja.search_dictionary import Matcher,vocabulary
            with db() as conn:
                canonical=conn.execute("SELECT id FROM tender_sources WHERE url=%s AND in_scope AND adapter='tenderinfo_public'",(TI,)).fetchone()
                if not canonical:raise problem("NO_ADAPTER","Канонический источник TenderInfo недоступен.")
                ti_lock_id=canonical["id"]
            try:
                data=collect_shaffof(report,check_active=check_active)
                write_mode="shaffof"
            except DiagnosticProblem as exc:
                if exc.code=="SEARCH_DISABLED":raise
                # Use the already approved indirect channel if the direct
                # endpoint cannot provide even one page; never bypass a block.
                report["direct_failure"]=exc.code
                event(report,exc,"https://api.shaffofxarid.uz",severity="warning")
                report["partial"]=True
                report["direct_channel"]=False
                storage_source_id=ti_lock_id
                with db() as conn:
                    matcher=Matcher(vocabulary(conn))
                    previous={r["external_id"]:r["origin_checked_at"] for r in conn.execute(
                        "SELECT external_id,origin_checked_at FROM tenders WHERE source_id=%s AND origin_url<>''",
                        (ti_lock_id,)).fetchall()}
                def score(row):
                    return max((h["weight"] for h in matcher.match(row["title"])),default=0)
                data=collect_tenderinfo(report,check_active=check_active,score=score,previous=previous,origin="shaffof")
                write_mode="tenderinfo"
        elif source["adapter"] in {"tenderinfo_public","tenderinfo_xarid","tenderinfo_ebirja"}:
            from berja.public_procurement import collect_tenderinfo, ORIGIN_CHANNELS, TI
            from berja.search_dictionary import Matcher,vocabulary
            with db() as conn:
                target=ORIGIN_CHANNELS.get(source["adapter"])
                if target:
                    if source["url"]!=target[0]:
                        raise problem("ORIGIN_MISMATCH","Канал не соответствует утверждённой площадке.")
                    canonical=conn.execute("SELECT id FROM tender_sources WHERE url=%s AND in_scope AND adapter='tenderinfo_public'",(TI,)).fetchone()
                    if not canonical:
                        raise problem("NO_ADAPTER","Канонический источник TenderInfo недоступен.")
                    storage_source_id=canonical["id"]
                matcher=Matcher(vocabulary(conn))
                previous={r["external_id"]:r["origin_checked_at"] for r in conn.execute(
                    "SELECT external_id,origin_checked_at FROM tenders WHERE source_id=%s AND origin_url<>''",
                    (storage_source_id,)).fetchall()}
            def score(row):
                return max((h["weight"] for h in matcher.match(row["title"])),default=0)
            data=collect_tenderinfo(report,check_active=check_active,score=score,previous=previous,
                                    origin=target[1] if target else None)
            write_mode="tenderinfo"
        with db() as conn:
            # Serialize writes to the shared TenderInfo store even when
            # separate origin jobs run concurrently. The canonical switch
            # can be off: the targeted job owns its independent permission.
            lock_id=ti_lock_id or (storage_source_id if storage_source_id!=job["source_id"] else None)
            if lock_id and lock_id!=job["source_id"]:
                canonical=conn.execute("SELECT in_scope,adapter FROM tender_sources WHERE id=%s FOR UPDATE",
                                       (lock_id,)).fetchone()
                if not canonical or not canonical["in_scope"] or canonical["adapter"]!="tenderinfo_public":
                    raise problem("NO_ADAPTER","Канонический источник TenderInfo недоступен.")
            # Lock source before job, in the same order as the master switch.
            current=conn.execute("SELECT in_scope,search_enabled FROM tender_sources WHERE id=%s FOR UPDATE",(job["source_id"],)).fetchone()
            locked=conn.execute("SELECT status FROM tender_jobs WHERE id=%s FOR UPDATE",(job["id"],)).fetchone()
            if not current or not current["in_scope"] or not current["search_enabled"] or locked["status"] != "processing":
                return True
            if write_mode=="shaffof":
                persist_shaffof(conn,storage_source_id,ti_lock_id,data,report)
            elif write_mode=="tenderinfo":
                persist_tenderinfo(conn,storage_source_id,data,report)
                if source["adapter"]=="shaffof_public":
                    unconfirm_shaffof(conn,job["source_id"],[],report)
            else:
                persist(conn,storage_source_id,data,report)
            if source["adapter"]=="hayot_public":
                from berja.hayot_collection import SECTIONS
                for section,state in report.get("pagination",{}).items():
                    if section in SECTIONS:
                        conn.execute("""INSERT INTO tender_collection_progress(source_id,section,next_page)
                            VALUES(%s,%s,%s) ON CONFLICT(source_id,section)
                            DO UPDATE SET next_page=excluded.next_page,updated_at=now()""",
                            (source["id"],section,state["next_page"]))
            conn.execute("UPDATE tender_jobs SET status=%s,report=%s,finished_at=now() WHERE id=%s",
                         ("partial" if report["partial"] else "complete",jsonb(report),job["id"]))
    except Exception as exc:
        if not isinstance(exc, DiagnosticProblem):
            exc = problem("WORKER_ERROR","Ошибка обработчика: "+type(exc).__name__+".",
                          "Проверьте журнал worker и повторите сбор.")
        # The transaction rolls back on persistence failure; do not claim committed writes.
        report.update(inserted=0,updated=0,unchanged=0)
        for key in ("promoted","shared_matched","unconfirmed"):
            if key in report:report[key]=0
        event(report,exc,API if source and source["adapter"]=="world_bank" else "")
        with db() as conn:
            conn.execute("""UPDATE tender_jobs SET status='failed',error=%s,report=%s,finished_at=now()
                WHERE id=%s AND status='processing'""",(exc.code+": "+str(exc),jsonb(report),job["id"]))
    return True

