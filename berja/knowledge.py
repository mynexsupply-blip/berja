"""Private knowledge packs. No prices, supplier offers, OEM/compatibility approval or external calls."""
import re
import unicodedata
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from berja.db import jsonb
from berja.importers import ImportProblem
from berja.import_policy import CATEGORIES
from berja.webimport import public_url

Kind=Literal["manufacturer","supplier","series","model","part","term"]
MAX_ENTRIES=20000
MAX_TOTAL=100000

def canonical(s):
    return " ".join(unicodedata.normalize("NFKC",s).casefold().split())

class Strict(BaseModel):
    model_config=ConfigDict(extra="forbid",str_strip_whitespace=True)

class Evidence(Strict):
    document:str=Field(min_length=1,max_length=500)
    locator:str=Field(min_length=1,max_length=500)
    detail:str=Field(default="",max_length=1500)

class Entry(Strict):
    kind:Kind
    brand:str=Field(default="",max_length=200)
    key:str=Field(min_length=1,max_length=250)
    name:str=Field(min_length=1,max_length=500)
    category:str=Field(default="",max_length=200)
    aliases:list[str]=Field(default_factory=list,max_length=100)
    description:str=Field(default="",max_length=2000)
    website:str=Field(default="",max_length=2000)
    evidence:list[Evidence]=Field(min_length=1,max_length=200)

    @field_validator("category")
    @classmethod
    def category_known(cls,v):
        if v and v not in CATEGORIES: raise ValueError("Неизвестная поисковая категория.")
        return v

    @field_validator("aliases")
    @classmethod
    def aliases_valid(cls,values):
        if any(not isinstance(v,str) or not v.strip() or len(v)>500 for v in values):
            raise ValueError("Недопустимый вариант названия.")
        return list(dict.fromkeys(v.strip() for v in values))

    @field_validator("website")
    @classmethod
    def website_valid(cls,v):
        if v: public_url(v)
        return v

    @model_validator(mode="after")
    def correct_fields(self):
        if not any(c.isalnum() for c in self.key):
            raise ValueError("Пустой поисковый идентификатор.")
        if self.kind in ("manufacturer","supplier","series") and not self.brand:
            raise ValueError("Для профиля или серии нужна марка/организация.")
        if self.kind=="part" and (not any(c.isdigit() for c in self.key) or len(self.key)<4):
            raise ValueError("Артикул должен содержать номер.")
        # Reject null bytes before SQL storage, including source evidence.
        fields=[self.brand,self.key,self.name,self.category,self.description,self.website,*self.aliases]
        for ev in self.evidence: fields.extend([ev.document,ev.locator,ev.detail])
        if any("\x00" in s for s in fields):
            raise ValueError("Недопустимый символ в записи.")
        return self

class Pack(Strict):
    version:Literal[1]
    entries:list[Entry]=Field(min_length=1,max_length=MAX_ENTRIES)


def merge_unique(a,b,limit):
    result=list(a)
    for v in b:
        if v not in result: result.append(v)
    if len(result)>limit:
        raise ImportProblem("Превышен лимит вариантов или доказательств для одной записи. Разделите/очистите данные.")
    return result


def merge_entry(old,new):
    # The first name/site/category remain primary. Conflicting names are retained separately
    # and never turned into a verified part relationship or a product offer.
    data=dict(old)
    data["aliases"]=merge_unique(old["aliases"],[a for a in [new["name"],*new["aliases"]] if a!=old["name"]],100)
    data["evidence"]=merge_unique(old["evidence"],new["evidence"],200)
    for field in ("description","website","category"):
        if not old[field]: data[field]=new[field]
    return data


def apply_pack(conn,pack):
    conn.execute("SELECT pg_advisory_xact_lock(98217347)")
    fields=("kind","brand","brand_key","code","code_key","name","category","aliases","description","website","evidence")
    data={}
    for p in pack.entries:
        d=p.model_dump()
        d["code"]=d.pop("key")
        d["brand_key"]=canonical(d["brand"])
        d["code_key"]=canonical(d["code"])
        ident=(d["kind"],d["brand_key"],d["code_key"])
        data[ident]=merge_entry(data[ident],d) if ident in data else d
    old={(r["kind"],r["brand_key"],r["code_key"]):r for r in conn.execute("SELECT * FROM knowledge_entries").fetchall()}
    new=[]; updates=[]; unchanged=0
    for ident,row in data.items():
        before=old.get(ident)
        if not before:
            new.append(tuple(jsonb(row[f]) if f in ("aliases","evidence") else row[f] for f in fields))
            continue
        merged=merge_entry(before,row)
        changing=("category","aliases","description","website","evidence")
        if all(before[f]==merged[f] for f in changing):
            unchanged+=1;continue
        updates.append(tuple(jsonb(merged[f]) if f in ("aliases","evidence") else merged[f] for f in changing)+(before["id"],))
    if len(old)+len(new)>MAX_TOTAL:
        raise ImportProblem("Лимит базы знаний 100 000 записей. Сначала пересмотрите объём базы.")
    with conn.cursor() as cur:
        if new:
            cur.executemany("INSERT INTO knowledge_entries("+",".join(fields)+") VALUES("+",".join(["%s"]*len(fields))+")",new)
        if updates:
            cur.executemany("UPDATE knowledge_entries SET category=%s,aliases=%s,description=%s,website=%s,evidence=%s,updated_at=now() WHERE id=%s",updates)
    return {"received":len(pack.entries),"unique":len(data),"inserted":len(new),"updated":len(updates),"unchanged":unchanged}


def search_terms(conn,enabled_categories):
    rows=conn.execute("""SELECT id,kind,brand,code,name,category,aliases FROM knowledge_entries
        WHERE enabled ORDER BY id""").fetchall()
    terms=[]
    def push(row,value,kind,weight):
        if value: terms.append({"kind":kind,"term":value,"weight":weight,"category":row["category"],
                             "knowledge_id":row["id"],"brand":row["brand"],"name":row["name"]})
    for row in rows:
        cat=row["category"]
        if cat and cat not in enabled_categories: continue
        kind=row["kind"]
        if kind=="manufacturer":
            for alias in dict.fromkeys([row["brand"],row["name"],*row["aliases"]]):
                if len(re.sub(r"\W","",alias))>=3: push(row,alias,"knowledge_brand",35)
        elif kind=="series":
            # Short/ambiguous series only when the explicit brand occurs in the same phrase.
            push(row,row["brand"]+" "+row["code"],"knowledge_series",65)
        elif kind=="model":
            code=row["code"]
            compact="".join(c for c in code if c.isalnum())
            if len(compact)>=4 and any(c.isalpha() for c in compact) and any(c.isdigit() for c in compact):
                push(row,code,"knowledge_model",80)
        elif kind=="part":
            code=row["code"];compact="".join(c for c in code if c.isalnum())
            # Numeric identifiers need context; short drawing numbers are not search terms.
            if (compact.isdigit() and len(compact)>=6) or (len(compact)>=5 and any(c.isdigit() for c in compact) and any(c.isalpha() for c in compact)):
                push(row,code,"knowledge_part",90)
        elif kind=="term":
            if len(row["code"].split())>=2 or len(row["code"])>=10:
                push(row,row["code"],"knowledge_term",55)
    return terms
