"""Durable job queue. One worker by default, can safely claim distinct jobs."""
import hashlib
import json
import base64
import time
import logging

from berja.db import db,jsonb
from berja.importers import file_drafts,ImportProblem
from berja.webimport import public_url,page_drafts
from berja.gemini import enrich, enabled, GeminiProblem
from berja.crawler import crawl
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

def web_drafts(pages, policy, report):
    # Bound both the number of paid requests and wall time. Never emit raw text as a product.
    budget=100
    deadline=time.monotonic()+720
    ai_enabled=enabled()
    seen=set()
    for url,data in pages:
        try:
            originals=list(page_drafts(data))
        except ImportProblem:
            report["filtered"]+=1
            continue
        for original in originals:
            if original.payload:
                results=[original]
            elif not relevant_text(original.raw.get("text","")):
                report["filtered"]+=1
                continue
            elif not ai_enabled or budget<=0 or time.monotonic()>=deadline:
                report["ai_skipped"]+=1
                continue
            else:
                budget-=1
                report["ai_requests"]+=1
                try:
                    results=enrich(original,policy)
                except GeminiProblem:
                    report["ai_errors"]+=1
                    # Stop on repeated API errors (quota, credentials, connectivity).
                    if report["ai_errors"]>=3: ai_enabled=False
                    continue
                if not results: report["filtered"]+=1
            for d in results:
                category=category_for_record(d.payload.get("name",""),d.raw)
                if category not in policy.categories:
                    report["filtered"]+=1
                    continue
                # Duplicate identical product facts, independent of URL. Preserve conflicts for review.
                key=tuple(exact(d.payload.get(k,"")) for k in ("name","brand","model","identifier"))+(d.raw.get("identifier_kind",""),json.dumps(d.raw.get("specifications",{}),sort_keys=True))
                if key in seen:
                    report["duplicates"]+=1
                    continue
                seen.add(key)
                yield Draft(url+" · "+d.locator,{**d.raw,"url":url,"category":category},d.payload)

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

def process(job):
    report={k:0 for k in ("pages","page_errors","filtered","duplicates","ai_requests","ai_errors","ai_skipped","approved","pending")}
    with db() as conn:
        policy=load_policy(conn)
        source=conn.execute("SELECT * FROM catalog_sources WHERE id=%s",(job['source_id'],)).fetchone()
        document=conn.execute("SELECT * FROM documents WHERE id=%s AND source_id=%s",(job['document_id'],source["id"])).fetchone() if job['document_id'] else None
    report["policy"]=policy.model_dump()
    report["version"]=1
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
        report.update(pages=len(pages),page_errors=len(errors),limit_reached=truncated)
        if not pages: raise ImportProblem("Нет доступных страниц каталога.")
        if not explicit_reprocess:
            # Avoid paid AI calls when identical snapshot has already been processed successfully under the same policy.
            with db() as conn:
                prior=conn.execute("""SELECT j.id,j.document_id FROM import_jobs j JOIN documents d ON d.id=j.document_id
                    WHERE j.source_id=%s AND d.checksum=%s AND j.status IN ('review','complete')
                    AND j.report->'policy'=%s AND j.report->>'version'='1'
                    AND j.report->>'ai_errors'='0' AND j.report->>'ai_skipped'='0'
                    AND j.report->>'page_errors'='0' AND j.report->>'candidate_limit'='false'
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
        for draft in table_drafts(source["kind"],raw,policy,report):
            if len(drafts)>=10000: raise ImportProblem("Более 10 000 кандидатов. Разделите источник.")
            drafts.append(draft)
    with db() as conn:
        current=conn.execute("SELECT status FROM import_jobs WHERE id=%s FOR UPDATE",(job['id'],)).fetchone()
        if current['status']!='processing': return
        if source['kind']=='website' and not explicit_reprocess:
            document=conn.execute("""INSERT INTO documents(source_id,filename,checksum,contents) VALUES(%s,%s,%s,%s)
                ON CONFLICT(source_id,checksum) DO NOTHING RETURNING id""",(source['id'],'crawl.json',checksum,raw)).fetchone()
            if not document:
                document=conn.execute("SELECT id FROM documents WHERE source_id=%s AND checksum=%s",(source["id"],checksum)).fetchone()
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
        status="review" if report["pending"] else "complete"
        conn.execute("UPDATE import_jobs SET status=%s,document_id=%s,report=%s,finished_at=now() WHERE id=%s",
            (status,document_id,jsonb(report),job['id']))

def run_once():
    job=claim()
    if not job: return False
    try:
        process(job)
    except Exception as e:
        # Do not include URLs, document text or credentials in logs or errors.
        message=str(e) if isinstance(e,ImportProblem) else 'Ошибка обработчика: '+type(e).__name__
        with db() as conn:
            conn.execute("UPDATE import_jobs SET status='failed',error=%s,finished_at=now() WHERE id=%s AND status='processing'",(message,job['id']))
    return True

if __name__=='__main__':
    logging.basicConfig(level=logging.INFO)
    while True:
        try: time.sleep(0.5 if run_once() else 3)
        except Exception:
            logging.error("Ошибка очереди. Повтор через 10 секунд.")
            time.sleep(10)
