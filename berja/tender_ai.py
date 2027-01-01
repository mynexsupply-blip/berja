"""Queue and evaluate tender candidates with the configured Gemini relevance policy."""
import hashlib
import json
from berja.ai_settings import load
from berja.db import db, jsonb
from berja.gemini import evaluate_tender, GeminiProblem
from berja.tender_eligibility import actionable

def queue(conn,tender_id):
    tender=conn.execute("SELECT notice_status,deadline_on FROM tenders WHERE id=%s",(tender_id,)).fetchone()
    if not tender or not actionable(tender):
        return False
    result=conn.execute("""INSERT INTO tender_ai_jobs(tender_id,status,attempts,error_code,enqueued_at,finished_at)
        VALUES(%s,'queued',0,'',now(),NULL)
        ON CONFLICT(tender_id) DO UPDATE SET status='queued',attempts=0,error_code='',
        enqueued_at=now(),started_at=NULL,finished_at=NULL,priority=0
        WHERE tender_ai_jobs.status NOT IN ('queued','processing')""",(tender_id,))
    return result.rowcount>0

def process_one():
    with db() as conn:
        # Serialize claims through the policy row. Pause survives restarts and
        # cannot be bypassed by requeueing failed jobs or by another worker.
        settings=conn.execute("""SELECT enabled,instruction,auto_scan_enabled,daily_attempt_limit FROM tender_ai_policy
            WHERE id=1 AND enabled AND (pause_until IS NULL OR pause_until<=now())
            FOR UPDATE SKIP LOCKED""").fetchone()
        if not settings:return False
        from berja.tender_ai_background import fill, reserve
        if settings.get("auto_scan_enabled"):
            fill(conn)
        job=conn.execute("""SELECT tender_id,priority FROM tender_ai_jobs WHERE status='queued'
            OR (status='processing' AND started_at<now()-interval '5 minutes')
            ORDER BY priority,enqueued_at,tender_id LIMIT 1 FOR UPDATE SKIP LOCKED""").fetchone()
        if not job:return False
        tender_id=job["tender_id"]
        tender=conn.execute("SELECT id,title,description,buyer,buyer_region,notice_status,deadline_on FROM tenders WHERE id=%s",(tender_id,)).fetchone()
        if not tender or not actionable(tender):
            conn.execute("DELETE FROM tender_ai_jobs WHERE tender_id=%s",(tender_id,))
            return True
        if job.get("priority")==1:
            visible=conn.execute("""SELECT 1 FROM tender_source_memberships m JOIN tender_sources s ON s.id=m.source_id
                WHERE m.tender_id=%s AND s.in_scope AND s.search_enabled LIMIT 1""",(tender_id,)).fetchone()
            if not visible:
                conn.execute("DELETE FROM tender_ai_jobs WHERE tender_id=%s",(tender_id,))
                return True
        if not reserve(conn,settings.get("daily_attempt_limit",400)):
            return False
        conn.execute("""UPDATE tender_ai_jobs SET status='processing',attempts=attempts+1,error_code='',started_at=now()
            WHERE tender_id=%s""",(tender_id,))
        from berja.tender_ai_limits import REQUEST_INTERVAL
        conn.execute("""UPDATE tender_ai_policy SET pause_until=now()+make_interval(secs => %s),
            last_error_code='',last_error_details='{}' WHERE id=1""",(REQUEST_INTERVAL,))
        instruction=settings["instruction"]
        from berja.search_dictionary import norm
        from berja.tender_relevance import load_search_rules
        rules=load_search_rules(conn)
    try:
        config=load()
        payload={key:tender[key] for key in ("title","description","buyer","buyer_region")}
        input_hash=hashlib.sha256(json.dumps(payload,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
        policy_payload=[{k:r[k] for k in ("rule_type","group_name","term","category","weight","language","reason_code")} for r in rules]
        policy_hash=hashlib.sha256((instruction+json.dumps(policy_payload,ensure_ascii=False,sort_keys=True)).encode()).hexdigest()
        normalized=" "+norm(payload["title"]+" "+payload["description"])+" "
        matched=[{k:r[k] for k in ("rule_type","group_name","term","category","weight","reason_code")}
                 for r in rules if " "+norm(r["term"])+" " in normalized]
        order={"exclude":0,"allow":1,"context":2,"include":3}
        matched_rules=sorted(matched,key=lambda r:(order.get(r["rule_type"],4),-r["weight"]))[:60]
        with db() as conn:
            cached=conn.execute("""SELECT 1 FROM tender_ai_evaluations WHERE tender_id=%s
                AND input_hash=%s AND policy_hash=%s AND model=%s""",
                (tender_id,input_hash,policy_hash,config["model"])).fetchone()
            if cached:
                conn.execute("UPDATE tender_ai_jobs SET status='complete',started_at=NULL,finished_at=now() WHERE tender_id=%s",(tender_id,))
                return True
        result=evaluate_tender(config,payload,instruction,matched_rules)
        with db() as conn:
            latest=conn.execute("SELECT title,description,buyer,buyer_region FROM tenders WHERE id=%s FOR UPDATE",(tender_id,)).fetchone()
            latest_payload={key:latest[key] for key in ("title","description","buyer","buyer_region")} if latest else None
            latest_hash=hashlib.sha256(json.dumps(latest_payload,ensure_ascii=False,sort_keys=True).encode()).hexdigest() if latest_payload else ""
            if latest_hash!=input_hash:
                conn.execute("UPDATE tender_ai_jobs SET status='queued',started_at=NULL,finished_at=NULL WHERE tender_id=%s",(tender_id,))
                return True
            conn.execute("""INSERT INTO tender_ai_evaluations
                (tender_id,decision,confidence,categories,rationale,evidence,input_hash,policy_hash,model)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT(tender_id) DO UPDATE SET decision=excluded.decision,
                confidence=excluded.confidence,categories=excluded.categories,rationale=excluded.rationale,
                evidence=excluded.evidence,input_hash=excluded.input_hash,policy_hash=excluded.policy_hash,
                model=excluded.model,evaluated_at=now()""",
                (tender_id,result["decision"],result["confidence"],jsonb(result["categories"]),
                 result["rationale"],jsonb(result["evidence"]),input_hash,policy_hash,config["model"]))
            conn.execute("UPDATE tender_ai_jobs SET status='complete',error_code='',started_at=NULL,finished_at=now() WHERE tender_id=%s",(tender_id,))
    except GeminiProblem as exc:
        with db() as conn:
            if exc.code=="RESOURCE_EXHAUSTED":
                from berja.tender_ai_limits import defer_quota
                defer_quota(conn,tender_id,exc)
            else:
                conn.execute("UPDATE tender_ai_jobs SET status='failed',error_code=%s,started_at=NULL,finished_at=now() WHERE tender_id=%s",
                             (exc.code[:80],tender_id))
    except Exception:
        with db() as conn:
            conn.execute("UPDATE tender_ai_jobs SET status='failed',error_code='AI_REVIEW_ERROR',started_at=NULL,finished_at=now() WHERE tender_id=%s",(tender_id,))
    return True

