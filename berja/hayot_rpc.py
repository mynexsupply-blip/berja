"""Observed anonymous, read-only XT-Xarid JSON-RPC procurement methods."""
from datetime import datetime, timezone
import json
from bs4 import BeautifulSoup

from berja.hayot_collection import LOT, problem

ROOT = "https://api.xt-xarid.uz"
ENDPOINT = ROOT + "/urpc"
PAGE_SIZE = 50
MAX_ITEMS = 500
MAX_LOTS = 20
MAX_TEXT = 200000


def valid_request(body):
    if not isinstance(body, dict) or set(body) != {"id", "jsonrpc", "method", "params"}:
        return False
    if type(body["id"]) is not int or body["id"] != 1 or body["jsonrpc"] != "2.0":
        return False
    method, p = body["method"], body["params"]
    if not isinstance(method, str) or not isinstance(p, dict):
        return False
    if method in ("get_proc", "get_lots"):
        value = p.get("proc_id")
        return (set(p) == {"proc_id"} and isinstance(value, str)
                and value.isascii() and value.isdigit() and 1 <= len(value) <= 20
                and int(value) > 0)
    return (method == "get_items" and set(p) == {"proc_id", "lot_id", "offset", "limit"}
            and all(type(v) is int for v in p.values())
            and 0 < p["proc_id"] < 10**20 and 0 < p["lot_id"] < 10**20
            and 0 <= p["offset"] < MAX_ITEMS and 1 <= p["limit"] <= 101)


def plain(value, limit=2000):
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        return ""
    soup = BeautifulSoup(str(value)[:20000], "html.parser")
    for node in soup.select("script,style"):
        node.decompose()
    return " ".join(soup.get_text(" ", strip=True).replace("\x00", "").split())[:limit]


def value(fields, key):
    field = fields.get(key)
    return field.get("value") if isinstance(field, dict) else None


def parse_lots(data, proc_id):
    if not isinstance(data, dict) or type(data.get("proc_id")) is not int or data["proc_id"] != proc_id:
        raise problem("HAYOT_DETAIL_ID", "Номер процедуры не совпадает с запросом.")
    lots = data.get("lots")
    if not isinstance(lots, list) or not lots or len(lots) > MAX_LOTS:
        raise problem("HAYOT_LOTS_FORMAT", "Неожиданный список лотов Hayot.")
    result = []
    for lot in lots:
        if not isinstance(lot, dict) or type(lot.get("id")) is not int or not 0 < lot["id"] < 10**20:
            raise problem("HAYOT_LOTS_FORMAT", "Некорректный номер лота Hayot.")
        fields = lot.get("fields")
        if not isinstance(fields, dict):
            raise problem("HAYOT_LOTS_FORMAT", "Некорректная структура полей лота Hayot.")
        # The public API also returns an empty fields object, without item_count.
        # Missing count is unknown, never zero. A malformed present field is an error.
        if "item_count" in fields and (not isinstance(fields["item_count"], dict)
                                       or "value" not in fields["item_count"]):
            raise problem("HAYOT_LOTS_FORMAT", "Некорректное поле количества позиций Hayot.")
        count = value(fields, "item_count")
        if count is not None and (type(count) is not int or count < 0):
            raise problem("HAYOT_LOTS_FORMAT", "Некорректное число позиций лота Hayot.")
        result.append((lot["id"], count))
    if len({i for i, _ in result}) != len(result):
        raise problem("HAYOT_ITEMS_DUPLICATE", "Повторяющиеся номера лотов Hayot.")
    known = sum(n for _, n in result if n is not None)
    if known > MAX_ITEMS or not known and all(n is not None for _, n in result):
        raise problem("HAYOT_ITEMS_LIMIT", "Число позиций пустое или превышает лимит подробной проверки.")
    return result


def parse_items(data, lot_id, expected):
    if (not isinstance(data, list) or len(data) > PAGE_SIZE
            or expected is not None and len(data) != expected):
        raise problem("HAYOT_ITEMS_COUNT", "Число полученных позиций не совпадает с ожидаемым.")
    result = []
    for item in data:
        if (not isinstance(item, dict) or type(item.get("lot_id")) is not int
                or item["lot_id"] != lot_id or type(item.get("item_id")) is not int
                or item["item_id"] <= 0 or not isinstance(item.get("fields"), dict)):
            raise problem("HAYOT_ITEMS_FORMAT", "Неожиданная структура позиции Hayot.")
        fields = item["fields"]
        product = value(fields, "product")
        name = plain(product.get("name")) if isinstance(product, dict) else ""
        if not name:
            raise problem("HAYOT_ITEMS_FORMAT", "В позиции Hayot отсутствует наименование.")
        parts = [f"Лот {lot_id}, позиция {item['item_id']}: {name}"]
        for key, label in (("amount_clone", "Количество"), ("spec", "Характеристики"),
                           ("spec_l2", "Характеристики (доп.)")):
            text = plain(value(fields, key))
            if text and not (key == "spec_l2" and text == plain(value(fields, "spec"))):
                parts.append(label + ": " + text)
        properties = value(fields, "product_properties")
        if isinstance(properties, list):
            for prop in properties[:50]:
                if isinstance(prop, dict):
                    label, text = plain(prop.get("prop_name"), 100), plain(prop.get("val_name"), 500)
                    if label and text and label not in {"Количество", "Единица измерения"}:
                        parts.append(label + ": " + text)
        result.append(((lot_id, item["item_id"]), "; ".join(parts)))
    return result


def detail(row, call):
    match = LOT.fullmatch(row.get("url", ""))
    if not match or row.get("external_id") != match[1]:
        raise problem("HAYOT_DETAIL_ID", "Номер и адрес процедуры Hayot не совпадают.")
    proc_id = int(match[1])
    proc = call("get_proc", {"proc_id": str(proc_id)})
    if (not isinstance(proc, dict) or type(proc.get("proc_id")) is not int
            or proc["proc_id"] != proc_id or not isinstance(proc.get("fields"), dict)):
        raise problem("HAYOT_DETAIL_ID", "Подробная карточка относится к другой процедуре.")
    lots = parse_lots(call("get_lots", {"proc_id": str(proc_id)}), proc_id)
    facts = []
    for key in ("anno", "anno_l2"):
        text = plain(value(proc["fields"], key), 4000)
        if text and text not in facts:
            facts.append(text)
    seen = set()
    for lot_id, count in lots:
        for offset in range(0, MAX_ITEMS if count is None else count, PAGE_SIZE):
            items = parse_items(call("get_items", {"proc_id": proc_id, "lot_id": lot_id,
                                "offset": offset, "limit": PAGE_SIZE}), lot_id, None if count is None else min(PAGE_SIZE, count-offset))
            for key, text in items:
                if key in seen:
                    raise problem("HAYOT_ITEMS_DUPLICATE", "Повтор позиций при обходе страниц Hayot.")
                seen.add(key)
                facts.append(text)
                if len(seen) > MAX_ITEMS:
                    raise problem("HAYOT_ITEMS_LIMIT", "Превышен лимит позиций процедуры Hayot.")
            if count is None:
                if len(items) < PAGE_SIZE:
                    break
                if offset + PAGE_SIZE >= MAX_ITEMS:
                    raise problem("HAYOT_ITEMS_LIMIT", "Не достигнут конец списка Hayot в пределах лимита.")
    if not seen:
        raise problem("HAYOT_ITEMS_EMPTY", "Hayot не вернул позиции; прежнее описание сохранено.")
    # Build a replacement, never append previously enriched text on refresh.
    description = "\n".join(facts)
    if len(description) > MAX_TEXT:
        raise problem("HAYOT_TEXT_LIMIT", f"Полный состав превышает лимит {MAX_TEXT} символов; прежнее описание сохранено.")
    out = {"description": description, "detail_checked_at": datetime.now(timezone.utc)}
    # Only codes observed in the public status reference; unknown stages stay unknown.
    status = {"open": "published", "close": "closed", "cancel": "cancelled",
              "canceled_by_minfin": "cancelled", "not_realized": "failed"}.get(proc.get("status")) if isinstance(proc.get("status"), str) else None
    if status:
        out["notice_status"] = status
    return out, len(seen)


def decode(raw):
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeError, TypeError, RecursionError):
        raise problem("HAYOT_RPC_FORMAT", "Hayot вернул некорректный JSON.") from None
    if not isinstance(data, dict) or "error" in data or "result" not in data:
        raise problem("HAYOT_RPC_ERROR", "Публичный API Hayot не вернул результат чтения.")
    return data["result"]
