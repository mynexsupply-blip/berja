"""Actionability of saved tenders; unknown status is never confirmed open."""
from datetime import datetime
from zoneinfo import ZoneInfo

def actionable(tender):
    status=(tender.get("notice_status") or "").strip().casefold()
    deadline=tender.get("deadline_on")
    return status in ("", "published", "revised") and (
        deadline is None or deadline >= datetime.now(ZoneInfo("Asia/Tashkent")).date()
    )
