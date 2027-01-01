"""Durable job queue. One worker by default, can safely claim distinct jobs."""
import hashlib
import json
import base64
import time
import logging
from itertools import islice

from berja.db import db,jsonb
from berja.importers import file_drafts,ImportProblem
from berja.webimport import public_url,page_drafts
from berja.gemini import enrich, enabled, GeminiProblem
from berja.crawler import crawl, document_kind, verify_document
from berja.catalog_cards import extract_cards, merge_cards, advertised_count
from berja.diagnostics import DiagnosticProblem, event, safe_url, network_problem
from berja.importers import Draft
from berja.import_policy import load_policy, category_for, category_for_record, relevant_text, exact
from berja.auto_import import approve
from berja.catalog import audit
from psycopg import IntegrityError

def claim():
    with db() as conn:
        # A killed worker leaves a recoverable job. Avoid unlimited automatic retries.
        conn.execute("""UPDATE import_jobs SET status='failed',error='Обработка прервана. Запустите повторно.',finished_at=now()
            WHERE status='processing' AND started_at < now()-interval '30 minutes'""")
        return conn.execute("""UPDATE import_jobs SET status='processing',started_at=now()
          WHERE id=(SELECT id FROM import_jobs WHERE status='queued' ORDER BY id FOR UPDATE SKIP LOCKED LIMIT 1)
          RETURNING *""").fetchone()

def new_report():
    return {**{k:0 for k in ("pages","page_errors","filtered","duplicates","ai_requests","ai_errors","ai_skipped","approved","pending","found_direct","found_ai","documents","parse_errors")},
        "version":2,"events":[],"page_results":[],"filter_reasons":{},"skip_reasons":{},"ai_usage":{}}

def bump(report,field,reason):
    values=report.setdefault(field,{})
    values[reason]=values.get(reason,0)+1

def web_drafts(pages, policy, report):
    budget=100
    deadline=time.monotonic()+720
    try: ai_enabled=enabled()
    except (ValueError,OSError):
        ai_enabled=False
        event(report,GeminiProblem("Не удалось прочитать настройки Gemini.",code="SETTINGS_ERROR",advice="Проверьте настройки AI на сервере.",fatal=True))
    stop_reason="AI_DISABLED" if not ai_enabled else ""
    try:
        from berja.ai_settings import load as load_ai
        ai_config=load_ai()
        report["gemini_model"]=ai_config.get("model","")
        if not ai_enabled and ai_config.get("enabled") and not ai_config.get("key"):
            stop_reason="MISSING_KEY"
    except (OSError,ValueError,TypeError):
        stop_reason="SETTINGS_ERROR"
    report["ai_request_limit"]=100
    consecutive_errors=0
    seen=set()
    records={}
    card_groups={}
    prepared=[]
    report.setdefault("ai_usage",{})
    def info(url):
        if url not in records:
            records[url]={"url":safe_url(url),"kind":document_kind(url) or "html","cards":0,"direct":0,"ai":0,"filtered":0,"skipped":0,"errors":0}
            report.setdefault("page_results",[]).append(records[url])
        return records[url]
    def filtered(url,reason):
        report["filtered"]+=1;info(url)["filtered"]+=1;bump(report,"filter_reasons",reason)
    def accept(d,url):
        category=category_for_record(d.payload.get("name",""),d.raw)
        if category not in policy.categories:
            filtered(url,"Категория не распознана или отключена")
            return None
        key=tuple(exact(d.payload.get(k,"")) for k in ("name","brand","model","identifier"))+(d.raw.get("identifier_kind",""),json.dumps(d.raw.get("specifications",{}),sort_keys=True))
        if key in seen:
            report["duplicates"]+=1
            return None
        seen.add(key)
        method=d.raw.get("method")
        if method=="gemini":
            report["found_ai"]=report.get("found_ai",0)+1;info(url)["ai"]+=1
        else:
            report["found_direct"]=report.get("found_direct",0)+1;info(url)["direct"]+=1
        return Draft(url+" · "+d.locator,{**d.raw,"url":url,"category":category},d.payload)
    # First extract deterministic card data on ALL pages, even if Gemini is disabled/quota exhausted.
    # This merges the list and detail pages before writing one product to the database.
    for url,data in pages:
        row=info(url)
        kind=document_kind(url)
        try:
            if kind:
                verify_document(kind,data)
                report["documents"]=report.get("documents",0)+1
                if kind=="pdf":
                    originals=list(islice(file_drafts("pdf",data),10001))
                    if len(originals)>10000: raise ImportProblem("Более 10 000 фрагментов PDF; разделите файл.")
                    if any(d.raw.get("notice") for d in originals):
                        event(report,DiagnosticProblem("В PDF есть страницы без текста.",stage="document",code="PDF_OCR_REQUIRED",advice="Для таких страниц требуется OCR."),url,severity="warning")
                        row["errors"]+=1;report["parse_errors"]=report.get("parse_errors",0)+1
                    originals=[d for d in originals if d.raw.get("text")]
                else:
                    # Public linked spreadsheets are parsed locally like a private upload.
                    originals=list(islice((d for d in table_drafts(kind,data,policy,report) if d.payload),10001))
                    if len(originals)>10000: raise ImportProblem("Более 10 000 строк; разделите файл.")
                    if not originals:
                        event(report,DiagnosticProblem("В таблице не найдены распознаваемые товарные колонки.",stage="document",code="UNKNOWN_COLUMNS",advice="Загрузите файл вручную и проверьте заголовки."),url,severity="warning")
                        row["errors"]+=1;report["parse_errors"]=report.get("parse_errors",0)+1
                prepared.append((url,originals))
                continue
            cards=extract_cards(url,data)
            row["cards"]=len(cards)
            for card in cards:
                key=(card.raw["product_url"],exact(card.payload.get("model","")))
                if key in card_groups:
                    merged=merge_cards(card_groups[key],card)
                    if merged:
                        card_groups[key]=merged
                        report["duplicates"]+=1
                    else:
                        # Preserve both conflicting observations and do not auto-accept either on ambiguity.
                        old=card_groups[key]
                        old.raw["spec_conflicts"]={"identity":["Сведения списка и карточки различаются"]}
                        card.raw["spec_conflicts"]={"identity":["Сведения списка и карточки различаются"]}
                        card_groups[(key[0],key[1],url)]=card
                else: card_groups[key]=card
            # SANY's complete catalogue cards and detail template are directly verified.
            # Other sites still use Gemini on remaining HTML evidence.
            from urllib.parse import urlsplit
            if cards and urlsplit(url).hostname in ("sanyasia.uz","www.sanyasia.uz") and all(c.payload.get("brand")=="SANY" for c in cards):
                expected=advertised_count(data)
                if expected is not None:
                    row["advertised_cards"]=expected
                    if expected==len(cards): continue
                    event(report,DiagnosticProblem("Количество распознанных карточек не совпало с числом моделей на сайте.",
                        stage="parse",code="CARD_COUNT_MISMATCH",advice="BERJA продолжит анализ текста; проверьте неполный результат.",
                        details={"advertised":expected,"parsed":len(cards)}),url,severity="warning")
                    row["errors"]+=1;report["parse_errors"]=report.get("parse_errors",0)+1
                elif any(c.raw.get("detail") for c in cards): continue
            prepared.append((url,list(page_drafts(data))))
        except Exception as exc:
            if isinstance(exc,DiagnosticProblem): problem=exc
            elif isinstance(exc,ImportProblem): problem=DiagnosticProblem(str(exc),stage="document" if kind else "parse",code="PARSE_ERROR",advice="Проверьте структуру или формат каталога.")
            else: problem=DiagnosticProblem("Не удалось разобрать содержимое: "+type(exc).__name__,stage="document" if kind else "parse",code="PARSE_ERROR",advice="Возможно, файл повреждён или формат не поддерживается.")
            event(report,problem,url)
            report["parse_errors"]=report.get("parse_errors",0)+1;row["errors"]+=1
            if kind: continue
            # Existing zero/noise counter remains useful; errors are separately visible.
            filtered(url,"Нет доступного товарного текста")
    for card in card_groups.values():
        accepted=accept(card,card.raw["url"])
        if accepted: yield accepted
    for url,originals in prepared:
        for original in originals:
            if original.payload:
                results=[original]
            elif not relevant_text(original.raw.get("text","")):
                filtered(url,"Нет признаков промышленной продукции")
                continue
            elif not ai_enabled or budget<=0 or time.monotonic()>=deadline:
                reason=stop_reason or ("REQUEST_LIMIT" if budget<=0 else "AI_TIME_LIMIT")
                report["ai_skipped"]+=1;info(url)["skipped"]+=1;bump(report,"skip_reasons",reason)
                continue
            else:
                budget-=1
                report["ai_requests"]+=1
                try:
                    results=enrich(original,policy,metrics=report["ai_usage"])
                    consecutive_errors=0
                except GeminiProblem as exc:
                    report["ai_errors"]+=1;info(url)["errors"]+=1
                    event(report,exc,url,original.locator)
                    consecutive_errors+=1
                    if exc.fatal or consecutive_errors>=3:
                        ai_enabled=False
                        stop_reason=exc.code if exc.fatal else "AI_ERROR_LIMIT"
                    continue
                if not results: filtered(url,"AI не подтвердил товар по источнику")
            for d in results:
                accepted=accept(d,url)
                if accepted: yield accepted
    if report.get("ai_skipped"):
        for reason,count in report.get("skip_reasons",{}).items():
            message={
                "AI_DISABLED":"Gemini отключён или ключ не настроен.",
                "MISSING_KEY":"Ключ Gemini не настроен.",
                "SETTINGS_ERROR":"Настройки Gemini недоступны.",
                "REQUEST_LIMIT":"Достигнут лимит BERJA: 100 AI-запросов.",
                "AI_TIME_LIMIT":"Достигнут лимит времени AI-обработки.",
                "AI_ERROR_LIMIT":"AI остановлен после трёх последовательных ошибок.",
            }.get(reason,"AI остановлен после ошибки "+reason+".")
            event(report,DiagnosticProblem(message+" Пропущено фрагментов: "+str(count),
                stage="gemini",code=reason,advice="Проверьте настройки или причину ошибки и обработайте сохранённый снимок."),severity="warning")

def table_drafts(kind, raw, policy, report):
    # File contents are private. Never call Gemini for these formats.
    seen=set()
    for d in file_drafts(kind,raw):
        if kind in ("xlsx","xls","csv") and d.payload:
            # The original column headers reveal whether the code is a manufacturer
            # number or supplier SKU. Generic "article/code" remains ambiguous.
            id_kind=""
            for key,value in d.raw.items():
                label=key.split(". ",1)[-1].strip().casefold()
                if value!=d.payload.get("identifier"): continue
                if label in ("mpn","oem","oem number","part number","part no","part no.","partnumber","каталожный номер","номер детали","номер по каталогу","артикул производителя"):
                    id_kind="MPN"
                elif label=="sku": id_kind="SKU"
            category=category_for(d.payload.get("name",""))
            if category and category not in policy.categories:
                report["filtered"]+=1
                continue
            specs={"Технические характеристики":d.payload["description"]} if d.payload.get("description") else {}
            key=json.dumps(d.payload,sort_keys=True)
            if key in seen:
                report["duplicates"]+=1
                continue
            seen.add(key)
            d=Draft(d.locator,{**d.raw,"method":"table","identifier_kind":id_kind,
                "category":category,"specifications":specs},d.payload)
        yield d

def process(job,report=None):
    if report is None: report=new_report()
    with db() as conn:
        policy=load_policy(conn)
        source=conn.execute("SELECT * FROM catalog_sources WHERE id=%s",(job['source_id'],)).fetchone()
        document=conn.execute("SELECT * FROM documents WHERE id=%s AND source_id=%s",(job['document_id'],source["id"])).fetchone() if job['document_id'] else None
    report["policy"]=policy.model_dump()
    report["version"]=2
    explicit_reprocess=bool(source["kind"]=="website" and document)
    if source['kind']=='website':
        if explicit_reprocess:
            raw=bytes(document["contents"])
            if document["filename"]=="crawl.json":
                pages=[(p["url"],base64.b64decode(p["html_b64"],validate=True)) for p in json.loads(raw)["pages"]]
            else: pages=[(source["url"],raw)]
            # Snapshots are generated by BERJA. Recheck same-origin URL syntax.
            origin=public_url(source["url"]).hostname
            if any(public_url(url).hostname!=origin for url,_ in pages):
                raise ImportProblem("Снимок содержит URL другого домена.")
            truncated=len(pages)>policy.max_pages
            pages=pages[:policy.max_pages]
            errors=[]
        else:
            pages,errors,truncated=crawl(source['url'],max_pages=policy.max_pages)
            raw=json.dumps({"pages":[{"url":url,"html_b64":base64.b64encode(data).decode("ascii")} for url,data in pages]},sort_keys=True).encode()
        checksum=hashlib.sha256(raw).hexdigest()
        report.update(pages=sum(not bool(document_kind(url)) for url,_ in pages),
            page_errors=sum(e.get("severity","error")=="error" for e in errors),limit_reached=truncated or any(e.get("code") in ("DOCUMENT_LIMIT","SNAPSHOT_LIMIT","PAGE_LIMIT","CRAWL_TIMEOUT") for e in errors))
        report["documents"]=sum(bool(document_kind(url)) for url,_ in pages)
        # web_drafts increments parsed documents, so track found files separately.
        report["documents_found"]=report["documents"];report["documents"]=0
        report["events"].extend(errors[:500])
        if not pages: raise DiagnosticProblem("Нет доступных страниц каталога.",stage="website",code="NO_PAGES",advice="Проверьте ошибки обхода.")
        # Persist downloaded data BEFORE AI, so even a failed parser can reprocess it.
        if not explicit_reprocess:
            with db() as conn:
                document=conn.execute("""INSERT INTO documents(source_id,filename,checksum,contents) VALUES(%s,%s,%s,%s)
                  ON CONFLICT(source_id,checksum) DO NOTHING RETURNING id""",(source["id"],"crawl.json",checksum,raw)).fetchone()
                if not document:
                    document=conn.execute("SELECT id FROM documents WHERE source_id=%s AND checksum=%s",(source["id"],checksum)).fetchone()
                conn.execute("UPDATE import_jobs SET document_id=%s,report=%s WHERE id=%s AND status='processing'",(document["id"],jsonb(report),job["id"]))
        if not explicit_reprocess:
            # Avoid paid AI calls when identical snapshot has already been processed successfully under the same policy.
            with db() as conn:
                prior=conn.execute("""SELECT j.id,j.document_id FROM import_jobs j JOIN documents d ON d.id=j.document_id
                    WHERE j.source_id=%s AND d.checksum=%s AND j.status IN ('review','complete')
                    AND j.report->'policy'=%s AND j.report->>'version'='2'
                    AND j.report->>'ai_errors'='0' AND j.report->>'ai_skipped'='0'
                    AND j.report->>'page_errors'='0' AND j.report->>'parse_errors'='0' AND j.report->>'candidate_limit'='false' AND j.report->>'limit_reached'='false'
                    ORDER BY j.id DESC LIMIT 1""",(source["id"],checksum,jsonb(policy.model_dump()))).fetchone()
                if prior:
                    conn.execute("UPDATE import_jobs SET status='duplicate',document_id=%s,report=%s,finished_at=now() WHERE id=%s AND status='processing'",
                        (prior["document_id"],jsonb({**report,"duplicate_of":prior["id"]}),job["id"]))
                    return
        # Bounded without raising "empty import" on correctly filtered sites.
        drafts=[]
        report["candidate_limit"]=False
        for draft in web_drafts(pages,policy,report):
            if len(drafts)>=10000:
                report["candidate_limit"]=True
                break
            drafts.append(draft)
    else:
        if not document: raise ImportProblem('Файл отсутствует.')
        raw=bytes(document['contents'])
        checksum=document['checksum']
        drafts=[]
        try:
            for draft in table_drafts(source["kind"],raw,policy,report):
                if len(drafts)>=10000: raise ImportProblem("Более 10 000 кандидатов. Разделите источник.")
                drafts.append(draft)
        except ImportProblem as exc:
            raise DiagnosticProblem(str(exc),stage="document",code="FILE_PARSE",advice="Проверьте формат, защиту паролем и размер файла.") from None
        except Exception as exc:
            raise DiagnosticProblem("Не удалось разобрать файл: "+type(exc).__name__,stage="document",code="INVALID_FILE",advice="Проверьте, что файл не повреждён и соответствует расширению.") from None
        if not drafts:
            event(report,DiagnosticProblem("В файле не найдены товарные строки.",stage="document",code="EMPTY_CATALOG",advice="Проверьте заголовки столбцов, формат и выбранные категории."),severity="warning")
        for draft in drafts:
            if draft.raw.get("notice"):
                event(report,DiagnosticProblem(draft.raw["notice"],stage="document",code="PDF_OCR_REQUIRED",advice="Для сканированных страниц требуется OCR."),locator=draft.locator,severity="warning")
            elif not draft.payload and source["kind"] in ("xlsx","csv","xls"):
                bump(report,"filter_reasons","Нераспознанная структура строки; оставлена для проверки")
    with db() as conn:
        conn.execute("UPDATE import_jobs SET report=%s WHERE id=%s AND status='processing'",(jsonb(report),job["id"]))
    with db() as conn:
        current=conn.execute("SELECT status FROM import_jobs WHERE id=%s FOR UPDATE",(job['id'],)).fetchone()
        if current['status']!='processing': return
        document_id=document["id"]
        # Same transaction holds the document, candidate, product and audit provenance.
        for d in drafts:
            category=d.raw.get("category")
            # Respect a prior rejection of identical facts for this source. Preserve
            # the historic decision instead of silently reintroducing the product.
            rejected=conn.execute("""SELECT 1 FROM import_candidates c JOIN import_jobs j ON j.id=c.job_id
                WHERE j.source_id=%s AND c.status='rejected' AND c.payload=%s
                AND c.payload<>'{}'::jsonb AND coalesce(c.raw->'specifications','{}'::jsonb)=%s LIMIT 1""",
                (source["id"],jsonb(d.payload),jsonb(d.raw.get("specifications",{})))).fetchone()
            if rejected:
                report["duplicates"]+=1
                continue
            c=conn.execute("INSERT INTO import_candidates(job_id,locator,raw,payload) VALUES(%s,%s,%s,%s) RETURNING id",
                (job['id'],d.locator,jsonb(d.raw),jsonb(d.payload))).fetchone()
            reason="Ручной режим или нераспознанная категория."
            product_id=None
            if policy.mode=="auto" and category in policy.categories:
                # Savepoint: a concurrent uniqueness conflict or schema issue must
                # not rollback the import or leave partial brands/models.
                try:
                    with conn.transaction():
                        product_id,reason=approve(conn,source,document_id,c["id"],d,category)
                except (IntegrityError,ValueError):
                    reason="Конфликт данных; требуется проверка."
            if product_id:
                report["approved"]+=1
            else:
                prior_pending=conn.execute("""SELECT c.id FROM import_candidates c JOIN import_jobs j ON j.id=c.job_id
                    WHERE j.source_id=%s AND c.id<>%s AND c.status='pending' AND c.payload=%s
                    AND c.payload<>'{}'::jsonb AND coalesce(c.raw->'specifications','{}'::jsonb)=%s LIMIT 1""",
                    (source["id"],c["id"],jsonb(d.payload),jsonb(d.raw.get("specifications",{})))).fetchone()
                if prior_pending:
                    # This unapproved duplicate is not needed; the existing candidate
                    # is still available for human review. Keep the snapshot/history.
                    conn.execute("DELETE FROM import_candidates WHERE id=%s",(c["id"],))
                    report["duplicates"]+=1
                    continue
                report["pending"]+=1
                conn.execute("UPDATE import_candidates SET raw=raw || %s WHERE id=%s",
                    (jsonb({"review_reason":reason}),c["id"]))
        if not (report["approved"] or report["pending"]):
            event(report,DiagnosticProblem("Новых товарных записей нет.",stage="import",code="NO_NEW_PRODUCTS",advice="Проверьте ошибки, причины фильтрации, дубликаты и настройки категорий."),severity="warning")
        status="review" if report["pending"] else "complete"
        conn.execute("UPDATE import_jobs SET status=%s,document_id=%s,report=%s,finished_at=now() WHERE id=%s",
            (status,document_id,jsonb(report),job['id']))

def run_once():
    from berja.scheduler import enqueue_due
    enqueue_due()
    from berja.tender_collection import run_once as collect_one
    if collect_one(): return True
    from berja.tender_ai import process_one as evaluate_one
    if evaluate_one(): return True
    job=claim()
    if not job: return False
    report=new_report()
    try:
        process(job,report)
    except Exception as e:
        if isinstance(e,DiagnosticProblem): problem=e
        elif isinstance(e,OSError): problem=network_problem(e,"website")
        elif isinstance(e,ImportProblem): problem=DiagnosticProblem(str(e),stage="document",code="IMPORT_ERROR",advice="Проверьте исходный файл или адрес.")
        else: problem=DiagnosticProblem("Ошибка обработчика: "+type(e).__name__,stage="import",code="WORKER_ERROR",advice="Проверьте формат файла или журнал worker.")
        event(report,problem)
        with db() as conn:
            conn.execute("UPDATE import_jobs SET status='failed',error=%s,report=%s,finished_at=now() WHERE id=%s AND status='processing'",(str(problem),jsonb(report),job['id']))
    return True

if __name__=='__main__':
    logging.basicConfig(level=logging.INFO)
    while True:
        try: time.sleep(0.5 if run_once() else 3)
        except Exception:
            logging.error("Ошибка очереди. Повтор через 10 секунд.")
            time.sleep(10)
