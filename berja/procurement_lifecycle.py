"""Conservative lifecycle parsing for explicitly labelled public facts."""
import re

def terminal_status(value):
    # Only labelled status fields are passed here, never the whole lot text.
    value=re.sub(r"\s+"," ",str(value or "").strip().casefold())
    value=value.rstrip(".")
    statuses={
        "closed":"closed", "закрыт":"closed", "лот закрыт":"closed",
        "завершён":"closed", "завершен":"closed", "завершено":"closed",
        "yopilgan":"closed", "yakunlangan":"closed",
        "cancelled":"cancelled", "canceled":"cancelled", "отменён":"cancelled",
        "отменен":"cancelled", "отменено":"cancelled", "лот отменён":"cancelled",
        "bekor qilingan":"cancelled",
        "failed":"failed", "не состоялся":"failed", "не состоялось":"failed",
        "состоялмаган":"failed", "o'tkazilmagan":"failed",
        "awarded":"awarded", "контракт заключён":"awarded", "контракт заключен":"awarded",
    }
    return statuses.get(value,"")
