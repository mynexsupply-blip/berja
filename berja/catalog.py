"""Whitelist for catalog writes. SQL identifiers never come directly from HTTP."""
from typing import Literal
from pydantic import BaseModel, Field, ConfigDict
from berja.db import jsonb
from berja.importers import normalize_identifier

class Strict(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)

class Supplier(Strict):
    name: str=Field(min_length=1,max_length=200)
    website: str=Field(default='',max_length=2000)
    country: str=Field(default='',max_length=120)
    active: bool=True

class Brand(Strict):
    name: str=Field(min_length=1,max_length=200)
    aliases: str=Field(default='',max_length=4000)

class Category(Strict):
    name: str=Field(min_length=1,max_length=200)
    parent_id: int|None=Field(default=None,gt=0)
    priority: int=Field(default=50,ge=0,le=100)
    enabled: bool=True

class Model(Strict):
    brand_id: int=Field(gt=0)
    name: str=Field(min_length=1,max_length=200)
    aliases: str=Field(default='',max_length=4000)

class Product(Strict):
    name: str=Field(min_length=1,max_length=500)
    category_id: int=Field(gt=0)
    brand_id: int|None=Field(default=None,gt=0)
    model_id: int|None=Field(default=None,gt=0)
    description: str=Field(default='',max_length=30000)
    attributes: dict=Field(default_factory=dict)
    active: bool=True

class Identifier(Strict):
    product_id: int=Field(gt=0)
    manufacturer_id: int|None=Field(default=None,gt=0)
    kind: Literal['OEM','MPN','SKU','other']='other'
    raw_value: str=Field(min_length=1,max_length=250)
    verified: bool=False

class Offer(Strict):
    product_id: int=Field(gt=0)
    supplier_id: int=Field(gt=0)
    supplier_sku: str=Field(default='',max_length=250)
    price: float|None=Field(default=None,ge=0,le=99999999999999)
    currency: str=Field(default='',max_length=8)

TABLES={
    'suppliers':Supplier,'brands':Brand,'categories':Category,'equipment_models':Model,
    'products':Product,'product_identifiers':Identifier,'supplier_offers':Offer
}

def audit(conn,actor,action,table,id,details):
    conn.execute("INSERT INTO audit_events(actor,action,entity,entity_id,details) VALUES(%s,%s,%s,%s,%s)",(actor,action,table,id,jsonb(details)))

def check_product(conn,data):
    if data['model_id']:
        m=conn.execute("SELECT brand_id FROM equipment_models WHERE id=%s FOR SHARE",(data['model_id'],)).fetchone()
        if not m or m['brand_id']!=data['brand_id']:
            raise ValueError('Марка и модель должны соответствовать друг другу.')

def write(conn,table,data,actor,id=None,document_id=None):
    schema=TABLES[table]
    values=schema.model_validate(data).model_dump()
    before=None
    if table=='categories':
        # Serialize hierarchy changes to rule out concurrent cycles.
        conn.execute("SELECT pg_advisory_xact_lock(98217342)")
    if table=='equipment_models':
        conn.execute("SELECT pg_advisory_xact_lock(98217343)")
    if table=='products':
        conn.execute("SELECT pg_advisory_xact_lock(98217343)")
        check_product(conn,values)
    if id is not None:
        before=conn.execute(f"SELECT * FROM {table} WHERE id=%s FOR UPDATE",(id,)).fetchone()
        if not before: raise LookupError()
    if table=='categories' and id is not None:
        parent=values['parent_id']
        if parent and conn.execute("""WITH RECURSIVE ancestors AS (
           SELECT id,parent_id FROM categories WHERE id=%s UNION
           SELECT c.id,c.parent_id FROM categories c JOIN ancestors a ON c.id=a.parent_id
           ) SELECT 1 FROM ancestors WHERE id=%s""",(parent,id)).fetchone():
            raise ValueError('Категория не может быть собственным предком.')
    if table=='equipment_models' and before and before['brand_id']!=values['brand_id']:
        if conn.execute("SELECT 1 FROM products WHERE model_id=%s LIMIT 1",(id,)).fetchone():
            raise ValueError('Модель используется в товарах. Создайте новую модель для другой марки.')
    if table=='product_identifiers':
        values['normalized_value']=normalize_identifier(values['raw_value'])
        if not values['normalized_value']: raise ValueError('Артикул не содержит букв или цифр.')
    if document_id is not None and table in ('product_identifiers','supplier_offers'):
        values['document_id']=document_id
    if 'attributes' in values: values['attributes']=jsonb(values['attributes'])
    cols=list(values)
    if id is None:
        sql=f"INSERT INTO {table} ({','.join(cols)}) VALUES ({','.join(['%s']*len(cols))}) RETURNING *"
        row=conn.execute(sql,list(values.values())).fetchone()
    else:
        sql=f"UPDATE {table} SET "+','.join(c+'=%s' for c in cols)+" WHERE id=%s RETURNING *"
        row=conn.execute(sql,[*values.values(),id]).fetchone()
    audit(conn,actor,'update' if before else 'create',table,row['id'],{
        # IDs and changed field names avoid copying secrets/prices into extra audit records.
        'fields':cols,'document_id':document_id})
    return row
