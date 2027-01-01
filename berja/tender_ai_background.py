"""Bounded background discovery and a conservative Pacific-day review budget."""
BUFFER = 100


def fill(conn):
    # Candidate/manual jobs retain priority 0. Only quota failures below the
    # retry cap are recovered; attempts and existing evaluations are preserved.
    pending = conn.execute("SELECT count(*) AS n FROM tender_ai_jobs WHERE status='queued'").fetchone()["n"]
    if pending >= BUFFER:
        return 0
    recovered = conn.execute("""WITH retryable AS (
        SELECT j.tender_id FROM tender_ai_jobs j JOIN tenders t ON t.id=j.tender_id
        JOIN tender_sources s ON s.id=t.source_id
        WHERE j.status='failed' AND j.error_code='RESOURCE_EXHAUSTED' AND j.attempts<3
          AND s.in_scope AND lower(coalesce(t.notice_status,'')) IN ('','published','revised')
          AND (t.deadline_on IS NULL OR t.deadline_on >= (now() AT TIME ZONE 'Asia/Tashkent')::date)
          AND EXISTS (SELECT 1 FROM tender_source_memberships m JOIN tender_sources v ON v.id=m.source_id
              WHERE m.tender_id=t.id AND v.in_scope AND v.search_enabled)
          AND NOT EXISTS (SELECT 1 FROM tender_feedback f WHERE f.tender_id=t.id AND f.decision='unsuitable')
          AND NOT EXISTS (SELECT 1 FROM tender_ai_evaluations e WHERE e.tender_id=t.id)
        ORDER BY j.enqueued_at,j.tender_id LIMIT %s FOR UPDATE OF j SKIP LOCKED)
        UPDATE tender_ai_jobs j SET status='queued',priority=1,started_at=NULL,finished_at=NULL,enqueued_at=now()
        FROM retryable r WHERE j.tender_id=r.tender_id""", (BUFFER-pending,)).rowcount
    pending += recovered
    if pending >= BUFFER:
        return recovered
    result = conn.execute("""INSERT INTO tender_ai_jobs(tender_id,status,attempts,error_code,enqueued_at,finished_at,priority)
        SELECT t.id,'queued',0,'',now(),NULL,1
        FROM tenders t JOIN tender_sources s ON s.id=t.source_id
        LEFT JOIN tender_feedback f ON f.tender_id=t.id
        WHERE s.in_scope
          AND lower(coalesce(t.notice_status,'')) IN ('','published','revised')
          AND (t.deadline_on IS NULL OR t.deadline_on >= (now() AT TIME ZONE 'Asia/Tashkent')::date)
          AND EXISTS (SELECT 1 FROM tender_source_memberships m
              JOIN tender_sources v ON v.id=m.source_id
              WHERE m.tender_id=t.id AND v.in_scope AND v.search_enabled)
          AND NOT EXISTS (SELECT 1 FROM tender_feedback f WHERE f.tender_id=t.id AND f.decision='unsuitable')
          AND NOT EXISTS (SELECT 1 FROM tender_ai_evaluations e WHERE e.tender_id=t.id)
          AND NOT EXISTS (SELECT 1 FROM tender_ai_jobs j WHERE j.tender_id=t.id)
        ORDER BY CASE WHEN f.decision='suitable' THEN 0 WHEN f.decision='unsuitable' THEN 2 ELSE 1 END,
            t.published_on DESC NULLS LAST,t.id DESC
        LIMIT %s ON CONFLICT(tender_id) DO NOTHING""", (BUFFER-pending,))
    return recovered + result.rowcount


def reserve(conn, limit):
    # Includes failed attempts and cache hits: intentionally conservative.
    # Other applications using this Google project are outside this counter.
    conn.execute("""INSERT INTO tender_ai_daily_usage(quota_day,attempts)
        VALUES((now() AT TIME ZONE 'America/Los_Angeles')::date,0)
        ON CONFLICT(quota_day) DO NOTHING""")
    used = conn.execute("""SELECT attempts FROM tender_ai_daily_usage
        WHERE quota_day=(now() AT TIME ZONE 'America/Los_Angeles')::date FOR UPDATE""").fetchone()["attempts"]
    if used >= limit:
        conn.execute("""UPDATE tender_ai_policy SET
            pause_until=(date_trunc('day',now() AT TIME ZONE 'America/Los_Angeles')+interval '1 day')
                AT TIME ZONE 'America/Los_Angeles',
            last_error_code='DAILY_BUDGET',last_error_details='{}' WHERE id=1""")
        return False
    conn.execute("""UPDATE tender_ai_daily_usage SET attempts=attempts+1
        WHERE quota_day=(now() AT TIME ZONE 'America/Los_Angeles')::date""")
    return True
