"""Bounded direct read-only adapter for UZEX Xarid proposal lots.

The list/detail endpoints are fixed to the public Xarid API host. No files,
login flows, arbitrary URLs, or write operations are used.
"""
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import json
import re
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from berja.diagnostics import DiagnosticProblem, event
from berja.tender_collection import clean, invalid, problem, today_uz
from berja.webimport import fetch

ROOT = "https://xarid-api-prequest.uzex.uz"
SITE = "https://xarid.uzex.uz"
LIST = ROOT + "/api/Public/GetLots"
DETAIL = ROOT + "/api/Public/GetLot"
PAGE_SIZE = 300
MAX_PAGES = 6
MAX_DETAILS = 40
JSON_TYPES = ("application/json",)
REQUEST_DELAY = 1.5


class XaridReader:
    """Call only fixed public Xarid API paths using the same paced HTTP flow as Tender Radar."""
    def __init__(self, read, check_active):
        self.read = read
        self.check_active = check_active
        self.last = 0.0

    def get(self, url, types, *, reader=None):
        if not url.startswith(ROOT + "/") or len(url) > 500:
            raise problem("XARID_URL", "Недопустимый адрес запроса Xarid.")
        self.check_active()
        wait = self.last + REQUEST_DELAY - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        self.check_active()
        self.last = time.monotonic()
        raw = (reader or self.read)(url, types)
        if not raw:
            raise problem("EMPTY_RESPONSE", "Xarid вернул пустой ответ.")
        return raw


def pick(obj, names):
    if not isinstance(obj, dict):
        return None
    for name in names:
        value = obj.get(name)
        if value is not None and value != "":
            return value
    indexed = {str(key).casefold(): key for key in obj}
    for name in names:
        key = indexed.get(name.casefold())
        if key is not None and obj[key] is not None and obj[key] != "":
            return obj[key]
    return None


def lot_id(value):
    if type(value) is int and 0 < value < 10**25:
        return str(value)
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,25}", value) and int(value) > 0:
        return value
    return ""


def decode(raw):
    try:
        return json.loads(raw)
    except (ValueError, UnicodeError, TypeError):
        raise problem("XARID_FORMAT", "Xarid вернул некорректный JSON.") from None


def unwrap(value):
    # The service currently wraps JSON in Data; tolerate documented casing
    # variants without accepting arbitrary nested shapes.
    for key in ("Data", "data"):
        nested = pick(value, (key,))
        if isinstance(nested, (dict, list)):
            return nested
    return value


def parse_list(raw, start, end):
    body = unwrap(decode(raw))
    if isinstance(body, dict):
        body = pick(body, ("items", "lots", "result"))
        body = unwrap(body)
    if not isinstance(body, list) or len(body) > end - start + 1:
        raise problem("XARID_FORMAT", "Xarid вернул неожиданную страницу списка.")
    return body


def local_datetime(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            seconds = value / 1000 if value > 10**12 else value
            return datetime.fromtimestamp(seconds, ZoneInfo("Asia/Tashkent"))
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, str):
        value = value.strip()
        for pattern in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S",
                        "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M",
                        "%Y-%m-%d", "%d.%m.%Y %H:%M:%S",
                        "%d.%m.%Y %H:%M", "%d.%m.%Y"):
            try:
                return datetime.strptime(value[:19], pattern)
            except ValueError:
                continue
    return None


def money(value):
    if isinstance(value, bool) or value is None:
        return "", ""
    try:
        amount = Decimal(str(value).replace(" ", "").replace(",", "."))
        if not amount.is_finite() or amount <= 0 or amount > Decimal("1e20") or amount.as_tuple().exponent < -4:
            return "", ""
        text = format(amount, "f")
        return (text.rstrip("0").rstrip(".") if "." in text else text), "UZS"
    except (InvalidOperation, ValueError, OverflowError):
        return "", ""


def product_rows(detail):
    rows = pick(detail, ("details", "products", "items", "lotDetails"))
    return rows[:100] if isinstance(rows, list) else []


def parse_detail(raw, listed):
    detail = unwrap(decode(raw))
    ident = lot_id(pick(detail, ("id", "lotId", "lot_id")))
    if not isinstance(detail, dict) or not ident or ident != listed["_id"]:
        raise problem("XARID_DETAIL_MISMATCH", "ID карточки Xarid не совпал с ID списка.")
    products = product_rows(detail)
    names = []
    product_text = []
    for item in products:
        if not isinstance(item, dict):
            continue
        name = clean(pick(item, ("productName", "product_name", "name", "Product_Name")) or "", 1000)
        quantity = clean(str(pick(item, ("quantity", "amount", "count", "Quantity")) or ""), 80)
        unit = clean(pick(item, ("unitName", "unit_name", "measureName", "unit")) or "", 120)
        code = clean(pick(item, ("productCode", "product_code", "code", "classifierCode")) or "", 120)
        props = pick(item, ("properties", "props", "characteristics"))
        property_lines = []
        if isinstance(props, list):
            for prop in props[:50]:
                if not isinstance(prop, dict):
                    continue
                prop_name = clean(pick(prop, ("propertyName", "name")) or "", 160)
                prop_value = clean(str(pick(prop, ("propertyValueName", "value", "propertyValue")) or ""), 500)
                if prop_name and prop_value:
                    property_lines.append(prop_name + ": " + prop_value)
                if not unit and re.search(r"единиц|бирлиг|birlig", prop_name, re.I) and prop_value:
                    unit = prop_value
        if name:
            names.append(name)
        desc = clean(pick(item, ("description", "technicalDescription", "technical_description")) or "", 3000)
        pieces = [name]
        if quantity:
            pieces.append((quantity + " " + unit).strip())
        if code:
            pieces.append("Код: " + code)
        pieces.extend(property_lines)
        if desc:
            pieces.append(desc)
        line = clean(" — ".join(x for x in pieces if x), 4000)
        if line:
            product_text.append(line)
    category = clean(pick(detail, ("categoryName", "category_name")) or listed.get("_category", ""), 250)
    title = clean(pick(detail, ("name", "title", "lotName", "subject")) or "", 1000)
    if not title:
        title = names[0] if names else category
    if not title:
        raise ValueError("NO_TITLE")
    deadline = local_datetime(pick(detail, ("endDate", "end_date", "deadline", "finishDate", "dateEnd"))
                              or pick(listed, ("endDate", "end_date", "deadline", "finishDate", "dateEnd")))
    published = local_datetime(pick(detail, ("startDate", "start_date", "createdDate", "created_at"))
                               or pick(listed, ("startDate", "start_date", "createdDate", "created_at")))
    if published and deadline and deadline < published:
        raise ValueError("BAD_DATE_ORDER")
    status = clean(pick(detail, ("statusName", "status_name", "statusText", "status")) or "", 100)
    cost, _ = money(pick(detail, ("startCost", "start_cost", "totalCost", "cost", "amount", "sum"))
                       or pick(listed, ("startCost", "start_cost", "totalCost", "cost", "amount", "sum")))
    currency_name = clean(pick(detail, ("currencyName", "currency_name", "currency")) or
                          pick(listed, ("currencyName", "currency_name", "currency")) or "UZS", 20)
    currency = "UZS" if re.search(r"(?i)uzs|сум|сўм|so.?m", currency_name) else currency_name
    buyer = clean(pick(detail, ("customerName", "customer_name", "organizationName", "companyName", "buyerName")) or
                  pick(listed, ("customerName", "customer_name", "organizationName", "companyName")) or "", 500)
    region = clean(pick(detail, ("customerRegionName", "customer_region_name", "regionName", "region_name")) or
                   pick(listed, ("regionName", "region_name")) or "", 200)
    description = clean(" ; ".join(x for x in (
        pick(detail, ("description", "note", "comment")),
        category,
        " ; ".join(product_text),
    ) if isinstance(x, str) and x), 20000)
    closed = bool(re.search(r"cancel|closed|expired|заверш|отмен|якун|бекор", status, re.I))
    active_date = not deadline or deadline.date() >= today_uz()
    return {
        "external_id": ident,
        "reference_no": clean(pick(detail, ("displayId", "lotNumber", "lot_number", "displayNo", "display_no", "number"))
                              or pick(listed, ("displayId", "lotNumber", "lot_number", "displayNo", "display_no", "number"))
                              or ident, 250),
        "title": title,
        "description": description,
        "url": f"{SITE}/request-proposal/3/detail/{ident}",
        "buyer": buyer,
        "buyer_region": region,
        "budget_amount": cost,
        "budget_currency": currency,
        "notice_type": "UZEX Xarid — Запрос предложений" + (" — " + category if category else ""),
        "notice_status": status,
        "published_on": published.date() if published else None,
        "deadline_on": deadline.date() if deadline else None,
        "deadline_local_time": deadline.strftime("%H:%M") if deadline else "",
        "track": active_date and not closed,
        "detail_checked_at": datetime.now().astimezone(),
    }


def collect_xarid(report, *, reader=None, poster=None, check_active=lambda: None, previous=None):
    """Read six bounded list ranges and at most 40 refreshed detail records per run."""
    r = XaridReader(reader or fetch, check_active)
    post = poster or (lambda url, types, body: fetch(url, types, json_body=body))
    by_id = {}
    previous = previous or {}
    ranges = [(i * PAGE_SIZE + 1, (i + 1) * PAGE_SIZE) for i in range(MAX_PAGES)]
    for start, end in ranges:
        check_active()
        try:
            raw = r.get(LIST, JSON_TYPES, reader=lambda url, types, a=start, b=end:
                        post(url, types, {"from": a, "to": b}))
            rows = parse_list(raw, start, end)
        except DiagnosticProblem as exc:
            if exc.code == "SEARCH_DISABLED" or report["pages"] == 0:
                raise
            report["partial"] = True
            event(report, exc, LIST, severity="warning")
            break
        report["pages"] += 1
        for item in rows:
            report["received"] += 1
            ident = lot_id(pick(item, ("id", "lotId", "lot_id"))) if isinstance(item, dict) else ""
            if not ident:
                invalid(report, "NO_ID")
                report["partial"] = True
                continue
            normalized = dict(item)
            normalized["_id"] = ident
            normalized["_category"] = clean(pick(item, ("categoryName", "category_name", "category")) or "", 250)
            previous = by_id.get(ident)
            if previous is not None:
                if previous != normalized:
                    invalid(report, "DUPLICATE_CONFLICT")
                    report["partial"] = True
                    by_id.pop(ident, None)
                else:
                    report["duplicates"] += 1
                continue
            by_id[ident] = normalized
    report["source_total"] = len(by_id)
    ordered = sorted(by_id.values(), key=lambda row: str(
        pick(row, ("endDate", "end_date", "deadline", "finishDate", "dateEnd")) or "9999"))
    today = today_uz()
    eligible = []
    for item in ordered:
        deadline = local_datetime(pick(item, ("endDate", "end_date", "deadline", "finishDate", "dateEnd")))
        if deadline and deadline.date() < today:
            report["excluded"] += 1
            continue
        saved = previous.get(item["_id"]) or {}
        checked = saved.get("detail_checked_at") if isinstance(saved, dict) else saved
        saved_deadline = saved.get("deadline_on") if isinstance(saved, dict) else None
        changed_deadline = bool(deadline and saved_deadline and deadline.date() != saved_deadline)
        stale = not checked
        if checked:
            try:
                stale = (datetime.now().astimezone() - checked).total_seconds() >= 7 * 86400
            except (TypeError, ValueError):
                stale = True
        if stale or changed_deadline:
            eligible.append(item)
    selected = eligible[:MAX_DETAILS]
    if len(eligible) > MAX_DETAILS:
        report["partial"] = True
        report["details_deferred"] = len(eligible) - MAX_DETAILS
    results = []
    for item in selected:
        check_active()
        url = DETAIL + "?" + urlencode({"id": item["_id"]})
        try:
            raw = r.get(url, JSON_TYPES)
            row = parse_detail(raw, item)
        except (DiagnosticProblem, ValueError) as exc:
            if isinstance(exc, DiagnosticProblem) and exc.code == "SEARCH_DISABLED":
                raise
            invalid(report, str(exc) if isinstance(exc, ValueError) and str(exc) in {"NO_TITLE", "BAD_DATE_ORDER"} else
                    (exc.code if isinstance(exc, DiagnosticProblem) else "BAD_RECORD"))
            report["partial"] = True
            event(report, exc if isinstance(exc, DiagnosticProblem) else
                  problem("XARID_RECORD", "Карточка Xarid пропущена из-за некорректных полей."), url, severity="warning")
            continue
        report["details_checked"] = report.get("details_checked", 0) + 1
        results.append(row)
    return results
