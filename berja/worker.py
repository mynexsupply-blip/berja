"""Durable job queue. One worker by default, can safely claim distinct jobs."""
import hashlib
import json
import base64
import time
import logging

from berja.db import db,jsonb
from berja.importers import file_drafts,collect_drafts,ImportProblem
from berja.webimport import website_bytes,page_drafts
from berja.gemini import enrich
from berja.crawler import crawl
from berja.importers import Draft

def claim():
    with db() as conn:
        # A killed worker leaves a recoverable job. Avoid unlimited automatic retries.
        conn.execute("""UPDATE import_jobs SET status='failed',error='Обработка прервана. Запустите повторно.',finished_at=now()
            WHERE status='processing' AND started_at < now()-interval '30 minutes'""")
        return conn.execute("""UPDATE import_jobs SET status='processing',started_at=now()
          WHERE id=(SELECT id FROM import_jobs WHERE status='queued' ORDER BY id FOR UPDATE SKIP LOCKED LIMIT 1)
          RETURNING *""").fetchone()

def process(job):
    with db() as conn:
        source=conn.execute("SELECT * FROM catalog_sources WHERE id=%s",(job['source_id'],)).fetchone()
        document=conn.execute("SELECT * FROM documents WHERE id=%s",(job['document_id'],)).fetchone() if job['document_id'] else None
    if source['kind']=='website':
        pages,errors,truncated=crawl(source['url'])
        raw=json.dumps({"pages":[{"url":url,"html_b64":base64.b64encode(data).decode("ascii")} for url,data in pages]},sort_keys=True).encode()
        checksum=hashlib.sha256(raw).hexdigest()
        def candidates():
            budget=10
            seen=set()
            for url,data in pages:
                try: originals=list(page_drafts(data))
                except ImportProblem: continue
                for original in originals:
                    results=enrich(original) if budget>0 and not original.payload else [original]
                    if not original.payload: budget-=1
                    for d in results:
                        key=json.dumps(d.payload,sort_keys=True) if d.payload else None
                        if key and key in seen: continue
                        if key: seen.add(key)
                        yield Draft(url+" · "+d.locator,{**d.raw,"url":url},d.payload)
            if errors or truncated:
                yield Draft("Отчёт обхода",{"errors":errors,"limit_reached":truncated,"pages":len(pages)}, {})
        drafts=collect_drafts(candidates())
    else:
        if not document: raise ImportProblem('Файл отсутствует.')
        raw=bytes(document['contents'])
        checksum=document['checksum']
        drafts=collect_drafts(file_drafts(source['kind'],raw))
    with db() as conn:
        current=conn.execute("SELECT status FROM import_jobs WHERE id=%s FOR UPDATE",(job['id'],)).fetchone()
        if current['status']!='processing': return
        if source['kind']=='website':
            document=conn.execute("""INSERT INTO documents(source_id,filename,checksum,contents) VALUES(%s,%s,%s,%s)
                ON CONFLICT(source_id,checksum) DO NOTHING RETURNING id""",(source['id'],'crawl.json',checksum,raw)).fetchone()
            if not document:
                conn.execute("UPDATE import_jobs SET status='duplicate',finished_at=now() WHERE id=%s",(job['id'],))
                return
        with conn.cursor() as cur:
            cur.executemany("INSERT INTO import_candidates(job_id,locator,raw,payload) VALUES(%s,%s,%s,%s)",
                [(job['id'],d.locator,jsonb(d.raw),jsonb(d.payload)) for d in drafts])
        conn.execute("UPDATE import_jobs SET status='review',document_id=%s,finished_at=now() WHERE id=%s",(document['id'],job['id']))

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
