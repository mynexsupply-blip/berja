"""Bounded extractors. Every result is a draft, including structured website data."""
from dataclasses import dataclass
from io import BytesIO, StringIO
import csv
import re
import unicodedata
import zipfile
from itertools import chain

MAX_BYTES = 20 * 1024 * 1024
MAX_ROWS = 10000
MAX_CELL = 4000

class ImportProblem(ValueError):
    pass

@dataclass
class Draft:
    locator: str
    raw: dict
    payload: dict

def normalize_identifier(value):
    return ''.join(c for c in unicodedata.normalize('NFKC',value).upper() if c.isalnum())

def cell(value):
    return str(value if value is not None else '').strip()[:MAX_CELL]

HEADERS = {
    'name': {'name','product','product name','description','наименование','товар','название','номенклатура','наименование товара','описание','mahsulot','nomi','mahsulot nomi','item name','item description','наименование запчасти','наименование продукции','название товара','产品名称','品名'},
    'brand': {'brand','manufacturer','бренд','марка','производитель','ishlab chiqaruvchi'},
    'model': {'model','модель','modeli'},
    'identifier': {'sku','mpn','oem','part number','part no','артикул','код','номер детали','partnumber','каталожный номер','kod','part no.','oem number','номер запчасти','номер по каталогу','артикул производителя','деталь №'},
    'description': {'specification','specs','характеристики','технические характеристики','примечание','details'},
    'price': {'price','цена','стоимость','narx'},
    'currency': {'currency','валюта'},
}

HEADERS["name"].update({"item","material description","part description","product description","наименование материала","tovar nomi","mahsulot tavsifi","零件名称","物料描述"})
HEADERS["brand"].update({"make","manufacturer name","изготовитель","brend","品牌","制造商"})
HEADERS["model"].update({"equipment model","machine model","модель техники","модель оборудования","texnika modeli","型号","设备型号"})
HEADERS["identifier"].update({"part #","p/n","pn","oem part number","manufacturer part number","номер запчасти oem","номер по каталогу производителя","ehtiyot qism raqami","零件号","物料编码"})
HEADERS["description"].update({"technical specification","technical specifications","specifications","параметры","техническое описание","texnik xususiyatlar","规格","技术参数"})
HEADERS["price"].update({"unit price","цена за единицу","birlik narxi","单价"})
HEADERS["currency"].update({"currency code","код валюты","valyuta","币种"})

def header_key(value):
    return re.sub(r'\s+',' ',cell(value).casefold().replace('_',' ')).strip()

def row_mapping(values):
    mapping={}
    for i,v in enumerate(values):
        for key,names in HEADERS.items():
            if header_key(v) in names and key not in mapping:
                mapping[key]=i
    return mapping

def tabular(rows, sheet):
    iterator=iter(rows)
    prefix=[]
    for _ in range(30):
        try: prefix.append(next(iterator))
        except StopIteration: break
    options=[]
    for i,row in enumerate(prefix):
        mapping=row_mapping(row)
        if mapping and ('name' in mapping or 'identifier' in mapping):
            options.append((len(mapping),-i,mapping))
    best=max(options,key=lambda x:x[:2]) if options else None
    header_index=-best[1] if best else -1
    mapping=best[2] if best else {}
    header=[cell(v) for v in prefix[header_index]] if best else []
    technical=re.compile(r'^(?:diameter|length|width|height|weight|pressure|power|flow|capacity|диаметр|длина|ширина|высота|масса|вес|давление|мощность|расход|производительность)(?:\b|$)|^(?:直径|长度|重量|压力|功率)',re.I)
    for index,values in enumerate(chain(prefix,iterator),1):
        if index>MAX_ROWS+1:
            raise ImportProblem('Больше 10 000 строк. Разделите каталог.')
        values=[cell(v) for v in values]
        if len(values)>100:
            raise ImportProblem('Больше 100 столбцов. Разделите таблицу.')
        if not any(values) or index==header_index+1: continue
        if best and index>header_index+1 and row_mapping(values)==mapping: continue
        raw={f'{i+1}. {header[i] if i<len(header) else "Столбец"}':v for i,v in enumerate(values) if v}
        payload={k:values[i] for k,i in mapping.items() if i<len(values) and values[i]} if index>header_index+1 else {}
        if payload:
            specs=[f"{header[i]}: {v}" for i,v in enumerate(values) if v and i<len(header) and i not in mapping.values() and technical.match(header[i])]
            if specs:
                payload["description"]="; ".join(([payload["description"]] if payload.get("description") else [])+specs)[:MAX_CELL]
        yield Draft(f'{sheet}, строка {index}',raw,payload)

def check_zip(data):
    with zipfile.ZipFile(BytesIO(data)) as z:
        infos=z.infolist()
        if len(infos)>2000 or sum(i.file_size for i in infos)>100*1024*1024:
            raise ImportProblem('Слишком большой распакованный Excel.')
        if any(i.flag_bits & 1 for i in infos):
            raise ImportProblem('Защищённый паролем файл не поддерживается.')

def file_drafts(kind,data):
    if not data or len(data)>MAX_BYTES:
        raise ImportProblem('Файл пустой или больше 20 МБ.')
    if kind=='csv':
        csv.field_size_limit(100000)
        try:
            content=data.decode('utf-8-sig')
        except UnicodeDecodeError:
            content=data.decode('cp1251')
        try:
            dialect=csv.Sniffer().sniff(content[:8192],delimiters=',;\t')
        except csv.Error:
            dialect=csv.excel
        yield from tabular(csv.reader(StringIO(content),dialect),'CSV')
    elif kind=='xlsx':
        check_zip(data)
        from openpyxl import load_workbook
        book=load_workbook(BytesIO(data),read_only=True,data_only=True,keep_links=False)
        try:
            for sheet in book:
                if sheet.max_column and sheet.max_column>100:
                    raise ImportProblem('Больше 100 столбцов. Разделите таблицу.')
                yield from tabular(sheet.values,sheet.title)
        finally:
            book.close()
    elif kind=='xls':
        import xlrd
        book=xlrd.open_workbook(file_contents=data,on_demand=True)
        try:
            for sheet in book.sheets():
                yield from tabular((sheet.row_values(i) for i in range(sheet.nrows)),sheet.name)
        finally:
            book.release_resources()
    elif kind=='pdf':
        from pypdf import PdfReader
        pdf=PdfReader(BytesIO(data))
        if pdf.is_encrypted:
            raise ImportProblem('PDF защищён паролем.')
        if len(pdf.pages)>300:
            raise ImportProblem('Больше 300 страниц. Разделите PDF.')
        import time
        import subprocess
        from berja.ocr import recognize_page
        ocr_attempts=0
        deadline=time.monotonic()+180
        for i,page in enumerate(pdf.pages,1):
            t=(page.extract_text() or '').strip()
            method="pdf_text"
            notice="Нет текста. OCR не вернул результат."
            if not t:
                if ocr_attempts>=10 or time.monotonic()>=deadline:
                    notice="Достигнут лимит OCR. Разделите сканированный каталог."
                else:
                    ocr_attempts+=1
                    try:
                        t=recognize_page(data,i,timeout=max(1,min(20,int((deadline-time.monotonic())/2))))
                        method="ocr"
                    except (OSError,subprocess.SubprocessError):
                        notice="OCR недоступен или завершился ошибкой. Проверьте зависимости и файл."
            # Preserve page evidence in chunks. Do not guess products, models or compatibility.
            if not t:
                yield Draft(f'PDF, страница {i}',{'notice':notice},{})
            else:
                for j in range(0,len(t),MAX_CELL):
                    yield Draft(f'PDF, страница {i}, фрагмент {j//MAX_CELL+1}',{'text':t[j:j+MAX_CELL],'method':method}, {})
    else:
        raise ImportProblem('Формат файла не поддерживается.')

def collect_drafts(iterator):
    result=[]
    for d in iterator:
        result.append(d)
        if len(result)>MAX_ROWS:
            raise ImportProblem('Более 10 000 кандидатов. Разделите источник.')
    if not result:
        raise ImportProblem('Нет данных для проверки.')
    return result
