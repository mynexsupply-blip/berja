"""Bounded, local procurement-list import. No network, AI, or source claims."""
import csv
from datetime import date, datetime
from io import BytesIO, StringIO
import re
from urllib.parse import urlsplit, parse_qsl
from zipfile import BadZipFile

from berja.importers import ImportProblem, check_zip, header_key
from berja.tender_collection import new_report
from berja.source_registry import WB_REGIONAL_SOURCES
from berja.webimport import public_url

MAX_FILE = 5 * 1024 * 1024
MAX_ROWS = 2000
MAX_COLUMNS = 50
HEADERS = {
    "external_id": {"external id","id","lot id","лот","номер лота","номер закупки","номер процедуры","lot raqami"},
    "title": {"title","name","название","наименование","предмет закупки","название закупки","nomi","xarid nomi"},
    "url": {"url","link","ссылка","первоисточник","ссылка на лот","havola"},
    "buyer": {"buyer","customer","заказчик","организатор","buyurtmachi"},
    "description": {"description","описание","позиции","техническое задание","tavsif"},
    "published_on": {"published on","дата публикации","опубликовано","e'lon sanasi"},
    "deadline_on": {"deadline on","deadline","срок","дедлайн","срок подачи","дата окончания","tugash sanasi"},
    "notice_type": {"notice type","тип","тип закупки","turi"},
    "reference_no": {"reference no","номер объявления","номер документа"},
}
REQUIRED={"external_id","title","url"}
LIMITS={"external_id":250,"title":1000,"url":2000,"buyer":500,"description":20000,"notice_type":150,"reference_no":250}
TEMPLATE=["Номер лота","Название","Ссылка на лот","Заказчик","Описание","Дата публикации","Дата окончания","Тип закупки","Номер объявления"]


def template():
    out=StringIO()
    csv.writer(out,delimiter=";").writerow(TEMPLATE)
    return out.getvalue().encode("utf-8-sig")


def source_link(value, source_url):
    try:
        u=public_url(value)
        host=urlsplit(source_url).hostname
        allowed={host}
        if host and host.startswith("www."):
            allowed.add(host[4:])
        elif host:
            allowed.add("www."+host)
        if host=="xarid.uzex.uz":
            allowed.add("new-xarid.uzex.uz")
        if source_url in WB_REGIONAL_SOURCES:
            # Country-specific source links point to the API; tender detail
            # links belong to the official projects site. A file cannot prove
            # country membership; the uploader chooses the correct source.
            allowed={"projects.worldbank.org"}
        # Do not store signed download links, credentials or tokens from files.
        sensitive={"token","access_token","api_key","apikey","key","signature","password","auth","session","sig","x-amz-signature"}
        if (u.hostname not in allowed or not (u.path.strip("/") or u.query)
            or any(k.casefold() in sensitive for k,_ in parse_qsl(u.query,keep_blank_values=True,max_num_fields=50))):
            raise ValueError
        return value
    except (ValueError, ImportProblem):
        raise ValueError("BAD_SOURCE_URL") from None


def text_value(value):
    if value is None: return ""
    if isinstance(value,bool): raise ValueError("BAD_VALUE")
    if isinstance(value,int):
        # Excel cannot preserve arbitrary long numeric identifiers.
        if abs(value)>=10**15: raise ValueError("UNSAFE_NUMBER")
        return str(value)
    if isinstance(value,float):
        if not value.is_integer() or abs(value)>=10**15: raise ValueError("UNSAFE_NUMBER")
        return str(int(value))
    if not isinstance(value,str): raise ValueError("BAD_VALUE")
    if "\x00" in value: raise ValueError("BAD_VALUE")
    return value.strip()


def read_date(value):
    if value is None or value=="": return None
    if isinstance(value,datetime): return value.date()
    if isinstance(value,date): return value
    if isinstance(value,str):
        for fmt in ("%Y-%m-%d","%d.%m.%Y"):
            try: return datetime.strptime(value.strip(),fmt).date()
            except ValueError: pass
    raise ValueError("BAD_DATE")


def parsed_rows(name,data):
    if not data or len(data)>MAX_FILE:
        raise ImportProblem("Файл закупок пустой или больше 5 МБ.")
    suffix=name.rsplit(".",1)[-1].lower()
    if suffix=="csv":
        try: content=data.decode("utf-8-sig")
        except UnicodeDecodeError: content=data.decode("cp1251")
        try: dialect=csv.Sniffer().sniff(content[:8192],delimiters=",;\t")
        except csv.Error: dialect=csv.excel
        yield from csv.reader(StringIO(content),dialect)
    elif suffix=="xlsx":
        from openpyxl import load_workbook
        check_zip(data)
        book=load_workbook(BytesIO(data),read_only=True,data_only=False,keep_links=False)
        try:
            # One sheet, explicitly stated; never silently skip hidden/imported data.
            if len(book.worksheets)!=1:
                raise ImportProblem("Оставьте один лист со списком закупок.")
            sheet=book.worksheets[0]
            if sheet.max_column and sheet.max_column>MAX_COLUMNS:
                raise ImportProblem("Допустимо не более 50 столбцов.")
            for cells in sheet.iter_rows(max_col=MAX_COLUMNS+1):
                yield [c.value if c.data_type!="f" else Formula() for c in cells]
        finally:
            book.close()
    else:
        raise ImportProblem("Поддерживаются CSV и XLSX.")

class Formula:
    pass


def parse_file(name,data,source_url):
    report=new_report()
    report.update(mode="file",invalid_rows=[],conflicts=0)
    rows={}
    conflicting=set()
    def reject(n,reason):
        report["invalid"]+=1
        report["invalid_reasons"][reason]=report["invalid_reasons"].get(reason,0)+1
        if len(report["invalid_rows"])<50:
            report["invalid_rows"].append({"row":n,"reason":reason})
    try:
        iterator=iter(parsed_rows(name,data))
        header=next(iterator,[])
        # The XLSX reader pads columns; strip blank trailing cells.
        while header and header[-1] is None: header.pop()
        if len(header)>MAX_COLUMNS: raise ImportProblem("Допустимо не более 50 столбцов.")
        mapping={}
        for i,v in enumerate(header):
            if not isinstance(v,str): continue
            key=header_key(v)
            for field,names in HEADERS.items():
                if key in names:
                    if field in mapping: raise ImportProblem("Повторяющиеся названия обязательных или дополнительных полей.")
                    mapping[field]=i
        if not REQUIRED.issubset(mapping):
            raise ImportProblem("Первая строка должна содержать номер лота, название и ссылку. Используйте шаблон.")
        for n,values in enumerate(iterator,2):
            if n>MAX_ROWS+1: raise ImportProblem("Допустимо не более 2 000 строк.")
            while values and values[-1] is None: values.pop()
            if len(values)>MAX_COLUMNS: raise ImportProblem("Допустимо не более 50 столбцов.")
            if not any(v is not None and v!="" for v in values): continue
            report["received"]+=1
            try:
                record={}
                for key,idx in mapping.items():
                    val=values[idx] if idx<len(values) else None
                    if isinstance(val,Formula): raise ValueError("FORMULA")
                    if key in ("published_on","deadline_on"):
                        record[key]=read_date(val)
                    else:
                        clean=text_value(val)
                        if len(clean)>LIMITS[key]: raise ValueError("VALUE_TOO_LONG")
                        record[key]=clean
                if not record["external_id"]: raise ValueError("NO_ID")
                if not record["title"]: raise ValueError("NO_TITLE")
                record["url"]=source_link(record["url"],source_url)
                if record.get("published_on") and record.get("deadline_on") and record["deadline_on"]<record["published_on"]:
                    raise ValueError("BAD_DATE_ORDER")
                ident=record["external_id"]
                if ident in conflicting:
                    reject(n,"DUPLICATE_CONFLICT")
                elif ident in rows:
                    prior,prior_n=rows[ident]
                    if prior==record: report["duplicates"]+=1
                    else:
                        conflicting.add(ident)
                        rows.pop(ident)
                        reject(prior_n,"DUPLICATE_CONFLICT")
                        reject(n,"DUPLICATE_CONFLICT")
                else:
                    rows[ident]=(record,n)
            except ValueError as exc:
                reject(n,str(exc))
        report["partial"]=bool(report["invalid"])
        return list(rows.values()),report
    except ImportProblem: raise
    except (BadZipFile, csv.Error, UnicodeError, ValueError, TypeError, OSError, KeyError, OverflowError) as exc:
        raise ImportProblem("Не удалось прочитать список закупок. Проверьте формат файла.") from None
    except Exception:
        raise ImportProblem("Не удалось открыть таблицу. Используйте корректный CSV или XLSX.") from None


def save_file(conn,source_id,records,report):
    # Called with the source locked: manual file cannot race the switch, or
    # overwrite automatic, legacy and manually entered procurement records.
    fields=("title","description","url","buyer","reference_no","notice_type","published_on","deadline_on")
    for record,n in records:
        row=conn.execute("SELECT * FROM tenders WHERE source_id=%s AND external_id=%s FOR UPDATE",
                         (source_id,record["external_id"])).fetchone()
        if row and row["ingest_method"]!="file":
            report["conflicts"]+=1
            continue
        if not row:
            values=[record.get(k,None if k.endswith("_on") else "") for k in fields]
            conn.execute(f"INSERT INTO tenders(source_id,external_id,{','.join(fields)},ingest_method) VALUES(%s,%s,{','.join(['%s']*len(fields))},'file')",
                         (source_id,record["external_id"],*values))
            report["inserted"]+=1
        else:
            values=[record[k] if k in record and record[k] not in (None,"") else row[k] for k in fields]
            if any(row[k]!=v for k,v in zip(fields,values)):
                conn.execute("UPDATE tenders SET "+",".join(k+"=%s" for k in fields)+",updated_at=now() WHERE id=%s",(*values,row["id"]))
                report["updated"]+=1
            else: report["unchanged"]+=1
    report["partial"]=bool(report["invalid"] or report["conflicts"])
