"""Durable job queue. One worker by default, can safely claim distinct jobs."""
import hashlib
import time
import logging

from berja.db import db,jsonb
from berja.importers import file_drafts,collect_drafts,ImportProblem
from berja.webimport import website_bytes,page_drafts
from berja.gemini import enrich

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
        raw=website_bytes(source['url'])
        checksum=hashlib.sha256(raw).hexdigest()
        drafts=collect_drafts(d for i,original in enumerate(page_drafts(raw)) for d in (enrich(original) if i<10 else [original]))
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
                ON CONFLICT(source_id,checksum) DO NOTHING RETURNING id""",(source['id'],'page.html',checksum,raw)).fetchone()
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
