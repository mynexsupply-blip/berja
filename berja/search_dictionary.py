"""Deterministic multilingual tender vocabulary; no invented catalogue identities."""
import re
import unicodedata
from collections import defaultdict
from berja.tender_taxonomy import BRAND_VARIANTS, PROCUREMENT_GROUPS

GROUPS={
 "Горная и карьерная техника": ["mining equipment","haul truck","haul trucks","карьерный самосвал","карьерные самосвалы","карьерных самосвалов","горно-шахтное оборудование","карьерная техника","kon texnikasi","kon samosvali","карьер самосвали","矿山设备"],
 "Строительная спецтехника": ["excavator","excavators","bulldozer","wheel loader","motor grader","экскаватор","экскаваторы","экскаватора","экскаваторов","бульдозер","бульдозеры","погрузчик","погрузчики","фронтальный погрузчик","автогрейдер","автогрейдеры","дорожный каток","ekskavator","buldozer","yuklagich","экскаваторлар","挖掘机"],
 "Запасные части и комплектующие": ["spare parts","replacement parts","запчасти","запчастей","запасные части","запасных частей","ehtiyot qismlar","ehtiyot qismlari","эҳтиёт қисмлар","эҳтиёт қисмлари","备件"],
 "Буровые станки DTH": ["DTH drilling rig","down the hole drilling rig","буровой станок DTH","буровые станки DTH","DTH burg'ilash qurilmasi","DTH бурғилаш қурилмаси","潜孔钻机"],
 "Буровые станки RC": ["RC drilling rig","reverse circulation drilling","буровой станок RC","буровые станки RC","бурение с обратной циркуляцией","RC burg'ilash qurilmasi","反循环钻机"],
 "Буровой инструмент": ["DTH hammer","drill bit","drill rod","пневмоударник","пневмоударники","пневмоударников","буровая коронка","буровые коронки","буровых коронок","буровая штанга","буровые штанги","буровой инструмент","бурового инструмента","burg'ilash asboblari","бургилаш асбоблари","бурғилаш асбоблари","钻头"],
 "Компрессорное оборудование": ["air compressor","air compressors","screw compressor","portable compressor","воздушный компрессор","воздушные компрессоры","винтовой компрессор","винтовые компрессоры","винтовых компрессоров","дизельный компрессор","компрессорная установка","havo kompressori","vintli kompressor","ҳаво компрессори","空气压缩机"],
 "Гидравлика и пневматика": ["hydraulic pump","hydraulic cylinder","hydraulic motor","гидронасос","гидронасосы","гидравлический насос","гидроцилиндр","гидроцилиндры","гидромотор","gidravlik nasos","гидравлик насос","液压泵"],
 "Двигатели и трансмиссии": ["diesel engine","diesel engines","transmission","дизельный двигатель","дизельные двигатели","двигатель дизельный","трансмиссия","коробка передач","dizel dvigatel","dizel dvigateli","дизел двигатели","柴油发动机"],
 "Расходные материалы": ["oil filter","fuel filter","масляный фильтр","масляные фильтры","топливный фильтр","топливные фильтры","воздушный фильтр","moy filtri","yonilg'i filtri","havo filtri","滤清器"],
}
# Broad terms are intentionally weaker than specific equipment categories.
BROAD_GROUPS={
 "Горная и карьерная техника":["горная техника","горное оборудование"],
 "Строительная спецтехника":["спецтехника","спецтехники","maxsus texnika"],
 "Компрессорное оборудование":["compressor","compressors","компрессор","компрессоры","компрессора","компрессоров","kompressor","kompressorlar"],
}
GENERIC_DRILLS=["буровая установка","буровые установки","буровых установок","drilling rig","drilling rigs","burg'ilash qurilmasi","бурғилаш қурилмаси"]
APOSTROPHES=str.maketrans({c:"'" for c in "ʻʼ‘’`´"})
def norm(value):
    value=unicodedata.normalize("NFKC",value).casefold().translate(APOSTROPHES).replace("ё","е")
    return " ".join(re.findall(r"[^\W_]+",value,re.UNICODE))
# Numeric part numbers may also be prices, quantities or unrelated IDs.
PART_CONTEXT=re.compile(r"\b(?:part numbers?|spare parts?|replacement parts?|oem|mpn|артикул\w*|каталожн\w+ номер\w*|запчаст\w*|запасн\w+ част\w*|номер детал\w*|ehtiyot qism\w*)\b")
class Matcher:
    def __init__(self,terms):
        self.terms=[]
        self.index=defaultdict(set)
        self.compact_index=defaultdict(set)
        self.chinese=[]
        for term in terms:
            key=norm(term["term"])
            if not key: continue
            compact=""
            if term.get("kind") in ("knowledge_part","knowledge_model","identifier","model"):
                # A hyphenated code can also be printed contiguously. Do not match partial tokens.
                compact="".join(key.split())
            chinese=bool(re.search(r"[\u3400-\u9fff]",key))
            idx=len(self.terms)
            self.terms.append((term,key,compact,chinese,norm(term.get("brand") or "")))
            self.index[key.split()[0]].add(idx)
            if compact:
                self.index[compact].add(idx)
                self.compact_index[compact].add(idx)
            if chinese: self.chinese.append(idx)
    def match(self,text):
        normalized=" "+norm(text)+" "
        words=normalized.split()
        tokens=set(words)
        joined_codes=set()
        # The source may split an alphanumeric code (SAC 2200) whose catalogue
        # spelling has no separator. Only join at most three adjacent short
        # tokens and only if the result is a known mixed identifier/model.
        if self.compact_index:
            for i in range(len(words)-1):
                if len(words[i])>16: continue
                for size in (2,3):
                    chunk=words[i:i+size]
                    if len(chunk)!=size or any(len(x)>16 for x in chunk): continue
                    candidate="".join(chunk)
                    if (candidate in self.compact_index and any(c.isdigit() for c in candidate)
                            and any(c.isalpha() for c in candidate)):
                        joined_codes.add(candidate)
        part_context=bool(PART_CONTEXT.search(normalized))
        hits=[]
        candidates=set(self.chinese)
        for token in tokens:
            candidates.update(self.index.get(token,()))
        for code in joined_codes:
            candidates.update(self.compact_index[code])
        for idx in sorted(candidates):
            term,key,compact,chinese,brand=self.terms[idx]
            if ((" "+key+" " in normalized) or (chinese and key in normalized) or (compact and (compact in tokens or compact in joined_codes))):
                # Context changes the strength, not the evidence. No OEM confirmation inferred.
                if compact.isdigit():
                    # A number may be a price, quantity, year, etc. Even verified
                    # identifiers are not proof of a matching product in such context.
                    label=r"(?:price|total|amount|quantity|цена|сумма|итого|количество|narx|miqdor)"
                    unit=r"(?:uzs|usd|eur|сум|сўм|руб|шт|pcs|dona)"
                    code=re.escape(key)
                    if re.search(r" (?:"+label+r") "+code+r" | "+code+r" "+unit+r" ",normalized):
                        hits.append({**term,"weight":min(40,term["weight"]),"reason":"numeric_price_or_quantity"})
                        continue
                    if len(compact)<6 or not (part_context or (brand and " "+brand+" " in normalized)):
                        hits.append({**term,"weight":min(40,term["weight"]),"reason":"numeric_without_context"})
                        continue
                hits.append(term)
        return sorted(hits,key=lambda x:-x["weight"])

def match(text,terms):
    return Matcher(terms).match(text)

def vocabulary(conn):
    rows=conn.execute("""WITH active_products AS (
        SELECT p.*,c.name AS category,coalesce(b.name,'') AS brand
        FROM products p JOIN categories c ON c.id=p.category_id
        LEFT JOIN brands b ON b.id=p.brand_id WHERE p.active AND c.enabled
      )
      SELECT DISTINCT * FROM (
        SELECT 'product' AS kind,p.name AS term,70 AS weight,p.category,p.brand FROM active_products p
        UNION ALL SELECT 'brand',p.brand,35,p.category,p.brand FROM active_products p WHERE p.brand<>''
        UNION ALL SELECT 'model',m.name,85,p.category,p.brand FROM equipment_models m JOIN active_products p ON p.model_id=m.id
        UNION ALL SELECT 'model',trim(a),85,p.category,p.brand FROM equipment_models m JOIN active_products p ON p.model_id=m.id
            CROSS JOIN LATERAL regexp_split_to_table(m.aliases,',') AS a
        UNION ALL SELECT 'identifier',i.raw_value,100,p.category,coalesce(b.name,p.brand) FROM product_identifiers i
            JOIN active_products p ON p.id=i.product_id LEFT JOIN brands b ON b.id=i.manufacturer_id WHERE i.verified
        UNION ALL SELECT 'brand',trim(a),35,p.category,p.brand FROM brands b JOIN active_products p ON p.brand_id=b.id
            CROSS JOIN LATERAL regexp_split_to_table(b.aliases,',') AS a
      ) AS terms WHERE term<>'' ORDER BY weight DESC,term,category,brand LIMIT 10000""").fetchall()
    enabled={r["name"] for r in conn.execute("SELECT name FROM categories WHERE enabled").fetchall()}
    result=[dict(r) for r in rows if len(norm(r["term"]))>=3]
    for group,terms in GROUPS.items():
        if group in enabled:
            result.extend({"kind":"category","term":t,"weight":55,"category":group} for t in terms)
    for group,terms in BROAD_GROUPS.items():
        if group in enabled:
            result.extend({"kind":"category_generic","term":t,"weight":45,"category":group} for t in terms)
    if enabled.intersection({'Буровые станки DTH','Буровые станки RC'}):
        result.extend({'kind':'category_generic','term':t,'weight':45} for t in GENERIC_DRILLS)
    from berja.knowledge import search_terms
    # Owner-approved procurement terms stay active independently of catalog switches.
    for group, terms in PROCUREMENT_GROUPS.items():
        result.extend({"kind":"category","term":term,"weight":65,"category":group}
                      for term in terms)
    for brand, variants in BRAND_VARIANTS.items():
        result.extend({"kind":"brand","term":term,"weight":35,"brand":brand}
                      for term in variants)
    result.extend(search_terms(conn,enabled))
    return result
