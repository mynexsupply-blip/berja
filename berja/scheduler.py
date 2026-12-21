"""Queue at most one due website per tick, using the source row lock."""
from berja.db import db
from berja.catalog import audit

def enqueue_due():
    with db() as conn:
        s=conn.execute("""SELECT s.id FROM catalog_sources s JOIN suppliers p ON p.id=s.supplier_id
            WHERE s.kind='website' AND s.auto_refresh AND p.active AND s.next_refresh_at<=now()
            AND NOT EXISTS (SELECT 1 FROM import_jobs j WHERE j.source_id=s.id AND j.status IN ('queued','processing'))
            ORDER BY s.next_refresh_at,s.id LIMIT 1 FOR UPDATE OF s SKIP LOCKED""").fetchone()
        if not s: return False
        if conn.execute("SELECT 1 FROM import_jobs WHERE source_id=%s AND status IN ('queued','processing')",(s["id"],)).fetchone(): return False
        j=conn.execute("INSERT INTO import_jobs(source_id,scheduled) VALUES(%s,true) RETURNING id",(s["id"],)).fetchone()
        conn.execute("UPDATE catalog_sources SET next_refresh_at=now()+interval '24 hours' WHERE id=%s",(s["id"],))
        audit(conn,"scheduler","queue","catalog_sources",s["id"],{"job_id":j["id"]})
        return True
