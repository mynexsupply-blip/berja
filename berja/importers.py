"""Bounded extractors. Every result is a draft, including structured website data."""
from dataclasses import dataclass
from io import BytesIO, StringIO
import csv
import re
import unicodedata
import zipfile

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
    'name': {'name','product','product name','description','наименование','товар','название','номенклатура','наименование товара','описание','mahsulot','nomi','mahsulot nomi'},
    'brand': {'brand','manufacturer','бренд','марка','производитель','ishlab chiqaruvchi'},
    'model': {'model','модель','modeli'},
    'identifier': {'sku','mpn','oem','part number','part no','артикул','код','номер детали','partnumber','каталожный номер','kod'},
    'description': {'specification','specs','характеристики','технические характеристики','примечание','details'},
    'price': {'price','цена','стоимость','narx'},
    'currency': {'currency','валюта'},
}

def header_key(value):
    return re.sub(r'\s+',' ',cell(value).casefold().replace('_',' ')).strip()

def tabular(rows, sheet):
    header, mapping = None, {}
    for index, values in enumerate(rows,1):
        if index > MAX_ROWS + 1:
            raise ImportProblem('Больше 10 000 строк. Разделите каталог.')
        values = [cell(v) for v in values]
        if len(values)>100:
            raise ImportProblem('Больше 100 столбцов. Разделите таблицу.')
        if not any(values):
            continue
        if header is None:
            header = values
            for i,v in enumerate(values):
                for key, names in HEADERS.items():
                    if header_key(v) in names and key not in mapping:
                        mapping[key]=i
            if mapping:
                continue
            # Unknown table layout: preserve the first row as a draft.
            header = [f'Столбец {i+1}' for i in range(len(values))]
        raw={f'{i+1}. {header[i] if i<len(header) else ""}':v for i,v in enumerate(values) if v}
        payload={k:values[i] for k,i in mapping.items() if i<len(values) and values[i]}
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
        for i,page in enumerate(pdf.pages,1):
            t=(page.extract_text() or '').strip()
            # Preserve page evidence in chunks. Do not guess products, models or compatibility.
            if not t:
                yield Draft(f'PDF, страница {i}',{'notice':'Нет текста. Для скана требуется OCR.'},{})
            else:
                for j in range(0,len(t),MAX_CELL):
                    yield Draft(f'PDF, страница {i}, фрагмент {j//MAX_CELL+1}',{'text':t[j:j+MAX_CELL]}, {})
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
