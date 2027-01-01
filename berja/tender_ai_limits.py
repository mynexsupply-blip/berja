"""Conservative quota backoff; no model/key rotation and no blocking sleeps."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import re
from berja.db import jsonb

REQUEST_INTERVAL = 15
MAX_QUOTA_ATTEMPTS = 3


def safe_details(details):
    out = {}
    if not isinstance(details, dict):
        return out
    for key in ("quotaId", "quotaMetric"):
        val = details.get(key)
        if isinstance(val, str) and re.fullmatch(r"[A-Za-z0-9_.:/-]{1,150}", val):
            out[key] = val
    val = details.get("quotaValue")
    if isinstance(val, (str, int)) and not isinstance(val, bool) and str(val).isascii() and str(val).isdigit():
        out["quotaValue"] = str(val)[:20]
    return out


def quota_delay(exc, now=None):
    details = safe_details(exc.details)
    retry = exc.retry_after
    retry = retry if type(retry) is int and retry >= 0 else None
    delay = max(60, min(retry, 86400)) if retry is not None else 900
    name = (details.get("quotaId", "") + details.get("quotaMetric", "")).casefold()
    if "perday" in name or "per_day" in name:
        local = (now or datetime.now(timezone.utc)).astimezone(ZoneInfo("America/Los_Angeles"))
        reset = datetime.combine(local.date() + timedelta(days=1), datetime.min.time(), local.tzinfo)
        until_reset = int((reset.astimezone(timezone.utc)-local.astimezone(timezone.utc)).total_seconds())+60
        delay = max(delay, until_reset)
    if details.get("quotaValue") == "0":
        delay = max(delay, 3600)
    return min(delay, 90060), details


def defer_quota(conn, tender_id, exc):
    seconds, details = quota_delay(exc)
    conn.execute("""UPDATE tender_ai_policy SET
        pause_until=GREATEST(coalesce(pause_until,now()),now()+make_interval(secs => %s)),
        last_error_code='RESOURCE_EXHAUSTED',last_error_details=%s WHERE id=1""", (seconds,jsonb(details)))
    # Retry only this attempted job. The rest of the queue stays untouched.
    conn.execute("""UPDATE tender_ai_jobs SET
        status=CASE WHEN attempts<%s THEN 'queued' ELSE 'failed' END,
        error_code='RESOURCE_EXHAUSTED',started_at=NULL,enqueued_at=now(),
        finished_at=CASE WHEN attempts<%s THEN NULL ELSE now() END
        WHERE tender_id=%s""", (MAX_QUOTA_ATTEMPTS,MAX_QUOTA_ATTEMPTS,tender_id))
