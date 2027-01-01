"""Read-only public Cooperation auction lists and detail cards."""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import json
import math
import re
import time
from urllib.parse import urlencode

from berja.diagnostics import DiagnosticProblem, event
from berja.public_procurement import PublicReader
from berja.tender_collection import clean, invalid, problem
from berja.webimport import fetch

ROOT = "https://cabinet.cooperation.uz"
LIST = ROOT + "/api/auction/public/lots"
DETAIL = LIST + "/"
SITE = "https://new.cooperation.uz/auction/"
PAGE_SIZE = 10
MAX_PAGES = 20
MAX_DETAILS = 12
JSON_TYPES = ("application/json",)


def decode(raw):
    try:
        return json.loads(raw, parse_float=Decimal)
    except (ValueError, UnicodeError, TypeError):
        raise problem("COOPERATION_FORMAT", "Кооперационный портал вернул некорректный JSON.") from None


def ident(value):
    if type(value) is int and value > 0:
        value = str(value)
    return value if isinstance(value, str) and re.fullmatch(r"[0-9]{1,20}", value) and int(value) > 0 else ""


def lot_number(value):
    return value if isinstance(value, str) and re.fullmatch(r"AL[0-9]{1,25}", value) else ""


def localized(value, limit):
    if isinstance(value, str):
        return clean(value, limit)
    if isinstance(value, dict):
        for key in ("ru", "uz", "en", "cyrl"):
            text = clean(value.get(key), limit)
            if text:
                return text
    return ""


def local_date(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?", value):
        return None, ""
    try:
        dt = datetime.fromisoformat(value)
        return dt.date(), dt.strftime("%H:%M")
    except ValueError:
        return None, ""


def amount(value):
    if isinstance(value, bool) or not isinstance(value, (int, Decimal, str)):
        return ""
    try:
        n = Decimal(value)
        if not n.is_finite() or n < 0 or n > Decimal("1e20") or n.as_tuple().exponent < -6:
            return ""
        text = format(n, "f")
        return text.rstrip("0").rstrip(".") if "." in text else text
    except (ValueError, InvalidOperation, OverflowError):
        return ""


def parse_page(raw, page, report, expected_total=None):
    data = decode(raw)
    if not isinstance(data, dict) or data.get("code") != 200 or data.get("message") != "OK":
        raise problem("COOPERATION_FORMAT", "Неожиданный ответ списка аукционов.")
    rows, pagination = data.get("data"), data.get("pagination")
    if not isinstance(rows, list) or len(rows) > PAGE_SIZE or not isinstance(pagination, dict):
        raise problem("COOPERATION_FORMAT", "Не найдены список или параметры пагинации аукционов.")
    current, pages, total = (pagination.get("currentPage"), pagination.get("totalPages"), pagination.get("totalCount"))
    if any(type(v) is not int or v < 0 for v in (current, pages, total)) or current != page:
        raise problem("COOPERATION_PAGINATION", "Параметры пагинации аукционов некорректны.")
    if expected_total is not None and total != expected_total:
        raise problem("COOPERATION_PAGINATION", "Количество аукционов изменилось во время сбора.")
    expected_pages = math.ceil(total / PAGE_SIZE) if total else 0
    expected_rows = min(PAGE_SIZE, max(0, total - (page - 1) * PAGE_SIZE))
    if pages != expected_pages or len(rows) != expected_rows or (total and page > pages):
        raise problem("COOPERATION_PAGINATION", "Размер страницы аукционов не совпал с заявленным количеством.")
    if pagination.get("hasNext") is not (page < pages) or pagination.get("hasPrevious") is not (page > 1):
        raise problem("COOPERATION_PAGINATION", "Флаги пагинации аукционов не совпали с номером страницы.")
    result = []
    for item in rows:
        report["received"] += 1
        if not isinstance(item, dict):
            invalid(report, "BAD_RECORD")
            continue
        internal, public = ident(item.get("id")), lot_number(item.get("lotNumber"))
        title = localized(item.get("name"), 1000)
        if not internal or not public or not title:
            invalid(report, "NO_ID" if not internal or not public else "NO_TITLE")
            continue
        published, _ = local_date(item.get("beginDate"))
        deadline, deadline_time = local_date(item.get("endDate"))
        if published and deadline and deadline < published:
            invalid(report, "BAD_DATE_ORDER")
            continue
        general = item.get("generalInformation")
        general = general if isinstance(general, dict) else {}
        row = dict(external_id=public, reference_no=public, title=title, url=SITE + internal,
                   buyer=localized(item.get("companyName"), 500),
                   budget_amount=amount(general.get("startingPrice")), budget_currency="UZS",
                   notice_type="Электронный кооперационный портал — аукцион", notice_status="",
                   published_on=published, deadline_on=deadline, deadline_local_time=deadline_time,
                   track=True, _internal=internal)
        region = localized(item.get("region"), 200)
        if region:
            row["buyer_region"] = region
        result.append(row)
    return total, len(rows), result


def product_text(products):
    output = []
    if not isinstance(products, list):
        return output
    for product in products[:100]:
        if not isinstance(product, dict):
            continue
        fields = []
        for key in ("name", "productName", "description", "productCode", "code",
                    "categoryName", "quantity", "productQuantity", "unitName", "unit"):
            value = product.get(key)
            if isinstance(value, dict):
                text = localized(value, 1000)
            elif isinstance(value, (str, int, Decimal)) and not isinstance(value, bool):
                text = clean(str(value), 1000)
            else:
                text = ""
            if text:
                fields.append(text)
        properties = product.get("properties")
        if isinstance(properties, list):
            for prop in properties[:50]:
                if isinstance(prop, dict):
                    name = localized(prop.get("propertyName"), 300)
                    value = localized(prop.get("propertyValueName"), 500)
                    if name and value:
                        fields.append(name + ": " + value)
        if fields:
            output.append("; ".join(fields))
    return output


def parse_detail(raw, row):
    payload = decode(raw)
    if not isinstance(payload, dict) or payload.get("code") != 200 or payload.get("message") != "OK":
        raise problem("COOPERATION_DETAIL", "Портал вернул некорректную карточку аукциона.")
    detail = payload.get("data")
    if not isinstance(detail, dict) or ident(detail.get("id")) != row["_internal"] or lot_number(detail.get("lotNumber")) != row["external_id"]:
        raise problem("COOPERATION_DETAIL_MISMATCH", "ID или номер карточки аукциона не совпадает со списком.")
    published, _ = local_date(detail.get("beginDate"))
    deadline, deadline_time = local_date(detail.get("endDate"))
    if published and deadline and deadline < published:
        raise problem("BAD_DATE_ORDER", "Некорректные даты в карточке аукциона.")
    general = detail.get("generalInformation")
    general = general if isinstance(general, dict) else {}
    delivery = detail.get("deliveryInformation")
    delivery = delivery if isinstance(delivery, dict) else {}
    portions = product_text(detail.get("lotProducts"))
    if delivery.get("deliveryDay") is not None:
        portions.append("Срок поставки, дней: " + clean(str(delivery["deliveryDay"]), 30))
    address = localized(delivery.get("address"), 500)
    if address:
        portions.append("Адрес поставки: " + address)
    result = dict(description="\n".join(dict.fromkeys(x for x in portions if x))[:20000],
                  notice_status="", detail_checked_at=datetime.now(timezone.utc))
    if published:
        result["published_on"] = published
    if deadline:
        result.update(deadline_on=deadline, deadline_local_time=deadline_time)
    buyer = localized(detail.get("companyName"), 500)
    if buyer:
        result["buyer"] = buyer
    region = localized(detail.get("region"), 200)
    if region:
        result["buyer_region"] = region
    budget = amount(general.get("startingPrice"))
    if budget:
        result.update(budget_amount=budget, budget_currency="UZS")
    return result


def collect_cooperation(report, *, reader=None, check_active=lambda: None, score=lambda row: 0, previous=None):
    public = PublicReader(ROOT, reader or fetch, check_active)
    previous = previous or {}
    stats = report["cooperation_pages"] = {"pages": 0, "received": 0, "status": "pending", "total": None, "invalid": 0}
    result, conflicts = {}, set()
    expected = None
    blocked = False
    started = time.monotonic()
    for page in range(1, MAX_PAGES + 1):
        if time.monotonic() - started > 210:
            report["partial"] = True
            stats["status"] = "limited"
            event(report, problem("PAGE_LIMIT", "Достигнут лимит страниц Кооперационного портала."), LIST, severity="warning")
            break
        url = LIST + "?" + urlencode({"pageSize": PAGE_SIZE, "pageIndex": page})
        try:
            before = report["invalid"]
            total, received, rows = parse_page(public.get(url, JSON_TYPES), page, report, expected)
        except DiagnosticProblem as exc:
            if exc.code == "SEARCH_DISABLED":
                raise
            stats.update(status="error", code=exc.code)
            report["partial"] = True
            event(report, exc, url)
            if exc.http_status in (401, 403, 429, 503) or exc.code in {"TIME_LIMIT", "ROBOTS_BLOCKED", "ROBOTS_FORMAT"}:
                blocked = True
                break
            continue
        if expected is None:
            expected = total
            stats["total"] = total
            report["source_total"] += total
        stats["pages"] += 1
        stats["received"] += received
        report["pages"] += 1
        stats["invalid"] += report["invalid"] - before
        if report["invalid"] > before:
            report["partial"] = True
        for item in rows:
            key = item["external_id"]
            if key in conflicts:
                continue
            old = result.get(key)
            if old and old["_internal"] != item["_internal"]:
                invalid(report, "DUPLICATE_CONFLICT")
                report["partial"] = True
                result.pop(key, None)
                conflicts.add(key)
            elif old:
                report["duplicates"] += 1
                report["partial"] = True
            else:
                result[key] = item
        if not total or page >= math.ceil(total / PAGE_SIZE):
            stats["status"] = "partial" if stats["invalid"] or report["duplicates"] else "complete"
            break
    else:
        report["partial"] = True
        stats["status"] = "limited"
    if stats["pages"] == 0 and not blocked:
        raise problem("COOPERATION_EMPTY", "Не удалось прочитать список аукционов Кооперационного портала.")
    if blocked:
        stats["status"] = "partial" if stats["pages"] else "error"
    report["unique_cards"] = len(result)
    report["details_limit"] = MAX_DETAILS
    report["details_fetched"] = 0
    if not blocked:
        def order(item):
            checked = previous.get(item["external_id"])
            weight = score(item)
            return (weight <= 0, checked is not None, checked.timestamp() if checked else 0, -weight)
        for item in sorted(result.values(), key=order)[:MAX_DETAILS]:
            url = DETAIL + item["_internal"]
            try:
                item.update(parse_detail(public.get(url, JSON_TYPES), item))
                report["details_fetched"] += 1
            except DiagnosticProblem as exc:
                if exc.code == "SEARCH_DISABLED":
                    raise
                report["partial"] = True
                event(report, exc, url)
                if exc.http_status in (401, 403, 429, 503) or exc.code in {"TIME_LIMIT", "ROBOTS_BLOCKED"}:
                    break
    report["details_available"] = sum(bool(item.get("detail_checked_at") or previous.get(item["external_id"])) for item in result.values())
    if len(result) > report["details_fetched"]:
        report["partial"] = True
        event(report, problem("DETAILS_LIMITED", "Подробности аукционов проверяются ограниченными порциями.",
            "Полные условия и актуальные цены сверяйте на Кооперационном портале."), LIST, severity="warning")
    check_active()
    return list(result.values())
